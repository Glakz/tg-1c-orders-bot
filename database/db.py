"""Модуль инициализации и подключения к локальной базе данных SQLite (режим WAL)."""

import aiosqlite
from core.config import settings


CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS orders_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL UNIQUE,
    contract_number TEXT NOT NULL,
    client_name TEXT NOT NULL,
    client_phone TEXT NOT NULL,
    total_amount REAL NOT NULL,
    prepayment_amount REAL NOT NULL DEFAULT 0.0,
    currency TEXT NOT NULL DEFAULT 'BYN',
    comment TEXT NOT NULL DEFAULT '',
    manager_tg_id INTEGER NOT NULL,
    photo_base64 TEXT NOT NULL,
    photo_ext TEXT NOT NULL DEFAULT 'jpg',
    status TEXT NOT NULL DEFAULT 'pending',
    retry_count INTEGER NOT NULL DEFAULT 0,
    onec_order_number TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders_outbox(status);
CREATE INDEX IF NOT EXISTS idx_orders_contract ON orders_outbox(contract_number);
CREATE INDEX IF NOT EXISTS idx_orders_manager_created ON orders_outbox(manager_tg_id, created_at);

CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'manager')),
    is_active INTEGER NOT NULL DEFAULT 1,
    added_by INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS security_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_tg_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    target_tg_id INTEGER,
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_audit_created ON security_audit_log(created_at);

CREATE TABLE IF NOT EXISTS owner_alert_settings (
    owner_tg_id INTEGER PRIMARY KEY,
    mute_until TEXT,
    is_muted_forever INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


async def get_db_connection() -> aiosqlite.Connection:
    """Открывает асинхронное соединение с SQLite и включает режим WAL."""
    conn = await aiosqlite.connect(settings.db_path)
    conn.row_factory = aiosqlite.Row
    await conn.execute("PRAGMA journal_mode=WAL;")
    await conn.execute("PRAGMA synchronous=NORMAL;")
    await conn.execute("PRAGMA busy_timeout=5000;")
    return conn


async def init_db() -> None:
    """Создаёт таблицы, выполняет мягкие миграции и синхронизирует владельцев из .env."""
    conn = await get_db_connection()
    try:
        await conn.executescript(CREATE_TABLES_SQL)

        # Мягкая миграция колонки currency для существующей БД
        cursor = await conn.execute("PRAGMA table_info(orders_outbox)")
        columns = {str(row["name"]) for row in await cursor.fetchall()}
        if "currency" not in columns:
            await conn.execute(
                "ALTER TABLE orders_outbox ADD COLUMN currency TEXT NOT NULL DEFAULT 'BYN'"
            )

        # Гарантируем, что все OWNER_IDS из .env всегда активны в роли owner
        for owner_id in settings.owner_ids:
            await conn.execute(
                """
                INSERT INTO users (telegram_id, full_name, role, is_active, added_by)
                VALUES (?, 'Владелец (.env)', 'owner', 1, 0)
                ON CONFLICT(telegram_id) DO UPDATE SET
                    role = 'owner',
                    is_active = 1,
                    updated_at = datetime('now')
                """,
                (owner_id,),
            )

        for admin_id in settings.admin_ids:
            if admin_id in settings.owner_ids:
                continue
            await conn.execute(
                """
                INSERT OR IGNORE INTO users (telegram_id, full_name, role, is_active, added_by)
                VALUES (?, 'Админ (.env)', 'admin', 1, 0)
                """,
                (admin_id,),
            )

        for manager_id in settings.manager_ids:
            if manager_id in settings.owner_ids or manager_id in settings.admin_ids:
                continue
            await conn.execute(
                """
                INSERT OR IGNORE INTO users (telegram_id, full_name, role, is_active, added_by)
                VALUES (?, 'Менеджер (.env)', 'manager', 1, 0)
                """,
                (manager_id,),
            )

        await conn.commit()
    finally:
        await conn.close()
