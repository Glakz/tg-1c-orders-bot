"""Репозиторий для работы с очередью заказов, правами доступа и журналом аудита."""

from datetime import datetime, timedelta, timezone
from typing import Any
from core.config import settings
from core.schemas import OrderCreatePayload, canonical_contract_key
from database.db import get_db_connection


# --- Блок 1: Очередь заказов (Transactional Outbox) ---


async def contract_exists(contract_number: str) -> bool:
    """Проверяет факт наличия договора в БД с учётом визуальных букв-двойников."""
    target_key = canonical_contract_key(contract_number)
    conn = await get_db_connection()
    try:
        cursor = await conn.execute("SELECT DISTINCT contract_number FROM orders_outbox")
        rows = await cursor.fetchall()
        return any(canonical_contract_key(str(row["contract_number"])) == target_key for row in rows)
    finally:
        await conn.close()


async def add_order_to_outbox(payload: OrderCreatePayload) -> int:
    """Сохраняет валидированный заказ в локальную очередь со статусом pending."""
    query = (
        "INSERT INTO orders_outbox ("
        "request_id, contract_number, client_name, client_phone, "
        "total_amount, prepayment_amount, currency, comment, manager_tg_id, "
        "photo_base64, photo_ext, status"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')"
    )
    params = (
        payload.request_id,
        payload.contract_number,
        payload.client_name,
        payload.client_phone,
        payload.total_amount,
        payload.prepayment_amount,
        payload.currency,
        payload.comment,
        payload.manager_tg_id,
        payload.photo_base64,
        payload.photo_ext,
    )
    conn = await get_db_connection()
    try:
        cursor = await conn.execute(query, params)
        await conn.commit()
        return int(cursor.lastrowid or 0)
    finally:
        await conn.close()


async def get_pending_orders(limit: int = 10) -> list[dict[str, Any]]:
    """Возвращает список заказов в статусе pending для отправки в 1С."""
    query = (
        "SELECT id, request_id, contract_number, client_name, client_phone, "
        "total_amount, prepayment_amount, currency, comment, manager_tg_id, "
        "photo_base64, photo_ext, retry_count "
        "FROM orders_outbox "
        "WHERE status = 'pending' "
        "ORDER BY id ASC LIMIT ?"
    )
    conn = await get_db_connection()
    try:
        cursor = await conn.execute(query, (limit,))
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        await conn.close()


async def mark_order_sent(order_id: int, onec_order_number: str) -> None:
    """Помечает заказ как успешно проведённый в 1С и сохраняет его номер."""
    query = (
        "UPDATE orders_outbox "
        "SET status = 'sent', onec_order_number = ?, "
        "last_error = NULL, updated_at = datetime('now') "
        "WHERE id = ?"
    )
    conn = await get_db_connection()
    try:
        await conn.execute(query, (onec_order_number, order_id))
        await conn.commit()
    finally:
        await conn.close()


async def record_order_failure(
    order_id: int,
    error_message: str,
    max_attempts: int,
) -> tuple[str, int]:
    """Увеличивает счётчик ошибок и при достижении лимита переводит заказ в error."""
    conn = await get_db_connection()
    try:
        cursor = await conn.execute(
            "SELECT retry_count FROM orders_outbox WHERE id = ?",
            (order_id,),
        )
        row = await cursor.fetchone()
        current_retries = int(row["retry_count"]) if row else 0
        new_retries = current_retries + 1
        new_status = "error" if new_retries >= max_attempts else "pending"

        update_sql = (
            "UPDATE orders_outbox "
            "SET retry_count = ?, status = ?, last_error = ?, "
            "updated_at = datetime('now') "
            "WHERE id = ?"
        )
        await conn.execute(
            update_sql,
            (new_retries, new_status, error_message[:500], order_id),
        )
        await conn.commit()
        return new_status, new_retries
    finally:
        await conn.close()


