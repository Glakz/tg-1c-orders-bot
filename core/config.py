"""Модуль конфигурации приложения на базе pydantic-settings."""

import base64
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Глобальные настройки бота, ролей, подключения к 1С и фонового воркера."""

    # Telegram Bot & Root Roles
    bot_token: str = Field(..., description="Токен Telegram-бота от @BotFather")
    owner_ids: Annotated[list[int], NoDecode] = Field(
        default_factory=list,
        description="Список Telegram ID владельцев системы (неприкасаемый доступ)",
    )
    admin_ids: Annotated[list[int], NoDecode] = Field(
        default_factory=list,
        description="Список Telegram ID технических администраторов",
    )
    manager_ids: Annotated[list[int], NoDecode] = Field(
        default_factory=list,
        description="Список начальных Telegram ID менеджеров из .env",
    )

    # 1C:Enterprise HTTP-service
    onec_base_url: str = Field(
        default="http://localhost/bot_orders/hs/bot_api",
        description="Базовый URL HTTP-сервиса 1С",
    )
    onec_user: str = Field(..., description="Имя пользователя 1С для Basic Auth")
    onec_password: str = Field(..., description="Пароль пользователя 1С")
    onec_timeout: float = Field(
        default=20.0,
        ge=1.0,
        description="Таймаут запросов к 1С в секундах",
    )

    # SQLite & Outbox Worker
    db_path: str = Field(
        default="orders_outbox.db",
        description="Путь к файлу локальной БД SQLite",
    )
    worker_poll_interval: float = Field(
        default=3.0,
        ge=0.5,
        description="Интервал опроса очереди Outbox в секундах",
    )
    max_retry_attempts: int = Field(
        default=5,
        ge=1,
        description="Максимум попыток отправки заказа в 1С до статуса error",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("owner_ids", "admin_ids", "manager_ids", mode="before")
    @classmethod
    def parse_id_list(cls, value: str | int | list[int] | None) -> list[int]:
        """Преобразует строку ID через запятую или одиночное число в список int."""
        if value is None or value == "":
            return []
        if isinstance(value, int):
            return [value]
        if isinstance(value, list):
            return [int(item) for item in value]
        if isinstance(value, str):
            return [int(part.strip()) for part in value.split(",") if part.strip()]
        raise ValueError(f"Некорректный формат списка Telegram ID: {value!r}")

    def get_onec_auth_header(self) -> str:
        """Формирует заголовок Basic Auth с принудительной кодировкой UTF-8 для кириллицы."""
        raw_credentials = f"{self.onec_user}:{self.onec_password}".encode("utf-8")
        encoded_token = base64.b64encode(raw_credentials).decode("ascii")
        return f"Basic {encoded_token}"


settings = Settings()
