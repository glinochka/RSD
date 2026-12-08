"""Automation (client) routes for /custom."""
from datetime import datetime, timedelta, timezone
from logging import getLogger
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status

from ..utils.rate_limit import rate_limit
from fastapi.responses import RedirectResponse
from sqlalchemy import and_, func, or_, select

from .schemas import (
    AccountBulkClassifyRequest,
    AccountBulkClassifyResponse,
    AccountBulkUpdateProfilesRequest,
    AccountBulkUpdateProfilesResponse,
    AccountBanStatsResponse,
    AccountClassUpdate,
    AccountConnectResponse,
    AccountHealthCheckResponse,
    AccountHealthCheckResult,
    AccountSpamblockCheckResponse,
    AccountTelegramCodeResponse,
    AccountSessionGuardPauseResponse,
    AccountAuthorizationListResponse,
    AccountListResponse,
    AccountPrepareStatusResponse,
    AccountProxyListResponse,
    AccountProxyReplaceRequest,
    AccountProxyReplaceResponse,
    AccountQrStartRequest,
    AccountQrStartResponse,
    AccountQrStatusRequest,
    AccountQrStatusResponse,
    AccountQrVerify2faRequest,
    AccountResponse,
    CloudPasswordConfirmRequest,
    CloudPasswordUpdateRequest,
    CloudPasswordUpdateResponse,
    InterceptReauthRequest,
    InterceptReauthResponse,
    AccountSmsRequest,
    AccountSmsStartResponse,
    AccountSmsVerifyRequest,
    AccountSetupTemplateUpdate,
    AccountSetupTemplatesResponse,
    AccountUploadResponse,
    AccountWarmupStartResponse,
    TestLabActionResponse,
    TestLabChannelActivityRequest,
    TestLabDmpRequest,
    TestLabJoinRequest,
    TestLabResponse,
    TestLabUpdate,
    ChatDiscoveryActionResponse,
    ChatDiscoveryApproveRequest,
    ChatDiscoveryCreate,
    ChatDiscoveryTaskListResponse,
    ChatDiscoveryTaskResponse,
    UnifiedJobListResponse,
    UnifiedJobPatchRequest,
    UnifiedJobResponse,
    UbtStatsResponse,
    ChatBlackboxRequest,
    ChatBlackboxBulkRequest,
    TelegramAccountLogListResponse,
    TaskAddlistCreateRequest,
    TaskAddlistListResponse,
    TaskDistributeRequest,
    TaskDistributeResponse,
    TaskPoolReplaceRequest,
    TaskPoolRequest,
    TaskPoolResponse,
    NeurocommentingModuleResponse,
    NeurocommentingSettings,
    NeurocommentingChannelsRequest,
    NeurocommentingPresetRequest,
    NeurocommentingPromptCreate,
    NeurochattingModuleResponse,
    NeurochattingSettings,
    NeurochattingGroupsRequest,
    NeurochattingPresetRequest,
    NeurochattingPromptCreate,
    ChatMonitoringSettings,
    ChatMonitoringModuleResponse,
    ChatMonitoringGroupsRequest,
    ChatMonitoringPresetRequest,
    ChatMonitoringPromptCreate,
    MasslookingSettings,
    MasslookingModuleResponse,
    MasslookingPresetRequest,
    MassprimingSettings,
    MassprimingModuleResponse,
    MassprimingPresetRequest,
    ParserSettings,
    ParserModuleResponse,
    ParserPresetRequest,
    ParserTargetsRequest,
    ChatBroadcastsSettings,
    ChatBroadcastsModuleResponse,
    ChatBroadcastsGroupsRequest,
    ChatBroadcastsPresetRequest,
    DmBroadcastsSettings,
    DmBroadcastsModuleResponse,
    DmBroadcastsRecipientsRequest,
    DmBroadcastsPresetRequest,
    NeuroshillingSettings,
    NeuroshillingModuleResponse,
    NeuroshillingTargetsRequest,
    NeuroshillingPresetRequest,
    NeuroshillingGenerateRequest,
    WarmupSettings,
    WarmupModuleResponse,
    WarmupTargetsRequest,
    WarmupPresetRequest,
    NeuroblogModuleResponse,
    NeuroblogSaveRequest,
    ChatFolderListResponse,
    ChatFolderResponse,
    ChatImportJobListResponse,
    ChatImportJobResponse,
    ChatInspectStatusResponse,
    ChatMessageListResponse,
    ChatMessageResponse,
    ChatTargetCreate,
    ChatTargetListResponse,
    ChatTargetResponse,
    ChatTargetUpdate,
    CustomAutomationDashboardResponse,
    CustomAutomationLoginRequest,
    CustomAutomationSettingsResponse,
    CustomAutomationSettingsValidationResponse,
    ActivityFeedResponse,
    ErrorFeedResponse,
    AmocrmCredentialsUpdate,
    AmocrmOAuthStartRequest,
    AmocrmOAuthStartResponse,
    AmocrmPipelineUpdate,
    AmocrmConnectionResponse,
    AmocrmTransferResponse,
    CustomAutomationSettingsUpdate,
    CustomLeadListResponse,
    CustomLeadMessageListResponse,
    CustomLeadMessageResponse,
    CustomLeadResponse,
    CustomLeadStatusUpdate,
    CustomLoginResponse,
    CustomPromptListResponse,
    CustomPromptResponse,
    CustomPromptTestRequest,
    CustomPromptTestResponse,
    CustomPromptUpdate,
    SkillbaseActivityResponse,
    SkillbaseBriefResponse,
    SkillbaseBriefUpdate,
    SkillbaseComplaint,
    SkillbaseGenerateResponse,
    SkillbaseModuleSave,
    SkillbaseResponse,
    DmpOneImportCreate,
    DmpOneImportListResponse,
    DmpOneImportResponse,
    DmpOneWebhookResponse,
    GoogleSheetsSettingsUpdate,
    IntegrationRouteListResponse,
    IntegrationRouteResponse,
    IntegrationRouteUpsert,
    TelegramBotSettingsUpdate,
)
from .dependencies import get_current_custom_admin, get_current_custom_automation, optional_is_custom_admin
from ..services.account_pool_service import (
    POOL_INTERCEPT,
    SessionUploadTooLarge,
    UnsupportedSessionArchive,
    bulk_upload_sessions,
    delete_pool_account,
    normalize_pool_purpose,
)
from ..services.custom.lead_keywords import normalize_lead_keywords
from ..services.custom.proxy_service import (
    ProxyChoiceError,
    ProxyParseError,
    account_proxy_picker_payload,
    proxy_label,
    proxy_settings_payload,
    replace_account_proxy_sets,
    replace_proxy_list,
    resolve_account_proxy_choice,
)
from ..services.custom.rotation_service import commit_daily_counter_reset, current_daily_messages_sent
from ..services.custom.account_connect_service import (
    poll_account_qr,
    request_account_sms,
    start_account_qr,
    verify_account_qr_2fa,
    verify_account_sms,
)
from ..services.custom.account_health_worker import AccountHealthWorker
from ..services.custom.account_login_code_service import read_last_telegram_login_code
from ..services.custom.account_authorizations_service import (
    AccountAuthorizationError,
    list_account_authorizations,
    terminate_account_authorization,
)
from ..services.custom.account_restriction import restriction_label, restriction_scope
from ..services.custom.account_session_guard_service import (
    LOGIN_CODE_GRACE_SECONDS,
    OPERATOR_PAUSE_SECONDS,
    adopt_account_sessions,
    pause_account_session_guard,
)
from ..services.custom.account_cloud_password_service import (
    CloudPasswordError,
    confirm_cloud_password_email,
    update_cloud_password,
)
from ..services.custom.account_pacing import intercept_public_state
from ..services.custom.intercept_reauth_service import (
    queue_intercept_reauth,
    run_intercept_reauth_account,
)
from ..services.telegram_userbot_auth import TelegramUserbotAuthError
from ..services.custom.bulk_profile_service import (
    BulkProfileUpdateWorker,
    _save_uploaded_avatar,
    update_account_bio,
    update_account_display_name,
)
from ..services.custom.chat_discovery_service import (
    approve_discovered_chats,
    create_discovery_task,
    list_discovery_tasks,
    reject_discovered_chats,
    run_discovery_task,
)
from ..services.custom.chat_import_service import import_chats_from_file, retry_import_errors
from ..services.custom.chat_inspect_service import get_inspect_status, mark_inspect_running, run_inspect_comments
from ..services.custom.job_service import (
    cancel_job,
    get_job,
    list_jobs,
    pause_job,
    queue_tracked,
    record_finished,
    resume_job,
    update_job,
)
from ..services.custom.account_prepare_service import (
    get_prepare_status,
    mark_prepare_running,
    merge_setup_template,
    prepare_accounts,
)
from ..services.custom.chat_join_service import create_chat_from_link, join_pending_chats
from ..services.custom.chat_membership_service import bulk_membership_counts
from ..services.custom.chat_monitoring_service import scan_chats_and_process
from ..services.custom.amocrm_service import (
    build_oauth_authorization_url,
    create_oauth_state,
    deactivate_connection,
    decode_oauth_state,
    exchange_authorization_code,
    get_connection,
    get_redirect_uri,
    run_amocrm_sync_for_automation,
    safe_return_url,
    save_credentials,
    serialize_connection,
    transfer_lead_to_amocrm,
    update_pipeline_config,
)
from ..services.custom.lead_warmup_service import auto_transfer_lead
from ..services.custom.analytics_service import (
    HISTORY_TYPES,
    blackbox_stats_chat,
    blackbox_stats_chats,
    get_automation_dashboard,
    get_ubt_stats,
)
from ..services.custom.activity_feed_service import FEED_ACTIVITY_TYPES, list_activity_feed
from ..services.custom.error_feed_service import list_error_feed
from ..services.custom.discussion_service import run_discussion_pass
from ..services.custom.settings_service import validate_settings
from ..services.custom.dmp_one_service import (
    create_order,
    dmp_webhook_secret_ok,
    ensure_dmp_webhook_secret,
    handle_webhook,
    poll_pending_imports,
    public_webhook_url,
    rotate_dmp_webhook_secret,
)
from ..services.custom.sasha_ai_service import (
    ensure_sasha_webhook_secret,
    sasha_settings_payload,
)
from ..services.custom.google_sheets_service import (
    encrypt_service_account_json,
    parse_spreadsheet_id,
    service_account_email,
    worksheet_name,
)
from ..services.custom.integration_webhook_service import (
    delete_route as delete_integration_route,
    ingest_inbound as ingest_integration_inbound,
    list_routes as list_integration_routes,
    upsert_route as upsert_integration_route,
)
from ..services.custom.solution_templates import is_dmp_notify_pipeline, lock_dmp_bot_modules
from ..services.custom.telegram_notify_bot_service import (
    bot_webhook_secret_ok,
    connect_telegram_bot,
    count_subscribers,
    disconnect_telegram_bot,
    handle_bot_update,
    public_bot_webhook_url,
    set_bot_password,
)
from ..services.custom.neurocommenting_service import run_neurocommenting_pass
from ..services.custom.neurocommenting_module_service import (
    add_neurocommenting_channels,
    blackbox_neurocommenting_chat,
    create_neurocommenting_prompt,
    get_neurocommenting_module,
    save_neurocommenting_module,
    save_neurocommenting_preset,
)
from ..services.custom.neurochatting_module_service import (
    add_neurochatting_groups,
    blackbox_neurochatting_chat,
    create_neurochatting_prompt,
    get_neurochatting_module,
    neurochatting_parser_run_config,
    save_neurochatting_module,
    save_neurochatting_preset,
)
from ..services.custom.chat_monitoring_module_service import (
    add_chat_monitoring_groups,
    blackbox_chat_monitoring_chat,
    create_chat_monitoring_prompt,
    get_chat_monitoring_module,
    save_chat_monitoring_module,
    save_chat_monitoring_preset,
)
from ..services.custom.masslooking_service import run_masslooking_pass
from ..services.custom.masslooking_module_service import (
    get_masslooking_module,
    save_masslooking_module,
    save_masslooking_preset,
)
from ..services.custom.masspriming_service import run_masspriming_pass
from ..services.custom.masspriming_module_service import (
    get_masspriming_module,
    save_masspriming_module,
    save_masspriming_preset,
)
from ..services.custom.parser_service import run_parser_pass
from ..services.custom.parser_module_service import (
    add_parser_targets,
    clear_parser_results,
    get_parser_module,
    import_parser_file,
    list_parser_results,
    save_parser_module,
    save_parser_preset,
)
from ..services.custom.chat_broadcast_service import run_chat_broadcast_pass
from ..services.custom.chat_broadcast_module_service import (
    add_chat_broadcast_groups,
    blackbox_chat_broadcast_chat,
    get_chat_broadcast_module,
    save_chat_broadcast_module,
    save_chat_broadcast_preset,
)
from ..services.custom.dm_broadcast_service import run_dm_broadcast_pass
from ..services.custom.dm_broadcast_module_service import (
    add_dm_broadcast_recipients,
    get_dm_broadcast_module,
    save_dm_broadcast_module,
    save_dm_broadcast_preset,
)
from ..services.custom.neuroshilling_module_service import (
    add_neuroshilling_targets,
    blackbox_neuroshilling_chat,
    check_neuroshilling_payload,
    generate_neuroshilling_lines,
    get_neuroshilling_module,
    save_neuroshilling_module,
    save_neuroshilling_preset,
)
from ..services.custom.warmup_module_service import (
    add_warmup_targets,
    get_warmup_module,
    run_warmup_module_pass,
    save_warmup_module,
    save_warmup_preset,
)
from ..services.custom.prompt_service import (
    list_prompts,
    get_prompt,
    test_prompt,
    toggle_prompt,
    update_prompt,
)
from ..services.custom.skillbase_service import (
    add_knowledge_file,
    generate_skillbase,
    get_skillbase,
    remove_knowledge_file,
    revise_neuroblog,
    revise_prompt,
    save_neuroblog_skill,
    save_skillbase_brief,
)
from ..services.custom.account_warmup_service import (
    normalize_warmup_messages,
    normalize_warmup_usernames,
)
from ..services.custom.test_lab_service import (
    activate_lab_shilling,
    get_channel_activity_status,
    join_lab_targets,
    reset_lab_targets,
    run_lab_neurocommenting,
    save_lab_targets,
    serialize_lab_async,
    simulate_dmp,
    start_channel_activity,
)
from ..services.custom.shilling_service import encode_shilling_lines, parse_shilling_lines, run_shilling_pass
from ..utils.JWT import create_access_token
from ..utils.security import verify_password
from ..alembic.database import async_session_maker
from ..config import settings
from ..alembic.models import (
    AccountPool,
    ChatDiscoveryTask,
    ChatImportJob,
    ChatMessage,
    ChatSource,
    ChatTarget,
    CustomAutomation,
    CustomAutomationCredential,
    CustomLead,
    CustomLeadMessage,
    DmpOneImport,
    PoolAccount,
    SocialAccount,
)


logger = getLogger(__name__)
router = APIRouter()


