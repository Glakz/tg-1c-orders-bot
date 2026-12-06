"""Inline-клавиатуры для навигации по шагам, сверки, валют, отчётов и безопасности."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from core.schemas import SUPPORTED_CURRENCIES


def get_step_nav_keyboard(allow_skip: bool = False) -> InlineKeyboardMarkup:
    """Клавиатура навигации + контекстная кнопка '❓ Правила ввода' на каждом шаге."""
    rows: list[list[InlineKeyboardButton]] = []
    if allow_skip:
        rows.append([InlineKeyboardButton(text="⏭ Пропустить", callback_data="order_skip")])
    rows.append([InlineKeyboardButton(text="❓ Правила ввода", callback_data="order_help")])
    rows.append([
        InlineKeyboardButton(text="⬅️ Назад", callback_data="order_back"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="order_cancel"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_duplicate_contract_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура при обнаружении дубля номера договора (только смена номера или отмена)."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Ввести другой номер договора", callback_data="contract_dup:reenter")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="order_cancel")],
    ])


def get_currency_keyboard(
    selected_currency: str = "BYN",
    expanded: bool = False,
) -> InlineKeyboardMarkup:
    """Конструктор валюты заказа: BYN по умолчанию + кнопка '+' со списком валют."""
    rows: list[list[InlineKeyboardButton]] = []
    if not expanded:
        rows.append([
            InlineKeyboardButton(
                text=f"➕ Изменить валюту (сейчас: {selected_currency})",
                callback_data="curr_expand:1",
            ),
        ])
    else:
        grid_row: list[InlineKeyboardButton] = []
        for code in SUPPORTED_CURRENCIES:
            label = f"✅ {code}" if code == selected_currency else code
            grid_row.append(InlineKeyboardButton(text=label, callback_data=f"curr_set:{code}"))
            if len(grid_row) == 4:
                rows.append(grid_row)
                grid_row = []
        if grid_row:
            rows.append(grid_row)
        rows.append([InlineKeyboardButton(text="➖ Свернуть список", callback_data="curr_expand:0")])

    rows.append([InlineKeyboardButton(text=f"➡️ Далее ({selected_currency})", callback_data="curr_next")])
    rows.append([
        InlineKeyboardButton(text="⬅️ Назад", callback_data="order_back"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="order_cancel"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_order_confirm_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура финальной карточки сверки перед постановкой заказа в очередь."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Всё верно, отправить в 1С", callback_data="order_confirm")],
        [
            InlineKeyboardButton(text="🔄 Заполнить заново", callback_data="order_restart"),
            InlineKeyboardButton(text="❌ Отмена", callback_data="order_cancel"),
        ],
    ])


def get_period_keyboard(prefix: str) -> InlineKeyboardMarkup:
    """Клавиатура выбора периода (prefix: 'my_orders' или 'summary')."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📅 Сегодня", callback_data=f"{prefix}:today"),
            InlineKeyboardButton(text="📆 Неделя", callback_data=f"{prefix}:week"),
            InlineKeyboardButton(text="🗓 Месяц", callback_data=f"{prefix}:month"),
        ]
    ])


def get_staff_manage_keyboard() -> InlineKeyboardMarkup:
    """Кнопки добавления и блокировки сотрудников."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="➕ Добавить сотрудника", callback_data="staff:add"),
            InlineKeyboardButton(text="🚫 Отозвать доступ", callback_data="staff:revoke"),
        ]
    ])


def get_role_choice_keyboard() -> InlineKeyboardMarkup:
    """Выбор роли для нового сотрудника."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🧑‍💼 Менеджер", callback_data="set_role:manager"),
            InlineKeyboardButton(text="🛠 Админ", callback_data="set_role:admin"),
        ],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="staff:cancel")],
    ])


def get_owner_security_keyboard() -> InlineKeyboardMarkup:
    """Панель управления журналом аудита и режимом тишины (DND) для Владельца."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📜 Аудит 3 дн.", callback_data="audit:3"),
            InlineKeyboardButton(text="📜 Аудит 7 дн.", callback_data="audit:7"),
            InlineKeyboardButton(text="📜 Аудит 30 дн.", callback_data="audit:30"),
        ],
        [
            InlineKeyboardButton(text="🔕 1 ч", callback_data="dnd:1h"),
            InlineKeyboardButton(text="🔕 4 ч", callback_data="dnd:4h"),
            InlineKeyboardButton(text="🔕 1 д", callback_data="dnd:1d"),
            InlineKeyboardButton(text="🔕 3 д", callback_data="dnd:3d"),
        ],
        [
            InlineKeyboardButton(text="🔕 7 д", callback_data="dnd:7d"),
            InlineKeyboardButton(text="🔕 30 д", callback_data="dnd:30d"),
            InlineKeyboardButton(text="🔇 Навсегда", callback_data="dnd:forever"),
        ],
        [
            InlineKeyboardButton(text="🔔 Включить оповещения", callback_data="dnd:on"),
        ],
    ])
