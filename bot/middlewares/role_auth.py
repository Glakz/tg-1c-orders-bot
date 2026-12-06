"""Middleware авторизации по ролям (owner / admin / manager) и защиты от флуда."""

import time
from typing import Any, Awaitable, Callable
from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update
from database.repository import get_user_role


class RoleAuthMiddleware(BaseMiddleware):
    """Проверяет актуальную роль пользователя в БД и ограничивает частоту запросов."""

    def __init__(self, throttle_seconds: float = 0.4) -> None:
        self.throttle_seconds = throttle_seconds
        self._last_event_time: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        user_id: int = user.id
        role = await get_user_role(user_id)

        msg = event.message if isinstance(event, Update) else None
        cb = event.callback_query if isinstance(event, Update) else None

        # 1. Отсекаем посторонних или заблокированных пользователей на самом входе
        if role is None:
            if msg is not None:
                await msg.answer(
                    "⛔ <b>Доступ ограничен.</b>\n"
                    f"Ваш Telegram ID (<code>{user_id}</code>) не зарегистрирован в системе.",
                    parse_mode="HTML",
                )
            elif cb is not None:
                await cb.answer("⛔ Доступ ограничен.", show_alert=True)
            return None

        # 2. Защита от флуда (кроме альбомов фото, у которых общий media_group_id)
        is_media_group = msg is not None and bool(msg.media_group_id)
        if not is_media_group:
            now = time.monotonic()
            last_time = self._last_event_time.get(user_id, 0.0)
            if now - last_time < self.throttle_seconds:
                if cb is not None:
                    await cb.answer()
                return None
            self._last_event_time[user_id] = now

        data["user_role"] = role
        return await handler(event, data)