async def _settings_payload(session, db_automation, *, is_admin: bool = True) -> dict:
    if (db_automation.is_dmp_one_enabled or is_dmp_notify_pipeline(db_automation)) and not db_automation.dmp_webhook_secret:
        ensure_dmp_webhook_secret(db_automation)
        await session.commit()
        await session.refresh(db_automation)
    if (db_automation.is_sasha_ai_enabled or db_automation.sasha_upload_url) and not db_automation.sasha_webhook_secret:
        ensure_sasha_webhook_secret(db_automation)
        await session.commit()
        await session.refresh(db_automation)
    validation = await validate_settings(session, db_automation)
    response = CustomAutomationSettingsResponse.model_validate(db_automation).model_dump()
    response["lead_keywords"] = normalize_lead_keywords(db_automation.lead_keywords)
    response["warnings"] = validation["warnings"]
    response["amocrm_redirect_uri"] = get_redirect_uri()
    if (db_automation.is_dmp_one_enabled or is_dmp_notify_pipeline(db_automation)) and db_automation.dmp_webhook_secret:
        response["dmp_webhook_secret"] = db_automation.dmp_webhook_secret
        response["dmp_webhook_url"] = public_webhook_url(db_automation.id, db_automation.dmp_webhook_secret)
    else:
        response["dmp_webhook_secret"] = None
        response["dmp_webhook_url"] = None
    response.update(sasha_settings_payload(db_automation))
    response["telegram_bot_token_set"] = bool((db_automation.telegram_bot_token_enc or "").strip())
    response["telegram_bot_password_set"] = bool((getattr(db_automation, "telegram_bot_password_hash", None) or "").strip())
    response["telegram_bot_username"] = db_automation.telegram_bot_username
    response["telegram_bot_webhook_url"] = public_bot_webhook_url(
        db_automation.id, db_automation.telegram_bot_webhook_secret
    ) if response["telegram_bot_token_set"] else None
    response["telegram_bot_subscribers"] = await count_subscribers(session, db_automation.id)
    response["google_sheets_spreadsheet_id"] = db_automation.google_sheets_spreadsheet_id
    response["google_sheets_worksheet"] = worksheet_name(db_automation)
    response["google_sheets_credentials_set"] = bool((db_automation.google_sheets_credentials_enc or "").strip())
    response["google_sheets_service_account_email"] = (
        service_account_email(db_automation) if response["google_sheets_credentials_set"] else None
    )
    response["account_warmup_usernames"] = normalize_warmup_usernames(db_automation.account_warmup_usernames)
    response["account_warmup_messages"] = normalize_warmup_messages(db_automation.account_warmup_messages)
    response["account_warmup_enabled"] = bool(db_automation.account_warmup_enabled)
    proxy_payload = await proxy_settings_payload(session, db_automation)
    response.update(proxy_payload)
    from ..services.custom.work_mode import work_mode_from_automation

    mode = work_mode_from_automation(db_automation)
    response["work_hour_start"] = mode["hour_start"]
    response["work_hour_end"] = mode["hour_end"]
    response["work_weekdays"] = mode["weekdays"]
    if not is_admin:
        response.pop("account_warmup_usernames", None)
        response.pop("account_warmup_messages", None)
        response.pop("account_warmup_enabled", None)
    response.pop("telegram_bot_token_enc", None)
    response.pop("telegram_bot_password_hash", None)
    response.pop("google_sheets_credentials_enc", None)
    return response


def _dmp_incoming_secret(request: Request, path_secret: str | None = None) -> str:
    incoming = (path_secret or "").strip()
    incoming = incoming or (
        request.headers.get("X-DMP-Webhook-Secret")
        or request.headers.get("X-Webhook-Secret")
        or ""
    ).strip()
    auth = request.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        incoming = incoming or auth[7:].strip()
    return incoming


@router.post(
    "/login",
    response_model=CustomLoginResponse,
    dependencies=[Depends(rate_limit(max_requests=10, window_seconds=60, scope="custom_automation_login"))],
)
async def login_automation(payload: CustomAutomationLoginRequest):
    async with async_session_maker() as session:
        credential = await session.scalar(
            select(CustomAutomationCredential).where(
                CustomAutomationCredential.username == payload.username,
                CustomAutomationCredential.is_active.is_(True),
            )
        )
        if not credential:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials",
            )

        if not verify_password(payload.password, credential.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials",
            )

        credential.last_login_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()

        token = create_access_token(
            data={
                "custom_automation_id": credential.custom_automation_id,
                "custom_credential_id": credential.id,
            },
            token_kind="custom_automation",
        )

        return CustomLoginResponse(
            access_token=token,
            custom_admin=False,
            custom_automation_id=credential.custom_automation_id,
        )


