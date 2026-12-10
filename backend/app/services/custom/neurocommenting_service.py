"""Neurocommenting: pool accounts leave relevant comments on posts."""
import asyncio
import json
import logging
import random
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .account_roles import account_matches_action
from .account_pacing import (
    account_is_resting,
    farm_overlap_active_hours,
    schedule_account_retry,
    schedule_account_target_rest,
)
from .module_account_filters import no_accounts_picked, skip_account_for_module
from .module_delays import format_delay_ru
from .chat_inspect_service import probe_comments_readonly
from .chat_membership_service import (
    account_is_joined,
    ensure_watcher_membership,
    get_reader_account,
    is_chat_watchable,
    list_joined_task_chats,
    list_watchable_chats,
    recover_reader_after_error,
    retire_reader_and_replace,
)
from .chat_scope import apply_entity_metadata, commit_chat_scan, count_target_actions_today, is_broadcast_channel, is_lab_chat, is_paused, is_public_readable
from .pending_action_service import enqueue_pending_action, has_pending_action
from .post_engagement import (
    NEUROCOMMENTING,
    SHILLING,
    SKIP,
    claim_post_engagement,
    get_post_engagement_claim,
    post_target_id,
)
from .rotation_service import (
    current_daily_messages_sent,
    moscow_day_start_utc_naive,
    record_successful_send,
)
from .shilling_service import perform_post_shilling
from .telegram_account_client import TelegramAccountClient
from .telegram_error_handler import comment_send_error_label, execute_with_telegram_retry, is_comments_unusable
from .telegram_invite import chat_entity_key
from ...alembic.database import release_session_before_wait
from ...alembic.models import AutomationActionLog, ChatTarget, CustomAutomation, CustomPrompt, PoolAccount, PromptType, SocialAccount
from ...config import settings
from ...services.ai_authoring import ai_client
from .conversation_guard import sanitize_public_text
from .lead_keywords import matched_lead_keyword, normalize_lead_keywords
from .prompt_service import ProviderOutage, is_provider_outage, render_prompt

logger = logging.getLogger(__name__)


DEFAULT_NEUROCOMMENTING_PROMPT = """Ты — участник Telegram-чата/канала. Тебе показали пост.
Напиши короткий, естественный, релевантный комментарий (1-2 предложения), который продолжает дискуссию или добавляет ценность.
Не спами, не используй хештеги, не предлагай ссылки.

Пост:
{post_text}

Контекст чата:
{chat_title}

Верни ТОЛЬКО JSON:
{
  "comment": "текст комментария"
}"""


# Cursor is the real filter (only unseen posts). Age is a safety backstop.
# 20 min was meant for "first replies", but join waves take hours and most
# channels post a few times a day — so the scanner armed the cursor on stale
# history and never commented. Six hours still skips yesterday, but a channel
# joined at noon can get a comment on this morning's post.
POST_MAX_AGE = timedelta(hours=6)

