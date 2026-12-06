"""Хендлеры руководителя: сводка продаж 1С, /health, управление доступом и аудит."""

import html
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from bot.keyboards.inline import (
    get_owner_security_keyboard,
    get_period_keyboard,
    get_role_choice_keyboard,
    get_staff_manage_keyboard,
)
from bot.keyboards.reply import get_main_menu_keyboard
from bot.states.order_fsm import StaffManageStates
from database.repository import (
    add_or_update_staff,
    get_owner_mute_status,
    get_owners_for_security_push,
    get_queue_stats,
    get_security_logs,
    list_active_users,
    revoke_staff_access,
    set_owner_mute,
)
from services.onec_client import OneCClientError, onec_client

router = Router(name="admin")


async def _notify_active_owners(bot: Bot, text: str) -> None:
    """Отправляет уведомление безопасности всем владельцам, у которых не включён DND."""
    owners = await get_owners_for_security_push()
    for owner_id in owners:
        try:
            await bot.send_message(chat_id=owner_id, text=text, parse_mode="HTML")
        except TelegramAPIError:
            pass


@router.message(F.text == "📊 Сводка продаж")
async def cmd_sales_summary(message: Message, user_role: str) -> None:
    """Открывает выбор периода для получения сводки продаж из 1С."""
    if user_role not in ("owner", "admin"):
        await message.answer("⛔ Сводка продаж доступна только руководителям.")
        return

    await message.answer(
        "📊 <b>Сводка продаж из 1С</b>\nВыберите период для отчёта:",
        reply_markup=get_period_keyboard("summary"),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("summary:"))
async def cb_sales_summary_period(callback: CallbackQuery, user_role: str) -> None:
    """Запрашивает сводку из 1С и рассчитывает средний чек и процент предоплаты."""
    if user_role not in ("owner", "admin"):
        await callback.answer("⛔ Нет прав", show_alert=True)
        return

    period = (callback.data or "").split(":", 1)[1]
    period_titles = {"today": "сегодня", "week": "неделю", "month": "месяц"}
    if period not in period_titles:
        await callback.answer("Неизвестный период", show_alert=True)
        return

    await callback.answer("Запрашиваю данные из 1С...")
    try:
        summary = await onec_client.get_summary(period)
        avg_check = (summary.total_sum / summary.orders_count) if summary.orders_count > 0 else 0.0
        prepay_pct = (summary.prepayment_sum / summary.total_sum * 100.0) if summary.total_sum > 0 else 0.0
        text = (
            f"📊 <b>Сводка продаж из 1С за {period_titles[period]}:</b>\n\n"
            f"• Количество заказов: <b>{summary.orders_count}</b>\n"
            f"• Общая сумма: <b>{summary.total_sum:.2f} BYN</b>\n"
            f"• Сумма предоплат: <b>{summary.prepayment_sum:.2f} BYN</b> ({prepay_pct:.1f}%)\n"
            f"• Средний чек: <b>{avg_check:.2f} BYN</b>"
        )
    except OneCClientError as exc:
        text = f"🚨 <b>Не удалось получить сводку из 1С:</b>\n<code>{html.escape(str(exc))}</code>"

    if callback.message:
        await callback.message.edit_text(
            text,
            reply_markup=get_period_keyboard("summary"),
            parse_mode="HTML",
        )


@router.message(Command("health"))
@router.message(F.text == "🩺 Статус системы")
async def cmd_health(message: Message, user_role: str) -> None:
    """Проверяет доступность HTTP-сервиса 1С и состояние очереди SQLite."""
    if user_role not in ("owner", "admin"):
        await message.answer("⛔ Диагностика доступна только руководителям.")
        return

    is_alive, health_info = await onec_client.check_health()
    stats = await get_queue_stats()
    onec_status = f"🟢 {html.escape(health_info)}" if is_alive else f"🔴 {html.escape(health_info)}"

    text = (
        "🩺 <b>Диагностика интеграционного контура:</b>\n\n"
        f"• <b>1С HTTP-сервис:</b> {onec_status}\n"
        f"• <b>Очередь SQLite (pending):</b> {stats['pending']}\n"
        f"• <b>Ошибки отправки (error):</b> {stats['error']}\n"
        f"• <b>Успешно проведено (sent):</b> {stats['sent']}"
    )
    await message.answer(text, parse_mode="HTML")


