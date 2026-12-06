"""Хендлеры менеджера: пошаговое оформление заказа, карточка сверки и 'Мои заказы'."""

import html
import uuid
from io import BytesIO
from typing import Any
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from bot.keyboards.inline import (
    get_currency_keyboard,
    get_duplicate_contract_keyboard,
    get_order_confirm_keyboard,
    get_period_keyboard,
    get_step_nav_keyboard,
)
from bot.keyboards.reply import get_main_menu_keyboard
from bot.states.order_fsm import OrderCreationStates
from core.schemas import (
    SUPPORTED_CURRENCIES,
    OrderCreatePayload,
    normalize_phone_number,
    parse_money_amount,
    validate_client_name,
    validate_contract_number,
)
from database.repository import (
    add_order_to_outbox,
    contract_exists,
    get_manager_orders_by_period,
)
from services.image_processor import prepare_photo_for_onec

router = Router(name="manager")
_processed_media_groups: set[str] = set()

STEP_PROMPTS: dict[str, tuple[str, bool]] = {
    OrderCreationStates.waiting_contract.state: (
        "📄 <b>Шаг 1 из 7.</b> Введите <b>номер договора</b> (например, <code>Д-105</code>):",
        False,
    ),
    OrderCreationStates.waiting_client_name.state: (
        "👤 <b>Шаг 2 из 7.</b> Введите <b>ФИО или название клиента</b>:",
        False,
    ),
    OrderCreationStates.waiting_client_phone.state: (
        "📞 <b>Шаг 3 из 7.</b> Введите <b>телефон клиента</b> (например, <code>+375291112233</code>):",
        False,
    ),
    OrderCreationStates.waiting_total_amount.state: (
        "💰 <b>Шаг 4 из 7.</b> Введите <b>общую сумму заказа</b> (строго число):",
        False,
    ),
    OrderCreationStates.waiting_prepayment.state: (
        "💳 <b>Шаг 5 из 7.</b> Введите <b>сумму предоплаты</b> (или нажмите «Пропустить», если 0):",
        True,
    ),
    OrderCreationStates.waiting_comment.state: (
        "📝 <b>Шаг 6 из 7.</b> Введите <b>комментарий</b> к заказу (или нажмите «Пропустить»):",
        True,
    ),
    OrderCreationStates.waiting_photo.state: (
        "📸 <b>Шаг 7 из 7.</b> Прикрепите <b>фото скана договора</b> (как фото, не файлом):",
        False,
    ),
}

STEP_HELP_TEXTS: dict[str, str] = {
    OrderCreationStates.waiting_contract.state: (
        "📄 Правила ввода номера договора:\n"
        "• Длина от 2 до 50 символов.\n"
        "• Пробелы, спецсимволы и эмодзи запрещены.\n"
        "• Разрешены буквы, цифры и знаки: № - / _ .\n"
        "Пример: Д-105 или 2026/04-А"
    ),
    OrderCreationStates.waiting_client_name.state: (
        "👤 Правила ввода клиента:\n"
        "• Длина от 3 до 150 символов.\n"
        "• Обязательно минимум 3 буквы.\n"
        "• Подходит для физлиц и юрлиц (кавычки, дефис, точка разрешены).\n"
        "Пример: Иванов Иван Иванович или ООО «Вектор-21»"
    ),
    OrderCreationStates.waiting_client_phone.state: (
        "📞 Правила ввода телефона:\n"
        "• Указывается реальный номер оператора.\n"
        "• Можно в международном формате (+375291112233) или локальном (80291112233).\n"
        "• Номер автоматически приводится к стандарту E.164."
    ),
    OrderCreationStates.waiting_total_amount.state: (
        "💰 Правила ввода общей суммы:\n"
        "• Строго положительное число больше 0.\n"
        "• Копейки отделяются точкой или запятой.\n"
        "• Буквы, пробелы и знак минуса запрещены.\n"
        "Пример: 1500 или 1500.50"
    ),
    OrderCreationStates.waiting_currency.state: (
        "💱 Выбор валюты заказа:\n"
        "• По умолчанию выбраны белорусские рубли (BYN).\n"
        "• Нажмите «➕ Другая валюта», чтобы выбрать из списка.\n"
        "• Повторное нажатие на выбранную валюту вернёт BYN."
    ),
    OrderCreationStates.waiting_prepayment.state: (
        "💳 Правила ввода предоплаты:\n"
        "• Строго число от 0 до общей суммы заказа.\n"
        "• Буквы и отрицательные значения запрещены.\n"
        "• Если предоплаты нет — нажмите «⏭ Пропустить»."
    ),
    OrderCreationStates.waiting_comment.state: (
        "📝 Правила ввода комментария:\n"
        "• Необязательное поле до 500 символов.\n"
        "• Укажите адрес доставки, сроки или детали.\n"
        "• Если комментария нет — нажмите «⏭ Пропустить»."
    ),
    OrderCreationStates.waiting_photo.state: (
        "📸 Правила загрузки скана:\n"
        "• Отправьте снимок как обычное ФОТО (не «файлом»).\n"
        "• Максимальный размер — до 15 МБ.\n"
        "• Если прислать альбом — возьмётся первое фото."
    ),
}