# Anti-spam-bot delay: some channels have bots that auto-delete comments posted
# within the first few minutes of a post.  We always wait at least this long.
POST_COMMENT_DELAY_MIN_SECONDS = 3 * 60   # 3 min
POST_COMMENT_DELAY_MAX_SECONDS = 4 * 60   # 4 min
_COMMENT_SCAN_BATCH = 4
_READ_TIMEOUT_SECONDS = 25
_PASS_SCAN_BUDGET_SECONDS = 110
_TERMINAL_COMMENT_ERRORS = frozenset({"no_discussion", "comments_closed", "discussion_private"})
_SKIP_DIGEST_SECONDS = 600
_last_skip_digest_at: dict[int, datetime] = {}
_SKIP_DIGEST_LABELS = {
    "armed_cursor": "старые посты, курсор",
    "no_fresh_posts": "нет свежих постов",
    "comments_closed": "комменты закрыты",
    "not_watchable": "ещё не вступили",
    "not_channel": "не канал",
    "no_account": "нет аккаунта",
    "night": "ночной простой",
    "chat_daily_limit": "лимит чата",
    "chat_daily_target_limit": "лимит действий",
    "rolled_skip": "вероятность",
    "deferred": "отложено",
    "paused": "на паузе",
    "account_blocked": "аккаунт заблокирован",
    "read_timeout": "тайм-аут чтения",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _message_posted_at(msg) -> datetime | None:
    raw = getattr(msg, "date", None)
    if not isinstance(raw, datetime):
        return None
    if raw.tzinfo is not None:
        return raw.astimezone(timezone.utc).replace(tzinfo=None)
    return raw


def is_fresh_channel_post(msg, *, now: datetime | None = None, lab_mode: bool = False) -> bool:
    """True only while a comment can still land among the first replies."""
    if lab_mode:
        return True
    posted = _message_posted_at(msg)
    if posted is None:
        return False
    current = now or _utc_now()
    return posted >= current - POST_MAX_AGE


def post_cursor_id(chat_target) -> int:
    raw = str(getattr(chat_target, "last_message_id", None) or "").strip()
    if not raw:
        return 0
    try:
        return int(raw)
    except ValueError:
        return 0


def set_post_cursor(chat_target, message_id: int) -> None:
    latest = int(message_id)
    if latest <= 0:
        return
    if latest > post_cursor_id(chat_target):
        chat_target.last_message_id = str(latest)


def collect_new_channel_posts(history, chat_target, *, lab_mode: bool = False, now: datetime | None = None):
    """Keep only posts the watcher has not seen yet.

    First scan comments on a still-fresh post if there is one; otherwise arms
    the cursor so we do not dump comments on old history.
    """
    messages = []
    for msg in history or []:
        if not msg or not getattr(msg, "text", None) or getattr(msg, "id", None) is None:
            continue
        messages.append(msg)
    messages.sort(key=lambda item: int(item.id))
    latest = int(messages[-1].id) if messages else 0
    if lab_mode:
        fresh = [item for item in messages if is_fresh_channel_post(item, now=now, lab_mode=True)]
        return fresh, latest, None
    cursor = post_cursor_id(chat_target)
    if latest and cursor <= 0:
        fresh = [item for item in messages if is_fresh_channel_post(item, now=now, lab_mode=False)]
        if fresh:
            return [fresh[-1]], latest, None
        return [], latest, "armed_cursor"
    new_posts = [
        item
        for item in messages
        if int(item.id) > cursor and is_fresh_channel_post(item, now=now, lab_mode=False)
    ]
    return new_posts, latest, None


async def _skip_chat(session: AsyncSession, chat_target: ChatTarget, reason: str) -> dict[str, Any]:
    await commit_chat_scan(session, chat_target)
    return {"status": "skipped", "reason": reason}


def _media_root() -> Path:
    return Path(settings.MEDIA_ROOT).resolve()


def _extract_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    return json.loads(raw)


async def _load_prompt(session: AsyncSession, automation_id: int, prompt_id: int | None = None) -> str:
    if prompt_id:
        chosen = await session.get(CustomPrompt, prompt_id)
        if chosen and chosen.custom_automation_id == automation_id and chosen.content:
            return str(chosen.content).strip()
    prompt = await session.scalar(
        select(CustomPrompt).where(
            CustomPrompt.custom_automation_id == automation_id,
            CustomPrompt.prompt_type == PromptType.NEUROCOMMENTING.value,
            CustomPrompt.is_active.is_(True),
        ).order_by(CustomPrompt.created_at.desc())
    )
    if prompt and prompt.content:
        return str(prompt.content).strip()
    return DEFAULT_NEUROCOMMENTING_PROMPT


async def _generate_comment(
    session: AsyncSession,
    automation_id: int,
    *,
    post_text: str,
    chat_title: str,
    prompt_id: int | None = None,
) -> str:
    prompt = render_prompt(
        await _load_prompt(session, automation_id, prompt_id),
        {"post_text": post_text or "", "chat_title": chat_title or ""},
    )
    try:
        await release_session_before_wait(session)
        response = await ai_client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=200,
            temperature=0.8,
        )
        data = _extract_json(response.choices[0].message.content or "")
        comment = sanitize_public_text(str(data.get("comment") or "").strip())
        return comment[:500]
    except Exception as exc:
        if is_provider_outage(exc):
            logger.warning("Comment generation stopped: provider error: %s", exc)
            raise ProviderOutage(str(exc)[:300]) from exc
        logger.warning("Comment generation failed: %s", exc)
        from .job_service import log_active

        await log_active(
            automation_id,
            "neurocommenting",
            f"Не смог написать текст комментария: {exc}",
            level="error",
        )
        return ""


def account_comment_daily_limit(
    account: SocialAccount | None,
    automation: CustomAutomation | None,
    *,
    lab_mode: bool = False,
    run_config: dict[str, Any] | None = None,
) -> int:
    if lab_mode:
        return 10**9
    try:
        cap = int((run_config or {}).get("max_per_account") or 15)
    except (TypeError, ValueError):
        cap = 15
    cap = max(1, min(200, cap))
    from .account_pacing import effective_daily_target_max
    auto_cap = effective_daily_target_max(account, automation)
    if auto_cap > 0:
        return min(cap, auto_cap)
    return cap


def _word_count(text: str) -> int:
    return len(re.findall(r"\w+", text or "", flags=re.UNICODE))


def _as_int_list(raw: Any) -> list[int]:
    items: list[int] = []
    for value in raw or []:
        try:
            items.append(int(value))
        except (TypeError, ValueError):
            continue
    return items


