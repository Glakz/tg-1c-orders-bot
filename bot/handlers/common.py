"""Базовые хендлеры: команда /start, сброс состояний и переключение вкладок."""

import html
from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from bot.keyboards.reply import get_main_menu_keyboard

router = Router(name="common")

ROLE_LABELS = {
    "owner": "👑 Владелец системы",
    "admin": "🛠 Администратор",
    "manager": "🧑‍💼 Менеджер",
}


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, user_role: str) -> None:
    """Обрабатывает /start, очищает состояние FSM и открывает меню по роли."""
    await state.clear()
    user_name = html.escape(message.from_user.first_name if message.from_user else "Коллега")
    role_title = ROLE_LABELS.get(user_role, user_role)

    await message.answer(
        f"👋 Привет, <b>{user_name}</b>!\n"
        f"Ваша роль в системе: <b>{role_title}</b>.\n\n"
        "Выберите нужное действие в меню ниже:",
        reply_markup=get_main_menu_keyboard(user_role),
        parse_mode="HTML",
    )


@router.message(F.text == "🧑‍💼 Режим менеджера")
async def switch_to_manager_mode(message: Message, state: FSMContext, user_role: str) -> None:
    """Переключает клавиатуру Владельца на вкладку оформления и просмотра заказов."""
    if user_role != "owner":
        return
    await state.clear()
    await message.answer(
        "🧑‍💼 Включена вкладка <b>Режим менеджера</b>.",
        reply_markup=get_main_menu_keyboard("owner", owner_mode="manager"),
        parse_mode="HTML",
    )


@router.message(F.text == "👑 Режим владельца")
async def switch_to_owner_mode(message: Message, state: FSMContext, user_role: str) -> None:
    """Возвращает Владельца в управленческое меню."""
    if user_role != "owner":
        return
    await state.clear()
    await message.answer(
        "👑 Включена вкладка <b>Режим владельца</b>.",
        reply_markup=get_main_menu_keyboard("owner", owner_mode="owner"),
        parse_mode="HTML",
    )


@router.message(Command("cancel"))
@router.message(F.text.casefold() == "отмена")
async def cmd_cancel(message: Message, state: FSMContext, user_role: str) -> None:
    """Сбрасывает текущий сценарий ввода и возвращает в главное меню."""
    current_state = await state.get_state()
    if current_state is None:
        await message.answer(
            "Активных действий нет. Выберите раздел в меню.",
            reply_markup=get_main_menu_keyboard(user_role),
        )
        return

    await state.clear()
    await message.answer(
        "❌ Текущее действие отменено.",
        reply_markup=get_main_menu_keyboard(user_role),
    )