PREVIOUS_STATE_MAP: dict[str, str] = {
    OrderCreationStates.waiting_client_name.state: OrderCreationStates.waiting_contract.state,
    OrderCreationStates.waiting_client_phone.state: OrderCreationStates.waiting_client_name.state,
    OrderCreationStates.waiting_total_amount.state: OrderCreationStates.waiting_client_phone.state,
    OrderCreationStates.waiting_currency.state: OrderCreationStates.waiting_total_amount.state,
    OrderCreationStates.waiting_prepayment.state: OrderCreationStates.waiting_total_amount.state,
    OrderCreationStates.waiting_comment.state: OrderCreationStates.waiting_prepayment.state,
    OrderCreationStates.waiting_photo.state: OrderCreationStates.waiting_comment.state,
}


def _build_summary_caption(data: dict[str, Any]) -> str:
    """Формирует HTML-текст карточки сверки с безопасным экранированием ввода."""
    contract = html.escape(str(data["contract_number"]))
    client = html.escape(str(data["client_name"]))
    phone = html.escape(str(data["client_phone"]))
    currency = html.escape(str(data.get("currency", "BYN")))
    comment = html.escape(str(data.get("comment") or "—"))
    total = float(data["total_amount"])
    prepay = float(data.get("prepayment_amount", 0.0))

    return (
        "📋 <b>Проверьте данные заказа перед отправкой в 1С:</b>\n\n"
        f"• Договор: <b>{contract}</b>\n"
        f"• Клиент: <b>{client}</b>\n"
        f"• Телефон: <code>{phone}</code>\n"
        f"• Общая сумма: <b>{total:.2f} {currency}</b>\n"
        f"• Предоплата: <b>{prepay:.2f} {currency}</b>\n"
        f"• Комментарий: {comment}"
    )


@router.message(F.text == "➕ Новый заказ")
async def start_new_order(message: Message, state: FSMContext, user_role: str) -> None:
    """Запускает сценарий оформления нового заказа."""
    if user_role not in ("manager", "owner"):
        await message.answer("⛔ Создание заказов доступно только менеджерам и владельцу.")
        return

    await state.clear()
    await state.set_state(OrderCreationStates.waiting_contract)
    prompt, allow_skip = STEP_PROMPTS[OrderCreationStates.waiting_contract.state]
    await message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")


@router.callback_query(F.data == "order_help")
async def cb_order_help(callback: CallbackQuery, state: FSMContext) -> None:
    """Показывает всплывающую подсказку с правилами ввода именно для текущего шага."""
    current_state = await state.get_state()
    help_text = STEP_HELP_TEXTS.get(
        current_state or "",
        "Следуйте подсказкам на экране или нажмите «❌ Отмена» для выхода.",
    )
    await callback.answer(help_text[:200], show_alert=True)


@router.callback_query(F.data == "order_cancel")
async def cb_order_cancel(callback: CallbackQuery, state: FSMContext, user_role: str) -> None:
    """Отменяет оформление заказа по inline-кнопке."""
    await state.clear()
    await callback.answer("Отменено")
    if callback.message:
        mode = "manager" if user_role == "owner" else user_role
        await callback.message.answer(
            "❌ Оформление заказа отменено.",
            reply_markup=get_main_menu_keyboard(user_role, owner_mode=mode),
        )


