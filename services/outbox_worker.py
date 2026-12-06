"""Фоновый воркер очереди Transactional Outbox для гарантированной доставки заказов в 1С."""

import asyncio
import html
import logging
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from core.config import settings
from database.repository import (
    get_pending_orders,
    mark_order_sent,
    record_order_failure,
)
from services.onec_client import OneCClientError, onec_client

logger = logging.getLogger(__name__)


async def _safe_send_message(bot: Bot, chat_id: int, text: str) -> None:
    """Отправляет уведомление в Telegram, изолируя сетевые сбои и блокировки бота."""
    try:
        await bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML")
    except TelegramAPIError as exc:
        logger.warning("Не удалось отправить уведомление в чат %s: %s", chat_id, exc)


async def _notify_manager_success(
    bot: Bot,
    order: dict,
    onec_order_number: str,
) -> None:
    """Отправляет менеджеру пуш об успешной регистрации заказа в 1С."""
    contract = html.escape(str(order["contract_number"]))
    client = html.escape(str(order["client_name"]))
    number = html.escape(onec_order_number)
    text = (
        f"✅ <b>Заказ проведён в 1С!</b>\n"
        f"• Номер в 1С: <code>{number}</code>\n"
        f"• Договор: <b>{contract}</b>\n"
        f"• Клиент: {client}\n"
        f"• Сумма: {order['total_amount']:.2f} {html.escape(str(order.get('currency', 'BYN')))}"
    )
    await _safe_send_message(bot, int(order["manager_tg_id"]), text)


async def _notify_admins_dead_letter(
    bot: Bot,
    order: dict,
    attempts: int,
    error_text: str,
) -> None:
    """Отправляет руководителям алерт, если заказ исчерпал лимит попыток отправки."""
    contract = html.escape(str(order["contract_number"]))
    client = html.escape(str(order["client_name"]))
    safe_error = html.escape(error_text[:250])
    text = (
        f"🚨 <b>Ошибка синхронизации с 1С (Dead Letter Queue)</b>\n"
        f"Заказ не удалось передать после <b>{attempts}</b> попыток.\n\n"
        f"• ID в очереди: <code>#{order['id']}</code>\n"
        f"• Договор: <b>{contract}</b>\n"
        f"• Клиент: {client}\n"
        f"• Менеджер ID: <code>{order['manager_tg_id']}</code>\n"
        f"• Причина: <code>{safe_error}</code>"
    )
    for admin_id in settings.admin_ids:
        await _safe_send_message(bot, admin_id, text)


async def process_outbox_batch(bot: Bot) -> None:
    """Обрабатывает одну пачку ожидающих заказов из локальной очереди SQLite."""
    pending_orders = await get_pending_orders(limit=10)
    for order in pending_orders:
        order_id = int(order["id"])
        try:
            response = await onec_client.create_order(order)
            await mark_order_sent(order_id, response.order_number)
            logger.info(
                "Заказ #%s (договор %s) успешно проведён в 1С под номером %s",
                order_id,
                order["contract_number"],
                response.order_number,
            )
            await _notify_manager_success(bot, order, response.order_number)

        except OneCClientError as exc:
            error_msg = str(exc)
            new_status, attempts = await record_order_failure(
                order_id=order_id,
                error_message=error_msg,
                max_attempts=settings.max_retry_attempts,
            )
            logger.warning(
                "Ошибка отправки заказа #%s (попытка %s/%s, статус=%s): %s",
                order_id,
                attempts,
                settings.max_retry_attempts,
                new_status,
                error_msg,
            )
            if new_status == "error":
                await _notify_admins_dead_letter(bot, order, attempts, error_msg)


async def run_outbox_worker(bot: Bot) -> None:
    """Бесконечный фоновый цикл опроса очереди Outbox."""
    logger.info(
        "Фоновый воркер Outbox запущен (интервал: %.1f сек, макс. попыток: %d)",
        settings.worker_poll_interval,
        settings.max_retry_attempts,
    )
    while True:
        try:
            await process_outbox_batch(bot)
        except asyncio.CancelledError:
            logger.info("Фоновый воркер Outbox получил сигнал остановки.")
            raise
        except Exception as exc:
            logger.exception("Непредвиденная ошибка в цикле воркера Outbox: %s", exc)

        await asyncio.sleep(settings.worker_poll_interval)
