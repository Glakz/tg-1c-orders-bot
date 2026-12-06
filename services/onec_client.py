"""Асинхронный HTTP-клиент для интеграции с HTTP-сервисом 1С:Предприятие 8.3 (BotAPI)."""

from typing import Any
import httpx
from core.config import settings
from core.schemas import OneCCreateOrderResponse, OneCSummaryResponse


class OneCClientError(Exception):
    """Исключение при сетевой ошибке, таймауте или некорректном ответе 1С."""


class OneCClient:
    """Клиент взаимодействия с HTTP-сервисом 1С BotAPI."""

    def __init__(self) -> None:
        self.base_url = settings.onec_base_url.rstrip("/")
        self.headers = {
            "Authorization": settings.get_onec_auth_header(),
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
        }
        self.timeout = httpx.Timeout(
            connect=5.0,
            read=settings.onec_timeout,
            write=settings.onec_timeout,
            pool=5.0,
        )

    async def create_order(self, order_data: dict[str, Any]) -> OneCCreateOrderResponse:
        """Отправляет данные заказа и скан договора в 1С (POST /v1/orders)."""
        url = f"{self.base_url}/v1/orders"
        currency = str(order_data.get("currency") or "BYN").upper()
        raw_comment = str(order_data.get("comment") or "").strip()
        if currency != "BYN":
            final_comment = f"[Валюта: {currency}] {raw_comment}".strip()
        else:
            final_comment = raw_comment

        payload = {
            "request_id": order_data["request_id"],
            "contract_number": order_data["contract_number"],
            "client_name": order_data["client_name"],
            "client_phone": order_data["client_phone"],
            "total_amount": order_data["total_amount"],
            "prepayment_amount": order_data["prepayment_amount"],
            "comment": final_comment,
            "manager_tg_id": order_data["manager_tg_id"],
            "photo_base64": order_data["photo_base64"],
            "photo_ext": order_data.get("photo_ext", "jpg"),
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(url, json=payload, headers=self.headers)
        except httpx.RequestError as exc:
            raise OneCClientError(f"Сетевая ошибка при обращении к 1С: {exc}") from exc

        if response.status_code not in (200, 201):
            raise OneCClientError(
                f"1С вернула статус {response.status_code}: {response.text[:300]}"
            )

        try:
            data = response.json()
            return OneCCreateOrderResponse.model_validate(data)
        except Exception as exc:
            raise OneCClientError(
                f"Некорректный JSON-ответ от 1С: {exc} | Тело: {response.text[:200]}"
            ) from exc

    async def get_summary(self, period: str) -> OneCSummaryResponse:
        """Запрашивает сводку продаж из 1С за период today, week или month."""
        if period not in ("today", "week", "month"):
            raise ValueError(f"Недопустимый период: {period!r}")

        url = f"{self.base_url}/v1/summary"
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.get(
                    url,
                    params={"period": period},
                    headers=self.headers,
                )
        except httpx.RequestError as exc:
            raise OneCClientError(f"Сетевая ошибка при запросе сводки 1С: {exc}") from exc

        if response.status_code != 200:
            raise OneCClientError(
                f"1С вернула статус {response.status_code}: {response.text[:300]}"
            )

        try:
            data = response.json()
            return OneCSummaryResponse.model_validate(data)
        except Exception as exc:
            raise OneCClientError(
                f"Некорректный JSON сводки от 1С: {exc} | Тело: {response.text[:200]}"
            ) from exc

    async def check_health(self) -> tuple[bool, str]:
        """Проверяет доступность HTTP-сервиса 1С для команды /health."""
        url = f"{self.base_url}/v1/summary"
        health_timeout = httpx.Timeout(connect=3.0, read=5.0, write=5.0, pool=3.0)
        try:
            async with httpx.AsyncClient(timeout=health_timeout) as client:
                response = await client.get(
                    url,
                    params={"period": "today"},
                    headers=self.headers,
                )
            if response.status_code == 200:
                return True, "HTTP 200 OK (сервис 1С отвечает)"
            return False, f"HTTP {response.status_code}: {response.text[:120]}"
        except httpx.RequestError as exc:
            return False, f"Нет связи с 1С ({type(exc).__name__})"


onec_client = OneCClient()