@router.callback_query(F.data == "order_restart")
async def cb_order_restart(callback: CallbackQuery, state: FSMContext) -> None:
    """Перезапускает ввод заказа с первого шага."""
    await state.clear()
    await state.set_state(OrderCreationStates.waiting_contract)
    await callback.answer("Начинаем заново")
    prompt, allow_skip = STEP_PROMPTS[OrderCreationStates.waiting_contract.state]
    if callback.message:
        await callback.message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")


@router.callback_query(F.data == "order_back")
async def cb_order_back(callback: CallbackQuery, state: FSMContext, user_role: str) -> None:
    """Возвращает менеджера на предыдущий шаг ввода."""
    current_state = await state.get_state()
    if current_state is None or current_state not in PREVIOUS_STATE_MAP:
        await state.clear()
        await callback.answer("Возврат в меню")
        if callback.message:
            mode = "manager" if user_role == "owner" else user_role
            await callback.message.answer(
                "Оформление заказа отменено.",
                reply_markup=get_main_menu_keyboard(user_role, owner_mode=mode),
            )
        return

    prev_state = PREVIOUS_STATE_MAP[current_state]
    await state.set_state(prev_state)
    await callback.answer("Шаг назад")
    prompt, allow_skip = STEP_PROMPTS[prev_state]
    if callback.message:
        await callback.message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")


@router.callback_query(F.data == "order_skip")
async def cb_order_skip(callback: CallbackQuery, state: FSMContext) -> None:
    """Пропускает необязательный шаг (предоплата = 0 или пустой комментарий)."""
    current_state = await state.get_state()
    await callback.answer("Пропущено")

    if current_state == OrderCreationStates.waiting_prepayment.state:
        await state.update_data(prepayment_amount=0.0)
        await state.set_state(OrderCreationStates.waiting_comment)
        next_state = OrderCreationStates.waiting_comment.state
    elif current_state == OrderCreationStates.waiting_comment.state:
        await state.update_data(comment="")
        await state.set_state(OrderCreationStates.waiting_photo)
        next_state = OrderCreationStates.waiting_photo.state
    else:
        return

    prompt, allow_skip = STEP_PROMPTS[next_state]
    if callback.message:
        await callback.message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")


@router.message(OrderCreationStates.waiting_contract, F.text)
async def process_contract(message: Message, state: FSMContext) -> None:
    """Проверяет формат номера договора и факт его наличия в базе (без утечки деталей)."""
    try:
        contract = validate_contract_number(message.text or "")
    except ValueError as exc:
        await message.answer(
            f"⚠️ {exc}\nНажмите «❓ Правила ввода», чтобы посмотреть требования.",
            reply_markup=get_step_nav_keyboard(False),
        )
        return

    await state.update_data(contract_number=contract)

    if await contract_exists(contract):
        await message.answer(
            f"⛔ Договор <b>{html.escape(contract)}</b> уже зарегистрирован в системе.\n"
            "Повторное оформление заказа по существующему номеру договора запрещено. Введите другой номер:",
            reply_markup=get_duplicate_contract_keyboard(),
            parse_mode="HTML",
        )
        return

    await state.set_state(OrderCreationStates.waiting_client_name)
    prompt, allow_skip = STEP_PROMPTS[OrderCreationStates.waiting_client_name.state]
    await message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")


@router.callback_query(OrderCreationStates.waiting_contract, F.data.startswith("contract_dup:"))
async def cb_contract_duplicate_decision(callback: CallbackQuery, state: FSMContext) -> None:
    """Обрабатывает выбор менеджера при совпадении номера договора."""
    decision = (callback.data or "").split(":", 1)[1]
    await callback.answer()

    if decision == "confirm":
        await state.set_state(OrderCreationStates.waiting_client_name)
        prompt, allow_skip = STEP_PROMPTS[OrderCreationStates.waiting_client_name.state]
        if callback.message:
            await callback.message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")
    else:
        prompt, allow_skip = STEP_PROMPTS[OrderCreationStates.waiting_contract.state]
        if callback.message:
            await callback.message.answer(
                f"✏️ Введите другой номер договора:\n\n{prompt}",
                reply_markup=get_step_nav_keyboard(allow_skip),
                parse_mode="HTML",
            )


