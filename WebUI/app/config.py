"""Application configuration."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")

    port: int = 8080
    host: str = "0.0.0.0"
    log_level: str = "INFO"
    cors_origins: list[str] = []
    auto_connect_port: str | None = None
    # MQTT broker URL of the Zigbee2MQTT instance (zboss NCP on ESP32-C6).
    z2m_mqtt_server: str = "mqtt://127.0.0.1:1883"
    # Default transition time (seconds) for color/color_temp/level commands.
    # Overridable at runtime via Settings UI (SystemSetting transition_seconds).
    transition_seconds: float = 0.5
    # Z2M availability "active" (mains-powered) devices timeout in minutes:
    # a device unseen for this long gets pinged; a failed ping marks it
    # offline. Lower = faster offline detection (old serial hub: ~1 min).
    # Overridable via Settings UI (SystemSetting availability_timeout_min).
    availability_timeout_min: int = 1
    admin_password: str | None = None
    # Directory with installed custom widget packages (relative to the app cwd).
    widgets_dir: str = "custom_widgets"
    # File holding the Fernet key that encrypts API key values at rest.
    # Generated on first use; keep it off-version-control and out of backups
    # that travel with the database.
    secret_key_file: str = "secret.key"


@lru_cache
def get_settings() -> Settings:
    return Settings()
