"""Reply-клавиатуры главного меню бота с разделением по ролям и вкладками."""

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup


def get_main_menu_keyboard(role: str, owner_mode: str = "owner") -> ReplyKeyboardMarkup:
    """Возвращает главное меню под роль ('owner', 'admin', 'manager') и активную вкладку."""
    if role == "manager":
        buttons = [
            [KeyboardButton(text="➕ Новый заказ"), KeyboardButton(text="🗂 Мои заказы")],
        ]
    elif role == "admin":
        buttons = [
            [KeyboardButton(text="📊 Сводка продаж"), KeyboardButton(text="🩺 Статус системы")],
            [KeyboardButton(text="👥 Сотрудники")],
        ]
    elif role == "owner":
        if owner_mode == "manager":
            buttons = [
                [KeyboardButton(text="➕ Новый заказ"), KeyboardButton(text="🗂 Мои заказы")],
                [KeyboardButton(text="👑 Режим владельца")],
            ]
        else:
            buttons = [
                [KeyboardButton(text="📊 Сводка продаж"), KeyboardButton(text="🩺 Статус системы")],
                [KeyboardButton(text="👥 Сотрудники"), KeyboardButton(text="🛡 Безопасность и аудит")],
                [KeyboardButton(text="🧑‍💼 Режим менеджера")],
            ]
    else:
        buttons = [[KeyboardButton(text="/start")]]

    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)