async def get_manager_orders_by_period(
    manager_tg_id: int,
    period: str,
) -> list[dict[str, Any]]:
    """Возвращает заказы менеджера за указанный период (today, week, month)."""
    period_modifiers = {
        "today": "start of day",
        "week": "-7 days",
        "month": "-30 days",
    }
    modifier = period_modifiers.get(period)
    if modifier is None:
        raise ValueError(f"Недопустимый период выборки: {period!r}")

    query = (
        "SELECT id, contract_number, client_name, total_amount, "
        "prepayment_amount, currency, status, onec_order_number, created_at "
        "FROM orders_outbox "
        "WHERE manager_tg_id = ? AND created_at >= datetime('now', ?) "
        "ORDER BY id DESC LIMIT 30"
    )
    conn = await get_db_connection()
    try:
        cursor = await conn.execute(query, (manager_tg_id, modifier))
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        await conn.close()


async def get_queue_stats() -> dict[str, int]:
    """Возвращает статистику очереди (количество pending, error и sent) для /health."""
    query = "SELECT status, COUNT(*) AS cnt FROM orders_outbox GROUP BY status"
    stats = {"pending": 0, "error": 0, "sent": 0}
    conn = await get_db_connection()
    try:
        cursor = await conn.execute(query)
        rows = await cursor.fetchall()
        for row in rows:
            status_key = str(row["status"])
            if status_key in stats:
                stats[status_key] = int(row["cnt"])
        return stats
    finally:
        await conn.close()


# --- Блок 2: Управление пользователями и ролями (RBAC) ---


async def get_user_role(telegram_id: int) -> str | None:
    """Возвращает роль активного пользователя ('owner', 'admin', 'manager') или None."""
    if telegram_id in settings.owner_ids:
        return "owner"

    conn = await get_db_connection()
    try:
        cursor = await conn.execute(
            "SELECT role, is_active FROM users WHERE telegram_id = ?",
            (telegram_id,),
        )
        row = await cursor.fetchone()
        if row and int(row["is_active"]) == 1:
            return str(row["role"])
        return None
    finally:
        await conn.close()


async def list_active_users() -> list[dict[str, Any]]:
    """Возвращает список всех активных пользователей с сортировкой по важности роли."""
    query = (
        "SELECT telegram_id, full_name, role, added_by, created_at "
        "FROM users WHERE is_active = 1 "
        "ORDER BY CASE role WHEN 'owner' THEN 1 WHEN 'admin' THEN 2 ELSE 3 END, "
        "created_at ASC"
    )
    conn = await get_db_connection()
    try:
        cursor = await conn.execute(query)
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        await conn.close()


async def add_or_update_staff(
    actor_tg_id: int,
    target_tg_id: int,
    full_name: str,
    new_role: str,
) -> tuple[bool, str]:
    """Добавляет или обновляет сотрудника (manager/admin) с защитой от изменения owner."""
    if new_role not in ("admin", "manager"):
        return False, "Можно назначать только роли 'manager' или 'admin'."

    if target_tg_id in settings.owner_ids:
        await log_security_event(
            actor_tg_id=actor_tg_id,
            action="BLOCKED_OWNER_MODIFY",
            target_tg_id=target_tg_id,
            details=f"Попытка изменить роль владельца на {new_role}",
        )
        return False, "⛔ Невозможно изменить права Владельца системы."

    conn = await get_db_connection()
    try:
        cursor = await conn.execute(
            "SELECT role FROM users WHERE telegram_id = ?",
            (target_tg_id,),
        )
        existing = await cursor.fetchone()
        if existing and str(existing["role"]) == "owner":
            await log_security_event(
                actor_tg_id=actor_tg_id,
                action="BLOCKED_OWNER_MODIFY",
                target_tg_id=target_tg_id,
                details="Попытка перезаписать запись владельца в БД",
            )
            return False, "⛔ Невозможно изменить права Владельца системы."

        upsert_sql = (
            "INSERT INTO users (telegram_id, full_name, role, is_active, added_by) "
            "VALUES (?, ?, ?, 1, ?) "
            "ON CONFLICT(telegram_id) DO UPDATE SET "
            "full_name = excluded.full_name, role = excluded.role, "
            "is_active = 1, added_by = excluded.added_by, "
            "updated_at = datetime('now')"
        )
        await conn.execute(
            upsert_sql,
            (target_tg_id, full_name[:100], new_role, actor_tg_id),
        )
        await conn.commit()
    finally:
        await conn.close()

    await log_security_event(
        actor_tg_id=actor_tg_id,
        action="USER_UPSERT",
        target_tg_id=target_tg_id,
        details=f"Назначена роль '{new_role}' ({full_name[:60]})",
    )
    return True, f"Сотрудник {full_name} (ID {target_tg_id}) назначен на роль '{new_role}'."


