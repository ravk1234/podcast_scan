from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    database_url: str
    assemblyai_api_key: str | None
    app_timezone: str
    scan_poll_seconds: float


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL", "sqlite:///./podscan.db"),
        assemblyai_api_key=os.getenv("ASSEMBLYAI_API_KEY"),
        app_timezone=os.getenv("APP_TIMEZONE", "Asia/Calcutta"),
        scan_poll_seconds=float(os.getenv("SCAN_POLL_SECONDS", "5")),
    )

