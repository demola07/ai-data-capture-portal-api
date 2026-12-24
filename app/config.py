import os
from functools import cached_property

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Settings come from the environment (or .env locally). On the server they
    are loaded from AWS SSM Parameter Store into the container's environment.
    """

    # ENV_FILE=/dev/null in compose.dev.yml keeps local runs from reading the real .env
    model_config = SettingsConfigDict(env_file=os.getenv("ENV_FILE", ".env"), extra="ignore")

    ENVIRONMENT: str = "development"  # development | staging | production
    # New records default to this YMR year; bump each December (or mark it in the editions table)
    CURRENT_EDITION: int = 2026

    # --- Database -------------------------------------------------------
    # Preferred: one URL, e.g. postgresql://user:pass@host/db?sslmode=require
    DATABASE_URL: str = ""
    # Legacy split settings (still read so existing .env files keep working)
    database_hostname: str = ""
    database_port: str = "5432"
    database_password: str = ""
    database_name: str = ""
    database_username: str = ""

    # --- Auth -----------------------------------------------------------
    secret_key: str
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 720
    SETUP_LINK_TTL_HOURS: int = 72  # invites
    RESET_LINK_TTL_HOURS: int = 2  # forgot password
    PUBLIC_SITE_URL: str = "https://www.ymrcounselling.com"

    # Comma-separated list of origins allowed to call the API from a browser
    CORS_ORIGINS: str = "http://localhost:8080,http://localhost:5174,https://www.ymrcounselling.com,https://ymrcounselling.com"
    # Optional regex for preview deployments, e.g. ^https://ymr-counselling-.*\.vercel\.app$
    CORS_ORIGIN_REGEX: str = ""

    # --- AWS (form images) ----------------------------------------------
    AWS_ACCESS_KEY: str = ""
    AWS_SECRET_KEY: str = ""
    AWS_REGION: str = "us-east-1"
    S3_BUCKET: str = ""

    # --- AI extraction --------------------------------------------------
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    GOOGLE_API_KEY: str = ""
    AI_MODEL_PROVIDER: str = "anthropic"  # anthropic (Claude); openai and gemini are kept as fallbacks
    # Claude model for the card reader until a super admin picks one in Settings
    ANTHROPIC_MODEL: str = "claude-opus-5-6"
    # Claude model for the portal's data assistant (Ask the data)
    ASSISTANT_MODEL: str = "claude-opus-5-6"
    # Card reads in flight at once, per API worker process (across everyone's uploads)
    CAPTURE_CONCURRENCY: int = 24

    # --- Termii: transactional email + SMS --------------------------------
    # Base URL: each Termii account has its own, shown on the dashboard.
    TERMII_BASE_URL: str = "https://v3.api.termii.com"
    TERMII_API_KEY: str = ""
    TERMII_SENDER_ID: str = "YMRFollowUp"  # approved SMS sender ID
    TERMII_SMS_CHANNEL: str = "generic"  # "dnd" once Termii activates the DND route
    TERMII_EMAIL_CONFIG_ID: str = ""  # Termii dashboard: email configuration (sender)
    TERMII_TEMPLATE_PASSWORD_RESET: str = ""  # template ids from the Termii dashboard
    TERMII_TEMPLATE_APPROVAL: str = ""
    TERMII_TEMPLATE_APPLICATION_RECEIVED: str = ""
    TERMII_TEMPLATE_WELCOME_BACK: str = ""
    TERMII_TEMPLATE_MESSAGE: str = ""  # the one general template for messages sent from the portal
    # Shown in the footer of every message email; change here, no new template approval needed
    MESSAGE_CONTACT_PHONES: str = "+234 816 249 5328 or +234 705 165 3148"
    MESSAGE_CONTACT_EMAIL: str = "ymrcounsellingfollowup@gmail.com"

    # --- Older notification code (not mounted; kept so it still imports) --
    EMAIL_PROVIDER: str = "termii"
    DEFAULT_FROM_EMAIL: str = ""
    TELEGRAM_LINK: str = ""
    SMS_PROVIDER: str = "termii"
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_PHONE_NUMBER: str = ""
    WHATSAPP_PROVIDER: str = "termii"

    @property
    def BUCKET_NAME(self) -> str:
        return self.S3_BUCKET

    @cached_property
    def database_url(self) -> str:
        if self.DATABASE_URL:
            url = self.DATABASE_URL
        else:
            host = self.database_hostname
            port = f":{self.database_port}" if self.database_port and ":" not in host else ""
            url = f"postgresql://{self.database_username}:{self.database_password}@{host}{port}/{self.database_name}"
            # The legacy settings always pointed at Neon, which requires TLS
            if "neon.tech" in host:
                url += "?sslmode=require"
        # Fail without echoing the value: parse errors from the driver print the whole URL, password included
        from .utils.safe_url import checked_database_url

        return checked_database_url(url)

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"


settings = Settings()