def comment_ready_at(
    *,
    posted_at: datetime,
    wait_seconds: float,
    rest_until: datetime | None,
) -> datetime:
    """Antibot pause after the post, then the account's action gap if it is later.

    A comment queued during the 40–60 min rest must wait that rest out, not be dropped.
    """
    ready = posted_at + timedelta(seconds=max(0.0, float(wait_seconds)))
    if rest_until is not None and rest_until > ready:
        return rest_until
    return ready


def _delay_bounds(run_config: dict[str, Any] | None) -> tuple[float, float]:
    from .module_delays import clamp_action_delay_pair

    low, high = clamp_action_delay_pair(
        run_config or {},
        default_min=POST_COMMENT_DELAY_MIN_SECONDS,
        default_max=POST_COMMENT_DELAY_MAX_SECONDS,
    )
    return float(low), float(high)


def chat_comment_daily_limit(config: dict | None, *, lab_mode: bool = False) -> int:
    if lab_mode:
        return 10**9
    raw = (config or {}).get("max_per_day")
    if raw is None or raw == "":
        return 10
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 10


def account_reached_daily_cap(account: SocialAccount | None, limit: int) -> bool:
    return current_daily_messages_sent(account) >= limit


async def _count_chat_comments_today(
    session: AsyncSession,
    automation_id: int,
    chat_target_id: int,
) -> int:
    started = moscow_day_start_utc_naive()
    count = await session.scalar(
        select(func.count(AutomationActionLog.id)).where(
            AutomationActionLog.custom_automation_id == automation_id,
            AutomationActionLog.action_type == "neurocommenting",
            AutomationActionLog.result == "success",
            AutomationActionLog.target_id.like(f"{chat_target_id}:%"),
            AutomationActionLog.created_at >= started,
        )
    )
    return int(count or 0)


async def _already_commented(
    session: AsyncSession,
    automation_id: int,
    chat_target_id: int,
    message_id: int,
) -> bool:
    target_id = f"{chat_target_id}:{message_id}"
    row = await session.scalar(
        select(AutomationActionLog).where(
            AutomationActionLog.custom_automation_id == automation_id,
            AutomationActionLog.action_type == "neurocommenting",
            AutomationActionLog.target_id == target_id,
            AutomationActionLog.result.in_(("success", *_TERMINAL_COMMENT_ERRORS)),
        ).limit(1)
    )
    return row is not None


def _record_terminal_comment_fail(
    session: AsyncSession,
    automation_id: int,
    chat_target: ChatTarget,
    account: SocialAccount,
    post_id: int,
    error: str,
    *,
    post_text: str = "",
    text: str = "",
) -> None:
    session.add(
        AutomationActionLog(
            custom_automation_id=automation_id,
            social_account_id=account.id,
            action_type="neurocommenting",
            target_id=f"{chat_target.id}:{post_id}",
            target_type="chat_post",
            result=error[:32],
            payload={
                "chat_target_id": chat_target.id,
                "chat_title": chat_target.title,
                "post_id": post_id,
                "post_text": (post_text or "")[:500],
                "text": (text or "")[:500],
                "error": error,
            },
            created_at=_utc_now(),
        )
    )


async def _send_comment(
    session: AsyncSession,
    automation_id: int,
    chat_target: ChatTarget,
    account: SocialAccount,
    post_id: int,
    text: str,
    *,
    post_text: str = "",
    lab_mode: bool = False,
) -> str | None:
    """Return None if the comment was sent, otherwise a short error code."""
    from .account_restriction import restriction_blocks_action

    if getattr(account, "is_channel_banned", False) or getattr(account, "is_frozen", False):
        return "account_cannot_write"
    if restriction_blocks_action(account, "neurocommenting"):
        return "account_cannot_write"
    if not account.session_file_path:
        return "no_session"
    session_path = _media_root() / account.session_file_path
    if not session_path.exists():
        return "no_session"

    payload = {
        "chat_target_id": chat_target.id,
        "chat_title": chat_target.title,
        "post_id": post_id,
        "post_text": (post_text or "")[:500],
        "text": text,
        "_mod_probed": False,
    }
    try:
        async with TelegramAccountClient.for_account(account) as client:
            entity = await client.get_entity(
                chat_entity_key(chat_target)
            )
            from .chat_join_service import join_linked_discussion
            from .human_dm import human_send_public

            async def _send():
                discussion = await join_linked_discussion(client, entity)
                return await human_send_public(
                    client,
                    entity,
                    text,
                    comment_to=post_id,
                    discussion_entity=discussion,
                    lab_mode=lab_mode,
                )

            await execute_with_telegram_retry(
                session,
                account,
                _send,
                action_type="neurocommenting",
                target_id=f"{chat_target.id}:{post_id}",
                target_type="chat_post",
                payload=payload,
                automation_id=automation_id,
                log_errors=False,
                telegram_client=client,
            )
    except Exception as exc:
        logger.warning("Send comment failed for chat %s post %s: %s", chat_target.id, post_id, exc)
        label = comment_send_error_label(exc)
        if is_comments_unusable(exc):
            from .chat_membership_service import blackbox_unusable_chat

            await blackbox_unusable_chat(session, chat_target, reason="comments_closed")
        if label in _TERMINAL_COMMENT_ERRORS:
            _record_terminal_comment_fail(
                session,
                automation_id,
                chat_target,
                account,
                post_id,
                label,
                post_text=post_text,
                text=text,
            )
        await session.commit()
        return label

    await record_successful_send(session, account)
    log = AutomationActionLog(
        custom_automation_id=automation_id,
        social_account_id=account.id,
        action_type="neurocommenting",
        target_id=f"{chat_target.id}:{post_id}",
        target_type="chat_post",
        result="success",
        payload=payload,
        created_at=_utc_now(),
    )
    session.add(log)
    await session.commit()
    from .job_service import actor_label, chat_label, clip_text, log_active

    await log_active(
        automation_id,
        "neurocommenting",
        f"{actor_label(account)} прокомментировал {chat_label(chat_target)}: «{clip_text(text)}»",
    )
    return None