@router.message(OrderCreationStates.waiting_client_name, F.text)
async def process_client_name(message: Message, state: FSMContext) -> None:
    """Проверяет ФИО или название клиента."""
    try:
        client_name = validate_client_name(message.text or "")
    except ValueError as exc:
        await message.answer(
            f"⚠️ {exc}",
            reply_markup=get_step_nav_keyboard(False),
        )
        return

    await state.update_data(client_name=client_name)
    await state.set_state(OrderCreationStates.waiting_client_phone)
    prompt, allow_skip = STEP_PROMPTS[OrderCreationStates.waiting_client_phone.state]
    await message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")


@router.message(OrderCreationStates.waiting_client_phone, F.text)
async def process_client_phone(message: Message, state: FSMContext) -> None:
    """Валидирует и очищает номер телефона клиента через libphonenumber."""
    try:
        phone = normalize_phone_number(message.text or "")
    except ValueError as exc:
        await message.answer(
            f"⚠️ {exc}",
            reply_markup=get_step_nav_keyboard(False),
        )
        return

    await state.update_data(client_phone=phone)
    await state.set_state(OrderCreationStates.waiting_total_amount)
    prompt, allow_skip = STEP_PROMPTS[OrderCreationStates.waiting_total_amount.state]
    await message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")


@router.message(OrderCreationStates.waiting_total_amount, F.text)
async def process_total_amount(message: Message, state: FSMContext) -> None:
    """Принимает строго числовую общую сумму заказа и открывает выбор валюты."""
    try:
        total = parse_money_amount(message.text or "")
        if total <= 0:
            raise ValueError("Общая сумма заказа должна быть больше 0")
    except ValueError as exc:
        await message.answer(
            f"⚠️ {exc}",
            reply_markup=get_step_nav_keyboard(False),
        )
        return

    await state.update_data(total_amount=total, currency="BYN")
    await state.set_state(OrderCreationStates.waiting_currency)
    await message.answer(
        f"💱 Сумма: <b>{total:.2f} BYN</b>.\n"
        "По умолчанию выбраны белорусские рубли (<b>BYN</b>). "
        "Нажмите «➕ Другая валюта», если расчёт в иностранной валюте, или «➡️ Далее»:",
        reply_markup=get_currency_keyboard(selected_currency="BYN", expanded=False),
        parse_mode="HTML",
    )


@router.callback_query(OrderCreationStates.waiting_currency, F.data.startswith("curr_expand:"))
async def cb_currency_expand(callback: CallbackQuery, state: FSMContext) -> None:
    """Раскрывает или сворачивает список доступных валют."""
    expanded = (callback.data or "").split(":", 1)[1] == "1"
    data = await state.get_data()
    current_curr = str(data.get("currency", "BYN"))
    total = float(data.get("total_amount", 0.0))

    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            f"💱 Сумма: <b>{total:.2f} {html.escape(current_curr)}</b>.\n"
            "Выберите валюту заказа (повторное нажатие на выбранную валюту вернёт BYN):",
            reply_markup=get_currency_keyboard(selected_currency=current_curr, expanded=expanded),
            parse_mode="HTML",
        )


@router.callback_query(OrderCreationStates.waiting_currency, F.data.startswith("curr_set:"))
async def cb_currency_select(callback: CallbackQuery, state: FSMContext) -> None:
    """Выбирает валюту или сбрасывает обратно на BYN при повторном нажатии."""
    chosen = (callback.data or "").split(":", 1)[1].upper()
    if chosen not in SUPPORTED_CURRENCIES:
        await callback.answer("Неизвестная валюта", show_alert=True)
        return

    data = await state.get_data()
    prev_curr = str(data.get("currency", "BYN"))
    new_curr = "BYN" if (chosen == prev_curr and chosen != "BYN") else chosen
    total = float(data.get("total_amount", 0.0))

    await state.update_data(currency=new_curr)
    await callback.answer(f"Валюта: {new_curr}")

    if callback.message:
        await callback.message.edit_text(
            f"💱 Сумма: <b>{total:.2f} {html.escape(new_curr)}</b>.\n"
            "Выберите валюту заказа или нажмите «➡️ Далее»:",
            reply_markup=get_currency_keyboard(selected_currency=new_curr, expanded=True),
            parse_mode="HTML",
        )


