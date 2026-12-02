"""AI content factory routes for /custom automations."""
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from logging import getLogger
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import select

from .dependencies import get_current_custom_automation
from .schemas import (
    ContentFactoryAccountConnectRequest,
    ContentFactoryAccountUpdateRequest,
    ContentFactoryGrokBotRequest,
    ContentFactorySettingsUpdate,
    ContentFactoryYoutubeOauthStartRequest,
)
from ..alembic.database import async_session_maker
from ..alembic.models import CustomAutomation, CustomContentFactoryAccount, CustomProxy
from ..config import settings as app_settings
from ..services.custom.content_factory_antifraud import factory_return_url
from ..services.custom.content_factory_media import factory_grok_bot_id, factory_media_file, factory_media_signature
from ..services.custom.content_factory_pipeline import FACTORY_UPLOAD_LIMIT, generate_now, publish_own_material, run_content_factory_pass
from ..services.custom.content_factory_proxy import (
    handshake_proxy,
    httpx_proxy_url,
)
from ..services.custom.content_factory_publishers import (
    oauth_configured,
    youtube_exchange_code,
    youtube_oauth_url,
)
from ..services.custom.content_factory_service import (
    apply_settings_update,
    connect_account,
    dashboard_snapshot,
    delete_account,
    get_or_create_settings,
    get_video,
    list_accounts,
    list_token_usage,
    list_videos,
    recent_warmup_events_map,
    retry_video,
    serialize_account,
    serialize_settings,
    serialize_video,
    skip_video,
    sync_module_flag,
    update_account,
)
from ..services.youtube_client import get_youtube_client
from ..utils.crypto import decrypt_token, encrypt_token

logger = getLogger(__name__)
_USED_OAUTH_STATE: dict[str, float] = {}


async def _row_proxy(session, account):
    if not account.proxy_id or account.proxy_problem:
        return None
    return await session.get(CustomProxy, int(account.proxy_id))


def _consume_oauth_state(state: str, exp: float | None) -> None:
    now = time.time()
    for key, until in list(_USED_OAUTH_STATE.items()):
        if until < now:
            _USED_OAUTH_STATE.pop(key, None)
    digest = hashlib.sha256(state.encode("utf-8")).hexdigest()
    if digest in _USED_OAUTH_STATE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth state уже использован. Запустите подключение снова.",
        )
    _USED_OAUTH_STATE[digest] = float(exp or now + 1200)
router = APIRouter()


