"""Pydantic-схемы и валидаторы данных для заказов и интеграции с 1С."""

import re
from typing import Literal
import phonenumbers
from pydantic import BaseModel, Field, field_validator, model_validator

CONTRACT_PATTERN = re.compile(r"^[A-Za-zА-Яа-яЁё0-9№\-/_.]+$")
CLIENT_NAME_PATTERN = re.compile(r"^[A-Za-zА-Яа-яЁё0-9\-'.\"«» ]+$")
MONEY_PATTERN = re.compile(r"^\d+(?:[.,]\d{1,2})?$")
SUPPORTED_CURRENCIES = ("BYN", "RUB", "USD", "EUR", "CNY", "GBP", "PLN", "KZT")


HOMOGLYPH_MAP = str.maketrans({
    "A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н",
    "K": "К", "M": "М", "O": "О", "P": "Р", "T": "Т",
    "X": "Х", "Y": "У", "I": "1",
})


def canonical_contract_key(contract: str) -> str:
    """Приводит номер договора к единому виду с защитой от букв-двойников (лат/кир и I/1)."""
    return contract.strip().upper().translate(HOMOGLYPH_MAP)


def validate_contract_number(raw_contract: str) -> str:
    """Проверяет номер договора: без пробелов, в верхнем регистре, без спецсимволов."""
    cleaned = raw_contract.strip().upper()
    if " " in cleaned:
        raise ValueError("В номере договора пробелы запрещены (пример: Д-105)")
    if not (2 <= len(cleaned) <= 50):
        raise ValueError("Номер договора должен содержать от 2 до 50 символов")
    if not CONTRACT_PATTERN.match(cleaned):
        raise ValueError("В номере договора допустимы только буквы, цифры и знаки №, -, /, _, .")
    return cleaned


def validate_client_name(raw_name: str) -> str:
    """Проверяет ФИО или название клиента: обязательно минимум 3 буквы, без мусора."""
    cleaned = " ".join(raw_name.strip().split())
    if not (3 <= len(cleaned) <= 150):
        raise ValueError("Имя/название клиента должно быть от 3 до 150 символов")
    if not CLIENT_NAME_PATTERN.match(cleaned) or sum(ch.isalpha() for ch in cleaned) < 3:
        raise ValueError("Укажите корректное ФИО или название клиента (минимум 3 буквы, без спецсимволов)")
    return cleaned


def parse_money_amount(raw_value: str | int | float) -> float:
    """Принимает строго неотрицательное число (без букв, пробелов и минусов)."""
    if isinstance(raw_value, (int, float)):
        amount = round(float(raw_value), 2)
    elif isinstance(raw_value, str):
        stripped = raw_value.strip()
        if not MONEY_PATTERN.match(stripped):
            raise ValueError("Введите сумму строго числом без букв и минусов (например: 1500 или 1500.50)")
        amount = round(float(stripped.replace(",", ".")), 2)
    else:
        raise ValueError("Сумма должна быть числом")

    if amount < 0:
        raise ValueError("Сумма не может быть отрицательной")
    return amount


def normalize_phone_number(raw_phone: str, default_region: str = "BY") -> str:
    """Проверяет телефон через Google libphonenumber и приводит к формату E.164."""
    stripped = raw_phone.strip()
    if not stripped:
        raise ValueError("Номер телефона не может быть пустым")

    try:
        parsed = phonenumbers.parse(stripped, default_region)
    except phonenumbers.NumberParseException as exc:
        raise ValueError("Некорректный формат номера. Пример: +375291112233") from exc

    if not phonenumbers.is_valid_number(parsed):
        raise ValueError("Указан несуществующий или неполный номер телефона")

    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


class OrderCreatePayload(BaseModel):
    """Модель полезной нагрузки для создания заказа в 1С и сохранения в SQLite."""

    request_id: str = Field(..., min_length=8, description="Уникальный UUID запроса")
    contract_number: str = Field(..., description="Номер договора")
    client_name: str = Field(..., description="ФИО или название клиента")
    client_phone: str = Field(..., description="Телефон клиента в формате E.164")
    total_amount: float = Field(..., gt=0, description="Общая сумма заказа")
    prepayment_amount: float = Field(default=0.0, ge=0, description="Сумма предоплаты")
    currency: str = Field(default="BYN", description="Код валюты заказа")
    comment: str = Field(default="", max_length=500, description="Комментарий к заказу")
    manager_tg_id: int = Field(..., description="Telegram ID менеджера")
    photo_base64: str = Field(..., min_length=10, description="Скан договора в Base64")
    photo_ext: str = Field(default="jpg", max_length=10, description="Расширение файла")

    @field_validator("contract_number", mode="before")
    @classmethod
    def check_contract(cls, value: str) -> str:
        """Проверяет формат номера договора."""
        return validate_contract_number(value or "")

    @field_validator("client_name", mode="before")
    @classmethod
    def check_client_name(cls, value: str) -> str:
        """Проверяет формат ФИО/названия клиента."""
        return validate_client_name(value or "")

    @field_validator("currency", mode="before")
    @classmethod
    def check_currency(cls, value: str | None) -> str:
        """Проверяет код валюты по белому списку."""
        code = (value or "BYN").strip().upper()
        if code not in SUPPORTED_CURRENCIES:
            raise ValueError(f"Неподдерживаемая валюта: {code}")
        return code

    @field_validator("comment", mode="before")
    @classmethod
    def strip_comment(cls, value: str | None) -> str:
        """Удаляет лишние пробелы по краям комментария."""
        return (value or "").strip()

    @field_validator("client_phone", mode="before")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        """Проверяет и нормализует номер телефона через libphonenumber."""
        return normalize_phone_number(value)

    @field_validator("total_amount", "prepayment_amount", mode="before")
    @classmethod
    def validate_amounts(cls, value: str | int | float) -> float:
        """Преобразует строковые суммы в корректный float."""
        return parse_money_amount(value)

    @model_validator(mode="after")
    def check_prepayment_not_exceeds_total(self) -> "OrderCreatePayload":
        """Проверяет, что предоплата не превышает общую сумму заказа."""
        if self.prepayment_amount > self.total_amount:
            raise ValueError("Сумма предоплаты не может быть больше общей суммы заказа")
        return self


class OneCCreateOrderResponse(BaseModel):
    """Модель ответа HTTP-сервиса 1С при создании заказа (POST /v1/orders)."""

    status: Literal["ok"]
    order_number: str
    is_duplicate: bool = False


class OneCSummaryResponse(BaseModel):
    """Модель ответа HTTP-сервиса 1С по сводке продаж (GET /v1/summary)."""

    status: Literal["ok"]
    period: Literal["today", "week", "month"]
    orders_count: int = Field(..., ge=0)
    total_sum: float = Field(..., ge=0)
    prepayment_sum: float = Field(..., ge=0)