@router.callback_query(OrderCreationStates.waiting_currency, F.data == "curr_next")
async def cb_currency_next(callback: CallbackQuery, state: FSMContext) -> None:
    """Подтверждает выбранную валюту и переводит к вводу предоплаты в этой же валюте."""
    data = await state.get_data()
    currency = html.escape(str(data.get("currency", "BYN")))
    total = float(data.get("total_amount", 0.0))

    await callback.answer()
    await state.set_state(OrderCreationStates.waiting_prepayment)
    if callback.message:
        await callback.message.answer(
            f"💳 <b>Шаг 5 из 7.</b> Введите <b>сумму предоплаты в {currency}</b> "
            f"(не больше {total:.2f} {currency}):\n"
            f"<i>Предоплата фиксируется в валюте заказа ({currency}). "
            "Если предоплаты нет — нажмите «⏭ Пропустить».</i>",
            reply_markup=get_step_nav_keyboard(True),
            parse_mode="HTML",
        )


@router.message(OrderCreationStates.waiting_prepayment, F.text)
async def process_prepayment(message: Message, state: FSMContext) -> None:
    """Принимает строго числовую предоплату и сверяет её с общей суммой."""
    data = await state.get_data()
    total = float(data.get("total_amount", 0.0))
    currency = str(data.get("currency", "BYN"))
    try:
        prepayment = parse_money_amount(message.text or "")
        if prepayment > total:
            raise ValueError(f"Предоплата не может превышать общую сумму ({total:.2f} {currency})")
    except ValueError as exc:
        await message.answer(
            f"⚠️ {exc}",
            reply_markup=get_step_nav_keyboard(True),
        )
        return

    await state.update_data(prepayment_amount=prepayment)
    await state.set_state(OrderCreationStates.waiting_comment)
    prompt, allow_skip = STEP_PROMPTS[OrderCreationStates.waiting_comment.state]
    await message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")


@router.message(OrderCreationStates.waiting_comment, F.text)
async def process_comment(message: Message, state: FSMContext) -> None:
    """Сохраняет комментарий к заказу."""
    comment = (message.text or "").strip()
    if len(comment) > 500:
        await message.answer(
            "⚠️ Комментарий слишком длинный (максимум 500 символов). Сократите текст:",
            reply_markup=get_step_nav_keyboard(True),
        )
        return

    await state.update_data(comment=comment)
    await state.set_state(OrderCreationStates.waiting_photo)
    prompt, allow_skip = STEP_PROMPTS[OrderCreationStates.waiting_photo.state]
    await message.answer(prompt, reply_markup=get_step_nav_keyboard(allow_skip), parse_mode="HTML")


@router.message(OrderCreationStates.waiting_photo, F.photo)
async def process_photo(message: Message, state: FSMContext, bot: Bot) -> None:
    """Принимает фото договора (игнорируя дубли альбомов), сжимает и показывает карточку сверки."""
    if message.media_group_id:
        if message.media_group_id in _processed_media_groups:
            return
        _processed_media_groups.add(message.media_group_id)
        if len(_processed_media_groups) > 500:
            _processed_media_groups.clear()

    if not message.photo:
        return

    best_photo = message.photo[-1]
    if best_photo.file_size and best_photo.file_size > 15 * 1024 * 1024:
        await message.answer("⚠️ Файл слишком большой (лимит 15 МБ). Отправьте фото меньшего размера:")
        return

    wait_msg = await message.answer("⏳ Обрабатываю скан договора...")
    try:
        buffer = BytesIO()
        await bot.download(best_photo, destination=buffer)
        photo_b64, photo_ext = await prepare_photo_for_onec(buffer.getvalue())
    except ValueError as exc:
        await wait_msg.delete()
        await message.answer(f"⚠️ {exc}. Пришлите корректное фото:")
        return

    await state.update_data(
        photo_base64=photo_b64,
        photo_ext=photo_ext,
        tg_photo_file_id=best_photo.file_id,
    )
    await state.set_state(OrderCreationStates.confirm_order)
    data = await state.get_data()
    await wait_msg.delete()

    await message.answer_photo(
        photo=best_photo.file_id,
        caption=_build_summary_caption(data),
        reply_markup=get_order_confirm_keyboard(),
        parse_mode="HTML",
    )