@router.api_route("/content-factory/media/{automation_id}/{video_id}/{name}", methods=["GET", "HEAD"])
async def get_signed_content_factory_media(
    automation_id: int, video_id: int, name: str, expires: int = 0, signature: str = "",
):
    expected = factory_media_signature(automation_id, video_id, name, expires)
    if expires <= time.time() or not hmac.compare_digest(expected.encode(), signature.encode()):
        raise HTTPException(status_code=404, detail="Файл недоступен")
    path = factory_media_file(automation_id, video_id, name)
    if path is None:
        raise HTTPException(status_code=404, detail="Файл недоступен")
    return FileResponse(path, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/automations/{automation_id}/content-factory")
async def get_content_factory(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = await dashboard_snapshot(session, automation.id)
        await session.commit()
        return snapshot


@router.get("/automations/{automation_id}/content-factory/settings")
async def get_content_factory_settings(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        row = await get_or_create_settings(session, automation.id)
        await session.commit()
        return serialize_settings(row)


@router.put("/automations/{automation_id}/content-factory/settings")
async def update_content_factory_settings(
    automation_id: int,
    payload: ContentFactorySettingsUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation.id, with_for_update=True)
        row = await get_or_create_settings(session, automation.id)
        apply_settings_update(row, payload.model_dump(exclude_unset=True))
        if db_automation is not None:
            sync_module_flag(db_automation, row.enabled)
        await session.commit()
        await session.refresh(row)
        return serialize_settings(row)


@router.post("/automations/{automation_id}/content-factory/grok-bot")
async def save_grok_carousel_bot(
    automation_id: int,
    payload: ContentFactoryGrokBotRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    """Keep one carousel bot for the factory. xAI has no create-bot call, so the brief lives here."""
    import httpx

    async with async_session_maker() as session:
        row = await get_or_create_settings(session, automation.id)
        incoming = payload.model_dump(exclude_unset=True)
        apply_settings_update(row, incoming)
        await session.commit()
        await session.refresh(row)
        key = ""
        raw = getattr(row, "xai_api_key_enc", None)
        if raw:
            try:
                key = decrypt_token(raw)
            except Exception:
                key = ""
        key = key or (app_settings.XAI_API_KEY or "").strip()
        ready = False
        detail = "Сохраните ключ xAI, затем бот сможет собирать пачки."
        if key:
            try:
                async with httpx.AsyncClient(timeout=20.0) as client:
                    response = await client.get(
                        "https://api.x.ai/v1/models",
                        headers={"Authorization": f"Bearer {key}"},
                    )
                if response.is_success:
                    ready = True
                    detail = "Бот сохранён. Ключ Grok отвечает, карусели пойдут через него."
                else:
                    detail = f"Ключ Grok не принят: HTTP {response.status_code}"
            except Exception as exc:
                detail = f"До Grok не достучались: {exc}"[:240]
        return {
            "bot_id": factory_grok_bot_id(automation.id),
            "grok_bot_name": row.grok_bot_name,
            "grok_bot_brief": row.grok_bot_brief,
            "ready": ready,
            "detail": detail,
        }


@router.get("/automations/{automation_id}/content-factory/accounts")
async def get_content_factory_accounts(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        settings = await get_or_create_settings(session, automation.id)
        accounts = await list_accounts(session, automation.id)
        events_map = await recent_warmup_events_map(session, [item.id for item in accounts])
        proxy_ids = {item.proxy_id for item in accounts if item.proxy_id}
        proxies = {}
        if proxy_ids:
            rows = await session.scalars(select(CustomProxy).where(
                CustomProxy.id.in_(proxy_ids), CustomProxy.custom_automation_id == automation.id, CustomProxy.is_active.is_(True),
            ))
            proxies = {row.id: row for row in rows}
        await session.commit()
        return {
            "items": [
                serialize_account(
                    item,
                    settings,
                    warmup_events=events_map.get(item.id) or [],
                    proxy=proxies.get(item.proxy_id),
                )
                for item in accounts
            ],
            "youtube_oauth_ready": oauth_configured(),
        }


@router.post("/automations/{automation_id}/content-factory/accounts", status_code=status.HTTP_201_CREATED)
async def create_content_factory_account(
    automation_id: int,
    payload: ContentFactoryAccountConnectRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            account = await connect_account(
                session,
                automation_id=automation.id,
                platform=payload.platform.strip().lower(),
                display_name=payload.display_name,
                handle=payload.handle,
                external_id=payload.external_id,
                credentials=payload.credentials,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        settings = await get_or_create_settings(session, automation.id)
        proxy = await _row_proxy(session, account)
        await session.commit()
        await session.refresh(account)
        return serialize_account(account, settings, proxy=proxy)


@router.patch("/automations/{automation_id}/content-factory/accounts/{account_id}")
async def patch_content_factory_account(
    automation_id: int,
    account_id: int,
    payload: ContentFactoryAccountUpdateRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            account = await update_account(
                session,
                automation_id=automation.id,
                account_id=account_id,
                payload=payload.model_dump(exclude_unset=True),
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        settings = await get_or_create_settings(session, automation.id)
        proxy = await _row_proxy(session, account)
        await session.commit()
        await session.refresh(account)
        return serialize_account(account, settings, proxy=proxy)


@router.delete("/automations/{automation_id}/content-factory/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_content_factory_account(
    automation_id: int,
    account_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            await delete_account(session, automation_id=automation.id, account_id=account_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        await session.commit()
    return None


@router.post("/automations/{automation_id}/content-factory/accounts/youtube/oauth-start")
async def start_youtube_oauth(
    automation_id: int,
    payload: ContentFactoryYoutubeOauthStartRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    account_id: Optional[int] = Query(None),
):
    if not oauth_configured():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="YouTube OAuth не настроен на сервере. Вставьте refresh_token вручную.",
        )
    state_payload = {
        "automation_id": automation.id,
        "return_url": factory_return_url(
            payload.return_url,
            automation.id,
            base_url=app_settings.BASE_URL or "",
        ),
        "exp": (datetime.now(timezone.utc) + timedelta(minutes=20)).timestamp(),
    }
    if account_id:
        async with async_session_maker() as session:
            account = await session.get(CustomContentFactoryAccount, account_id)
            if not account or account.custom_automation_id != automation.id or account.platform != "youtube":
                raise HTTPException(status_code=404, detail="Канал YouTube не найден")
        state_payload["account_id"] = int(account_id)
    state = encrypt_token(json.dumps(state_payload, ensure_ascii=False))
    redirect_uri = (app_settings.YOUTUBE_OAUTH_REDIRECT_URI or "").strip() or None
    try:
        auth_url = youtube_oauth_url(state=state, redirect_uri=redirect_uri)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {"auth_url": auth_url}


@router.get("/content-factory/youtube/callback")
async def youtube_oauth_callback(
    code: str = Query(""),
    state: str = Query(""),
    error: Optional[str] = Query(None),
):
    if error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error)
    try:
        data = json.loads(decrypt_token(state))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Некорректный OAuth state: {exc}")
    automation_id = int(data.get("automation_id") or 0)
    if not automation_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="В state нет automation_id")
    exp = data.get("exp")
    try:
        if exp is not None and float(exp) < datetime.now(timezone.utc).timestamp():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="OAuth state истёк, запустите подключение снова")
    except HTTPException:
        raise
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректный OAuth state")
    _consume_oauth_state(state, float(exp) if exp is not None else None)
    return_url = factory_return_url(
        str(data.get("return_url") or "").strip() or None,
        automation_id,
        base_url=app_settings.BASE_URL or "",
    )
    sep = "&" if "?" in return_url else "?"
    known_account_id = None
    raw_account_id = data.get("account_id")
    if raw_account_id not in (None, ""):
        try:
            known_account_id = int(raw_account_id)
        except (TypeError, ValueError):
            known_account_id = -1
    async with async_session_maker() as session:
        automation = await session.get(CustomAutomation, automation_id)
        if automation is None or automation.status == "archived":
            raise HTTPException(status_code=404, detail="Автоматизация не найдена")
        proxy = await handshake_proxy(session, automation_id, account_id=known_account_id)
        proxy_url = httpx_proxy_url(proxy)
        if proxy is None or not proxy_url:
            await session.rollback()
            return RedirectResponse(f"{return_url}{sep}youtube=no_proxy")
        try:
            tokens = await youtube_exchange_code(code=code, proxy_url=proxy_url)
        except Exception as exc:
            await session.rollback()
            detail = str(exc).strip() or "YouTube не выдал токен"
            lowered = detail.lower()
            if any(marker in lowered for marker in ("ya29.", "client_secret", "refresh_token=", "access_token=")):
                detail = "YouTube не выдал токен через прокси аккаунта"
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail[:300])
        display_name = "YouTube"
        external_id = ""
        link_error = None
        try:
            health = await get_youtube_client().health_check(token_bundle=tokens, proxy=proxy_url)
            if health.get("ok"):
                display_name = str((health.get("details") or {}).get("title") or display_name)
                external_id = str(health.get("external_id") or "")
                if external_id == "youtube":
                    external_id = ""
            if isinstance(health.get("token_bundle"), dict):
                tokens = {**tokens, **health["token_bundle"]}
            if not str(tokens.get("refresh_token") or "").strip():
                link_error = "YouTube не отдал refresh. Access один, обновить его будет нечем."
        except Exception:
            logger.info("YouTube health_check after OAuth failed")
            link_error = "YouTube не подтвердил канал через прокси аккаунта."
        if not external_id:
            await session.rollback()
            return RedirectResponse(f"{return_url}{sep}youtube=channel_unverified")
        try:
            account = await connect_account(
                session,
                automation_id=automation_id,
                platform="youtube",
                display_name=display_name,
                handle="",
                external_id=external_id,
                credentials={
                    "access_token": str(tokens.get("access_token") or ""),
                    "refresh_token": str(tokens.get("refresh_token") or ""),
                    "expires_at": str(tokens.get("expires_at") or ""),
                    "token_type": str(tokens.get("token_type") or "Bearer"),
                },
                preferred_proxy_id=proxy.id,
                verify=False,
                link_error=link_error,
                expected_account_id=known_account_id,
            )
        except ValueError:
            await session.rollback()
            return RedirectResponse(f"{return_url}{sep}youtube=channel_mismatch")
        await session.commit()
        account_id = account.id
    return_url = factory_return_url(
        str(data.get("return_url") or "").strip() or None,
        automation_id,
        base_url=app_settings.BASE_URL or "",
    )
    sep = "&" if "?" in return_url else "?"
    return RedirectResponse(f"{return_url}{sep}youtube=connected&account_id={account_id}")


@router.post("/automations/{automation_id}/content-factory/manual", status_code=status.HTTP_202_ACCEPTED)
async def publish_content_factory_manual(
    automation_id: int,
    account_id: int = Form(...),
    title: str = Form(""),
    caption: str = Form(""),
    media_kind: str = Form("carousel"),
    files: list[UploadFile] = File(...),
    automation: CustomAutomation = Depends(get_current_custom_automation),
    request_key: str | None = Header(None, alias="Idempotency-Key", min_length=1, max_length=100),
):
    blobs: list[tuple[str, bytes]] = []
    total = 0
    for upload in files:
        raw = await upload.read(FACTORY_UPLOAD_LIMIT - total + 1)
        total += len(raw)
        if total > FACTORY_UPLOAD_LIMIT:
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Материалы должны занимать не более 19 МБ")
        blobs.append((upload.filename or "file", raw))
    async with async_session_maker() as session:
        try:
            video = await publish_own_material(
                session,
                automation_id=automation.id,
                account_id=account_id,
                title=title,
                caption=caption,
                media_kind=media_kind,
                files=blobs,
                request_key=request_key,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        await session.commit()
        video = await get_video(session, automation.id, video.id)
        return serialize_video(video)


@router.get("/automations/{automation_id}/content-factory/videos")
async def get_content_factory_videos(
    automation_id: int,
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(40, ge=1, le=100),
    offset: int = Query(0, ge=0),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        items, total = await list_videos(
            session,
            automation.id,
            status=status_filter,
            limit=limit,
            offset=offset,
        )
        return {"items": [serialize_video(item) for item in items], "total": total, "limit": limit, "offset": offset}


@router.get("/automations/{automation_id}/content-factory/videos/{video_id}")
async def get_content_factory_video(
    automation_id: int,
    video_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            video = await get_video(session, automation.id, video_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        return serialize_video(video)


@router.get("/automations/{automation_id}/content-factory/tokens")
async def get_content_factory_tokens(
    automation_id: int,
    limit: int = Query(80, ge=1, le=200),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        rows = await list_token_usage(session, automation.id, limit=limit)
        return {
            "items": [
                {
                    "id": row.id,
                    "video_id": row.video_id,
                    "provider": row.provider,
                    "model": row.model,
                    "operation": row.operation,
                    "prompt_tokens": row.prompt_tokens,
                    "completion_tokens": row.completion_tokens,
                    "cost_usd": row.cost_usd,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in rows
            ]
        }


@router.post("/automations/{automation_id}/content-factory/videos/{video_id}/retry")
async def retry_content_factory_video(
    automation_id: int,
    video_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    confirm_unpublished: bool = Query(False),
):
    async with async_session_maker() as session:
        try:
            video = await retry_video(session, automation.id, video_id, confirm_unpublished=confirm_unpublished)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        await session.commit()
        video = await get_video(session, automation.id, video.id)
        return serialize_video(video)


@router.post("/automations/{automation_id}/content-factory/videos/{video_id}/skip")
async def skip_content_factory_video(
    automation_id: int,
    video_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            video = await skip_video(session, automation.id, video_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        await session.commit()
        return serialize_video(video)


@router.post("/automations/{automation_id}/content-factory/generate", status_code=status.HTTP_202_ACCEPTED)
async def generate_content_factory_video(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    request_key: str | None = Header(None, alias="Idempotency-Key", min_length=1, max_length=100),
):
    async with async_session_maker() as session:
        try:
            video = await generate_now(session, automation.id, request_key=request_key)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        await session.commit()
        video = await get_video(session, automation.id, video.id)
        return serialize_video(video)


@router.post("/automations/{automation_id}/content-factory/run", status_code=status.HTTP_202_ACCEPTED)
async def run_content_factory_tick(
    automation_id: int,
    background: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    if automation.status == "archived":
        raise HTTPException(status_code=409, detail="Автоматизация в архиве")
    background.add_task(run_content_factory_pass, automation.id)
    return {"ok": True, "status": "accepted"}