@router.message(F.text == "👥 Сотрудники")
async def cmd_staff_list(message: Message, user_role: str) -> None:
    """Показывает список активных сотрудников и кнопки управления доступом."""
    if user_role not in ("owner", "admin"):
        await message.answer("⛔ Управление сотрудниками доступно только руководителям.")
        return

    users = await list_active_users()
    role_badges = {"owner": "👑 Владелец", "admin": "🛠 Админ", "manager": "🧑‍💼 Менеджер"}
    lines = ["👥 <b>Активные пользователи системы:</b>\n"]
    for u in users:
        badge = role_badges.get(str(u["role"]), str(u["role"]))
        name = html.escape(str(u["full_name"] or "Без имени"))
        lines.append(f"• {badge} — <b>{name}</b> (ID: <code>{u['telegram_id']}</code>)")

    await message.answer(
        "\n".join(lines),
        reply_markup=get_staff_manage_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "staff:cancel")
async def cb_staff_cancel(callback: CallbackQuery, state: FSMContext, user_role: str) -> None:
    """Отменяет сценарий изменения доступа."""
    await state.clear()
    await callback.answer("Отменено")
    if callback.message:
        await callback.message.answer(
            "❌ Действие отменено.",
            reply_markup=get_main_menu_keyboard(user_role),
        )


@router.callback_query(F.data == "staff:add")
async def cb_staff_add_start(callback: CallbackQuery, state: FSMContext, user_role: str) -> None:
    """Запускает добавление нового сотрудника."""
    if user_role not in ("owner", "admin"):
        await callback.answer("⛔ Нет прав", show_alert=True)
        return

    await state.clear()
    await state.set_state(StaffManageStates.waiting_new_user_id)
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            "➕ <b>Добавление сотрудника</b>\n"
            "Введите цифровой <b>Telegram ID</b> сотрудника (узнать можно через @userinfobot):",
            parse_mode="HTML",
        )


@router.message(StaffManageStates.waiting_new_user_id, F.text)
async def process_new_staff_id(message: Message, state: FSMContext) -> None:
    """Принимает цифровой Telegram ID нового сотрудника."""
    raw_id = (message.text or "").strip()
    if not raw_id.isdigit():
        await message.answer("⚠️ Telegram ID должен состоять только из цифр. Повторите ввод:")
        return

    await state.update_data(target_tg_id=int(raw_id))
    await state.set_state(StaffManageStates.waiting_new_user_name)
    await message.answer("Введите <b>имя и фамилию</b> (или пометку) для этого сотрудника:", parse_mode="HTML")


@router.message(StaffManageStates.waiting_new_user_name, F.text)
async def process_new_staff_name(message: Message, state: FSMContext) -> None:
    """Принимает имя сотрудника и предлагает выбрать роль."""
    staff_name = (message.text or "").strip()
    if len(staff_name) < 2:
        await message.answer("⚠️ Имя должно быть не короче 2 символов. Повторите ввод:")
        return

    await state.update_data(target_name=staff_name[:100])
    await state.set_state(StaffManageStates.waiting_new_user_role)
    await message.answer(
        f"Выберите роль для <b>{html.escape(staff_name)}</b>:",
        reply_markup=get_role_choice_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(StaffManageStates.waiting_new_user_role, F.data.startswith("set_role:"))
async def cb_set_staff_role(
    callback: CallbackQuery,
    state: FSMContext,
    user_role: str,
    bot: Bot,
) -> None:
    """Сохраняет сотрудника с выбранной ролью и уведомляет активных владельцев."""
    if user_role not in ("owner", "admin"):
        await callback.answer("⛔ Нет прав", show_alert=True)
        return

    chosen_role = (callback.data or "").split(":", 1)[1]
    data = await state.get_data()
    target_id = int(data["target_tg_id"])
    target_name = str(data["target_name"])
    actor_id = callback.from_user.id

    ok, msg_text = await add_or_update_staff(
        actor_tg_id=actor_id,
        target_tg_id=target_id,
        full_name=target_name,
        new_role=chosen_role,
    )
    await state.clear()
    await callback.answer("Готово" if ok else "Заблокировано")

    if callback.message:
        await callback.message.answer(
            msg_text,
            reply_markup=get_main_menu_keyboard(user_role),
        )

    alert_prefix = "🛡 <b>Изменение прав доступа</b>" if ok else "🚨 <b>Попытка вмешательства в права Владельца!</b>"
    await _notify_active_owners(
        bot,
        f"{alert_prefix}\n"
        f"• Инициатор ID: <code>{actor_id}</code>\n"
        f"• Результат: {html.escape(msg_text)}",
    )


@router.callback_query(F.data == "staff:revoke")
async def cb_staff_revoke_start(callback: CallbackQuery, state: FSMContext, user_role: str) -> None:
    """Запускает отзыв доступа у сотрудника."""
    if user_role not in ("owner", "admin"):
        await callback.answer("⛔ Нет прав", show_alert=True)
        return

    await state.clear()
    await state.set_state(StaffManageStates.waiting_revoke_user_id)
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            "🚫 <b>Отзыв доступа</b>\n"
            "Введите цифровой <b>Telegram ID</b> сотрудника, которого нужно заблокировать:",
            parse_mode="HTML",
        )