async def revoke_staff_access(actor_tg_id: int, target_tg_id: int) -> tuple[bool, str]:
    """Отзывает доступ у сотрудника, блокируя любые попытки удалить owner."""
    if target_tg_id in settings.owner_ids:
        await log_security_event(
            actor_tg_id=actor_tg_id,
            action="BLOCKED_OWNER_REVOKE",
            target_tg_id=target_tg_id,
            details="Попытка удалить Владельца из системы",
        )
        return False, "⛔ Запрещено удалять Владельца системы! Инцидент записан в журнал."

    conn = await get_db_connection()
    try:
        cursor = await conn.execute(
            "SELECT role, full_name, is_active FROM users WHERE telegram_id = ?",
            (target_tg_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return False, "Пользователь с таким ID не найден в базе."
        if str(row["role"]) == "owner":
            await log_security_event(
                actor_tg_id=actor_tg_id,
                action="BLOCKED_OWNER_REVOKE",
                target_tg_id=target_tg_id,
                details="Попытка деактивировать Владельца в БД",
            )
            return False, "⛔ Запрещено удалять Владельца системы!"
        if int(row["is_active"]) == 0:
            return False, "Доступ этого пользователя уже заблокирован."

        revoke_sql = (
            "UPDATE users SET is_active = 0, updated_at = datetime('now') "
            "WHERE telegram_id = ?"
        )
        await conn.execute(revoke_sql, (target_tg_id,))
        await conn.commit()
        staff_name = str(row["full_name"])
    finally:
        await conn.close()

    await log_security_event(
        actor_tg_id=actor_tg_id,
        action="USER_REVOKED",
        target_tg_id=target_tg_id,
        details=f"Отозван доступ у {staff_name}",
    )
    return True, f"Доступ для {staff_name} (ID {target_tg_id}) мгновенно заблокирован."
# --- Блок 3: Журнал аудита безопасности и режим DND владельца ---


async def log_security_event(
    actor_tg_id: int,
    action: str,
    target_tg_id: int | None = None,
    details: str = "",
) -> None:
    """Записывает событие безопасности в неубиваемый журнал аудита."""
    insert_sql = (
        "INSERT INTO security_audit_log (actor_tg_id, action, target_tg_id, details) "
        "VALUES (?, ?, ?, ?)"
    )
    conn = await get_db_connection()
    try:
        await conn.execute(
            insert_sql,
            (actor_tg_id, action, target_tg_id, details[:500]),
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_security_logs(days: int) -> list[dict[str, Any]]:
    """Возвращает записи журнала безопасности за последние N дней (3, 7 или 30)."""
    if days not in (3, 7, 30):
        raise ValueError("Допустимые периоды аудита: 3, 7 или 30 дней")

    select_sql = (
        "SELECT id, actor_tg_id, action, target_tg_id, details, created_at "
        "FROM security_audit_log "
        "WHERE created_at >= datetime('now', ?) "
        "ORDER BY id DESC LIMIT 50"
    )
    conn = await get_db_connection()
    try:
        cursor = await conn.execute(select_sql, (f"-{days} days",))
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        await conn.close()


async def set_owner_mute(owner_tg_id: int, duration_code: str) -> str:
    """Настраивает режим тишины (DND) для владельца: on, 1h, 4h, 1d, 3d, 7d, 30d, forever."""
    if owner_tg_id not in settings.owner_ids:
        raise PermissionError("Настраивать режим тишины может только Владелец.")

    durations_map: dict[str, timedelta] = {
        "1h": timedelta(hours=1),
        "4h": timedelta(hours=4),
        "1d": timedelta(days=1),
        "3d": timedelta(days=3),
        "7d": timedelta(days=7),
        "30d": timedelta(days=30),
    }

    mute_until_str: str | None = None
    is_forever = 0

    if duration_code == "on":
        status_text = "🔔 Оповещения безопасности ВКЛЮЧЕНЫ."
    elif duration_code == "forever":
        is_forever = 1
        status_text = (
            "🔇 Оповещения отключены НАВСЕГДА (до ручного включения). "
            "Журнал аудита продолжает вестись."
        )
    elif duration_code in durations_map:
        until_dt = datetime.now(timezone.utc) + durations_map[duration_code]
        mute_until_str = until_dt.strftime("%Y-%m-%d %H:%M:%S")
        status_text = (
            f"🔕 Оповещения отключены до {mute_until_str} UTC. "
            "Журнал аудита продолжает вестись."
        )
    else:
        raise ValueError(f"Неизвестный код паузы: {duration_code!r}")

    upsert_dnd_sql = (
        "INSERT INTO owner_alert_settings (owner_tg_id, mute_until, is_muted_forever, updated_at) "
        "VALUES (?, ?, ?, datetime('now')) "
        "ON CONFLICT(owner_tg_id) DO UPDATE SET "
        "mute_until = excluded.mute_until, "
        "is_muted_forever = excluded.is_muted_forever, "
        "updated_at = datetime('now')"
    )
    conn = await get_db_connection()
    try:
        await conn.execute(upsert_dnd_sql, (owner_tg_id, mute_until_str, is_forever))
        await conn.commit()
    finally:
        await conn.close()

    await log_security_event(
        actor_tg_id=owner_tg_id,
        action="OWNER_DND_CHANGE",
        target_tg_id=owner_tg_id,
        details=f"Режим оповещений изменён: {duration_code}",
    )
    return status_text


async def get_owner_mute_status(owner_tg_id: int) -> str:
    """Возвращает человекочитаемый статус уведомлений для конкретного владельца."""
    conn = await get_db_connection()
    try:
        cursor = await conn.execute(
            "SELECT mute_until, is_muted_forever FROM owner_alert_settings WHERE owner_tg_id = ?",
            (owner_tg_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return "🔔 Включены"
        if int(row["is_muted_forever"]) == 1:
            return "🔇 Отключены навсегда (только ручное включение)"
        if row["mute_until"]:
            until_dt = datetime.strptime(
                str(row["mute_until"]), "%Y-%m-%d %H:%M:%S"
            ).replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) < until_dt:
                return f"🔕 На паузе до {row['mute_until']} UTC"
        return "🔔 Включены"
    finally:
        await conn.close()


async def get_owners_for_security_push() -> list[int]:
    """Возвращает список ID владельцев, у которых сейчас не активен режим DND."""
    now_utc = datetime.now(timezone.utc)
    active_owners: list[int] = list()

    conn = await get_db_connection()
    try:
        for owner_id in settings.owner_ids:
            cursor = await conn.execute(
                "SELECT mute_until, is_muted_forever FROM owner_alert_settings WHERE owner_tg_id = ?",
                (owner_id,),
            )
            row = await cursor.fetchone()
            if not row:
                active_owners.append(owner_id)
                continue
            if int(row["is_muted_forever"]) == 1:
                continue
            if row["mute_until"]:
                until_dt = datetime.strptime(
                    str(row["mute_until"]), "%Y-%m-%d %H:%M:%S"
                ).replace(tzinfo=timezone.utc)
                if now_utc < until_dt:
                    continue
            active_owners.append(owner_id)
    finally:
        await conn.close()

    return active_owners
