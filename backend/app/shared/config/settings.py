from functools import lru_cache
from typing import Literal

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="EVENTCOMMERCE_",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "EventCommerce Backend"
    app_version: str = "0.1.0"
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    reload: bool = False

    postgres_user: str = Field(default="postgres", alias="EVENTCOMMERCE_POSTGRES_USER")
    postgres_password: str = Field(
        default="postgres", alias="EVENTCOMMERCE_POSTGRES_PASSWORD"
    )
    postgres_db: str = Field(default="eventcommerce", alias="EVENTCOMMERCE_POSTGRES_DB")
    postgres_host: str = Field(default="localhost", alias="EVENTCOMMERCE_POSTGRES_HOST")
    postgres_port: str = Field(default="5432", alias="EVENTCOMMERCE_POSTGRES_PORT")

    rabbitmq_user: str = Field(default="guest", alias="EVENTCOMMERCE_RABBITMQ_USER")
    rabbitmq_password: str = Field(
        default="guest", alias="EVENTCOMMERCE_RABBITMQ_PASSWORD"
    )
    rabbitmq_host: str = Field(default="localhost", alias="EVENTCOMMERCE_RABBITMQ_HOST")
    rabbitmq_port: str = Field(default="5672", alias="EVENTCOMMERCE_RABBITMQ_PORT")
    rabbitmq_vhost: str = Field(default="/", alias="EVENTCOMMERCE_RABBITMQ_VHOST")

    rabbitmq_outbox_poll_interval: float = Field(
        default=1.0, alias="EVENTCOMMERCE_RABBITMQ_OUTBOX_POLL_INTERVAL"
    )
    rabbitmq_outbox_batch_size: int = Field(
        default=100, alias="EVENTCOMMERCE_RABBITMQ_OUTBOX_BATCH_SIZE"
    )
    rabbitmq_outbox_max_attempts: int = Field(
        default=10, alias="EVENTCOMMERCE_RABBITMQ_OUTBOX_MAX_ATTEMPTS"
    )
    rabbitmq_consumer_max_attempts: int = Field(
        default=5, alias="EVENTCOMMERCE_RABBITMQ_CONSUMER_MAX_ATTEMPTS"
    )
    rabbitmq_dead_letter_exchange: str = Field(
        default="order.events.dlx", alias="EVENTCOMMERCE_RABBITMQ_DEAD_LETTER_EXCHANGE"
    )

    payment_provider: Literal["simulated", "sandbox"] = Field(
        default="simulated", alias="EVENTCOMMERCE_PAYMENT_PROVIDER"
    )
    payment_gateway_url: str = Field(
        default="", alias="EVENTCOMMERCE_PAYMENT_GATEWAY_URL"
    )
    payment_gateway_timeout_seconds: float = Field(
        default=5.0, alias="EVENTCOMMERCE_PAYMENT_GATEWAY_TIMEOUT_SECONDS"
    )

    jwt_secret: str = Field(default="", alias="EVENTCOMMERCE_JWT_SECRET")
    jwt_issuer: str = Field(default="", alias="EVENTCOMMERCE_JWT_ISSUER")
    jwt_audience: str = Field(default="", alias="EVENTCOMMERCE_JWT_AUDIENCE")
    jwt_expires_minutes: int = Field(
        default=30, alias="EVENTCOMMERCE_JWT_EXPIRES_MINUTES"
    )
    refresh_token_expires_days: int = Field(
        default=14, alias="EVENTCOMMERCE_REFRESH_TOKEN_EXPIRES_DAYS"
    )

    login_rate_limit_attempts: int = Field(
        default=10, alias="EVENTCOMMERCE_LOGIN_RATE_LIMIT_ATTEMPTS"
    )
    login_rate_limit_host_attempts: int = Field(
        default=60, alias="EVENTCOMMERCE_LOGIN_RATE_LIMIT_HOST_ATTEMPTS"
    )
    login_rate_limit_window_seconds: float = Field(
        default=60.0, alias="EVENTCOMMERCE_LOGIN_RATE_LIMIT_WINDOW_SECONDS"
    )
    register_rate_limit_attempts: int = Field(
        default=20, alias="EVENTCOMMERCE_REGISTER_RATE_LIMIT_ATTEMPTS"
    )
    register_rate_limit_window_seconds: float = Field(
        default=60.0, alias="EVENTCOMMERCE_REGISTER_RATE_LIMIT_WINDOW_SECONDS"
    )

    @computed_field
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @computed_field
    def test_database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}_test"
        )

    @computed_field
    def rabbitmq_url(self) -> str:
        return (
            f"amqp://{self.rabbitmq_user}:{self.rabbitmq_password}"
            f"@{self.rabbitmq_host}:{self.rabbitmq_port}{self.rabbitmq_vhost}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
