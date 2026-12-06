"""Машина состояний (FSM) для оформления заказов и управления доступами."""

from aiogram.fsm.state import State, StatesGroup


class OrderCreationStates(StatesGroup):
    """Пошаговые состояния оформления нового заказа менеджером."""

    waiting_contract = State()
    waiting_client_name = State()
    waiting_client_phone = State()
    waiting_total_amount = State()
    waiting_currency = State()
    waiting_prepayment = State()
    waiting_comment = State()
    waiting_photo = State()
    confirm_order = State()


class StaffManageStates(StatesGroup):
    """Состояния добавления или отзыва доступа сотрудника (owner / admin)."""

    waiting_new_user_id = State()
    waiting_new_user_name = State()
    waiting_new_user_role = State()
    waiting_revoke_user_id = State()
