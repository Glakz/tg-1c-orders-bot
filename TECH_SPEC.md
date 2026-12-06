# Технический паспорт проекта (Disaster Recovery Blueprint)

**Проект:** Telegram-бот приёма заказов с отказоустойчивой интеграцией в 1С:Предприятие 8.3  
**Репозиторий:** `Glakz/tg-1c-orders-bot` (ветка `main`)

---

## 1. Архитектура и поток данных

```text
[Менеджер / Владелец в Telegram]
        │  (aiogram 3, FSM + Middlewares: RBAC & Throttling)
        ▼
[SQLite WAL: orders_outbox.db]  ◄── Transactional Outbox (статус: pending)
        │
        ▼  (Фоновый воркер services/outbox_worker.py: ретраи до 5 раз, backoff)
[Async HTTP Client (httpx, Basic Auth)]
        │  POST /v1/orders (JSON + Base64 JPEG + UUID request_id)
        │  GET  /v1/summary?period=today|week|month
        ▼
[Веб-сервер Apache 2.4 / IIS] ──► [1С:Предприятие 8.3: HTTP-сервис BotAPI]
                                        ├─ Проверка идемпотентности (RequestID)
                                        ├─ Поиск/создание Контрагента по телефону
                                        ├─ Проведение Документ.ЗаказПокупателя
                                        └─ Запись скана в РегистрСведений.ФайлыЗаказов
```

---

## 2. Стек и системные зависимости

* **ОС сервера:** Ubuntu 22.04/24.04 LTS или Debian 12+ (`python3`, `python3-venv`, `python3-pip`, `systemd`).
* **Python 3.12+:** `aiogram==3.x`, `httpx`, `pydantic>=2.0`, `pydantic-settings`, `aiosqlite`, `Pillow`, `phonenumbers`.
* **1С:Предприятие 8.3 (8.3.20+):** платформа 1С + веб-расширение `wsap24.so` (Apache 2.4 на Linux) или `wsisapi.dll` (IIS на Windows).

---

## 3. Структура БД SQLite (`orders_outbox.db`, режим `WAL`)

1. **`orders_outbox`** — очередь гарантированной доставки:
   * `id` (PK), `request_id` (TEXT UNIQUE, UUID идемпотентности), `contract_number`, `client_name`, `client_phone` (E.164), `total_amount`, `prepayment_amount`, `currency` (по умолчанию `BYN`), `comment`, `manager_tg_id`, `photo_base64`, `photo_ext`, `status` (`pending` / `sent` / `error`), `retry_count`, `last_error`, `onec_order_number`, `created_at`, `updated_at`.
2. **`staff_users`** — ролевая матрица доступа (RBAC):
   * `telegram_id` (PK), `full_name`, `role` (`owner` / `admin` / `manager`), `is_active` (1/0), `added_by`, `created_at`.
3. **`security_audit_log`** — журнал безопасности:
   * `id` (PK), `event_type`, `actor_tg_id`, `target_tg_id`, `details`, `created_at`.
4. **`system_settings`** — системные флаги:
   * `key` (PK, например `dnd_until` для режима тишины), `value`.

---

## 4. Спецификация стороны 1С:Предприятие 8.3

Артефакты хранятся в папке `1c/` (`BotAPI_config.cf` — выгрузка конфигурации, `BotAPI.bsl` — исходный код модуля):

* **Объекты метаданных 1С:**
  * Справочник `Контрагенты` (реквизит `Телефон` — Строка 20).
  * Документ `ЗаказПокупателя` (реквизиты: `RequestID` Строка 36 с индексом, `НомерДоговора` Строка 50, `Контрагент` СправочникСсылка.Контрагенты, `ТелефонКлиента` Строка 20, `СуммаЗаказа` Число 15.2, `СуммаПредоплаты` Число 15.2, `Комментарий` Строка 500, `TelegramIDМенеджера` Строка 20, `Статус` ПеречислениеСсылка.СтатусыЗаказов).
  * Регистр сведений `ФайлыЗаказов` (измерение `Заказ` ДокументСсылка.ЗаказПокупателя; ресурсы `ДанныеФайла` ХранилищеЗначения, `РасширениеФайла` Строка 10).
  * Роль `БотСервис` (права на чтение/запись/проведение указанных объектов + запуск HTTP-сервиса `BotAPI`).
  * Пользователь ИБ `БотСервис` (пароль строго латиница + цифры без спецсимволов `:`, `@`, `/`).
* **HTTP-сервис `BotAPI` (корневой URL: `bot_api`):**
  * `POST /v1/orders` -> `ordersPOST`: принимает JSON, проверяет дубль по `RequestID`, ищет/создаёт контрагента, проводит `ЗаказПокупателя` в транзакции, сохраняет Base64-фото в `ФайлыЗаказов`, возвращает `{"status": "ok", "order_number": "...", "is_duplicate": false}`.
  * `GET /v1/summary?period=today|week|month` -> `summaryGET`: агрегирует проведённые заказы, возвращает `{"status": "ok", "period": "...", "orders_count": 0, "total_sum": 0, "prepayment_sum": 0}`.

---

## 5. Ключевые правила безопасности и валидации

* **RBAC & DND:** `OWNER_IDS` из `.env` имеют неприкасаемый корневой доступ; `admin` не может изменять `owner`; при любом изменении прав или рестарте бота отправляется пуш владельцам (если не активен `dnd_until`).
* **Валидация ввода:**
  * Договор: верхний регистр, запрет пробелов, жёсткая блокировка дублей с нормализацией визуально похожих символов (кириллица/латиница и `I`/`1`).
  * Телефон: парсинг и форматирование в E.164 через Google `phonenumbers` (регион по умолчанию `BY`).
  * Суммы: строго числа (`> 0` для заказа, `0 <= prepay <= total` для предоплаты), выбор валюты (`BYN`, `RUB`, `USD`, `EUR` и др.; при валюте `!= BYN` добавляется тег `[Валюта: XXX]` в комментарий для 1С).
  * Фото: лимит 15 МБ и `40M` пикселей, пересборка с нуля в JPEG (`max 1280px`) через `Pillow` (удаление EXIF и защита от вшитых пейлоадов).

---

## 6. Пошаговое аварийное восстановление с нуля (Disaster Recovery)

1. **Клонировать репозиторий и развернуть окружение:**
   ```bash
   git clone <URL_приватного_репозитория> /opt/tg_1c_orders_bot
   cd /opt/tg_1c_orders_bot
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. **Создать и защитить `.env`:**
   ```bash
   cp .env.example .env && chmod 600 .env
   # Заполнить BOT_TOKEN, OWNER_IDS, ONEC_BASE_URL, ONEC_USER, ONEC_PASSWORD
   ```
3. **Поднять 1С и веб-сервер (Apache):**
   * Загрузить `1c/BotAPI_config.cf` в ИБ 1С, создать пользователя `БотСервис` с ролью `БотСервис`, опубликовать HTTP-сервис `BotAPI` на Apache/IIS.
   * На Linux с Docker-контейнером Apache:
     ```bash
     sudo docker start 1c-apache && sudo docker exec 1c-apache service apache2 start
     ```
4. **Запустить фоновую службу `systemd`:**
   ```bash
   sudo cp deploy/tg_1c_bot.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now tg_1c_bot
   ```