@router.get("/automations/{automation_id}/dashboard", response_model=CustomAutomationDashboardResponse)
async def automation_dashboard(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_automation_dashboard(session, automation_id)
        return CustomAutomationDashboardResponse.model_validate(data)


@router.get("/automations/{automation_id}/stats", response_model=UbtStatsResponse)
async def automation_ubt_stats(
    automation_id: int,
    period: str = "all",
    history_type: str = "neurocommenting",
    search: Optional[str] = None,
    log_status: Optional[str] = Query(None, alias="status"),
    visibility: Optional[str] = None,
    threshold: float = Query(50.0, ge=0, le=100),
    min_attempts: int = Query(3, ge=1, le=100),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    if period not in {"all", "month", "week", "today"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown period")
    if history_type not in set(HISTORY_TYPES):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown history type")
    async with async_session_maker() as session:
        data = await get_ubt_stats(
            session,
            automation_id,
            period=period,
            history_type=history_type,
            search=search,
            status=log_status,
            visibility=visibility,
            threshold=threshold,
            min_attempts=min_attempts,
            limit=limit,
            offset=offset,
        )
        return UbtStatsResponse.model_validate(data)


@router.post("/automations/{automation_id}/stats/blacklist", response_model=ChatTargetResponse)
async def automation_stats_blacklist(
    automation_id: int,
    payload: ChatBlackboxRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            chat = await blackbox_stats_chat(
                session,
                automation_id,
                chat_id=payload.chat_id,
                query=payload.query,
                reason=payload.reason or "manual",
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return ChatTargetResponse.model_validate(chat)


@router.post("/automations/{automation_id}/stats/blacklist-bulk")
async def automation_stats_blacklist_bulk(
    automation_id: int,
    payload: ChatBlackboxBulkRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    del automation
    async with async_session_maker() as session:
        count = await blackbox_stats_chats(
            session,
            automation_id,
            payload.chat_ids,
            reason=payload.reason or "generated_blacklist",
        )
        return {"status": "ok", "count": count}


@router.get("/automations/{automation_id}/addlists", response_model=TaskAddlistListResponse)
async def list_automation_addlists(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.chat_addlist_service import list_task_addlists

    async with async_session_maker() as session:
        row = await session.get(CustomAutomation, automation_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        return TaskAddlistListResponse(items=list_task_addlists(row))


@router.post("/automations/{automation_id}/addlists")
async def create_automation_addlist(
    automation_id: int,
    payload: TaskAddlistCreateRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.chat_addlist_service import export_manual_addlist

    del automation
    async with async_session_maker() as session:
        row = await session.get(CustomAutomation, automation_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        try:
            return await export_manual_addlist(
                session,
                row,
                account_id=payload.account_id,
                chat_ids=payload.chat_ids,
                task_key=payload.task_key,
                title=payload.title,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/automations/{automation_id}/task-pool", response_model=TaskPoolResponse)
async def get_automation_task_pool(
    automation_id: int,
    task_key: str = Query(..., min_length=1),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.chat_addlist_service import serialize_task_pool

    del automation
    async with async_session_maker() as session:
        row = await session.get(CustomAutomation, automation_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        return TaskPoolResponse.model_validate(await serialize_task_pool(session, row, task_key))


@router.post("/automations/{automation_id}/task-pool", response_model=TaskPoolResponse)
async def save_automation_task_pool(
    automation_id: int,
    payload: TaskPoolRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.chat_addlist_service import expand_task_pool

    del automation
    task_key = str(payload.task_key or "").strip()
    if not task_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите модуль")
    mode = str(payload.mode or "fill").strip().lower()
    if mode not in {"fill", "mix"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="mode: fill или mix")
    async with async_session_maker() as session:
        row = await session.get(CustomAutomation, automation_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        data = await expand_task_pool(
            session,
            row,
            task_key,
            account_ids=payload.account_ids,
            folder_ids=payload.folder_ids,
            chat_ids=payload.chat_ids,
            mode=mode,
        )
        return TaskPoolResponse.model_validate(data)


@router.post("/automations/{automation_id}/task-pool/replace", response_model=TaskPoolResponse)
async def replace_automation_task_pool_account(
    automation_id: int,
    payload: TaskPoolReplaceRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.chat_addlist_service import replace_task_pool_account

    del automation
    task_key = str(payload.task_key or "").strip()
    if not task_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите модуль")
    async with async_session_maker() as session:
        row = await session.get(CustomAutomation, automation_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        try:
            data = await replace_task_pool_account(
                session,
                row,
                task_key,
                account_id=payload.account_id,
                replacement_account_id=payload.replacement_account_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return TaskPoolResponse.model_validate(data)


@router.post("/automations/{automation_id}/task-distribute", response_model=TaskDistributeResponse)
async def save_automation_task_distribute(
    automation_id: int,
    payload: TaskDistributeRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.chat_addlist_service import import_chat_links, save_task_assignments

    del automation
    task_key = str(payload.task_key or "").strip()
    if not task_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите модуль")
    async with async_session_maker() as session:
        row = await session.get(CustomAutomation, automation_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        mapped: dict[int, list[int]] = {}
        errors: list[str] = []
        for raw_id, links in (payload.assignments or {}).items():
            try:
                account_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            text = "\n".join(str(item or "").strip() for item in (links or []) if str(item or "").strip())
            if not text:
                mapped[account_id] = []
                continue
            added, errs = await import_chat_links(session, automation_id, text)
            mapped[account_id] = added
            errors.extend(errs)
        result = await save_task_assignments(session, row, task_key, mapped)
        return TaskDistributeResponse(
            assignments=result.get("assignments") or {},
            chat_ids=result.get("chat_ids") or [],
            reserve_chat_ids=result.get("reserve_chat_ids") or [],
            add_errors=errors,
        )


@router.get("/automations/{automation_id}/modules/neurocommenting", response_model=NeurocommentingModuleResponse)
async def get_neurocommenting_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_neurocommenting_module(session, automation_id)
        return NeurocommentingModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/neurocommenting", response_model=NeurocommentingModuleResponse)
async def save_neurocommenting_screen(
    automation_id: int,
    payload: NeurocommentingSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_neurocommenting_module(session, automation_id, payload.model_dump())
        return NeurocommentingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neurocommenting/run")
async def run_neurocommenting_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: NeurocommentingSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_neurocommenting_module(session, automation_id, snapshot)
            data = await get_neurocommenting_module(session, automation_id)
        else:
            data = await get_neurocommenting_module(session, automation_id)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "neurocommenting",
        run_neurocommenting_pass,
        automation_id,
        settings,
        params=settings,
    )
    background_tasks.add_task(_join_chats_background, automation_id)
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/neurocommenting/channels", response_model=NeurocommentingModuleResponse)
async def add_neurocommenting_channel_links(
    automation_id: int,
    payload: NeurocommentingChannelsRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await add_neurocommenting_channels(session, automation_id, payload.links)
    if data.get("added_ids"):
        background_tasks.add_task(_join_chats_background, automation_id)
    return NeurocommentingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neurocommenting/presets", response_model=NeurocommentingModuleResponse)
async def save_neurocommenting_launch_preset(
    automation_id: int,
    payload: NeurocommentingPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_neurocommenting_preset(session, automation_id, payload.name)
        return NeurocommentingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neurocommenting/prompts", response_model=NeurocommentingModuleResponse)
async def create_neurocommenting_module_prompt(
    automation_id: int,
    payload: NeurocommentingPromptCreate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await create_neurocommenting_prompt(session, automation_id, payload.name, payload.content)
        return NeurocommentingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neurocommenting/blacklist", response_model=NeurocommentingModuleResponse)
async def neurocommenting_blacklist(
    automation_id: int,
    payload: ChatBlackboxRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            data = await blackbox_neurocommenting_chat(
                session, automation_id, chat_id=payload.chat_id, query=payload.query
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return NeurocommentingModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/neurochatting", response_model=NeurochattingModuleResponse)
async def get_neurochatting_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_neurochatting_module(session, automation_id)
        return NeurochattingModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/neurochatting", response_model=NeurochattingModuleResponse)
async def save_neurochatting_screen(
    automation_id: int,
    payload: NeurochattingSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_neurochatting_module(session, automation_id, payload.model_dump())
        return NeurochattingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neurochatting/run")
async def run_neurochatting_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: NeurochattingSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_neurochatting_module(session, automation_id, snapshot)
            data = await get_neurochatting_module(session, automation_id)
        else:
            data = await get_neurochatting_module(session, automation_id)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "discussion",
        run_discussion_pass,
        automation_id,
        settings,
        params=settings,
    )
    if not settings.get("only_joined"):
        background_tasks.add_task(_join_chats_background, automation_id)
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/neurochatting/parse-users")
async def parse_neurochatting_users(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: ParserSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        edits = payload.model_dump(exclude_unset=True) if payload else None
        try:
            settings = await neurochatting_parser_run_config(session, automation_id, edits)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "parser",
        run_parser_pass,
        automation_id,
        settings,
        params=settings,
    )
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/neurochatting/groups", response_model=NeurochattingModuleResponse)
async def add_neurochatting_group_links(
    automation_id: int,
    payload: NeurochattingGroupsRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await add_neurochatting_groups(session, automation_id, payload.links)
    if data.get("added_ids"):
        background_tasks.add_task(_join_chats_background, automation_id)
    return NeurochattingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neurochatting/presets", response_model=NeurochattingModuleResponse)
async def save_neurochatting_launch_preset(
    automation_id: int,
    payload: NeurochattingPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_neurochatting_preset(session, automation_id, payload.name)
        return NeurochattingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neurochatting/prompts", response_model=NeurochattingModuleResponse)
async def create_neurochatting_module_prompt(
    automation_id: int,
    payload: NeurochattingPromptCreate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await create_neurochatting_prompt(session, automation_id, payload.name, payload.content)
        return NeurochattingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neurochatting/blacklist", response_model=NeurochattingModuleResponse)
async def neurochatting_blacklist(
    automation_id: int,
    payload: ChatBlackboxRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            data = await blackbox_neurochatting_chat(
                session, automation_id, chat_id=payload.chat_id, query=payload.query
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return NeurochattingModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/chat-monitoring", response_model=ChatMonitoringModuleResponse)
async def get_chat_monitoring_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_chat_monitoring_module(session, automation_id)
        return ChatMonitoringModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/chat-monitoring", response_model=ChatMonitoringModuleResponse)
async def save_chat_monitoring_screen(
    automation_id: int,
    payload: ChatMonitoringSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_chat_monitoring_module(session, automation_id, payload.model_dump())
        return ChatMonitoringModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/chat-monitoring/run")
async def run_chat_monitoring_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: ChatMonitoringSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_chat_monitoring_module(session, automation_id, snapshot)
            data = await get_chat_monitoring_module(session, automation_id)
        else:
            data = await get_chat_monitoring_module(session, automation_id)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "chat_monitoring",
        scan_chats_and_process,
        automation_id,
        params=settings,
    )
    background_tasks.add_task(_join_chats_background, automation_id)
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/chat-monitoring/groups", response_model=ChatMonitoringModuleResponse)
async def add_chat_monitoring_group_links(
    automation_id: int,
    payload: ChatMonitoringGroupsRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await add_chat_monitoring_groups(session, automation_id, payload.links)
    if data.get("added_ids"):
        background_tasks.add_task(_join_chats_background, automation_id)
    return ChatMonitoringModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/chat-monitoring/presets", response_model=ChatMonitoringModuleResponse)
async def save_chat_monitoring_launch_preset(
    automation_id: int,
    payload: ChatMonitoringPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_chat_monitoring_preset(session, automation_id, payload.name)
        return ChatMonitoringModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/chat-monitoring/prompts", response_model=ChatMonitoringModuleResponse)
async def create_chat_monitoring_module_prompt(
    automation_id: int,
    payload: ChatMonitoringPromptCreate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await create_chat_monitoring_prompt(
            session,
            automation_id,
            payload.name,
            payload.content,
            prompt_type=payload.prompt_type,
        )
        return ChatMonitoringModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/chat-monitoring/blacklist", response_model=ChatMonitoringModuleResponse)
async def chat_monitoring_blacklist(
    automation_id: int,
    payload: ChatBlackboxRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            data = await blackbox_chat_monitoring_chat(
                session, automation_id, chat_id=payload.chat_id, query=payload.query
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return ChatMonitoringModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/masslooking", response_model=MasslookingModuleResponse)
async def get_masslooking_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_masslooking_module(session, automation_id)
        return MasslookingModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/masslooking", response_model=MasslookingModuleResponse)
async def save_masslooking_screen(
    automation_id: int,
    payload: MasslookingSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_masslooking_module(session, automation_id, payload.model_dump())
        return MasslookingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/masslooking/run")
async def run_masslooking_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: MasslookingSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_masslooking_module(session, automation_id, snapshot)
            data = await get_masslooking_module(session, automation_id)
        else:
            data = await get_masslooking_module(session, automation_id)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "masslooking",
        run_masslooking_pass,
        automation_id,
        settings,
        params=settings,
    )
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/masslooking/presets", response_model=MasslookingModuleResponse)
async def save_masslooking_launch_preset(
    automation_id: int,
    payload: MasslookingPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_masslooking_preset(session, automation_id, payload.name)
        return MasslookingModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/chat-broadcasts", response_model=ChatBroadcastsModuleResponse)
async def get_chat_broadcasts_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_chat_broadcast_module(session, automation_id)
        return ChatBroadcastsModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/chat-broadcasts", response_model=ChatBroadcastsModuleResponse)
async def save_chat_broadcasts_screen(
    automation_id: int,
    payload: ChatBroadcastsSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_chat_broadcast_module(session, automation_id, payload.model_dump())
        return ChatBroadcastsModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/chat-broadcasts/run")
async def run_chat_broadcasts_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: ChatBroadcastsSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_chat_broadcast_module(session, automation_id, snapshot)
            data = await get_chat_broadcast_module(session, automation_id)
        else:
            data = await get_chat_broadcast_module(session, automation_id)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "chat_broadcast",
        run_chat_broadcast_pass,
        automation_id,
        settings,
        params=settings,
    )
    if not settings.get("only_joined"):
        background_tasks.add_task(_join_chats_background, automation_id)
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/chat-broadcasts/groups", response_model=ChatBroadcastsModuleResponse)
async def add_chat_broadcast_group_links(
    automation_id: int,
    payload: ChatBroadcastsGroupsRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await add_chat_broadcast_groups(session, automation_id, payload.links)
    if data.get("added_ids") and not (data.get("settings") or {}).get("only_joined"):
        background_tasks.add_task(_join_chats_background, automation_id)
    return ChatBroadcastsModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/chat-broadcasts/presets", response_model=ChatBroadcastsModuleResponse)
async def save_chat_broadcasts_launch_preset(
    automation_id: int,
    payload: ChatBroadcastsPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_chat_broadcast_preset(session, automation_id, payload.name)
        return ChatBroadcastsModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/chat-broadcasts/blacklist", response_model=ChatBroadcastsModuleResponse)
async def chat_broadcasts_blacklist(
    automation_id: int,
    payload: ChatBlackboxRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            data = await blackbox_chat_broadcast_chat(
                session, automation_id, chat_id=payload.chat_id, query=payload.query
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return ChatBroadcastsModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/dm-broadcasts", response_model=DmBroadcastsModuleResponse)
async def get_dm_broadcasts_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_dm_broadcast_module(session, automation_id)
        return DmBroadcastsModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/dm-broadcasts", response_model=DmBroadcastsModuleResponse)
async def save_dm_broadcasts_screen(
    automation_id: int,
    payload: DmBroadcastsSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_dm_broadcast_module(session, automation_id, payload.model_dump())
        return DmBroadcastsModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/dm-broadcasts/run")
async def run_dm_broadcasts_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: DmBroadcastsSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_dm_broadcast_module(session, automation_id, snapshot)
            data = await get_dm_broadcast_module(session, automation_id)
        else:
            data = await get_dm_broadcast_module(session, automation_id)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "dm_broadcast",
        run_dm_broadcast_pass,
        automation_id,
        settings,
        params=settings,
    )
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/dm-broadcasts/recipients", response_model=DmBroadcastsModuleResponse)
async def add_dm_broadcast_recipient_links(
    automation_id: int,
    payload: DmBroadcastsRecipientsRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await add_dm_broadcast_recipients(
            session, automation_id, payload.recipients or payload.links
        )
        return DmBroadcastsModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/dm-broadcasts/presets", response_model=DmBroadcastsModuleResponse)
async def save_dm_broadcasts_launch_preset(
    automation_id: int,
    payload: DmBroadcastsPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_dm_broadcast_preset(session, automation_id, payload.name)
        return DmBroadcastsModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/neuroshilling", response_model=NeuroshillingModuleResponse)
async def get_neuroshilling_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_neuroshilling_module(session, automation_id)
        return NeuroshillingModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/neuroshilling", response_model=NeuroshillingModuleResponse)
async def save_neuroshilling_screen(
    automation_id: int,
    payload: NeuroshillingSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_neuroshilling_module(session, automation_id, payload.model_dump())
        return NeuroshillingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neuroshilling/run")
async def run_neuroshilling_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: NeuroshillingSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_neuroshilling_module(session, automation_id, snapshot)
            data = await get_neuroshilling_module(session, automation_id)
        else:
            data = await get_neuroshilling_module(session, automation_id)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "shilling",
        run_shilling_pass,
        automation_id,
        params=settings,
    )
    background_tasks.add_task(_join_chats_background, automation_id)
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/neuroshilling/check", response_model=NeuroshillingModuleResponse)
async def check_neuroshilling_module(
    automation_id: int,
    payload: NeuroshillingSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            data = await save_neuroshilling_module(session, automation_id, snapshot)
        else:
            data = await get_neuroshilling_module(session, automation_id)
        data["check"] = check_neuroshilling_payload(data)
        return NeuroshillingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neuroshilling/targets", response_model=NeuroshillingModuleResponse)
async def add_neuroshilling_target_links(
    automation_id: int,
    payload: NeuroshillingTargetsRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await add_neuroshilling_targets(session, automation_id, payload.links, kind=payload.kind or "auto")
    if data.get("added_ids"):
        background_tasks.add_task(_join_chats_background, automation_id)
    return NeuroshillingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neuroshilling/presets", response_model=NeuroshillingModuleResponse)
async def save_neuroshilling_launch_preset(
    automation_id: int,
    payload: NeuroshillingPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_neuroshilling_preset(session, automation_id, payload.name)
        return NeuroshillingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neuroshilling/generate", response_model=NeuroshillingModuleResponse)
async def generate_neuroshilling_module_lines(
    automation_id: int,
    payload: NeuroshillingGenerateRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            data = await generate_neuroshilling_lines(session, automation_id, payload.topic)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return NeuroshillingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neuroshilling/blacklist", response_model=NeuroshillingModuleResponse)
async def neuroshilling_blacklist(
    automation_id: int,
    payload: ChatBlackboxRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            data = await blackbox_neuroshilling_chat(
                session, automation_id, chat_id=payload.chat_id, query=payload.query
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return NeuroshillingModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/neuroblog", response_model=NeuroblogModuleResponse)
async def get_neuroblog_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.neuroblog_service import get_neuroblog_module

    async with async_session_maker() as session:
        data = await get_neuroblog_module(session, automation_id)
        return NeuroblogModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/neuroblog", response_model=NeuroblogModuleResponse)
async def save_neuroblog_screen(
    automation_id: int,
    payload: NeuroblogSaveRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.neuroblog_service import save_neuroblog_module

    async with async_session_maker() as session:
        data = await save_neuroblog_module(session, automation_id, payload.model_dump())
        return NeuroblogModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neuroblog/run", response_model=NeuroblogModuleResponse)
async def run_neuroblog_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.neuroblog_service import get_neuroblog_module, run_neuroblog_pass

    await run_neuroblog_pass(automation_id, force=True)
    async with async_session_maker() as session:
        data = await get_neuroblog_module(session, automation_id)
        return NeuroblogModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/neuroblog/avatar", response_model=NeuroblogModuleResponse)
async def upload_neuroblog_avatar(
    automation_id: int,
    file: UploadFile = File(...),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.neuroblog_service import save_neuroblog_avatar

    content = await file.read()
    if len(content) > 5_000_000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Аватарка больше 5 МБ")
    async with async_session_maker() as session:
        data = await save_neuroblog_avatar(session, automation_id, file.filename or "avatar.jpg", content)
        return NeuroblogModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/warmup", response_model=WarmupModuleResponse)
async def get_warmup_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    is_admin: bool = Depends(optional_is_custom_admin),
):
    async with async_session_maker() as session:
        data = await get_warmup_module(session, automation_id, is_admin=is_admin)
        return WarmupModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/warmup", response_model=WarmupModuleResponse)
async def save_warmup_screen(
    automation_id: int,
    payload: WarmupSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    is_admin: bool = Depends(optional_is_custom_admin),
):
    async with async_session_maker() as session:
        data = await save_warmup_module(session, automation_id, payload.model_dump(), is_admin=is_admin)
        return WarmupModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/warmup/run")
async def run_warmup_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: WarmupSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    is_admin: bool = Depends(optional_is_custom_admin),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_warmup_module(session, automation_id, snapshot, is_admin=is_admin)
            data = await get_warmup_module(session, automation_id, is_admin=is_admin)
        else:
            data = await get_warmup_module(session, automation_id, is_admin=is_admin)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "warmup",
        run_warmup_module_pass,
        automation_id,
        params=settings,
    )
    if settings.get("do_joins") and settings.get("chat_ids"):
        background_tasks.add_task(_join_chats_background, automation_id)
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/warmup/targets", response_model=WarmupModuleResponse)
async def add_warmup_target_links(
    automation_id: int,
    payload: WarmupTargetsRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await add_warmup_targets(session, automation_id, payload.links)
    if data.get("added_ids"):
        background_tasks.add_task(_join_chats_background, automation_id)
    return WarmupModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/warmup/presets", response_model=WarmupModuleResponse)
async def save_warmup_launch_preset(
    automation_id: int,
    payload: WarmupPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_warmup_preset(session, automation_id, payload.name)
        return WarmupModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/masspriming", response_model=MassprimingModuleResponse)
async def get_masspriming_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_masspriming_module(session, automation_id)
        return MassprimingModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/masspriming", response_model=MassprimingModuleResponse)
async def save_masspriming_screen(
    automation_id: int,
    payload: MassprimingSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_masspriming_module(session, automation_id, payload.model_dump())
        return MassprimingModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/masspriming/run")
async def run_masspriming_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: MassprimingSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_masspriming_module(session, automation_id, snapshot)
            data = await get_masspriming_module(session, automation_id)
        else:
            data = await get_masspriming_module(session, automation_id)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "masspriming",
        run_masspriming_pass,
        automation_id,
        settings,
        params=settings,
    )
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/masspriming/presets", response_model=MassprimingModuleResponse)
async def save_masspriming_launch_preset(
    automation_id: int,
    payload: MassprimingPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_masspriming_preset(session, automation_id, payload.name)
        return MassprimingModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/parser", response_model=ParserModuleResponse)
async def get_parser_screen(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await get_parser_module(session, automation_id)
        return ParserModuleResponse.model_validate(data)


@router.put("/automations/{automation_id}/modules/parser", response_model=ParserModuleResponse)
async def save_parser_screen(
    automation_id: int,
    payload: ParserSettings,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_parser_module(session, automation_id, payload.model_dump())
        return ParserModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/parser/run")
async def run_parser_module(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: ParserSettings | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        snapshot = payload.model_dump(exclude_unset=True) if payload else None
        if snapshot:
            await save_parser_module(session, automation_id, snapshot)
            data = await get_parser_module(session, automation_id)
        else:
            data = await get_parser_module(session, automation_id)
        issues = data.get("issues") or []
        if issues:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="; ".join(issues))
        settings = data["settings"]
    job_id = await queue_tracked(
        background_tasks,
        automation_id,
        "parser",
        run_parser_pass,
        automation_id,
        settings,
        params=settings,
    )
    return {"status": "started", "job_id": f"job:{job_id}"}


@router.post("/automations/{automation_id}/modules/parser/presets", response_model=ParserModuleResponse)
async def save_parser_launch_preset(
    automation_id: int,
    payload: ParserPresetRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await save_parser_preset(session, automation_id, payload.name)
        return ParserModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/parser/targets", response_model=ParserModuleResponse)
async def add_parser_target_links(
    automation_id: int,
    payload: ParserTargetsRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await add_parser_targets(session, automation_id, payload.links)
    if data.get("added_ids") and (data.get("settings") or {}).get("do_join") is not False:
        background_tasks.add_task(_join_chats_background, automation_id)
    return ParserModuleResponse.model_validate(data)


@router.post("/automations/{automation_id}/modules/parser/import", response_model=ParserModuleResponse)
async def import_parser_chats_file(
    automation_id: int,
    archive: UploadFile = File(...),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    content = await archive.read()
    async with async_session_maker() as session:
        try:
            data = await import_parser_file(
                session,
                automation_id,
                filename=archive.filename or "chats.txt",
                content=content,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Parser import failed: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Не удалось прочитать файл. Нужен CSV, Excel или список ссылок.",
            ) from exc
        return ParserModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/modules/parser/results")
async def get_parser_result_rows(
    automation_id: int,
    query: str = "",
    limit: int = 200,
    offset: int = 0,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        return await list_parser_results(session, automation_id, query=query, limit=limit, offset=offset)


@router.post("/automations/{automation_id}/modules/parser/results/clear", response_model=ParserModuleResponse)
async def clear_parser_result_rows(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await clear_parser_results(session, automation_id)
        return ParserModuleResponse.model_validate(data)


@router.get("/automations/{automation_id}/activity", response_model=ActivityFeedResponse)
async def automation_activity(
    automation_id: int,
    activity_type: Optional[str] = None,
    sort: str = "newest",
    limit: int = 20,
    offset: int = 0,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    if activity_type and activity_type not in FEED_ACTIVITY_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown activity type")
    if sort not in {"newest", "oldest"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown sort")
    async with async_session_maker() as session:
        data = await list_activity_feed(
            session,
            automation_id,
            activity_type=activity_type,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        return ActivityFeedResponse.model_validate(data)


@router.get("/automations/{automation_id}/errors", response_model=ErrorFeedResponse)
async def automation_errors(
    automation_id: int,
    action_type: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        data = await list_error_feed(
            session,
            automation_id,
            action_type=action_type,
            limit=limit,
            offset=offset,
        )
        return ErrorFeedResponse.model_validate(data)


@router.get("/automations/{automation_id}/settings", response_model=CustomAutomationSettingsResponse)
async def get_automation_settings(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    is_admin: bool = Depends(optional_is_custom_admin),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        if not db_automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        return await _settings_payload(session, db_automation, is_admin=is_admin)


@router.patch("/automations/{automation_id}/settings", response_model=CustomAutomationSettingsResponse)
async def update_automation_settings(
    automation_id: int,
    payload: CustomAutomationSettingsUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    is_admin: bool = Depends(optional_is_custom_admin),
):
    async with async_session_maker() as session:
        db_automation = await session.merge(automation)
        update_data = payload.model_dump(exclude_unset=True)
        if not is_admin:
            for field in ("account_warmup_usernames", "account_warmup_messages", "account_warmup_enabled"):
                update_data.pop(field, None)
        if "lead_keywords" in update_data:
            update_data["lead_keywords"] = normalize_lead_keywords(update_data.get("lead_keywords"))
        if "account_warmup_usernames" in update_data:
            update_data["account_warmup_usernames"] = normalize_warmup_usernames(
                update_data.get("account_warmup_usernames")
            )
        if "account_warmup_messages" in update_data:
            update_data["account_warmup_messages"] = normalize_warmup_messages(
                update_data.get("account_warmup_messages")
            )
        proxy_list_text = update_data.pop("proxy_list_text", None)
        proxy_country = update_data.pop("proxy_country", None)
        work_fields = {}
        for key in ("work_hour_start", "work_hour_end", "work_weekdays"):
            if key in update_data:
                work_fields[key] = update_data.pop(key)
        if work_fields:
            from ..services.custom.work_mode import persist_work_mode

            persist_work_mode(db_automation, work_fields)
        for field, value in update_data.items():
            setattr(db_automation, field, value)
        if proxy_list_text is not None:
            try:
                await replace_proxy_list(
                    session, db_automation, proxy_list_text, default_country=proxy_country
                )
            except ProxyParseError as exc:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        if is_dmp_notify_pipeline(db_automation):
            lock_dmp_bot_modules(db_automation)
        modules_on = any([
            db_automation.is_chat_monitoring_enabled,
            db_automation.is_neurocommenting_enabled,
            db_automation.is_digital_footprint_enabled,
            db_automation.is_dmp_one_enabled,
            db_automation.is_amocrm_enabled,
            db_automation.is_shilling_enabled,
            db_automation.is_sasha_ai_enabled,
        ])
        if modules_on and db_automation.status == "draft":
            db_automation.status = "active"
        if db_automation.is_dmp_one_enabled:
            ensure_dmp_webhook_secret(db_automation)
        if db_automation.is_sasha_ai_enabled or db_automation.sasha_upload_url:
            ensure_sasha_webhook_secret(db_automation)
        db_automation.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
        await session.refresh(db_automation)
        return await _settings_payload(session, db_automation, is_admin=is_admin)


@router.get(
    "/automations/{automation_id}/settings/validation",
    response_model=CustomAutomationSettingsValidationResponse,
)
async def validate_automation_settings(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        if not db_automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        validation = await validate_settings(session, db_automation)
        return CustomAutomationSettingsValidationResponse(**validation)


def _session_status(social_account: SocialAccount) -> str:
    if not social_account.session_file_path:
        return "empty"
    if not social_account.is_active:
        return "revoked"
    return "active"


def _prompt_response(prompt) -> CustomPromptResponse:
    data = CustomPromptResponse.model_validate(prompt).model_dump()
    if prompt.prompt_type == "shilling":
        setup, reply = parse_shilling_lines(prompt.content)
        data["shilling_setup"] = setup
        data["shilling_reply"] = reply
    return CustomPromptResponse.model_validate(data)


def _restriction_label(social_account: SocialAccount) -> str | None:
    try:
        return restriction_label(social_account)
    except Exception:
        return None


def _restriction_scope(social_account: SocialAccount) -> str | None:
    try:
        return restriction_scope(social_account)
    except Exception:
        return None


def _account_rest_chip(social_account: SocialAccount) -> dict | None:
    try:
        from ..services.custom.account_pacing import account_rest_chip

        return account_rest_chip(social_account)
    except Exception:
        return None


def _rest_fields(social_account: SocialAccount) -> dict:
    chip = _account_rest_chip(social_account) or {}
    return {"rest_kind": chip.get("kind"), "rest_label": chip.get("label")}


def _account_response(
    pool_account: PoolAccount,
    social_account: SocialAccount,
    max_daily: int = 50,
) -> AccountResponse:
    return AccountResponse(
        id=social_account.id,
        provider=social_account.provider,
        phone_number=social_account.phone_number,
        username=social_account.username,
        display_name=social_account.display_name,
        bio=social_account.current_bio or social_account.bio,
        avatar_url=social_account.avatar_url
        or (f"/media/{social_account.avatar_file_path}" if social_account.avatar_file_path else None),
        avatar_file_path=social_account.avatar_file_path,
        warmup_status=pool_account.warmup_status or "idle",
        warmup_started_at=pool_account.warmup_started_at,
        warmup_dialog_count=pool_account.warmup_dialog_count or 0,
        status=_session_status(social_account),
        is_active=social_account.is_active,
        is_banned=social_account.is_banned,
        is_spamblocked=bool(getattr(social_account, "is_spamblocked", False)),
        is_frozen=bool(getattr(social_account, "is_frozen", False)),
        is_channel_banned=bool(getattr(social_account, "is_channel_banned", False)),
        restriction_kind=getattr(social_account, "restriction_kind", None),
        restriction_until=getattr(social_account, "restriction_until", None),
        restriction_label=_restriction_label(social_account),
        restriction_scope=_restriction_scope(social_account),
        **_rest_fields(social_account),
        session_guard_enabled=bool(getattr(social_account, "session_guard_enabled", True)),
        session_guard_paused_until=getattr(social_account, "session_guard_paused_until", None),
        risk_score=social_account.risk_score,
        trust_score=social_account.trust_score,
        session_file_path=social_account.session_file_path,
        daily_messages_sent=current_daily_messages_sent(social_account),
        daily_messages_reset_at=social_account.daily_messages_reset_at,
        last_used_at=social_account.last_used_at,
        max_daily_messages_per_account=max_daily,
        added_at=pool_account.added_at,
        created_at=getattr(social_account, "created_at", None) or pool_account.added_at,
        last_health_check_at=social_account.last_health_check_at,
        spamblock_checked_at=getattr(social_account, "spamblock_checked_at", None),
        frozen_at=getattr(social_account, "frozen_at", None),
        flood_quarantined_until=getattr(social_account, "flood_quarantined_until", None),
        updated_at=social_account.updated_at,
        proxy_label=proxy_label(getattr(social_account, "telegram_proxy", None)),
        proxy_problem=bool(getattr(pool_account, "proxy_problem", False)),
        telegram_session_count=getattr(social_account, "telegram_session_count", None),
        origin=getattr(social_account, "origin", None) or "farm",
        **intercept_public_state(social_account),
    )


def _apply_chat_target_update(chat: ChatTarget, payload: ChatTargetUpdate) -> None:
    if payload.is_active is not None:
        chat.is_active = payload.is_active
        if payload.mode is None:
            chat.mode = "monitoring" if payload.is_active else "inactive"
    if payload.mode is not None:
        chat.mode = payload.mode
        if payload.mode == "inactive":
            chat.is_active = False
        elif payload.is_active is None:
            chat.is_active = True
    if payload.neurocommenting_config is not None:
        chat.neurocommenting_config = payload.neurocommenting_config
    if payload.discussion_config is not None:
        chat.discussion_config = payload.discussion_config
    if payload.shilling_config is not None:
        chat.shilling_config = payload.shilling_config
    chat.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)


def _userbot_auth_http_error(exc: TelegramUserbotAuthError) -> HTTPException:
    extra = getattr(exc, "extra", None) or {}
    if extra:
        return HTTPException(status_code=exc.status_code, detail={"message": str(exc), **extra})
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _queue_account_health_check(background_tasks: BackgroundTasks, automation_id: int) -> None:
    background_tasks.add_task(AccountHealthWorker().check_all_accounts_for_automation, automation_id)


def _apply_account_query_filters(stmt, *, status: Optional[str] = None, search: Optional[str] = None):
    if status in {"loaded", "active"}:
        stmt = stmt.where(
            SocialAccount.session_file_path.isnot(None),
            SocialAccount.is_active.is_(True),
            SocialAccount.is_banned.is_(False),
            SocialAccount.is_frozen.is_(False),
        )
    elif status == "in_work":
        stmt = stmt.where(SocialAccount.daily_messages_sent > 0, SocialAccount.is_active.is_(True))
    elif status == "quarantine":
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        stmt = stmt.where(
            or_(
                PoolAccount.warmup_status.in_(["rest", "warming"]),
                SocialAccount.flood_quarantined_until > now,
            )
        )
    elif status == "revoked":
        stmt = stmt.where(
            SocialAccount.session_file_path.isnot(None),
            SocialAccount.is_active.is_(False),
        )
    elif status == "invalid":
        stmt = stmt.where(
            or_(
                SocialAccount.session_file_path.is_(None),
                and_(
                    SocialAccount.session_file_path.isnot(None),
                    SocialAccount.is_active.is_(False),
                    SocialAccount.is_banned.is_(False),
                ),
            )
        )
    elif status == "spamblock":
        stmt = stmt.where(SocialAccount.is_spamblocked.is_(True))
    elif status == "frozen":
        stmt = stmt.where(SocialAccount.is_frozen.is_(True))
    elif status == "banned":
        stmt = stmt.where(SocialAccount.is_banned.is_(True))
    elif status == "channel_banned":
        stmt = stmt.where(SocialAccount.is_channel_banned.is_(True))
    elif status == "empty":
        stmt = stmt.where(SocialAccount.session_file_path.is_(None))
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            or_(
                SocialAccount.phone_number.ilike(pattern),
                SocialAccount.username.ilike(pattern),
                SocialAccount.display_name.ilike(pattern),
            )
        )
    return stmt


async def _accounts_pool(session, automation_id: int, pool: str | None):
    purpose = normalize_pool_purpose(pool)
    if purpose == POOL_INTERCEPT:
        row = await session.scalar(
            select(AccountPool).where(
                AccountPool.custom_automation_id == automation_id,
                AccountPool.purpose == POOL_INTERCEPT,
            )
        )
        return row
    return await session.scalar(
        select(AccountPool).where(
            AccountPool.custom_automation_id == automation_id,
            AccountPool.is_default.is_(True),
        )
    )


@router.get("/automations/{automation_id}/accounts", response_model=AccountListResponse)
async def list_accounts(
    automation_id: int,
    status: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    pool: Optional[str] = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        pool_row = await _accounts_pool(session, automation_id, pool)
        if not pool_row:
            return AccountListResponse(items=[], total=0)

        stmt = (
            select(PoolAccount, SocialAccount)
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(PoolAccount.account_pool_id == pool_row.id)
        )
        stmt = _apply_account_query_filters(stmt, status=status, search=search)
        count_stmt = (
            select(func.count(PoolAccount.id))
            .select_from(PoolAccount)
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(PoolAccount.account_pool_id == pool_row.id)
        )
        count_stmt = _apply_account_query_filters(count_stmt, status=status, search=search)
        stmt = stmt.order_by(PoolAccount.added_at.desc()).limit(limit).offset(offset)

        result = await session.execute(stmt)
        rows = result.all()
        total = await session.scalar(count_stmt)

        max_daily = automation.max_daily_messages_per_account
        await commit_daily_counter_reset(session, [social_account for _, social_account in rows])
        await session.commit()
        from ..services.custom.work_mode import apply_work_mode, reset_work_mode

        token = apply_work_mode(automation)
        try:
            items = [
                _account_response(pool_account, social_account, max_daily)
                for pool_account, social_account in rows
            ]
        finally:
            reset_work_mode(token)
        return AccountListResponse(items=items, total=total or 0)


@router.get("/automations/{automation_id}/accounts/ban-stats", response_model=AccountBanStatsResponse)
async def account_ban_stats(
    automation_id: int,
    pool: Optional[str] = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        pool = await _accounts_pool(session, automation_id, pool)
        if not pool:
            return AccountBanStatsResponse(
                total=0, active=0, banned=0, revoked=0, spamblocked=0, frozen=0, banned_percent=0.0, alert=False
            )
        total = await session.scalar(
            select(func.count(PoolAccount.id)).where(PoolAccount.account_pool_id == pool.id)
        )
        banned = await session.scalar(
            select(func.count(PoolAccount.id))
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(
                PoolAccount.account_pool_id == pool.id,
                SocialAccount.is_banned.is_(True),
            )
        )
        active = await session.scalar(
            select(func.count(PoolAccount.id))
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(
                PoolAccount.account_pool_id == pool.id,
                SocialAccount.is_active.is_(True),
                SocialAccount.is_banned.is_(False),
                SocialAccount.is_frozen.is_(False),
            )
        )
        revoked = await session.scalar(
            select(func.count(PoolAccount.id))
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(
                PoolAccount.account_pool_id == pool.id,
                SocialAccount.is_active.is_(False),
                SocialAccount.is_banned.is_(False),
                SocialAccount.session_file_path.isnot(None),
            )
        )
        spamblocked = await session.scalar(
            select(func.count(PoolAccount.id))
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(
                PoolAccount.account_pool_id == pool.id,
                SocialAccount.is_spamblocked.is_(True),
            )
        )
        frozen = await session.scalar(
            select(func.count(PoolAccount.id))
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(
                PoolAccount.account_pool_id == pool.id,
                SocialAccount.is_frozen.is_(True),
            )
        )
        in_work = await session.scalar(
            select(func.count(PoolAccount.id))
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(
                PoolAccount.account_pool_id == pool.id,
                SocialAccount.is_active.is_(True),
                SocialAccount.daily_messages_sent > 0,
            )
        )
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        quarantine = await session.scalar(
            select(func.count(PoolAccount.id))
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(
                PoolAccount.account_pool_id == pool.id,
                or_(
                    PoolAccount.warmup_status.in_(["rest", "warming"]),
                    SocialAccount.flood_quarantined_until > now,
                ),
            )
        )
        empty = await session.scalar(
            select(func.count(PoolAccount.id))
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(
                PoolAccount.account_pool_id == pool.id,
                SocialAccount.session_file_path.is_(None),
            )
        )
        channel_banned = await session.scalar(
            select(func.count(PoolAccount.id))
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(
                PoolAccount.account_pool_id == pool.id,
                SocialAccount.is_channel_banned.is_(True),
            )
        )
        banned_percent = round((banned or 0) / total, 2) if total else 0.0
        alert_threshold = float(settings.CUSTOM_BAN_ALERT_THRESHOLD or 0.3)
        is_alert = banned_percent >= alert_threshold
        if is_alert:
            logger.warning(
                "High ban rate for automation %s: %s/%s (%.0f%%)",
                automation_id, banned, total, banned_percent * 100
            )
        return AccountBanStatsResponse(
            total=total or 0,
            active=active or 0,
            banned=banned or 0,
            revoked=revoked or 0,
            spamblocked=spamblocked or 0,
            frozen=frozen or 0,
            in_work=in_work or 0,
            quarantine=quarantine or 0,
            invalid=(revoked or 0) + (empty or 0),
            channel_banned=channel_banned or 0,
            banned_percent=banned_percent,
            alert_threshold=alert_threshold,
            alert=is_alert,
        )


@router.get("/automations/{automation_id}/accounts/proxies", response_model=AccountProxyListResponse)
async def list_account_proxies(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        return AccountProxyListResponse(**await account_proxy_picker_payload(session, automation_id))


@router.post(
    "/automations/{automation_id}/accounts/proxy-sets",
    response_model=AccountProxyReplaceResponse,
)
async def replace_accounts_proxy_sets(
    automation_id: int,
    payload: AccountProxyReplaceRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            result = await replace_account_proxy_sets(
                session,
                automation_id,
                payload.account_ids,
                payload.proxy_lines,
            )
        except (ProxyParseError, ProxyChoiceError) as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        await session.commit()
        return AccountProxyReplaceResponse(**result)


@router.post("/automations/{automation_id}/accounts/health-check", response_model=AccountHealthCheckResponse)
async def run_account_health_check(
    automation_id: int,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    worker = AccountHealthWorker()
    results = await worker.check_all_accounts_for_automation(automation_id, force=True)
    ok = sum(1 for r in results if r.get("status") == "ok")
    fallback = sum(1 for r in results if r.get("status") == "fallback")
    error = sum(
        1
        for r in results
        if r.get("status") in {"error", "not_found", "session_invalid", "banned", "spamblock", "frozen"}
    )
    await record_finished(
        automation_id,
        "health_check",
        result={"Всего": len(results), "OK": ok, "Fallback": fallback, "Ошибок": error},
        message=f"Проверено {len(results)}: OK {ok}, ошибок {error}",
    )
    return AccountHealthCheckResponse(
        results=[AccountHealthCheckResult(**r) for r in results],
        total=len(results),
        ok=ok,
        fallback=fallback,
        error=error,
    )


@router.post("/automations/{automation_id}/accounts/qr/start", response_model=AccountQrStartResponse)
async def start_qr_account(
    automation_id: int,
    background_tasks: BackgroundTasks,
    payload: AccountQrStartRequest | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    body = payload or AccountQrStartRequest()
    async with async_session_maker() as session:
        try:
            result = await start_account_qr(
                session,
                automation_id,
                proxy_id=body.proxy_id,
                proxy_line=body.proxy_line,
            )
        except ProxyChoiceError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        except TelegramUserbotAuthError as exc:
            raise _userbot_auth_http_error(exc) from exc
    account = None
    if result.get("pool_account") is not None and result.get("social_account") is not None:
        account = _account_response(
            result["pool_account"],
            result["social_account"],
            automation.max_daily_messages_per_account,
        )
        if result.get("created"):
            _queue_account_health_check(background_tasks, automation_id)
    return AccountQrStartResponse(
        auth_token=result["auth_token"],
        qr_url=result.get("qr_url") or "",
        qr_data_url=result.get("qr_data_url") or "",
        already_authorized=bool(result.get("already_authorized")),
        account=account,
    )


@router.post("/automations/{automation_id}/accounts/qr/status", response_model=AccountQrStatusResponse)
async def qr_account_status(
    automation_id: int,
    payload: AccountQrStatusRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            result = await poll_account_qr(session, automation_id, auth_token=payload.auth_token)
        except TelegramUserbotAuthError as exc:
            raise _userbot_auth_http_error(exc) from exc
    account = None
    if result.get("pool_account") is not None and result.get("social_account") is not None:
        account = _account_response(
            result["pool_account"],
            result["social_account"],
            automation.max_daily_messages_per_account,
        )
        if result.get("created"):
            _queue_account_health_check(background_tasks, automation_id)
    return AccountQrStatusResponse(
        status=result.get("status") or "pending",
        error=result.get("error"),
        account=account,
    )


@router.post("/automations/{automation_id}/accounts/qr/verify_2fa", response_model=AccountConnectResponse)
async def qr_account_verify_2fa(
    automation_id: int,
    payload: AccountQrVerify2faRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            pool_account, social_account = await verify_account_qr_2fa(
                session,
                automation_id,
                auth_token=payload.auth_token,
                password=payload.password,
            )
        except TelegramUserbotAuthError as exc:
            raise _userbot_auth_http_error(exc) from exc
    _queue_account_health_check(background_tasks, automation_id)
    return AccountConnectResponse(
        account=_account_response(pool_account, social_account, automation.max_daily_messages_per_account)
    )


@router.post("/automations/{automation_id}/accounts/sms/request", response_model=AccountSmsStartResponse)
async def sms_account_request(
    automation_id: int,
    payload: AccountSmsRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            result = await request_account_sms(
                session,
                automation_id,
                phone_number=payload.phone_number,
                proxy_id=payload.proxy_id,
                proxy_line=payload.proxy_line,
            )
        except ProxyChoiceError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        except TelegramUserbotAuthError as exc:
            raise _userbot_auth_http_error(exc) from exc
    return AccountSmsStartResponse(auth_token=result["auth_token"])


@router.post("/automations/{automation_id}/accounts/sms/verify", response_model=AccountConnectResponse)
async def sms_account_verify(
    automation_id: int,
    payload: AccountSmsVerifyRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            pool_account, social_account = await verify_account_sms(
                session,
                automation_id,
                auth_token=payload.auth_token,
                code=payload.code,
                password=payload.password,
            )
        except TelegramUserbotAuthError as exc:
            raise _userbot_auth_http_error(exc) from exc
    _queue_account_health_check(background_tasks, automation_id)
    return AccountConnectResponse(
        account=_account_response(pool_account, social_account, automation.max_daily_messages_per_account)
    )


@router.get("/automations/{automation_id}/accounts/setup-templates", response_model=AccountSetupTemplatesResponse)
async def get_account_setup_templates(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    return AccountSetupTemplatesResponse(templates=dict(automation.account_setup_templates or {}))


@router.get("/automations/{automation_id}/accounts/prepare-status", response_model=AccountPrepareStatusResponse)
async def account_prepare_status(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    return AccountPrepareStatusResponse(**get_prepare_status(automation_id))


@router.get("/automations/{automation_id}/accounts/{account_id}", response_model=AccountResponse)
async def get_account(
    automation_id: int,
    account_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        row = await session.execute(
            select(PoolAccount, SocialAccount)
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .join(AccountPool, PoolAccount.account_pool_id == AccountPool.id)
            .where(
                AccountPool.custom_automation_id == automation_id,
                SocialAccount.id == account_id,
            )
        )
        result = row.one_or_none()
        if not result:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
        pool_account, social_account = result
        return _account_response(pool_account, social_account, automation.max_daily_messages_per_account)


def _spamblock_check_detail(result: dict) -> str:
    status_value = str(result.get("status") or "")
    if status_value == "no_session":
        return "Нет сессии Telegram. Подключите аккаунт заново по QR или SMS."
    if status_value in {"session_invalid", "session_retry"}:
        return "Нет входа в Telegram. Подключите аккаунт заново по QR или SMS."
    if status_value == "banned":
        return "Аккаунт забанен."
    if result.get("spamblocked") is True:
        kind = str(((result.get("classification") or {}) if isinstance(result.get("classification"), dict) else {}).get("kind") or "")
        labels = {
            "limited": "Временный лимит: нельзя писать в ЛС незнакомцам и инвайтить. Чаты и комменты можно.",
            "limited_permanent": "Постоянный лимит ЛС/инвайтов. Чаты и комменты можно.",
            "geo": "Гео/новый номер: лимит как у спамблока (ЛС и инвайты). Чаты и комменты можно.",
            "frozen": "Заморозка: любые записи запрещены, только чтение.",
        }
        base = labels.get(kind, "Telegram ограничил аккаунт (спамблок ЛС/инвайтов). Чаты и комменты обычно можно.")
        if result.get("appealed"):
            return f"{base} Отправлена жалоба в @SpamBot."
        return base
    if result.get("spamblocked") is False:
        if result.get("appealed") or result.get("source") == "spambot_appeal":
            return "Спамблок снят через @SpamBot."
        return "В новом ответе SpamBot нет ограничения ЛС и инвайтов."
    if result.get("source") == "peer_flood":
        return "Telegram отклонил запрос в SpamBot. Подтверждения спамблока нет."
    if status_value == "ok":
        return "Нет нового однозначного ответа SpamBot. Сохранённый статус не обновлён."
    if status_value == "session_busy":
        return "Сессия уже занята другой задачей. Подождите секунду и проверьте снова."
    if status_value == "proxy":
        return "Прокси аккаунта не отвечает, до SpamBot не достучались."
    if status_value == "frozen":
        return "Заморозка: любые записи запрещены, только чтение."
    return "Не удалось проверить спамблок."


@router.post(
    "/automations/{automation_id}/accounts/{account_id}/spamblock-check",
    response_model=AccountSpamblockCheckResponse,
)
async def check_account_spamblock(
    automation_id: int,
    account_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            result = await AccountHealthWorker().check_account_spamblock(session, automation_id, account_id)
        except Exception as exc:
            logger.exception("spamblock-check crashed for account %s", account_id)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Не удалось проверить спамблок: {exc}",
            ) from exc
        if result.get("status") == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
        if result.get("status") in {"no_session", "held"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Первые 24 часа и до переавторизации аккаунт не трогаем"
                if result.get("status") == "held"
                else _spamblock_check_detail(result),
            )
        classification = result.get("classification") if isinstance(result.get("classification"), dict) else {}
        pool_account = result.get("pool_account")
        social_account = result.get("social_account")
        if pool_account is None or social_account is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=_spamblock_check_detail(result),
            )
        return AccountSpamblockCheckResponse(
            account=_account_response(
                pool_account,
                social_account,
                automation.max_daily_messages_per_account,
            ),
            spamblocked=result.get("spamblocked"),
            source=result.get("source"),
            detail=_spamblock_check_detail(result),
            restriction_kind=(classification or {}).get("kind") or getattr(social_account, "restriction_kind", None),
        )


@router.get(
    "/automations/{automation_id}/accounts/{account_id}/telegram-logs",
    response_model=TelegramAccountLogListResponse,
)
async def get_account_telegram_logs(
    automation_id: int,
    account_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.telegram_rpc_log_service import list_account_telegram_logs

    del automation
    async with async_session_maker() as session:
        items = await list_account_telegram_logs(session, automation_id, account_id)
        return TelegramAccountLogListResponse(items=items)


@router.get(
    "/automations/{automation_id}/accounts/{account_id}/telegram-code",
    response_model=AccountTelegramCodeResponse,
)
async def get_account_telegram_code(
    automation_id: int,
    account_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    del automation
    async with async_session_maker() as session:
        result = await read_last_telegram_login_code(session, automation_id, account_id)
        status_value = str(result.get("status") or "")
        if status_value == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
        if status_value == "held":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(result.get("error") or "Первые 24 часа аккаунт не трогаем"),
            )
        if status_value == "no_session":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Нет сессии Telegram. Подключите аккаунт заново по QR или SMS.",
            )
        paused_until = None
        social = result.get("social_account")
        if social is not None:
            from ..services.custom.account_session_guard_service import pause_session_guard

            paused_until = pause_session_guard(social, seconds=LOGIN_CODE_GRACE_SECONDS)
            await session.commit()
        if status_value == "error":
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=str(result.get("error") or "Не удалось прочитать чат Telegram"),
            )
        grace = " Защита сессий на паузе 15 минут — можно входить."
        if status_value == "empty":
            return AccountTelegramCodeResponse(
                detail="В служебном чате Telegram кода пока нет." + grace,
                session_guard_paused_until=paused_until,
            )
        return AccountTelegramCodeResponse(
            code=result.get("code"),
            sent_at=result.get("sent_at"),
            detail="Последний код из чата Telegram." + grace,
            session_guard_paused_until=paused_until,
        )


def _authorization_http_error(result: dict[str, Any]) -> None:
    status_value = str(result.get("status") or "")
    if status_value == "not_found":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
    if status_value == "no_session":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Нет сессии Telegram. Подключите аккаунт заново по QR или SMS.",
        )
    if status_value == "not_ready":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(result.get("error") or "Сначала дождитесь переавторизации сессии"),
        )
    if status_value == "held":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(result.get("error") or "Первые 24 часа аккаунт не трогаем"),
        )
    if status_value == "error":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(result.get("error") or "Не удалось получить список сессий Telegram"),
        )


@router.get(
    "/automations/{automation_id}/accounts/{account_id}/authorizations",
    response_model=AccountAuthorizationListResponse,
)
async def get_account_authorizations(
    automation_id: int,
    account_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        result = await list_account_authorizations(session, automation_id, account_id)
        _authorization_http_error(result)
        return AccountAuthorizationListResponse(
            items=result.get("items") or [],
            count=int(result.get("count") or 0),
            account=_account_response(
                result["pool_account"],
                result["social_account"],
                automation.max_daily_messages_per_account,
            ),
        )


@router.delete(
    "/automations/{automation_id}/accounts/{account_id}/authorizations/{hash_value}",
    response_model=AccountAuthorizationListResponse,
)
async def delete_account_authorization(
    automation_id: int,
    account_id: int,
    hash_value: str,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    try:
        parsed_hash = int(hash_value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Некорректный идентификатор сессии") from exc
    async with async_session_maker() as session:
        try:
            result = await terminate_account_authorization(session, automation_id, account_id, parsed_hash)
        except AccountAuthorizationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        _authorization_http_error(result)
        return AccountAuthorizationListResponse(
            items=result.get("items") or [],
            count=int(result.get("count") or 0),
            account=_account_response(
                result["pool_account"],
                result["social_account"],
                automation.max_daily_messages_per_account,
            ),
        )


@router.post(
    "/automations/{automation_id}/accounts/{account_id}/session-guard/pause",
    response_model=AccountSessionGuardPauseResponse,
)
async def pause_account_session_guard_endpoint(
    automation_id: int,
    account_id: int,
    minutes: int = Query(15, ge=1, le=60),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        result = await pause_account_session_guard(
            session,
            automation_id,
            account_id,
            seconds=int(minutes) * 60 or OPERATOR_PAUSE_SECONDS,
        )
        if result.get("status") == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
        until = result.get("paused_until")
        return AccountSessionGuardPauseResponse(
            account=_account_response(
                result["pool_account"],
                result["social_account"],
                automation.max_daily_messages_per_account,
            ),
            paused_until=until,
            detail="Защита сессий на паузе. Можно входить с телефона.",
        )


@router.post(
    "/automations/{automation_id}/accounts/{account_id}/session-guard/adopt",
    response_model=AccountAuthorizationListResponse,
)
async def adopt_account_sessions_endpoint(
    automation_id: int,
    account_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        result = await adopt_account_sessions(session, automation_id, account_id)
        _authorization_http_error(result)
        return AccountAuthorizationListResponse(
            items=result.get("items") or [],
            count=int(result.get("count") or 0),
            account=_account_response(
                result["pool_account"],
                result["social_account"],
                automation.max_daily_messages_per_account,
            ),
        )


@router.post(
    "/automations/{automation_id}/accounts/{account_id}/cloud-password",
    response_model=CloudPasswordUpdateResponse,
)
async def update_account_cloud_password(
    automation_id: int,
    account_id: int,
    payload: CloudPasswordUpdateRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            result = await update_cloud_password(
                session,
                automation_id,
                account_id,
                current_password=payload.current_password,
                new_password=payload.new_password,
                hint=payload.hint,
                email=payload.email,
            )
        except CloudPasswordError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        _authorization_http_error(result)
        status_value = str(result.get("status") or "")
        account = _account_response(
            result["pool_account"],
            result["social_account"],
            automation.max_daily_messages_per_account,
        )
        if status_value == "need_email_code":
            return CloudPasswordUpdateResponse(
                status=status_value,
                detail="Пароль принят. Введите код из письма, чтобы подтвердить почту.",
                email_pattern=result.get("email_pattern"),
                code_length=int(result.get("code_length") or 6),
                account=account,
            )
        return CloudPasswordUpdateResponse(
            status="ok",
            detail="Облачный пароль обновлён.",
            account=account,
        )


@router.post(
    "/automations/{automation_id}/accounts/{account_id}/cloud-password/confirm",
    response_model=CloudPasswordUpdateResponse,
)
async def confirm_account_cloud_password_email(
    automation_id: int,
    account_id: int,
    payload: CloudPasswordConfirmRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            result = await confirm_cloud_password_email(
                session,
                automation_id,
                account_id,
                code=payload.code,
            )
        except CloudPasswordError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        _authorization_http_error(result)
        return CloudPasswordUpdateResponse(
            status="ok",
            detail="Почта для облачного пароля подтверждена.",
            account=_account_response(
                result["pool_account"],
                result["social_account"],
                automation.max_daily_messages_per_account,
            ),
        )


@router.post(
    "/automations/{automation_id}/accounts/{account_id}/intercept-reauth",
    response_model=InterceptReauthResponse,
)
async def intercept_reauth_account_endpoint(
    automation_id: int,
    account_id: int,
    background: BackgroundTasks,
    payload: InterceptReauthRequest | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    body = payload or InterceptReauthRequest()
    async with async_session_maker() as session:
        result = await queue_intercept_reauth(
            session,
            automation_id,
            account_id,
            cloud_password=body.cloud_password,
        )
        if result.get("status") == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
        if result.get("status") == "not_ready":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(result.get("error") or "Переавторизация недоступна"),
            )
        pool_account = result.get("pool_account")
        social_account = result["social_account"]
        if pool_account is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
        account = _account_response(pool_account, social_account, automation.max_daily_messages_per_account)
        if result.get("status") == "in_progress":
            return InterceptReauthResponse(
                status="in_progress",
                detail="Переавторизация уже идёт. Это занимает несколько минут.",
                account=account,
            )
        background.add_task(run_intercept_reauth_account, automation_id, account_id)
        return InterceptReauthResponse(
            status="queued",
            detail="Переавторизация запущена. Новая сессия на том же прокси, старая сама себя завершит только после успеха.",
            account=account,
        )


@router.post("/automations/{automation_id}/accounts/warmup/start", response_model=AccountWarmupStartResponse)
async def start_account_warmup(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        if not db_automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        db_automation.account_warmup_enabled = True
        db_automation.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
        await session.refresh(db_automation)
        usernames = normalize_warmup_usernames(db_automation.account_warmup_usernames)
        await record_finished(
            automation_id,
            "warmup",
            result={"Включен": True, "Юзернеймов": len(usernames)},
            message="Прогрев включён для следующих заливов",
        )
        return AccountWarmupStartResponse(
            account_warmup_enabled=True,
            account_warmup_usernames=usernames,
        )


@router.get("/automations/{automation_id}/test", response_model=TestLabResponse)
async def get_test_lab(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        data = await serialize_lab_async(session, db_automation)
        return TestLabResponse.model_validate(data)


@router.patch("/automations/{automation_id}/test", response_model=TestLabResponse)
async def update_test_lab(
    automation_id: int,
    payload: TestLabUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        db_automation = await session.merge(automation)
        try:
            data = await save_lab_targets(
                session,
                db_automation,
                channel_username=payload.channel_username,
                chat_username=payload.chat_username,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return TestLabResponse.model_validate(data)


@router.post("/automations/{automation_id}/test/join", response_model=TestLabActionResponse)
async def join_test_lab(
    automation_id: int,
    payload: TestLabJoinRequest | None = None,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        body = payload or TestLabJoinRequest()
        return await join_lab_targets(
            session,
            automation_id,
            channel_username=body.channel_username,
            chat_username=body.chat_username,
        )


@router.post("/automations/{automation_id}/test/shilling", response_model=TestLabActionResponse)
async def run_test_lab_shilling(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        db_automation = await session.merge(automation)
        return await activate_lab_shilling(session, db_automation)


@router.post("/automations/{automation_id}/test/neurocommenting", response_model=TestLabActionResponse)
async def run_test_lab_neurocommenting(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        return await run_lab_neurocommenting(session, automation_id)


@router.get("/automations/{automation_id}/test/channel-activity", response_model=TestLabActionResponse)
async def get_test_lab_channel_activity(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    return await get_channel_activity_status(automation_id)


@router.post("/automations/{automation_id}/test/channel-activity", response_model=TestLabActionResponse)
async def start_test_lab_channel_activity(
    automation_id: int,
    payload: TestLabChannelActivityRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        db_automation = await session.merge(automation)
        return await start_channel_activity(session, db_automation, payload.activity)


@router.post("/automations/{automation_id}/test/dmp", response_model=TestLabActionResponse)
async def run_test_lab_dmp(
    automation_id: int,
    payload: TestLabDmpRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        db_automation = await session.merge(automation)
        return await simulate_dmp(session, db_automation, payload.phone)


@router.post("/automations/{automation_id}/test/reset", response_model=TestLabActionResponse)
async def reset_test_lab(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
    admin=Depends(get_current_custom_admin),
):
    async with async_session_maker() as session:
        return await reset_lab_targets(session, automation_id)


@router.post("/automations/{automation_id}/accounts/bulk-upload", response_model=AccountUploadResponse)
async def bulk_upload_accounts(
    automation_id: int,
    background_tasks: BackgroundTasks,
    archive: UploadFile = File(...),
    proxy_id: int | None = Form(default=None),
    proxy_line: str | None = Form(default=None),
    pool: str | None = Form(default=None),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        preferred_proxy_id = None
        if (proxy_line or "").strip() or proxy_id:
            try:
                chosen = await resolve_account_proxy_choice(
                    session,
                    automation_id,
                    proxy_id=proxy_id,
                    proxy_line=proxy_line,
                )
            except (ProxyChoiceError, ValueError) as exc:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
            preferred_proxy_id = chosen.id if chosen else None
        try:
            result = await bulk_upload_sessions(
                session,
                automation_id,
                archive,
                preferred_proxy_id=preferred_proxy_id,
                pool_purpose=pool,
            )
        except SessionUploadTooLarge as exc:
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)) from exc
        except UnsupportedSessionArchive as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    _queue_account_health_check(background_tasks, automation_id)
    return AccountUploadResponse(**result)


@router.patch("/automations/{automation_id}/accounts/setup-templates", response_model=AccountSetupTemplatesResponse)
async def update_account_setup_template(
    automation_id: int,
    payload: AccountSetupTemplateUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        auto_row = await session.get(CustomAutomation, automation_id)
        if not auto_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        auto_row.account_setup_templates = merge_setup_template(
            auto_row.account_setup_templates,
            bio_template=payload.bio_template,
            generate_unique=payload.generate_unique,
        )
        auto_row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
        await session.refresh(auto_row)
        return AccountSetupTemplatesResponse(templates=dict(auto_row.account_setup_templates or {}))


@router.post("/automations/{automation_id}/accounts/prepare", response_model=AccountPrepareStatusResponse)
async def start_account_prepare(
    automation_id: int,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    current = get_prepare_status(automation_id)
    if current.get("status") == "running":
        return AccountPrepareStatusResponse(**current)
    mark_prepare_running(automation_id)
    await queue_tracked(background_tasks, automation_id, "prepare", prepare_accounts, automation_id)
    return AccountPrepareStatusResponse(status="running", alive=current.get("alive") or 0)


@router.post("/automations/{automation_id}/accounts/bulk-classify", response_model=AccountBulkClassifyResponse)
async def bulk_classify(
    automation_id: int,
    payload: AccountBulkClassifyRequest,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        pool = await session.scalar(
            select(AccountPool).where(
                AccountPool.custom_automation_id == automation_id,
                AccountPool.is_default.is_(True),
            )
        )
        if not pool:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Default pool not found",
            )

        if payload.account_ids:
            account_ids = list(payload.account_ids)
        else:
            result = await session.execute(
                select(PoolAccount.social_account_id).where(
                    PoolAccount.account_pool_id == pool.id
                )
            )
            account_ids = [row[0] for row in result.all()]

        if not account_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No accounts to classify",
            )

    worker = AccountHealthWorker()
    background_tasks.add_task(worker.process_accounts, automation_id, account_ids, force=True)
    return AccountBulkClassifyResponse(queued=len(account_ids))


@router.post("/automations/{automation_id}/accounts/bulk-update-profiles", response_model=AccountBulkUpdateProfilesResponse)
async def bulk_update_profiles(
    automation_id: int,
    background_tasks: BackgroundTasks,
    avatar: UploadFile | None = File(None),
    payload: str = Form("{}"),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    data = AccountBulkUpdateProfilesRequest.model_validate_json(payload)

    avatar_relative_path = None
    if avatar:
        content = await avatar.read()
        if content:
            avatar_relative_path = await _save_uploaded_avatar(
                automation_id, avatar.filename or "avatar.jpg", content
            )

    async with async_session_maker() as session:
        pool = await session.scalar(
            select(AccountPool).where(
                AccountPool.custom_automation_id == automation_id,
                AccountPool.is_default.is_(True),
            )
        )
        if not pool:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Default pool not found",
            )

        stmt = (
            select(PoolAccount.social_account_id)
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .where(PoolAccount.account_pool_id == pool.id)
        )
        if data.account_ids:
            stmt = stmt.where(SocialAccount.id.in_(data.account_ids))
        if data.status == "loaded":
            stmt = stmt.where(SocialAccount.session_file_path.isnot(None))
        elif data.status == "empty":
            stmt = stmt.where(SocialAccount.session_file_path.is_(None))

        result = await session.execute(stmt)
        account_ids = [row[0] for row in result.all()]

        if not account_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No accounts to update",
            )

        if data.save_as_template:
            auto_row = await session.get(CustomAutomation, automation_id)
            if auto_row is not None:
                auto_row.account_setup_templates = merge_setup_template(
                    auto_row.account_setup_templates,
                    bio_template=data.bio_template,
                    generate_unique=data.generate_unique,
                    avatar_relative_path=avatar_relative_path,
                )
                auto_row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
                await session.commit()

    worker = BulkProfileUpdateWorker()
    job_kwargs = {
        "avatar_relative_path": avatar_relative_path,
        "bio_template": data.bio_template,
        "generate_unique": data.generate_unique,
        "force": True,
    }
    if len(account_ids) <= 5:
        results = await worker.process_accounts(automation_id, account_ids, **job_kwargs)
        return AccountBulkUpdateProfilesResponse(queued=len(account_ids), results=results)
    background_tasks.add_task(worker.process_accounts, automation_id, account_ids, **job_kwargs)
    return AccountBulkUpdateProfilesResponse(queued=len(account_ids))


@router.patch("/automations/{automation_id}/accounts/{account_id}", response_model=AccountResponse)
async def update_account(
    automation_id: int,
    account_id: int,
    payload: AccountClassUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    if payload.display_name is None and payload.bio is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Nothing to update")
    async with async_session_maker() as session:
        row = await session.execute(
            select(PoolAccount, SocialAccount)
            .join(SocialAccount, PoolAccount.social_account_id == SocialAccount.id)
            .join(AccountPool, PoolAccount.account_pool_id == AccountPool.id)
            .where(
                AccountPool.custom_automation_id == automation_id,
                SocialAccount.id == account_id,
            )
        )
        result = row.one_or_none()
        if not result:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")

        pool_account, social_account = result
        if payload.display_name is not None:
            try:
                await update_account_display_name(session, automation_id, social_account, payload.display_name)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)[:255]) from exc
        if payload.bio is not None:
            try:
                await update_account_bio(session, automation_id, social_account, payload.bio)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)[:255]) from exc
        await session.commit()
        await session.refresh(pool_account)
        await session.refresh(social_account)
        return _account_response(pool_account, social_account)


@router.delete("/automations/{automation_id}/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    automation_id: int,
    account_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            await delete_pool_account(session, automation_id, account_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found") from None


# --- Chat targets ---

@router.get("/automations/{automation_id}/chats", response_model=ChatTargetListResponse)
async def list_chats(
    automation_id: int,
    join_status: Optional[str] = None,
    comments_open: Optional[bool] = None,
    comments_unchecked: Optional[bool] = None,
    min_members: Optional[int] = Query(None, ge=0),
    max_members: Optional[int] = Query(None, ge=0),
    activity_within_hours: Optional[int] = Query(None, ge=1, le=24 * 90),
    folder_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        filters = [
            ChatTarget.custom_automation_id == automation_id,
            ChatTarget.source != ChatSource.TEST.value,
        ]
        if join_status:
            filters.append(ChatTarget.join_status == join_status)
        if folder_id:
            filters.append(ChatTarget.folder_id == folder_id)
        if comments_unchecked:
            filters.append(ChatTarget.comments_open.is_(None))
        elif comments_open is not None:
            filters.append(ChatTarget.comments_open.is_(comments_open))
        if min_members is not None:
            filters.append(ChatTarget.members_count.is_not(None))
            filters.append(ChatTarget.members_count >= min_members)
        if max_members is not None:
            filters.append(ChatTarget.members_count.is_not(None))
            filters.append(ChatTarget.members_count <= max_members)
        if activity_within_hours:
            since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=activity_within_hours)
            filters.append(ChatTarget.last_activity_at.is_not(None))
            filters.append(ChatTarget.last_activity_at >= since)
        stmt = select(ChatTarget).where(*filters).order_by(ChatTarget.created_at.desc()).limit(limit).offset(offset)
        result = await session.execute(stmt)
        items = result.scalars().all()
        total = await session.scalar(select(func.count(ChatTarget.id)).where(*filters))
        counts = await bulk_membership_counts(session, [chat.id for chat in items])
        serialized = []
        for chat in items:
            row = ChatTargetResponse.model_validate(chat)
            stats = counts.get(chat.id, {"joined": 0, "total": 0})
            row.memberships_joined = stats.get("joined", 0)
            row.memberships_total = stats.get("total", 0)
            serialized.append(row)
        return ChatTargetListResponse(
            items=serialized,
            total=total or 0,
        )


@router.post("/automations/{automation_id}/chats", response_model=ChatTargetResponse, status_code=status.HTTP_201_CREATED)
async def create_chat(
    automation_id: int,
    payload: ChatTargetCreate,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    try:
        async with async_session_maker() as session:
            chat = await create_chat_from_link(
                session,
                automation_id,
                payload.invite_link,
                mode=payload.mode,
                folder_id=payload.folder_id,
            )
            response = ChatTargetResponse.model_validate(chat)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    background_tasks.add_task(_join_chats_background, automation_id)
    return response


@router.get("/automations/{automation_id}/chats/folders", response_model=ChatFolderListResponse)
async def list_chat_folders(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.chat_folder_service import list_folders

    async with async_session_maker() as session:
        rows = await list_folders(session, automation_id)
        items = [
            ChatFolderResponse(
                id=folder.id,
                name=folder.name,
                chats_count=count,
                created_at=folder.created_at,
            )
            for folder, count in rows
        ]
        return ChatFolderListResponse(items=items, total=len(items))


@router.delete("/automations/{automation_id}/chats/folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat_folder(
    automation_id: int,
    folder_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.chat_folder_service import delete_folder

    async with async_session_maker() as session:
        deleted = await delete_folder(session, automation_id, folder_id)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")
        return None


@router.patch("/automations/{automation_id}/chats/{chat_id}/neurocommenting-config", response_model=ChatTargetResponse)
async def update_chat_neurocommenting_config(
    automation_id: int,
    chat_id: int,
    payload: ChatTargetUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        chat = await session.get(ChatTarget, chat_id)
        if not chat or chat.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat not found")
        _apply_chat_target_update(chat, payload)
        await session.commit()
        await session.refresh(chat)
        return ChatTargetResponse.model_validate(chat)


@router.post("/automations/{automation_id}/chats/neurocommenting")
async def run_neurocommenting(
    automation_id: int,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    await queue_tracked(background_tasks, automation_id, "neurocommenting", run_neurocommenting_pass, automation_id)
    return {"status": "started"}


@router.patch("/automations/{automation_id}/chats/{chat_id}/discussion-config", response_model=ChatTargetResponse)
async def update_chat_discussion_config(
    automation_id: int,
    chat_id: int,
    payload: ChatTargetUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        chat = await session.get(ChatTarget, chat_id)
        if not chat or chat.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat not found")
        _apply_chat_target_update(chat, payload)
        await session.commit()
        await session.refresh(chat)
        return ChatTargetResponse.model_validate(chat)


@router.post("/automations/{automation_id}/chats/discussion")
async def run_discussion(
    automation_id: int,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    await queue_tracked(background_tasks, automation_id, "discussion", run_discussion_pass, automation_id)
    return {"status": "started"}


@router.patch("/automations/{automation_id}/chats/{chat_id}/shilling-config", response_model=ChatTargetResponse)
async def update_chat_shilling_config(
    automation_id: int,
    chat_id: int,
    payload: ChatTargetUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        chat = await session.get(ChatTarget, chat_id)
        if not chat or chat.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat not found")
        _apply_chat_target_update(chat, payload)
        await session.commit()
        await session.refresh(chat)
        return ChatTargetResponse.model_validate(chat)


@router.post("/automations/{automation_id}/chats/shilling")
async def run_shilling(
    automation_id: int,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    await queue_tracked(background_tasks, automation_id, "shilling", run_shilling_pass, automation_id)
    return {"status": "started"}


@router.delete("/automations/{automation_id}/chats/{chat_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat(
    automation_id: int,
    chat_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        chat = await session.get(ChatTarget, chat_id)
        if not chat or chat.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat not found")
        await session.delete(chat)
        await session.commit()
        return None


@router.get("/automations/{automation_id}/chats/{chat_id}/messages", response_model=ChatMessageListResponse)
async def list_chat_messages(
    automation_id: int,
    chat_id: int,
    limit: int = 50,
    offset: int = 0,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        stmt = (
            select(ChatMessage)
            .where(ChatMessage.custom_automation_id == automation_id, ChatMessage.chat_target_id == chat_id)
            .order_by(ChatMessage.sent_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await session.execute(stmt)
        items = result.scalars().all()
        total = await session.scalar(
            select(func.count(ChatMessage.id)).where(
                ChatMessage.custom_automation_id == automation_id, ChatMessage.chat_target_id == chat_id
            )
        )
        return ChatMessageListResponse(
            items=[ChatMessageResponse.model_validate(m) for m in items],
            total=total or 0,
        )


@router.post("/automations/{automation_id}/chats/bulk-import", response_model=ChatImportJobResponse)
async def bulk_import_chats(
    automation_id: int,
    archive: UploadFile = File(...),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    content = await archive.read()
    async with async_session_maker() as session:
        try:
            job = await import_chats_from_file(
                session,
                automation_id=automation_id,
                filename=archive.filename or "import.csv",
                content=content,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Chat import failed: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Не удалось прочитать файл. Проверьте формат и размер.",
            ) from exc
        return ChatImportJobResponse.model_validate(job)


@router.get("/automations/{automation_id}/chats/import-jobs", response_model=ChatImportJobListResponse)
async def list_import_jobs(
    automation_id: int,
    limit: int = 50,
    offset: int = 0,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        stmt = (
            select(ChatImportJob)
            .where(ChatImportJob.custom_automation_id == automation_id)
            .order_by(ChatImportJob.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await session.execute(stmt)
        items = result.scalars().all()
        total = await session.scalar(
            select(func.count(ChatImportJob.id)).where(ChatImportJob.custom_automation_id == automation_id)
        )
        return ChatImportJobListResponse(
            items=[ChatImportJobResponse.model_validate(j) for j in items],
            total=total or 0,
        )


@router.post("/automations/{automation_id}/chats/import-jobs/{job_id}/retry", response_model=ChatImportJobResponse)
async def retry_import_job(
    automation_id: int,
    job_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        job = await retry_import_errors(session, job_id)
        if not job or job.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
        return ChatImportJobResponse.model_validate(job)


@router.post("/automations/{automation_id}/chats/inspect-comments", response_model=ChatInspectStatusResponse)
async def start_inspect_comments(
    automation_id: int,
    background_tasks: BackgroundTasks,
    force: bool = False,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    current = get_inspect_status(automation_id)
    if current.get("status") == "running":
        return ChatInspectStatusResponse(**current)
    mark_inspect_running(automation_id)
    await queue_tracked(background_tasks, automation_id, "inspect", run_inspect_comments, automation_id, force)
    return ChatInspectStatusResponse(status="running", total=current.get("total") or 0)


@router.get("/automations/{automation_id}/chats/inspect-status", response_model=ChatInspectStatusResponse)
async def chat_inspect_status(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    return ChatInspectStatusResponse(**get_inspect_status(automation_id))


@router.post("/automations/{automation_id}/chats/join")
async def run_join_chats(
    automation_id: int,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    await queue_tracked(background_tasks, automation_id, "join", _join_chats_background, automation_id)
    return {"status": "started"}


async def _join_chats_background(automation_id: int) -> None:
    async with async_session_maker() as session:
        await join_pending_chats(session, automation_id)


async def _run_discovery_background(automation_id: int, task_id: int) -> None:
    async with async_session_maker() as session:
        try:
            await run_discovery_task(session, task_id)
        except Exception as exc:
            logger.exception("Discovery task %s failed for automation %s: %s", task_id, automation_id, exc)


@router.post("/automations/{automation_id}/chats/discovery", response_model=ChatDiscoveryTaskResponse, status_code=status.HTTP_201_CREATED)
async def start_chat_discovery(
    automation_id: int,
    payload: ChatDiscoveryCreate,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        task = await create_discovery_task(
            session,
            automation_id=automation_id,
            query=payload.query,
            mode=payload.mode or "monitoring",
            max_chats=payload.max_chats,
            require_approval=payload.require_approval,
            relevance_threshold=payload.relevance_threshold,
        )
        task_id = task.id
    background_tasks.add_task(_run_discovery_background, automation_id, task_id)
    async with async_session_maker() as session:
        task = await session.get(ChatDiscoveryTask, task_id)
        return ChatDiscoveryTaskResponse.model_validate(task)


@router.get("/automations/{automation_id}/chats/discovery", response_model=ChatDiscoveryTaskListResponse)
async def list_chat_discovery_tasks(
    automation_id: int,
    limit: int = 50,
    offset: int = 0,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        items = await list_discovery_tasks(session, automation_id, limit=limit, offset=offset)
        total = await session.scalar(
            select(func.count(ChatDiscoveryTask.id)).where(
                ChatDiscoveryTask.custom_automation_id == automation_id
            )
        )
        return ChatDiscoveryTaskListResponse(
            items=[ChatDiscoveryTaskResponse.model_validate(i) for i in items],
            total=total or 0,
        )


@router.get("/automations/{automation_id}/jobs", response_model=UnifiedJobListResponse)
async def list_automation_jobs(
    automation_id: int,
    bucket: str = "all",
    category: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        data = await list_jobs(
            session,
            automation_id,
            bucket=bucket,
            category=category,
            search=search,
            limit=limit,
            offset=offset,
        )
        return UnifiedJobListResponse(
            items=[UnifiedJobResponse.model_validate(item) for item in data["items"]],
            total=data["total"],
        )


@router.get("/automations/{automation_id}/jobs/{job_id}", response_model=UnifiedJobResponse)
async def get_automation_job(
    automation_id: int,
    job_id: str,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        item = await get_job(session, automation_id, job_id)
        if not item:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        return UnifiedJobResponse.model_validate(item)


@router.post("/automations/{automation_id}/jobs/{job_id}/cancel", response_model=UnifiedJobResponse)
async def cancel_automation_job(
    automation_id: int,
    job_id: str,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        item = await cancel_job(session, automation_id, job_id)
        if not item:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        return UnifiedJobResponse.model_validate(item)


@router.post("/automations/{automation_id}/jobs/{job_id}/pause", response_model=UnifiedJobResponse)
async def pause_automation_job(
    automation_id: int,
    job_id: str,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        item = await pause_job(session, automation_id, job_id)
        if not item:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        return UnifiedJobResponse.model_validate(item)


@router.post("/automations/{automation_id}/jobs/{job_id}/resume", response_model=UnifiedJobResponse)
async def resume_automation_job(
    automation_id: int,
    job_id: str,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        item = await resume_job(session, automation_id, job_id)
        if not item:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        return UnifiedJobResponse.model_validate(item)


@router.patch("/automations/{automation_id}/jobs/{job_id}", response_model=UnifiedJobResponse)
async def patch_automation_job(
    automation_id: int,
    job_id: str,
    payload: UnifiedJobPatchRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        item = await update_job(
            session,
            automation_id,
            job_id,
            params=payload.params,
            title=payload.title,
        )
        if not item:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        return UnifiedJobResponse.model_validate(item)


@router.get("/automations/{automation_id}/chats/discovery/{task_id}", response_model=ChatDiscoveryTaskResponse)
async def get_chat_discovery_task(
    automation_id: int,
    task_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        task = await session.get(ChatDiscoveryTask, task_id)
        if not task or task.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Discovery task not found")
        return ChatDiscoveryTaskResponse.model_validate(task)


@router.post("/automations/{automation_id}/chats/discovery/{task_id}/approve", response_model=ChatDiscoveryActionResponse)
async def approve_discovery_task(
    automation_id: int,
    task_id: int,
    payload: ChatDiscoveryApproveRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        result = await approve_discovered_chats(
            session,
            automation_id=automation_id,
            task_id=task_id,
            indices=payload.indices,
            mode=payload.mode,
        )
        return ChatDiscoveryActionResponse(**result)


@router.post("/automations/{automation_id}/chats/discovery/{task_id}/reject", response_model=ChatDiscoveryActionResponse)
async def reject_discovery_task(
    automation_id: int,
    task_id: int,
    payload: ChatDiscoveryApproveRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        result = await reject_discovered_chats(
            session,
            automation_id=automation_id,
            task_id=task_id,
            indices=payload.indices,
        )
        return ChatDiscoveryActionResponse(created=0, rejected=result.get("rejected", 0))


@router.post("/automations/{automation_id}/chats/monitor")
async def run_chat_monitoring(
    automation_id: int,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    background_tasks.add_task(scan_chats_and_process, automation_id)
    return {"status": "started"}


@router.get("/automations/{automation_id}/leads", response_model=CustomLeadListResponse)
async def list_leads(
    automation_id: int,
    status: Optional[str] = None,
    source: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        stmt = select(CustomLead).where(CustomLead.custom_automation_id == automation_id)
        if status:
            stmt = stmt.where(CustomLead.status == status)
        if source:
            stmt = stmt.where(CustomLead.source == source)
        stmt = stmt.order_by(CustomLead.created_at.desc()).limit(limit).offset(offset)
        result = await session.execute(stmt)
        items = result.scalars().all()
        total = await session.scalar(
            select(func.count(CustomLead.id)).where(CustomLead.custom_automation_id == automation_id)
        )
        return CustomLeadListResponse(
            items=[CustomLeadResponse.model_validate(l) for l in items],
            total=total or 0,
        )


@router.get("/automations/{automation_id}/leads/{lead_id}", response_model=CustomLeadResponse)
async def get_lead(
    automation_id: int,
    lead_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        lead = await session.get(CustomLead, lead_id)
        if not lead or lead.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
        return CustomLeadResponse.model_validate(lead)


@router.get("/automations/{automation_id}/leads/{lead_id}/messages", response_model=CustomLeadMessageListResponse)
async def list_lead_messages(
    automation_id: int,
    lead_id: int,
    limit: int = 100,
    offset: int = 0,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        lead = await session.get(CustomLead, lead_id)
        if not lead or lead.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
        stmt = (
            select(CustomLeadMessage)
            .where(CustomLeadMessage.custom_lead_id == lead_id)
            .order_by(CustomLeadMessage.sent_at.asc())
            .limit(limit)
            .offset(offset)
        )
        result = await session.execute(stmt)
        items = result.scalars().all()
        total = await session.scalar(
            select(func.count(CustomLeadMessage.id)).where(CustomLeadMessage.custom_lead_id == lead_id)
        )
        return CustomLeadMessageListResponse(
            items=[CustomLeadMessageResponse.model_validate(m) for m in items],
            total=total or 0,
        )


@router.patch("/automations/{automation_id}/leads/{lead_id}/status", response_model=CustomLeadResponse)
async def update_lead_status(
    automation_id: int,
    lead_id: int,
    payload: CustomLeadStatusUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        lead = await session.get(CustomLead, lead_id)
        if not lead or lead.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
        lead.status = payload.status
        lead.status_history = (lead.status_history or []) + [{"status": payload.status, "changed_at": datetime.now(timezone.utc).isoformat()}]
        lead.updated_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(lead)
        return CustomLeadResponse.model_validate(lead)


@router.delete("/automations/{automation_id}/leads/{lead_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_lead_endpoint(
    automation_id: int,
    lead_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    from ..services.custom.lead_delete_service import delete_lead

    async with async_session_maker() as session:
        deleted = await delete_lead(session, automation_id, lead_id)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
        return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/automations/{automation_id}/leads/{lead_id}/transfer", response_model=AmocrmTransferResponse)
async def transfer_lead(
    automation_id: int,
    lead_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        lead = await session.get(CustomLead, lead_id)
        if not lead or lead.custom_automation_id != automation_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

        result = await auto_transfer_lead(session, automation_id, lead)
        if not result.get("transferred"):
            reason = result.get("reason") or "unknown"
            status_code = (
                status.HTTP_502_BAD_GATEWAY
                if reason not in {"no_manager_contact", "invalid_contact", "unsupported_contact_type", "automation_not_found"}
                else status.HTTP_400_BAD_REQUEST
            )
            raise HTTPException(status_code=status_code, detail=f"Lead transfer failed: {reason}")

        await session.refresh(lead)
        return AmocrmTransferResponse(
            lead_id=lead.id,
            status=lead.status,
            transferred_at=lead.transferred_at,
            amocrm_lead_id=lead.amocrm_lead_id,
            amocrm_contact_id=lead.amocrm_contact_id,
            reason=result.get("reason"),
        )


@router.get("/automations/{automation_id}/dmp/imports", response_model=DmpOneImportListResponse)
async def list_dmp_imports(
    automation_id: int,
    limit: int = 50,
    offset: int = 0,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        stmt = (
            select(DmpOneImport)
            .where(DmpOneImport.custom_automation_id == automation_id)
            .order_by(DmpOneImport.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await session.execute(stmt)
        items = result.scalars().all()
        total = await session.scalar(
            select(func.count(DmpOneImport.id)).where(DmpOneImport.custom_automation_id == automation_id)
        )
        return DmpOneImportListResponse(
            items=[DmpOneImportResponse.model_validate(i) for i in items],
            total=total or 0,
        )


@router.post("/automations/{automation_id}/dmp/orders", response_model=DmpOneImportResponse)
async def create_dmp_order(
    automation_id: int,
    payload: DmpOneImportCreate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            dmp_import = await create_order(
                session,
                automation_id,
                import_type=payload.import_type,
                source_url=payload.source_url,
                requested_count=payload.requested_count,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        return DmpOneImportResponse.model_validate(dmp_import)


@router.post("/automations/{automation_id}/dmp/poll")
async def run_dmp_poll(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    result = await poll_pending_imports(automation_id)
    return {"status": "done", **result}


async def _accept_dmp_webhook(automation_id: int, payload: Any, incoming_secret: str) -> DmpOneWebhookResponse:
    async with async_session_maker() as session:
        automation = await session.get(CustomAutomation, automation_id)
        if not automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        if not dmp_webhook_secret_ok(automation, incoming_secret):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid DMP webhook secret")
        result = await handle_webhook(session, automation_id, payload)
        return DmpOneWebhookResponse(
            created_leads=result.get("created_leads") or 0,
            received_count=result.get("received_count") or 0,
            purchased_count=result.get("purchased_count") or 0,
        )


@router.post("/webhooks/dmp/{automation_id}/{secret}", response_model=DmpOneWebhookResponse)
async def dmp_public_webhook_with_secret(
    automation_id: int,
    secret: str,
    request: Request,
    payload: Any = Body(default=None),
):
    return await _accept_dmp_webhook(automation_id, payload, secret or _dmp_incoming_secret(request))


@router.post("/webhooks/dmp/{automation_id}", response_model=DmpOneWebhookResponse)
async def dmp_public_webhook(
    automation_id: int,
    request: Request,
    payload: Any = Body(default=None),
):
    return await _accept_dmp_webhook(automation_id, payload, _dmp_incoming_secret(request))


@router.post("/automations/{automation_id}/dmp/webhook", response_model=DmpOneWebhookResponse)
async def dmp_webhook(
    automation_id: int,
    request: Request,
    payload: Any = Body(default=None),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        result = await handle_webhook(session, automation_id, payload)
        return DmpOneWebhookResponse(
            created_leads=result.get("created_leads") or 0,
            received_count=result.get("received_count") or 0,
            purchased_count=result.get("purchased_count") or 0,
        )


@router.post("/automations/{automation_id}/dmp/webhook-secret/rotate")
async def rotate_automation_dmp_webhook_secret(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        if not db_automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        secret = rotate_dmp_webhook_secret(db_automation)
        await session.commit()
        return {
            "dmp_webhook_secret": secret,
            "dmp_webhook_url": public_webhook_url(automation_id, secret),
        }


@router.post("/automations/{automation_id}/telegram-bot", response_model=CustomAutomationSettingsResponse)
async def save_telegram_bot(
    automation_id: int,
    payload: TelegramBotSettingsUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        if not db_automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        try:
            if payload.disconnect:
                await disconnect_telegram_bot(db_automation)
            elif (payload.bot_token or "").strip():
                await connect_telegram_bot(db_automation, payload.bot_token or "")
            if (payload.password or "").strip() and not payload.disconnect:
                set_bot_password(db_automation, payload.password or "")
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await session.commit()
        await session.refresh(db_automation)
        return await _settings_payload(session, db_automation)


@router.get("/automations/{automation_id}/integrations/routes", response_model=IntegrationRouteListResponse)
async def list_integration_webhooks(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    del automation
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        if not db_automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        return IntegrationRouteListResponse(
            items=[IntegrationRouteResponse.model_validate(item) for item in list_integration_routes(db_automation)]
        )


@router.put("/automations/{automation_id}/integrations/routes", response_model=IntegrationRouteResponse)
async def save_integration_webhook(
    automation_id: int,
    payload: IntegrationRouteUpsert,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        if not db_automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        try:
            route = upsert_integration_route(db_automation, payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await session.commit()
        return IntegrationRouteResponse.model_validate(route)


@router.delete("/automations/{automation_id}/integrations/routes/{route_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_integration_webhook(
    automation_id: int,
    route_id: str,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        if not db_automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        if not delete_integration_route(db_automation, route_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Route not found")
        await session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/webhooks/integrations/{automation_id}/{route_id}/{secret}")
async def integration_inbound_webhook(
    automation_id: int,
    route_id: str,
    secret: str,
    request: Request,
    payload: Any = Body(default=None),
):
    header_secret = (
        request.headers.get("X-Webhook-Secret")
        or request.headers.get("X-Integration-Secret")
        or ""
    ).strip()
    auth = request.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        header_secret = header_secret or auth[7:].strip()
    async with async_session_maker() as session:
        try:
            return await ingest_integration_inbound(
                session, automation_id, route_id, secret, payload, header_secret
            )
        except ValueError as exc:
            code = str(exc)
            if code == "forbidden":
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid secret") from exc
            if code == "contact_required":
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Нужен contact_value") from exc
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Route not found") from exc


@router.post("/automations/{automation_id}/google-sheets", response_model=CustomAutomationSettingsResponse)
async def save_google_sheets(
    automation_id: int,
    payload: GoogleSheetsSettingsUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        db_automation = await session.get(CustomAutomation, automation_id)
        if not db_automation:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
        if payload.spreadsheet is not None:
            db_automation.google_sheets_spreadsheet_id = parse_spreadsheet_id(payload.spreadsheet) or None
        if payload.worksheet is not None:
            name = (payload.worksheet or "").strip()
            db_automation.google_sheets_worksheet = name or None
        raw_json = (payload.service_account_json or "").strip()
        if raw_json:
            try:
                db_automation.google_sheets_credentials_enc = encrypt_service_account_json(raw_json)
            except (ValueError, TypeError) as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        db_automation.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
        await session.refresh(db_automation)
        return await _settings_payload(session, db_automation)


@router.post("/webhooks/telegram/{automation_id}/{secret}")
async def telegram_bot_public_webhook(
    automation_id: int,
    secret: str,
    request: Request,
    payload: Any = Body(default=None),
):
    header_token = (request.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
    try:
        async with async_session_maker() as session:
            automation = await session.get(CustomAutomation, automation_id)
            if not automation or not bot_webhook_secret_ok(automation, secret, header_token):
                return {"ok": True}
            await handle_bot_update(session, automation, payload if isinstance(payload, dict) else {})
    except Exception:
        logger.exception("Telegram bot webhook failed for automation %s", automation_id)
    return {"ok": True}


@router.get("/automations/{automation_id}/amocrm/connection", response_model=AmocrmConnectionResponse)
async def get_amocrm_connection(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        connection = await get_connection(session, automation_id)
        return AmocrmConnectionResponse.model_validate(serialize_connection(connection))


@router.post("/automations/{automation_id}/amocrm/credentials", response_model=AmocrmConnectionResponse)
async def save_amocrm_credentials(
    automation_id: int,
    payload: AmocrmCredentialsUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            connection = await save_credentials(
                session,
                automation_id,
                subdomain=payload.subdomain,
                client_id=payload.client_id,
                client_secret=payload.client_secret,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return AmocrmConnectionResponse.model_validate(serialize_connection(connection))


@router.post("/automations/{automation_id}/amocrm/oauth/start", response_model=AmocrmOAuthStartResponse)
async def start_amocrm_oauth(
    automation_id: int,
    payload: AmocrmOAuthStartRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        connection = await get_connection(session, automation_id)
        if not connection or not connection.client_id or not connection.client_secret_enc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Сначала сохраните client_id и client_secret",
            )
        redirect_uri = get_redirect_uri()
        if not redirect_uri:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="AMOCRM_REDIRECT_URI не задан",
            )
        return_url = safe_return_url(payload.return_url, automation_id)
        state = create_oauth_state(automation_id=automation_id, return_url=return_url)
        return AmocrmOAuthStartResponse(
            auth_url=build_oauth_authorization_url(connection.client_id, state),
            redirect_uri=redirect_uri,
        )


@router.get("/amocrm/oauth/callback")
async def amocrm_oauth_callback(
    code: str | None = None,
    state: str | None = None,
    referer: str | None = None,
    error: str | None = None,
):
    fallback = f"{(settings.BASE_URL or '').rstrip('/')}/custom"
    if error or not code or not state:
        return RedirectResponse(url=f"{fallback}?amocrm=error", status_code=302)
    try:
        data = decode_oauth_state(state)
        automation_id = int(data["automation_id"])
        return_url = safe_return_url(data.get("return_url"), automation_id)
        async with async_session_maker() as session:
            await exchange_authorization_code(
                session,
                automation_id,
                code=code,
                referer=referer,
            )
        separator = "&" if "?" in return_url else "?"
        return RedirectResponse(url=f"{return_url}{separator}amocrm=connected", status_code=302)
    except Exception:
        logger.exception("AmoCRM OAuth callback failed")
        return RedirectResponse(url=f"{fallback}?amocrm=error", status_code=302)


@router.post("/automations/{automation_id}/amocrm/connection", response_model=AmocrmConnectionResponse)
async def save_amocrm_pipeline(
    automation_id: int,
    payload: AmocrmPipelineUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            connection = await update_pipeline_config(
                session,
                automation_id,
                pipeline_id=payload.pipeline_id,
                responsible_user_id=payload.responsible_user_id,
                lead_status_id=payload.lead_status_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return AmocrmConnectionResponse.model_validate(serialize_connection(connection))


@router.delete("/automations/{automation_id}/amocrm/connection", status_code=status.HTTP_204_NO_CONTENT)
async def delete_amocrm_connection(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        await deactivate_connection(session, automation_id)
        return None


@router.post("/automations/{automation_id}/amocrm/sync")
async def run_amocrm_sync(
    automation_id: int,
    background_tasks: BackgroundTasks,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    background_tasks.add_task(run_amocrm_sync_for_automation, automation_id)
    return {"status": "started"}


@router.get("/automations/{automation_id}/skillbase", response_model=SkillbaseResponse)
async def get_automation_skillbase(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            payload = await get_skillbase(session, automation_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        return SkillbaseResponse(**payload)


@router.put("/automations/{automation_id}/skillbase", response_model=SkillbaseBriefResponse)
async def save_automation_skillbase(
    automation_id: int,
    payload: SkillbaseBriefUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            brief = await save_skillbase_brief(session, automation_id, payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        return SkillbaseBriefResponse(**brief)


@router.post("/automations/{automation_id}/skillbase/generate", response_model=SkillbaseGenerateResponse)
async def generate_automation_skillbase(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            payload = await generate_skillbase(session, automation_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        return SkillbaseGenerateResponse(**payload)


@router.post("/automations/{automation_id}/skillbase/files", response_model=SkillbaseBriefResponse)
async def upload_skillbase_file(
    automation_id: int,
    file: UploadFile = File(...),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    raw = await file.read()
    async with async_session_maker() as session:
        try:
            brief = await add_knowledge_file(session, automation_id, file.filename or "file.txt", raw)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        return SkillbaseBriefResponse(**brief)


@router.delete("/automations/{automation_id}/skillbase/files", response_model=SkillbaseBriefResponse)
async def delete_skillbase_file(
    automation_id: int,
    name: str = Query(...),
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            brief = await remove_knowledge_file(session, automation_id, name)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        return SkillbaseBriefResponse(**brief)


@router.put("/automations/{automation_id}/skillbase/neuroblog", response_model=SkillbaseActivityResponse)
async def save_skillbase_neuroblog(
    automation_id: int,
    payload: SkillbaseModuleSave,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            text = await save_neuroblog_skill(session, automation_id, payload.content)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        return SkillbaseActivityResponse(
            key="neuroblog",
            title="Нейроблог",
            where="Памятка автору постов",
            variables=[],
            storage="neuroblog",
            module_text=text,
        )


@router.post("/automations/{automation_id}/skillbase/neuroblog/revise", response_model=SkillbaseActivityResponse)
async def revise_skillbase_neuroblog(
    automation_id: int,
    payload: SkillbaseComplaint,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            text = await revise_neuroblog(session, automation_id, payload.complaint)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        return SkillbaseActivityResponse(
            key="neuroblog",
            title="Нейроблог",
            where="Памятка автору постов",
            variables=[],
            storage="neuroblog",
            module_text=text,
        )


@router.get("/automations/{automation_id}/prompts", response_model=CustomPromptListResponse)
async def list_automation_prompts(
    automation_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        items = await list_prompts(session, automation_id)
        return CustomPromptListResponse(
            items=[_prompt_response(p) for p in items],
        )


@router.get("/automations/{automation_id}/prompts/{prompt_id}", response_model=CustomPromptResponse)
async def get_automation_prompt(
    automation_id: int,
    prompt_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        prompt = await get_prompt(session, automation_id, prompt_id)
        if not prompt:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Prompt not found")
        return _prompt_response(prompt)


@router.patch("/automations/{automation_id}/prompts/{prompt_id}", response_model=CustomPromptResponse)
async def update_automation_prompt(
    automation_id: int,
    prompt_id: int,
    payload: CustomPromptUpdate,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            content = payload.content
            if payload.shilling_setup is not None or payload.shilling_reply is not None:
                content = encode_shilling_lines(
                    payload.shilling_setup or "",
                    payload.shilling_reply or "",
                )
            prompt = await update_prompt(
                session,
                automation_id,
                prompt_id,
                content=content,
                model=payload.model,
                temperature=payload.temperature,
                max_tokens=payload.max_tokens,
                is_active=payload.is_active,
            )
            return _prompt_response(prompt)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.post("/automations/{automation_id}/prompts/{prompt_id}/toggle", response_model=CustomPromptResponse)
async def toggle_automation_prompt(
    automation_id: int,
    prompt_id: int,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            prompt = await toggle_prompt(session, automation_id, prompt_id)
            return _prompt_response(prompt)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.post("/automations/{automation_id}/prompts/{prompt_id}/revise", response_model=CustomPromptResponse)
async def revise_automation_prompt(
    automation_id: int,
    prompt_id: int,
    payload: SkillbaseComplaint,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            prompt = await revise_prompt(session, automation_id, prompt_id, payload.complaint)
            return _prompt_response(prompt)
        except ValueError as exc:
            code = status.HTTP_404_NOT_FOUND if "not found" in str(exc).lower() else status.HTTP_400_BAD_REQUEST
            raise HTTPException(status_code=code, detail=str(exc))


@router.post("/automations/{automation_id}/prompts/{prompt_id}/test", response_model=CustomPromptTestResponse)
async def test_automation_prompt(
    automation_id: int,
    prompt_id: int,
    payload: CustomPromptTestRequest,
    automation: CustomAutomation = Depends(get_current_custom_automation),
):
    async with async_session_maker() as session:
        try:
            result = await test_prompt(session, automation_id, prompt_id, payload.variables)
            return CustomPromptTestResponse(**result)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