async def process_chat_target(
    session: AsyncSession,
    automation_id: int,
    chat_target: ChatTarget,
    *,
    max_comments_per_run: int = 1,
    include_lab: bool = False,
    lab_mode: bool = False,
    run_config: dict[str, Any] | None = None,
    work_pool: Any = None,
    unavailable_reader_sessions: set[int] | None = None,
) -> dict[str, Any]:
    if is_lab_chat(chat_target) and not (include_lab or lab_mode):
        return await _skip_chat(session, chat_target, "lab")
    if is_paused(chat_target):
        return await _skip_chat(session, chat_target, "paused")
    if chat_target.chat_type and not is_broadcast_channel(chat_target):
        return await _skip_chat(session, chat_target, "not_channel")
    if chat_target.comments_open is False:
        return await _skip_chat(session, chat_target, "comments_closed")
    if not await is_chat_watchable(session, chat_target):
        await ensure_watcher_membership(session, automation_id, chat_target, include_lab=include_lab or lab_mode)
        return await _skip_chat(session, chat_target, "not_watchable")

    automation = await session.get(CustomAutomation, automation_id)
    if not automation:
        return await _skip_chat(session, chat_target, "automation_missing")
    neuro_enabled = bool(automation.is_neurocommenting_enabled) or lab_mode
    shilling_enabled = bool(automation.is_shilling_enabled) and not lab_mode
    if shilling_enabled:
        ns = (automation.module_settings or {}).get("neuroshilling") or {}
        if isinstance(ns, dict) and ns.get("post_shilling") is False:
            shilling_enabled = False
    if not neuro_enabled and not shilling_enabled:
        return await _skip_chat(session, chat_target, "feature_disabled")

    config = dict(chat_target.neurocommenting_config or {})
    cfg = run_config or {}
    if cfg.get("max_per_chat") not in (None, ""):
        config["max_per_day"] = cfg.get("max_per_chat")
    allowed_accounts = set(_as_int_list(cfg.get("account_ids")))
    if not lab_mode and not allowed_accounts:
        return await _skip_chat(session, chat_target, "no_account")
    keywords = normalize_lead_keywords(cfg.get("keywords"))
    post_filter = str(cfg.get("post_filter") or "new").strip().lower()
    try:
        min_words = max(0, int(cfg.get("min_words") or 0))
    except (TypeError, ValueError):
        min_words = 0
    try:
        probability = max(0, min(100, int(cfg.get("probability") if cfg.get("probability") is not None else 100)))
    except (TypeError, ValueError):
        probability = 100
    prompt_id = cfg.get("prompt_id")
    try:
        prompt_id = int(prompt_id) if prompt_id else None
    except (TypeError, ValueError):
        prompt_id = None
    delay_min, delay_max = _delay_bounds(cfg)
    respect_night = bool(cfg.get("respect_night_hours", True))
    chat_limit = chat_comment_daily_limit(config, lab_mode=lab_mode)
    # Hard cap: max 3 target actions per chat per day to avoid annoying admins.
    target_actions_today = 0 if lab_mode else await count_target_actions_today(session, automation_id, chat_target.id)
    if not lab_mode and target_actions_today >= chat_target.max_daily_target_actions:
        return await _skip_chat(session, chat_target, "chat_daily_target_limit")
    # Per-actor randomized daily cap is checked inside the actor-selection loop.
    chat_sent_today = 0 if lab_mode else await _count_chat_comments_today(session, automation_id, chat_target.id)
    tried = set(unavailable_reader_sessions or ())
    chat_id = chat_target.id
    account = None
    posts = []
    while True:
        account = await get_reader_account(session, chat_target, exclude_account_ids=tried)
        if not account:
            return await _skip_chat(session, chat_target, "no_account")
        if allowed_accounts and account.id not in allowed_accounts:
            tried.add(account.id)
            continue
        from .task_dedup import account_owns_chat

        if work_pool is not None:
            if not work_pool.allows(automation, "neurocommenting", account.id, chat_target.id):
                tried.add(account.id)
                continue
        elif not account_owns_chat(automation, "neurocommenting", account.id, chat_target.id):
            tried.add(account.id)
            continue
        pool = await session.scalar(
            select(PoolAccount).where(
                PoolAccount.social_account_id == account.id,
                PoolAccount.custom_automation_id == automation_id,
            )
        )
        if skip_account_for_module(cfg, account, pool):
            tried.add(account.id)
            continue
        if not account.session_file_path:
            tried.add(account.id)
            continue
        session_path = _media_root() / account.session_file_path
        if not session_path.exists():
            tried.add(account.id)
            continue
        tried.add(account.id)
        reader_id = account.id
        posts = []
        await session.commit()
        read_stage = "session"
        try:
            async with asyncio.timeout(_READ_TIMEOUT_SECONDS), TelegramAccountClient.for_account(account) as client:
                read_stage = "probe"
                probe = await probe_comments_readonly(client, chat_target)
                if probe.members_count:
                    chat_target.members_count = probe.members_count
                if probe.last_activity_at:
                    chat_target.last_activity_at = probe.last_activity_at
                if probe.comments_open is not None:
                    chat_target.comments_open = probe.comments_open
                chat_target.comments_checked_at = _utc_now()
                chat_target.comments_check_error = probe.error
                if probe.chat_read_lost:
                    await retire_reader_and_replace(
                        session, chat_target, account.id, error=probe.error
                    )
                    continue
                if probe.account_blocked:
                    return await _skip_chat(session, chat_target, "account_blocked")
                if probe.comments_open is False:
                    return await _skip_chat(session, chat_target, "comments_closed")
                read_stage = "entity"
                entity = await client.get_entity(
                    chat_entity_key(chat_target)
                )
                apply_entity_metadata(chat_target, entity)
                if not is_broadcast_channel(chat_target):
                    return await _skip_chat(session, chat_target, "not_channel")
                read_stage = "history"
                history = await client.client.get_messages(entity, limit=12)
                posts, latest_id, cursor_reason = collect_new_channel_posts(
                    history, chat_target, lab_mode=lab_mode
                )
                filtered = []
                for msg in posts:
                    sender = getattr(msg, "sender", None)
                    sender_id = getattr(sender, "id", None)
                    if sender_id == account.id or (sender_id and str(sender_id) in (account.username or "")):
                        continue
                    filtered.append(msg)
                posts = filtered
                if latest_id:
                    set_post_cursor(chat_target, latest_id)
                if cursor_reason == "armed_cursor":
                    return await _skip_chat(session, chat_target, "armed_cursor")
                if not posts:
                    return await _skip_chat(session, chat_target, "no_fresh_posts")
                if not lab_mode and respect_night and not farm_overlap_active_hours():
                    return await _skip_chat(session, chat_target, "night")
            break
        except TimeoutError:
            logger.warning("Reading channel %s timed out at %s", chat_id, read_stage)
            if read_stage == "session" and unavailable_reader_sessions is not None:
                unavailable_reader_sessions.add(reader_id)
            await session.rollback()
            fresh_chat = await session.get(ChatTarget, chat_id)
            if fresh_chat is not None:
                await commit_chat_scan(session, fresh_chat)
            return {"status": "error", "reason": "read_timeout"}
        except Exception as exc:
            logger.warning("Fetch posts for chat %s failed: %s", chat_target.id, exc)
            if await recover_reader_after_error(session, chat_target, account, exc):
                continue
            await commit_chat_scan(session, chat_target)
            return {"status": "error", "error": str(exc)}

    if not account:
        return await _skip_chat(session, chat_target, "no_account")

    posts.sort(key=lambda msg: int(msg.id), reverse=True)
    sent = 0
    shilled = 0
    deferred = 0
    if not lab_mode and chat_sent_today >= chat_limit:
        chat_target.last_scanned_at = _utc_now()
        chat_target.updated_at = _utc_now()
        await session.commit()
        return {"status": "ok", "sent": 0, "shilled": 0, "reason": "chat_daily_limit"}
    for post in posts:
        if min_words and _word_count(post.text or "") < min_words:
            continue
        if post_filter == "keywords":
            if not keywords or not matched_lead_keyword(post.text or "", keywords):
                continue
        if probability < 100 and random.random() * 100 > probability:
            continue
        if await _already_commented(session, automation_id, chat_target.id, post.id):
            continue
        if await has_pending_action(
            session, automation_id, "neurocommenting", post_target_id(chat_target.id, post.id)
        ):
            continue
        if sent + shilled >= max_comments_per_run:
            break
        if not lab_mode and chat_sent_today + sent >= chat_limit:
            break

        actor = account
        if getattr(actor, "is_channel_banned", False):
            actor = await get_reader_account(
                session, chat_target, require_writable=True, exclude_account_ids={account.id}
            )
            if not actor:
                continue

        claimed = await claim_post_engagement(
            session,
            automation_id=automation_id,
            chat_target_id=chat_target.id,
            post_id=post.id,
            account_id=actor.id,
            neuro_enabled=neuro_enabled,
            shilling_enabled=shilling_enabled,
            lab_mode=lab_mode,
        )
        if claimed == SKIP:
            continue
        if claimed == SHILLING:
            result = await perform_post_shilling(
                session,
                automation,
                chat_target,
                post.id,
                post_text=post.text or "",
            )
            if result.get("status") == "ok":
                shilled += 1
                continue
            # Only a skip from before any message is sent can become a comment.
            # setup_failed / reply_failed may already have posted the question.
            if not neuro_enabled or result.get("status") != "skipped":
                continue
            if result.get("reason") not in {
                "post_shilling_off",
                "channel_not_selected",
                "chat_daily_target_limit",
                "other_action",
                "comments_closed",
                "need_two_accounts",
                "same_account",
                "same_telegram_user",
                "account_blocked",
                "reader_lost",
                "waiting_join",
                "empty_dialogue",
            }:
                continue
            claim_row = await get_post_engagement_claim(
                session, automation_id, chat_target.id, post.id
            )
            if claim_row is not None and claim_row.result == SHILLING:
                claim_row.result = NEUROCOMMENTING
                await session.commit()
            claimed = NEUROCOMMENTING
        if claimed != NEUROCOMMENTING or not neuro_enabled:
            continue
        if not lab_mode:
            from .daily_quota import account_blocked_for_task
            from .pending_action_service import pending_comment_count

            if await account_blocked_for_task(
                session,
                automation_id,
                actor,
                "neurocommenting",
                cfg,
                default_max=15,
                extra_done=await pending_comment_count(session, automation_id, actor.id),
            ):
                continue
        if not lab_mode and account_is_resting(actor):
            from .pending_action_service import COMMENT_QUEUE_PER_ACCOUNT, pending_comment_count

            if await pending_comment_count(session, automation_id, actor.id) < COMMENT_QUEUE_PER_ACCOUNT:
                posted_at = _message_posted_at(post) or _utc_now()
                wait = random.uniform(delay_min, delay_max)
                ready = comment_ready_at(
                    posted_at=posted_at,
                    wait_seconds=wait,
                    rest_until=getattr(actor, "next_action_at", None),
                )
                pending = await enqueue_pending_action(
                    session,
                    automation_id=automation_id,
                    chat_target=chat_target,
                    account=actor,
                    action_type="neurocommenting",
                    target_id=post_target_id(chat_target.id, post.id),
                    payload={"post_id": post.id, "post_text": (post.text or "")[:500], "prompt_id": prompt_id},
                )
                if pending and pending.status != "done":
                    pending.next_attempt_at = ready
                    await session.commit()
                    from .job_service import actor_label, chat_label, log_active

                    remaining = max(0.0, (ready - _utc_now()).total_seconds())
                    await log_active(
                        automation_id,
                        "neurocommenting",
                        f"{actor_label(actor)} отложил комментарий в {chat_label(chat_target)} "
                        f"на {format_delay_ru(remaining)} — пауза между действиями",
                    )
                    deferred += 1
            continue
        pool = await session.scalar(
            select(PoolAccount).where(
                PoolAccount.social_account_id == actor.id,
                PoolAccount.custom_automation_id == automation_id,
            )
        )
        if not account_matches_action(pool, actor, "commenting"):
            continue
        joined = await account_is_joined(session, chat_target.id, actor.id)
        if not joined and not is_public_readable(chat_target):
            continue

        # ── Anti-spam-bot delay ──────────────────────────────────────────────
        # Some channels have bots that auto-delete comments posted within the
        # first 3-4 min after a post.  If the post is still too fresh, defer
        # the send by creating a pending action with a future next_attempt_at.
        # The pending action worker will pick it up once the delay has elapsed.
        if not lab_mode:
            posted_at = _message_posted_at(post)
            if posted_at is not None:
                post_age = (_utc_now() - posted_at).total_seconds()
                min_delay = random.uniform(delay_min, delay_max)
                if post_age < min_delay:
                    remaining = min_delay - post_age
                    delay_until = posted_at + timedelta(seconds=min_delay)
                    pending = await enqueue_pending_action(
                        session,
                        automation_id=automation_id,
                        chat_target=chat_target,
                        account=actor,
                        action_type="neurocommenting",
                        target_id=post_target_id(chat_target.id, post.id),
                        payload={"post_id": post.id, "post_text": (post.text or "")[:500], "prompt_id": prompt_id},
                    )
                    if pending:
                        pending.next_attempt_at = delay_until
                        await session.commit()
                        from .job_service import actor_label, chat_label, log_active

                        await log_active(
                            automation_id,
                            "neurocommenting",
                            f"{actor_label(actor)} отложил комментарий в {chat_label(chat_target)} "
                            f"на {format_delay_ru(remaining)} — пост ещё свежий, ждём антибот-паузу",
                        )
                        deferred += 1
                    continue
        # ────────────────────────────────────────────────────────────────────

        try:
            comment = await _generate_comment(
                session,
                automation_id,
                post_text=post.text,
                chat_title=chat_target.title or "",
                prompt_id=prompt_id,
            )
        except ProviderOutage:
            await session.rollback()
            return {
                "status": "ok",
                "sent": sent,
                "shilled": shilled,
                "deferred": deferred,
                "reason": "provider_outage",
            }
        if not comment:
            continue

        send_error = await _send_comment(
            session, automation_id, chat_target, actor, post.id, comment, post_text=post.text or "", lab_mode=lab_mode
        )
        if send_error is None:
            sent += 1
            if not lab_mode:
                from .module_delays import clamp_comment_gap_pair

                gap_lo, gap_hi = clamp_comment_gap_pair(cfg)
                schedule_account_target_rest(actor, seconds=random.uniform(gap_lo, gap_hi))
        elif not lab_mode:
            if send_error in _TERMINAL_COMMENT_ERRORS:
                from .module_delays import clamp_comment_gap_pair

                gap_lo, gap_hi = clamp_comment_gap_pair(cfg)
                schedule_account_target_rest(actor, seconds=random.uniform(gap_lo, gap_hi))
            else:
                schedule_account_retry(actor)

    chat_target.last_scanned_at = _utc_now()
    chat_target.updated_at = _utc_now()
    await session.commit()
    reason = None
    if sent == 0 and shilled == 0:
        if deferred:
            reason = "deferred"
        elif posts:
            reason = "rolled_skip"
        else:
            reason = "no_fresh_posts"
    return {"status": "ok", "sent": sent, "shilled": shilled, "deferred": deferred, "reason": reason}


