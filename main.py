"""Точка входа приложения: инициализация БД, запуск воркера Outbox и Telegram-бота."""

import asyncio
import logging
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand
from bot.keyboards.reply import get_main_menu_keyboard
from bot.handlers import admin, common, manager
from bot.middlewares.role_auth import RoleAuthMiddleware
from core.config import settings
from database.db import init_db
from database.repository import (
    get_owners_for_security_push,
    list_active_users,
    log_security_event,
)
from services.outbox_worker import run_outbox_worker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


async def _notify_startup_security(bot: Bot) -> None:
    """Фиксирует запуск бота в журнале аудита и уведомляет активных владельцев."""
    users = await list_active_users()
    owners_cnt = sum(1 for u in users if u["role"] == "owner")
    admins_cnt = sum(1 for u in users if u["role"] == "admin")
    managers_cnt = sum(1 for u in users if u["role"] == "manager")

    summary = (
        f"Запуск бота. Активных пользователей: "
        f"владельцев={owners_cnt}, админов={admins_cnt}, менеджеров={managers_cnt}"
    )
    await log_security_event(actor_tg_id=0, action="BOT_STARTED", details=summary)

    active_owners = await get_owners_for_security_push()
    text = (
        "ℹ️ <b>Сервис бота запущен (или перезапущен).</b>\n"
        f"• Владельцев: <b>{owners_cnt}</b>\n"
        f"• Админов: <b>{admins_cnt}</b>\n"
        f"• Менеджеров: <b>{managers_cnt}</b>"
    )
    for owner_id in active_owners:
        try:
            await bot.send_message(chat_id=owner_id, text=text, reply_markup=get_main_menu_keyboard("owner"), parse_mode="HTML")
        except TelegramAPIError as exc:
            logger.warning("Не удалось отправить стартовое уведомление владельцу %s: %s", owner_id, exc)


async def main() -> None:
    """Основная асинхронная функция запуска бота и фоновых задач."""
    await init_db()

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    # Подключаем единый Middleware авторизации по ролям и защиты от флуда
    dp.update.outer_middleware(RoleAuthMiddleware(throttle_seconds=0.4))

    # Подключаем роутеры диалогов
    dp.include_router(common.router)
    dp.include_router(manager.router)
    dp.include_router(admin.router)

    await _notify_startup_security(bot)

    worker_task = asyncio.create_task(run_outbox_worker(bot))
    logger.info("Бот запущен и готов к приёму сообщений.")

    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="🔄 Главное меню / Обновить"),
            BotCommand(command="cancel", description="❌ Отменить ввод"),
        ])
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()
        logger.info("Бот и фоновый воркер корректно остановлены.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Остановка по сигналу пользователя (Ctrl+C).")
