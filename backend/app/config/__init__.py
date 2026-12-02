from datetime import timedelta
from pathlib import Path
from typing import Literal
import os

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DB_PORT: int
    DB_NAME: str
    DB_USER: str
    DB_PASSWORD: str
    SECRET_KEY: str
    USER_JWT_SECRET_KEY: str = ""
    ADMIN_JWT_SECRET_KEY: str = ""
    ALGORITHM: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    # Внутренний портал отдела продаж (отдельный JWT, как у пользователей — тот же SECRET в get_auth_data).
    SALES_STAFF_TOKEN_EXPIRE_HOURS: int = 24
    # Дневная выдача контактов из общего пула (если у сотрудника daily_contacts_quota = 0).
    SALES_TRAINEE_DAILY_QUOTA: int = 30
    SALES_MOP_DAILY_QUOTA: int = 50
    # Календарный день для архива и лимитов выдачи контактов (IANA timezone).
    SALES_DAY_TIMEZONE: str = "Europe/Moscow"
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    QDRANT_API_KEY: str = ""
    # production = no /docs or /openapi.json; development enables Swagger locally.
    ENVIRONMENT: Literal["development", "staging", "production"] = "production"
    DEEPSEEK_API_KEY: str
    # Website Builder: HTML/layout generation (DeepSeek Chat recommended for creative design).
    # Note: deepseek-coder is optimized for code completion, while deepseek-chat
    # is better for creative HTML page design with Tailwind CSS.
    WEBSITE_GENERATION_MODEL: str = "deepseek-chat"
    # Website Builder: editing existing HTML (DeepSeek Coder is usually better at precise diffs).
    # If empty, backend falls back to WEBSITE_GENERATION_MODEL.
    WEBSITE_EDIT_MODEL: str = "deepseek-coder"
    # Fallback STT when local faster-whisper is disabled or returns empty (optional).
    OPENAI_API_KEY: str = ""
    # Speech-to-text: faster_whisper (local), openai (API), auto = try local then API.
    VOICE_STT_BACKEND: Literal["auto", "faster_whisper", "openai"] = "auto"
    FASTER_WHISPER_MODEL: str = "base"
    FASTER_WHISPER_DEVICE: str = "cpu"
    FASTER_WHISPER_COMPUTE_TYPE: str = "int8"
    # Empty = auto-detect language; e.g. "ru" for Russian-only short voice notes.
    FASTER_WHISPER_LANGUAGE: str = ""
    # Silero VAD often strips short/quiet mobile webm clips; preview disables VAD separately.
    FASTER_WHISPER_VAD_FILTER: bool = True
    # STT resource limits (abuse + DoS guardrails).
    VOICE_MAX_BYTES: int = 10 * 1024 * 1024
    VOICE_TRANSCRIPTION_TIMEOUT_SECONDS: float = 120.0
    KLING_API_KEY: str = ""
    KLING_API_BASE_URL: str = "https://api.klingai.com"
    KLING_TIMEOUT_SECONDS: float = 30.0
    KLING_MAX_RETRIES: int = 3
    YOUTUBE_OAUTH_CLIENT_ID: str = ""
    YOUTUBE_OAUTH_CLIENT_SECRET: str = ""
    YOUTUBE_OAUTH_REDIRECT_URI: str = ""
    YOUTUBE_OAUTH_SCOPES: str = "https://www.googleapis.com/auth/youtube.upload"
    YOUTUBE_TIMEOUT_SECONDS: float = 45.0
    YOUTUBE_MAX_RETRIES: int = 3
    CONTENT_FACTORY_ENABLED: bool = False
    CONTENT_FACTORY_POLL_INTERVAL_SECONDS: int = 20
    CONTENT_FACTORY_RENDER_POLL_INTERVAL_SECONDS: int = 6
    CONTENT_FACTORY_RENDER_MAX_POLLS: int = 60

    ARTICLE_PUBLISHER_ENABLED: bool = False
    ARTICLE_PUBLISHER_POLL_INTERVAL_SECONDS: int = 300
    ARTICLE_PUBLISHER_IMAGES_DIR: str = ""

    AI_MOP_ENABLED: bool = False
    AI_MOP_POLL_INTERVAL_SECONDS: int = 30
    AI_MOP_MAX_PROVISIONED_BACKLOG: int = 10
    # Домен для автогенерации login-email лидам без почты в базе (translit@domain).
    AI_MOP_ACCOUNT_EMAIL_DOMAIN: str = "rsd-ai.ru"
    # Стоимость LLM (юани / 1M токенов) для учёта расхода на лида; курс для дашборда.
    AI_MOP_LLM_INPUT_CNY_PER_MTOK: float = 1.0
    AI_MOP_LLM_OUTPUT_CNY_PER_MTOK: float = 2.0
    AI_MOP_LLM_CACHE_HIT_CNY_PER_MTOK: float = 0.02
    AI_MOP_LLM_CODER_INPUT_CNY_PER_MTOK: float = 1.0
    AI_MOP_LLM_CODER_OUTPUT_CNY_PER_MTOK: float = 2.0
    AI_MOP_CNY_TO_RUB_RATE: float = 12.0

    QDRANT_URL: str
    DB_HOST: str
    INTERNAL_API_KEY: str = ""
    INTERNAL_REQUEST_SIGNING_SECRET: str = ""
    INTERNAL_REQUEST_SIGNATURE_TTL_SECONDS: int = 300
    ALLOW_INSECURE_INTERNAL_API: bool = False
    CORS_ALLOWED_ORIGINS: str = ""
    # Public base URL (domain) used by Telegram webhooks.
    # Bot container uses this as well to reach `/webhook/{bot_id}`.
    BASE_URL: str | None = None
    ADMIN_WEB_LOGIN: str = ""
    ADMIN_WEB_PASSWORD_HASH: str = ""

    # /custom subsystem credentials and JWT secrets
    CUSTOM_ADMIN_LOGIN: str = ""
    CUSTOM_ADMIN_PASSWORD_HASH: str = ""
    CUSTOM_ADMIN_JWT_SECRET_KEY: str = ""
    CUSTOM_AUTOMATION_JWT_SECRET_KEY: str = ""

    # Local media storage (uploaded sessions, avatars, etc.).
    MEDIA_ROOT: str = "media"

    # DMP.one integration (optional).
    DMP_ONE_API_BASE_URL: str = ""
    DMP_ONE_API_KEY: str = ""
    DMP_ONE_WEBHOOK_SECRET: str = ""
    DMP_ONE_TIMEOUT_SECONDS: float = 30.0
    DMP_ONE_POLL_INTERVAL_SECONDS: int = 300
    DMP_ONE_OUTREACH_ENABLED: bool = True

    # AmoCRM integration (optional).
    AMOCRM_CLIENT_ID: str = ""
    AMOCRM_CLIENT_SECRET: str = ""
    AMOCRM_REDIRECT_URI: str = ""

    # /custom automation scheduler intervals (seconds).
    CUSTOM_SCHEDULER_REFRESH_INTERVAL_SECONDS: int = 60
    CUSTOM_MONITOR_INTERVAL_SECONDS: int = 60
    CUSTOM_MONITOR_LLM_REQUESTS_PER_DAY: int = 200
    CUSTOM_JOIN_INTERVAL_SECONDS: int = 120
    CUSTOM_DISCOVERY_INTERVAL_SECONDS: int = 30
    CUSTOM_NEUROCOMMENTING_INTERVAL_SECONDS: int = 150
    CUSTOM_SHILLING_INTERVAL_SECONDS: int = 180
    CUSTOM_DISCUSSION_INTERVAL_SECONDS: int = 240
    CUSTOM_MASSLOOKING_INTERVAL_SECONDS: int = 300
    CUSTOM_MASSPRIMING_INTERVAL_SECONDS: int = 300
    CUSTOM_CHAT_BROADCAST_INTERVAL_SECONDS: int = 180
    CUSTOM_DM_BROADCAST_INTERVAL_SECONDS: int = 180
    CUSTOM_LEAD_WARMUP_INTERVAL_SECONDS: int = 90
    CUSTOM_INBOUND_DM_INTERVAL_SECONDS: int = 75
    CUSTOM_ACCOUNT_WARMUP_INTERVAL_SECONDS: int = 900
    CUSTOM_PEER_DIALOG_INTERVAL_SECONDS: int = 900
    CUSTOM_IDLE_BROWSE_INTERVAL_SECONDS: int = 600
    CUSTOM_ACCOUNT_SESSION_INTERVAL_SECONDS: int = 20
    CUSTOM_MOD_PROBE_INTERVAL_SECONDS: int = 900
    CUSTOM_CHAT_ROTATION_INTERVAL_SECONDS: int = 2400
    CUSTOM_SESSION_HYGIENE_INTERVAL_SECONDS: int = 3600
    CUSTOM_INTERCEPT_REAUTH_INTERVAL_SECONDS: int = 300
    CUSTOM_TEST_WATCH_INTERVAL_SECONDS: int = 15
    CUSTOM_AMOCRM_SYNC_INTERVAL_SECONDS: int = 600
    CUSTOM_BAN_ALERT_THRESHOLD: float = 0.3
    CUSTOM_MONITOR_SCAN_BATCH: int = 40
    CUSTOM_ACTION_SCAN_BATCH: int = 20

    @field_validator("ADMIN_WEB_PASSWORD_HASH", "CUSTOM_ADMIN_PASSWORD_HASH", mode="before")
    @classmethod
    def unescape_compose_dollars_in_admin_hash(cls, v: object) -> object:
        # Docker Compose interpolates `$name` in env values; bcrypt hashes look like `$2b$12$...`.
        # Store `$$` for a literal `$` in `.env`, then collapse here (also works when Compose
        # already collapsed `$$` → `$` before injecting into the container).
        if isinstance(v, str) and "$$" in v:
            return v.replace("$$", "$")
        return v

    YOOKASSA_SHOP_ID: str = ""
    YOOKASSA_SECRET_KEY: str = ""
    YOOKASSA_RETURN_URL: str | None = None
    # Recurring payments in YooKassa merchant settings must be enabled when true.
    YOOKASSA_AUTOPAY_ENABLED: bool = False
    MASTER_BOT_TOKEN: str = ""
    # Шаблон наименования услуги в чеке «Мой налог» ({org_name}, {contact_id}).
    SALES_INVOICE_SERVICE_NAME_TEMPLATE: str = "Услуги RSD для {org_name}"
    SALES_INVOICE_DEFAULT_AMOUNT_RUB: str = "10000.00"
    # Интеграция «Мой налог» (самозанятый), lknpd.nalog.ru.
    # Вариант A: MOY_NALOG_REFRESH_TOKEN (+ MOY_NALOG_INN) — без пароля в .env.
    # Вариант B: MOY_NALOG_INN + MOY_NALOG_PASSWORD (первый вход; дальше — session file).
    MOY_NALOG_INN: str = ""
    MOY_NALOG_PASSWORD: str = ""
    MOY_NALOG_REFRESH_TOKEN: str = ""
    MOY_NALOG_ACCESS_TOKEN: str = ""
    MOY_NALOG_SESSION_FILE: str = "data/moy_nalog_session.json"
    GOOGLE_OAUTH_CLIENT_ID: str = ""
    GOOGLE_OAUTH_ALLOWED_HD: str = ""
    MAILOPOST_API_URL: str = "https://api.mailopost.ru/v1"
    MAILOPOST_API_TOKEN: str = ""
    MAILOPOST_FROM_EMAIL: str = ""
    MAILOPOST_FROM_NAME: str = ""
    MAILOPOST_SEND_TIMEOUT_SECONDS: float = 10.0
    # Случайная пауза между письмами в админских рассылках (подтверждённые, точечные группы), сек.
    MAILOPOST_BROADCAST_INTERVAL_MIN_SECONDS: int = 300
    MAILOPOST_BROADCAST_INTERVAL_MAX_SECONDS: int = 600
    # Случайная пауза между onboarding-напоминаниями, сек.
    MAILOPOST_REMINDER_BATCH_INTERVAL_MIN_SECONDS: int = 300
    MAILOPOST_REMINDER_BATCH_INTERVAL_MAX_SECONDS: int = 600
    WHATSAPP_USERBOT_BRIDGE_URL: str = ""
    WHATSAPP_USERBOT_BRIDGE_API_KEY: str = ""
    WHATSAPP_USERBOT_BRIDGE_TIMEOUT_SECONDS: float = 60.0
    USERBOT_POLL_INTERVAL_SECONDS: int = 30
    MAX_BOT_POLL_INTERVAL_SECONDS: int = 15
    MAX_BOT_UPDATES_TIMEOUT_SECONDS: int = 30
    MAX_BOT_RECONNECT_DELAY_SECONDS: int = 5
    MAX_USERBOT_POLL_INTERVAL_SECONDS: int = 30
    MAX_USERBOT_RECONNECT_DELAY_SECONDS: int = 5
    WHATSAPP_USERBOT_POLL_INTERVAL_SECONDS: int = 5
    WHATSAPP_USERBOT_RECONNECT_DELAY_SECONDS: int = 5
    WA_USERBOT_SESSION_SECRET: str = ""
    # Опционально: своя пара с my.telegram.org для всех userbot (иначе opentele official API).
    TELEGRAM_USERBOT_API_ID: int = 0
    TELEGRAM_USERBOT_API_HASH: str = ""
    TELEPHONY_ENABLED: bool = False
    TELEPHONY_INTERNAL_API_KEY: str = ""
    TELEPHONY_MAX_TURN_SECONDS: int = 30
    TELEPHONY_MAX_CALL_MINUTES: int = 15
    TELEPHONY_MAX_TURNS: int = 15
    TELEPHONY_TTS_PROVIDER: Literal["voximplant", "yandex", "openai"] = "voximplant"
    YANDEX_SPEECHKIT_API_KEY: str = ""
    # Опционально: каталог Yandex Cloud (x-folder-id) для учёта в консоли.
    YANDEX_SPEECHKIT_FOLDER_ID: str = ""
    TELEPHONY_TTS_TIMEOUT_SECONDS: float = 10.0
    TELEPHONY_WEBHOOK_BASE_URL: str = ""
    TELEPHONY_WEBHOOK_SIGNATURE_TTL_SECONDS: int = 300
    TELEPHONY_WEBHOOK_RATE_LIMIT_PER_CONNECTION: int = 120
    TELEPHONY_WEBHOOK_RATE_LIMIT_PER_IP: int = 240
    TELEPHONY_WEBHOOK_RATE_WINDOW_SECONDS: int = 60
    TELEPHONY_TURNS_RETENTION_DAYS: int = 90
    # Test profile: give LLM/TTS more room (not production E2E tuning).
    TELEPHONY_LLM_TIMEOUT_SECONDS: float = 8.0
    TELEPHONY_LLM_RETRY_TIMEOUT_SECONDS: float = 5.0
    TELEPHONY_PREVIEW_LLM_TIMEOUT_SECONDS: float = 8.0
    TELEPHONY_TURN_LATENCY_ALERT_P95_MS: int = 3000
    TELEPHONY_E2R_ALERT_P90_MS: int = 3000
    # Stage 5: latency / streaming pipeline
    TELEPHONY_STREAMING_ENABLED: bool = True
    TELEPHONY_SYNTAGMA_MIN_CHARS: int = 12
    TELEPHONY_LLM_MODE: Literal["chat", "groq", "xai", "openrouter"] = "openrouter"
    TELEPHONY_LLM_DEEPSEEK_MODEL: str = "deepseek-v4-flash"
    TELEPHONY_GROQ_MODEL: str = "llama-3.3-70b-versatile"
    TELEPHONY_XAI_MODEL: str = "grok-2-latest"
    TELEPHONY_OPENROUTER_MODEL: str = "meta-llama/llama-3.3-70b-instruct"
    TELEPHONY_RAG_MIN_SCORE: float = 0.55
    GROQ_API_KEY: str = ""
    XAI_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""
    TELEPHONY_STREAM_TTS_PROVIDER: Literal["yandex", "elevenlabs", "voximplant", "openai"] = "yandex"
    # Default voice ID for telephony TTS - locked to ElevenLabs Mila (AB9XsbSA4eLG12t2myjN)
    TELEPHONY_VOICE_ID: str = "AB9XsbSA4eLG12t2myjN"
    ELEVENLABS_API_KEY: str = ""
    TELEPHONY_CRM_FILLER_THRESHOLD_MS: int = 1500
    TELEPHONY_DEDICATED_POOL_ENABLED: bool = True
    TELEPHONY_DEDICATED_POOL_SIZE: int = 8
    TELEPHONY_WORKER_PORT: int = 8001
    # Stage 6: human-like dialogue
    TELEPHONY_BARGE_IN_ENABLED: bool = True
    TELEPHONY_SSML_ENABLED: bool = True
    REDIS_URL: str = ""
    # Stage 4: stateful dialog orchestrator + Redis hot session
    TELEPHONY_REDIS_SESSION_TTL_SEC: int = 7200
    TELEPHONY_DIALOG_MAX_TURNS: int = 16
    TELEPHONY_ORCHESTRATOR_ENABLED: bool = True
    VOXIMPLANT_API_BASE_URL: str = "https://api.voximplant.com/platform_api"
    TELEPHONY_VOXIMPLANT_API_TIMEOUT_SECONDS: float = 15.0
    # Platform pool: один DID Voximplant для всех агентов + DTMF-добавочный на агента.
    TELEPHONY_SHARED_POOL_E164: str = ""
    TELEPHONY_VOXIMPLANT_ACCOUNT_ID: str = ""
    TELEPHONY_VOXIMPLANT_API_KEY: str = ""
    TELEPHONY_VOXIMPLANT_APPLICATION_ID: str = ""
    TELEPHONY_VOXIMPLANT_RULE_ID: str = ""
    TELEPHONY_OPERATOR_TRANSFER_E164: str = ""
    TELEPHONY_BRIDGE_API_KEY: str = ""
    CRM_CREDENTIALS_ENCRYPTION_KEY: str = ""
    CRM_CREDENTIALS_ENCRYPTION_KEY_PREVIOUS: str = ""
    BOOKING_PAYMENT_ENCRYPTION_KEY: str = ""
    EMBEDDING_THREADS: int = 1
    EMBEDDING_BATCH_SIZE: int = 16
    EMBEDDING_PARALLEL: int = 1
    EMBEDDING_MAX_CONCURRENT_DOCUMENTS: int = 1
    EMBEDDING_PROFILE_KEY: str = "bge_m3_v1"
    EMBEDDING_SCHEMA_VERSION: int = 1
    EMBEDDING_CHUNK_SIZE: int = 1000
    EMBEDDING_CHUNK_OVERLAP: int = 100
    # If set, load the SentenceTransformer from this directory (no Hub download). For air-gapped / offline deploys.
    EMBEDDING_LOCAL_MODEL_PATH: str = ""

    model_config = SettingsConfigDict(
        # Keep parity with previous location of `app/config.py` which loaded repo-root `.env`.
        env_file=Path(__file__).resolve().parents[3] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()

if not os.path.exists("/.dockerenv"):
    settings.DB_HOST = "localhost"
    settings.QDRANT_URL = "http://localhost:6333"


def get_db_url():
    return (
        f"postgresql+asyncpg://{settings.DB_USER}:{settings.DB_PASSWORD}@"
        f"{settings.DB_HOST}:{settings.DB_PORT}/{settings.DB_NAME}"
    )


def get_auth_data(token_kind: Literal["user", "admin", "sales_staff", "custom_admin", "custom_automation"] = "user"):
    if token_kind == "admin":
        secret_key = settings.ADMIN_JWT_SECRET_KEY.strip()
        if not secret_key:
            raise RuntimeError("ADMIN_JWT_SECRET_KEY is not configured")
    elif token_kind == "custom_admin":
        secret_key = settings.CUSTOM_ADMIN_JWT_SECRET_KEY.strip() or settings.ADMIN_JWT_SECRET_KEY.strip()
        if not secret_key:
            raise RuntimeError("CUSTOM_ADMIN_JWT_SECRET_KEY or ADMIN_JWT_SECRET_KEY is not configured")
    elif token_kind == "custom_automation":
        secret_key = settings.CUSTOM_AUTOMATION_JWT_SECRET_KEY.strip() or settings.USER_JWT_SECRET_KEY.strip()
        if not secret_key:
            raise RuntimeError("CUSTOM_AUTOMATION_JWT_SECRET_KEY or USER_JWT_SECRET_KEY is not configured")
    else:
        secret_key = settings.USER_JWT_SECRET_KEY.strip()
        if not secret_key:
            raise RuntimeError("USER_JWT_SECRET_KEY is not configured")

    return {"secret_key": secret_key, "algorithm": settings.ALGORITHM}


def sales_staff_token_expire_delta() -> timedelta:
    hours = max(1, int(settings.SALES_STAFF_TOKEN_EXPIRE_HOURS))
    return timedelta(hours=hours)