def _comment_scan_limit() -> int:
    return min(max(int(settings.CUSTOM_ACTION_SCAN_BATCH or 20), 1), _COMMENT_SCAN_BATCH)


def _skip_digest_line(skip_counts: dict[str, int], *, chats: int, sent: int, deferred: int) -> str:
    parts = [f"Проверил {chats} каналов, куда уже вступили: отправил {sent}, отложил {deferred}"]
    bits = []
    for key, count in skip_counts.items():
        if count <= 0:
            continue
        bits.append(f"{_SKIP_DIGEST_LABELS.get(key, key)} {count}")
    if bits:
        parts.append("пропуски: " + ", ".join(bits))
    return ". ".join(parts)


def _should_log_skip_digest(automation_id: int, *, sent: int, deferred: int) -> bool:
    now = _utc_now()
    if sent or deferred:
        _last_skip_digest_at[automation_id] = now
        return True
    last = _last_skip_digest_at.get(automation_id)
    if last is not None and (now - last).total_seconds() < _SKIP_DIGEST_SECONDS:
        return False
    _last_skip_digest_at[automation_id] = now
    return True


async def run_neurocommenting_pass(automation_id: int, run_config: dict[str, Any] | None = None) -> dict[str, Any]:
    from ...alembic.database import async_session_maker

    total_sent = 0
    total_deferred = 0
    chat_count = 0
    skip_counts: dict[str, int] = {}
    started_at = asyncio.get_running_loop().time()
    async with async_session_maker() as session:
        automation = await session.get(CustomAutomation, automation_id)
        if not automation:
            return {"status": "skipped", "reason": "feature_disabled", "chats_processed": 0, "comments_sent": 0}

        cfg = run_config if isinstance(run_config, dict) else None
        if cfg is None:
            from .job_service import load_active_job_params

            cfg = await load_active_job_params(session, automation_id, "neurocommenting")
        if cfg is None:
            cfg = ((automation.module_settings or {}).get("neurocommenting") or {})
        from .pending_action_service import process_due_pending_actions

        try:
            flushed = await process_due_pending_actions(
                session, automation_id, action_types=("neurocommenting",), limit=1
            )
        except ProviderOutage:
            return {
                "chats_processed": 0,
                "comments_sent": 0,
                "comments_deferred": 0,
                "skips": {"provider_outage": 1},
            }
        if not (
            automation.is_neurocommenting_enabled
            or automation.is_shilling_enabled
            or bool(cfg.get("enabled"))
        ):
            logger.info("Post engagement disabled or automation not found for %s", automation_id)
            return {
                "status": "skipped",
                "reason": "feature_disabled",
                "chats_processed": 0,
                "comments_sent": flushed,
            }
        if no_accounts_picked(cfg):
            return {
                "status": "skipped",
                "reason": "no_accounts",
                "chats_processed": 0,
                "comments_sent": flushed,
            }
        if flushed:
            from .job_service import log_active

            await log_active(
                automation_id,
                "neurocommenting",
                f"Отправил {flushed} отложенных комментариев по уже вступившим каналам",
            )
            total_sent += flushed
        from .task_targets import has_chat_pool, load_work_pool

        scan_limit = _comment_scan_limit()
        work_pool = await load_work_pool(session, automation_id, cfg, task_key="neurocommenting")
        explicit_chat_pool = has_chat_pool(cfg)
        if explicit_chat_pool and not work_pool.active:
            return {
                "chats_processed": 0,
                "comments_sent": total_sent,
                "comments_deferred": 0,
                "skips": {"empty_chat_pool": 1},
            }
        chat_ids = work_pool.chat_ids if work_pool.active else set()
        chats = [
            chat
            for chat in await list_joined_task_chats(
                session,
                automation_id,
                _as_int_list(cfg.get("account_ids")),
                chat_ids,
                limit=scan_limit,
            )
            if is_broadcast_channel(chat) or not chat.chat_type
        ]
        if not chats and not (explicit_chat_pool or work_pool.active):
            chats = [
                chat
                for chat in await list_watchable_chats(
                    session,
                    automation_id,
                    limit=scan_limit,
                )
                if is_broadcast_channel(chat) or not chat.chat_type
            ]
        from .task_dedup import persist_unique_chats

        persist_unique_chats(
            automation,
            "neurocommenting",
            _as_int_list(cfg.get("account_ids")),
            list(work_pool.assigned) or [chat.id for chat in chats],
        )
        await session.commit()
        selected_chat_ids = [chat.id for chat in chats]
        unavailable_reader_sessions: set[int] = set()
        for chat_id in selected_chat_ids:
            if asyncio.get_running_loop().time() - started_at >= _PASS_SCAN_BUDGET_SECONDS:
                break
            chat_target = await session.get(ChatTarget, chat_id)
            if chat_target is None:
                continue
            try:
                res = await process_chat_target(
                    session,
                    automation_id,
                    chat_target,
                    max_comments_per_run=1,
                    run_config=cfg,
                    work_pool=work_pool,
                    unavailable_reader_sessions=unavailable_reader_sessions,
                )
                if res.get("reason") == "provider_outage":
                    break
                chat_count += 1
                sent_now = int(res.get("sent") or 0)
                deferred_now = int(res.get("deferred") or 0)
                total_sent += sent_now
                total_deferred += deferred_now
                if sent_now or deferred_now:
                    break
                if sent_now == 0 and deferred_now == 0:
                    reason = str(res.get("reason") or "skipped")
                    skip_counts[reason] = skip_counts.get(reason, 0) + 1
            except ProviderOutage:
                break
            except Exception as exc:
                await session.rollback()
                logger.exception("Neurocommenting failed for chat %s: %s", chat_id, exc)
                from .job_service import log_active

                await log_active(
                    automation_id,
                    "neurocommenting",
                    f"Ошибка канала #{chat_id}: {exc}",
                    level="error",
                )

        if chat_count and _should_log_skip_digest(
            automation_id, sent=total_sent, deferred=total_deferred
        ):
            from .job_service import log_active

            await log_active(
                automation_id,
                "neurocommenting",
                _skip_digest_line(
                    skip_counts, chats=chat_count, sent=total_sent, deferred=total_deferred
                ),
            )

    return {
        "chats_processed": chat_count,
        "comments_sent": total_sent,
        "comments_deferred": total_deferred,
        "skips": skip_counts,
    }


async def run_lab_neurocommenting_pass(automation_id: int) -> dict[str, Any]:
    from ...alembic.database import async_session_maker

    total_sent = 0
    chat_count = 0
    async with async_session_maker() as session:
        automation = await session.get(CustomAutomation, automation_id)
        if not automation or not (automation.test_channel_username or "").strip():
            return {"status": "skipped", "reason": "no_lab_channel", "chats_processed": 0, "comments_sent": 0}

        chats = [
            chat
            for chat in await list_watchable_chats(session, automation_id, include_lab=True)
            if is_lab_chat(chat) and is_broadcast_channel(chat)
        ]
        for chat_target in chats:
            try:
                res = await process_chat_target(
                    session,
                    automation_id,
                    chat_target,
                    lab_mode=True,
                    max_comments_per_run=10,
                )
                if res.get("reason") == "provider_outage":
                    break
                chat_count += 1
                if res.get("sent"):
                    total_sent += int(res["sent"])
            except ProviderOutage:
                break
            except Exception as exc:
                logger.exception("Lab neurocommenting failed for chat %s: %s", chat_target.id, exc)

    return {"chats_processed": chat_count, "comments_sent": total_sent}