@router.message(StaffManageStates.waiting_revoke_user_id, F.text)
async def process_revoke_staff_id(
    message: Message,
    state: FSMContext,
    user_role: str,
    bot: Bot,
) -> None:
    """Блокирует доступ сотрудника и оповещает активных владельцев."""
    raw_id = (message.text or "").strip()
    if not raw_id.isdigit():
        await message.answer("⚠️ Telegram ID должен состоять только из цифр. Повторите ввод:")
        return

    target_id = int(raw_id)
    actor_id = message.from_user.id if message.from_user else 0
    ok, msg_text = await revoke_staff_access(actor_tg_id=actor_id, target_tg_id=target_id)
    await state.clear()

    await message.answer(msg_text, reply_markup=get_main_menu_keyboard(user_role))
    alert_prefix = "🛡 <b>Отзыв прав доступа</b>" if ok else "🚨 <b>Попытка удалить Владельца!</b>"
    await _notify_active_owners(
        bot,
        f"{alert_prefix}\n"
        f"• Инициатор ID: <code>{actor_id}</code>\n"
        f"• Результат: {html.escape(msg_text)}",
    )


@router.message(F.text == "🛡 Безопасность и аудит")
async def cmd_owner_security_panel(message: Message, user_role: str) -> None:
    """Открывает панель безопасности и режима тишины (строго для Владельца)."""
    if user_role != "owner" or not message.from_user:
        await message.answer("⛔ Раздел доступен только Владельцу системы.")
        return

    mute_status = await get_owner_mute_status(message.from_user.id)
    text = (
        "🛡 <b>Центр безопасности и аудита Владельца</b>\n\n"
        f"• Текущий статус пуш-уведомлений: <b>{mute_status}</b>\n"
        "• Журнал безопасности пишется в БД <b>непрерывно</b>, даже если пуши отключены.\n\n"
        "Выберите выгрузку журнала (3 / 7 / 30 дней) или настройте паузу уведомлений:"
    )
    await message.answer(
        text,
        reply_markup=get_owner_security_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("dnd:"))
async def cb_owner_dnd(callback: CallbackQuery, user_role: str) -> None:
    """Переключает режим тишины (DND) для Владельца."""
    if user_role != "owner":
        await callback.answer("⛔ Только для Владельца", show_alert=True)
        return

    duration_code = (callback.data or "").split(":", 1)[1]
    try:
        result_msg = await set_owner_mute(callback.from_user.id, duration_code)
    except Exception as exc:
        await callback.answer(f"Ошибка: {exc}", show_alert=True)
        return

    await callback.answer("Настройки сохранены")
    mute_status = await get_owner_mute_status(callback.from_user.id)
    text = (
        "🛡 <b>Центр безопасности и аудита Владельца</b>\n\n"
        f"{html.escape(result_msg)}\n"
        f"• Текущий статус: <b>{mute_status}</b>"
    )
    if callback.message:
        await callback.message.edit_text(
            text,
            reply_markup=get_owner_security_keyboard(),
            parse_mode="HTML",
        )


@router.callback_query(F.data.startswith("audit:"))
async def cb_owner_audit_logs(callback: CallbackQuery, user_role: str) -> None:
    """Выгружает журнал событий безопасности за 3, 7 или 30 дней."""
    if user_role != "owner":
        await callback.answer("⛔ Только для Владельца", show_alert=True)
        return

    raw_days = (callback.data or "").split(":", 1)[1]
    if not raw_days.isdigit() or int(raw_days) not in (3, 7, 30):
        await callback.answer("Некорректный период", show_alert=True)
        return

    days = int(raw_days)
    logs = await get_security_logs(days)
    await callback.answer()

    if not logs:
        text = f"📜 За последние <b>{days} дн.</b> записей в журнале безопасности нет."
    else:
        lines = [f"📜 <b>Журнал безопасности за последние {days} дн.:</b>\n"]
        for entry in logs[:20]:
            ts = html.escape(str(entry["created_at"]))
            act = html.escape(str(entry["action"]))
            det = html.escape(str(entry["details"]))
            lines.append(f"• <code>{ts}</code> | <b>{act}</b> (actor: <code>{entry['actor_tg_id']}</code>) — {det}")
        text = "\n".join(lines)

    if callback.message:
        await callback.message.edit_text(
            text,
            reply_markup=get_owner_security_keyboard(),
            parse_mode="HTML",
        )