@router.message(OrderCreationStates.waiting_photo)
async def process_photo_invalid(message: Message) -> None:
    """Подсказывает менеджеру отправить именно фотографию, а не текст или документ."""
    await message.answer(
        "⚠️ На этом шаге нужно прикрепить <b>фотографию</b> скана договора (сжатое изображение).",
        reply_markup=get_step_nav_keyboard(False),
        parse_mode="HTML",
    )


@router.callback_query(OrderCreationStates.confirm_order, F.data == "order_confirm")
async def cb_order_confirm(
    callback: CallbackQuery,
    state: FSMContext,
    user_role: str,
) -> None:
    """Валидирует финальный пакет, пишет заказ в SQLite Outbox и очищает FSM."""
    data = await state.get_data()
    user_id = callback.from_user.id

    try:
        payload = OrderCreatePayload(
            request_id=str(uuid.uuid4()),
            contract_number=data["contract_number"],
            client_name=data["client_name"],
            client_phone=data["client_phone"],
            total_amount=data["total_amount"],
            prepayment_amount=data.get("prepayment_amount", 0.0),
            currency=data.get("currency", "BYN"),
            comment=data.get("comment", ""),
            manager_tg_id=user_id,
            photo_base64=data["photo_base64"],
            photo_ext=data.get("photo_ext", "jpg"),
        )
        queue_id = await add_order_to_outbox(payload)
    except Exception as exc:
        await callback.answer("Ошибка валидации", show_alert=True)
        if callback.message:
            await callback.message.answer(f"❌ Не удалось сохранить заказ: {exc}")
        return

    await state.clear()
    await callback.answer("Поставлено в очередь!")
    if callback.message:
        mode = "manager" if user_role == "owner" else user_role
        await callback.message.answer(
            f"📥 <b>Заказ #{queue_id} принят в очередь отправки в 1С!</b>\n"
            "Как только 1С зарегистрирует документ, вам придёт пуш-уведомление с его номером.",
            reply_markup=get_main_menu_keyboard(user_role, owner_mode=mode),
            parse_mode="HTML",
        )


@router.message(F.text == "🗂 Мои заказы")
async def cmd_my_orders(message: Message, user_role: str) -> None:
    """Открывает выбор периода для просмотра заказов менеджера."""
    if user_role not in ("manager", "owner"):
        await message.answer("⛔ Раздел доступен только менеджерам и владельцу.")
        return

    await message.answer(
        "🗂 <b>Мои заказы</b>\nВыберите период для просмотра:",
        reply_markup=get_period_keyboard("my_orders"),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("my_orders:"))
async def cb_my_orders_period(callback: CallbackQuery) -> None:
    """Выводит список заказов менеджера за выбранный период через edit_text."""
    period = (callback.data or "").split(":", 1)[1]
    period_titles = {"today": "сегодня", "week": "последние 7 дней", "month": "последние 30 дней"}
    if period not in period_titles:
        await callback.answer("Неизвестный период", show_alert=True)
        return

    orders = await get_manager_orders_by_period(callback.from_user.id, period)
    await callback.answer()

    if not orders:
        text = f"🗂 Заказы за <b>{period_titles[period]}</b> не найдены."
    else:
        status_icons = {
            "sent": "✅ Проведён",
            "pending": "⏳ В очереди",
            "error": "🚨 Ошибка 1С",
        }
        lines = [f"🗂 <b>Ваши заказы за {period_titles[period]}:</b>\n"]
        for item in orders:
            st = status_icons.get(str(item["status"]), str(item["status"]))
            curr = html.escape(str(item.get("currency") or "BYN"))
            onec_num = f" (1С №<code>{html.escape(str(item['onec_order_number']))}</code>)" if item["onec_order_number"] else ""
            contract = html.escape(str(item["contract_number"]))
            client = html.escape(str(item["client_name"]))
            lines.append(
                f"• <b>{contract}</b> | {client} | {item['total_amount']:.2f} {curr} — {st}{onec_num}"
            )
        text = "\n".join(lines)

    if callback.message:
        await callback.message.edit_text(
            text,
            reply_markup=get_period_keyboard("my_orders"),
            parse_mode="HTML",
        )
