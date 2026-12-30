# Finance Tracker

Owner-only Telegram-бот и Telegram Mini App для личного учёта финансов.
Данные хранятся в SQLite, а интерфейс TMA объединяет обзор, историю, долги,
криптоактивы и подписки.

**Статус:** 1.2.0
**Лицензия:** [MIT](LICENSE)

## Возможности

- Захват операций текстом без ИИ: `600р ВкусВилл` и `такси 450` — расходы,
  `+600р зарплата` — доход. Сумма без описания (`600`) попадает на проверку.
  Если текст неоднозначен, бот предложит ручной ввод или обратится к ИИ.
- Ручной ввод: `/manual` в Telegram и новая операция из «Истории» в TMA работают
  без `OPENROUTER_API_KEY`.
- Опциональный ИИ-захват: текст, фото и PDF чеков разбираются через OpenRouter.
  Без `OPENROUTER_API_KEY` ручной ввод и TMA продолжают работать.
- Правка, подтверждение, soft delete и восстановление операций.
- Обзор месяца, история с фильтрами и поиском, недельный бюджет.
- Долги: кредиты, личные долги, платежи, корректировка остатка и прогноз.
- Отдельные разделы для криптоактивов и регулярных подписок.
- Вечернее напоминание со сводкой дня и операциями, требующими проверки.

## Архитектура

- `finance_bot/` — Python 3.11+, aiogram, aiohttp, SQLite/aiosqlite.
- `tma/` — React 19, TypeScript, Vite, `tg-mini-app-uikit`, Recharts.
- `finance_bot/api/` — owner-only API с проверкой Telegram `initData`.
- `tma/dist/` — production bundle, который раздаёт aiohttp-сервер.
- `/api/integrations/finance/*` — owner-only read-only маршруты для локального
  Finance MCP (`finance_mcp/`).
- Docker mock-профиль (`tools/mock_tma_server.py` + `tools/seed_mock_database.py`) —
  безопасный локальный просмотр TMA на настоящем API и mock-базе без Telegram.

## Локальный запуск

Нужны Python 3.11+; Node.js 22 — только для TMA (версия из CI).

### 1. Окружение и зависимости

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

Для macOS/Linux: `python3 -m venv .venv`, `source .venv/bin/activate`,
`pip install -r requirements-dev.txt`. `requirements-dev.txt` подключает
`requirements.txt` и добавляет pytest, ruff и coverage.

### 2. Локальный `.env`

```powershell
Copy-Item .env.example .env
```

Для macOS/Linux — `cp .env.example .env`.

`.env` перечислен в `.gitignore`, в репозитории лежит только `.env.example` с
заглушками. Свои токены и ключи держи только в локальном `.env`: не коммить
его, не вставляй значения в issues, pull request'ы и документацию.

Обязательные переменные (без них `validate_config()` не даст процессу
запуститься):

- `BOT_TOKEN` — токен отдельного dev-бота из @BotFather, формат `<id>:<ключ>`;
- `ALLOWED_USER_ID` — твой Telegram user id, положительное число.

Необязательные:

- `OPENROUTER_API_KEY` — только для AI-захвата; `/manual` и TMA работают без него;
- `FINANCE_AGENT_TOKEN` — отдельный секрет для MCP (`/mcp` и read-only маршрутов
  интеграции), не `BOT_TOKEN`; один токен для чтения и записи (см. ниже);
- `TMA_URL` — локально можно оставить пустым или указать `http://localhost:5173`;
- `PORT` — порт локального API, по умолчанию `8080`;
- `TIMEZONE`, `PRIMARY_MODEL`, `FALLBACK_MODEL`, `BACKUP_*` — значения по умолчанию
  уже прописаны в `.env.example`.

Пути из `.env.example` рассчитаны на Railway (`/data/...`). Для локальной базы
замени их:

```dotenv
DB_PATH=./finance.db
DB_REQUIRE_PERSISTENT_DIR=0
BACKUP_DIR=./backups/daily
```

### 3. Запуск бота и API

```powershell
python -m finance_bot.main
```

Один процесс поднимает всё локальное окружение: читает `.env`, подключается к
Telegram, поднимает owner-only API на `0.0.0.0:$PORT` (по умолчанию `8080`),
включает планировщик бэкапов и напоминаний и начинает polling. Успешный старт
видно в логе по строкам `Бот @<username> (id=<id>) запущен` и
`Запускаю polling`. Остановка — `Ctrl+C`.

Если в логе `Некорректная конфигурация: ...` — в `.env` не хватает
`BOT_TOKEN`/`ALLOWED_USER_ID` или неверен их формат.

> ⚠️ Не запускай локальную копию с production-токеном. Два поллера на одном
> токене конфликтуют (`TelegramConflictError`), и апдейты случайно делятся
> между ними. Заведи отдельного dev-бота в @BotFather, используй его токен и
> локальный `DB_PATH`. По логу `Бот @<username> (id=<id>) запущен` проверь, что
> подключился именно dev-бот.

Основные команды Telegram-бота:

- `/start` — справка и запуск;
- `/manual` — пошаговый ввод операции без ИИ;
- `/dashboard` — сводка и ссылка на TMA;
- `/budget` — статус недельного бюджета;
- `/balance` — деньги на руках; `/balance 15000` — задать новый якорь;
- `/list` (или `/список`) — разобрать следующий скриншот как список трат за день;
- `/note текст` — заметка к операции (ответом на подтверждение);
- `/export` — выгрузить операции или копию базы;
- `/backup` — получить копию базы за нужный день;
- `/remind 21:30` — время вечернего пинга;
- `/cancel` — отменить ручной ввод.

Меню «/» регистрируется ботом на старте (`set_my_commands`) только для чата владельца.

## MCP: чтение и запись

Finance Tracker предоставляет удалённый MCP-эндпоинт `POST /mcp`
(Streamable HTTP, без состояния) и локальный STDIO-мост `finance_mcp/`.
Оба используют один секрет `FINANCE_AGENT_TOKEN`; он открывает чтение и,
если запись включена, запись операций, личных долгов, кредитов и карт,
якоря остатка денег и настроек недельного бюджета. Не используй `BOT_TOKEN`, не храни
токен в Git, файлах проекта и переписке.

### Удалённый `/mcp`

Адрес production-сервиса: `https://worker-production-08a9.up.railway.app/mcp`
(для своего окружения подставь `<домен>`).

Подключение клиента по URL: адрес `https://<домен>/mcp`, заголовок
`Authorization: Bearer <значение FINANCE_AGENT_TOKEN>`. Значение токена клиент
берёт из своего окружения, в конфиг и файлы проекта его не записывай.

- Запрос — `POST /mcp` с `Authorization: Bearer <FINANCE_AGENT_TOKEN>` и
  `Content-Type: application/json`. Тело — одно JSON-RPC-сообщение (объект);
  пакеты (массив) не поддерживаются.
- Если `FINANCE_AGENT_TOKEN` не задан на сервере, ответ —
  `503 integration_not_configured`. Если заголовка нет или токен неверный —
  `401 invalid_agent_token`.
- `GET /mcp` и `DELETE /mcp` отвечают `405`: сессий, SSE-потока, серверных
  уведомлений, ресурсов и промптов нет.
- `FINANCE_MCP_HTTP_ENABLED` (по умолчанию `1`): `0` выключает `/mcp`
  (`404` на `POST`, `GET` и `DELETE`), остальные маршруты (`/health`,
  API, TMA) продолжают работать.
- `FINANCE_MCP_ALLOWED_ORIGINS` — разрешённые значения заголовка `Origin`
  через запятую. Запрос с `Origin` не из списка получает
  `403 origin_not_allowed`; запрос без `Origin` (серверный клиент) разрешён.
  Пустое значение — только запросы без `Origin`.
- Ограничения: тело до 64 КиБ (`413`), не `application/json` — `415`,
  битый JSON — `400`, не больше 60 запросов в минуту на процесс (`429`).
  Лимит хранится в памяти процесса и общий для всех клиентов.
- Версии протокола: legacy `initialize` (`2024-11-05`, `2025-03-26`,
  `2025-06-18`, `2025-11-25`) и modern `2026-07-28` (`server/discover`
  и `_meta`). Уведомление без `id` получает `202` без тела.

Инструменты чтения (`readOnlyHint: true`, `destructiveHint: false`):

| Инструмент | Вход | Что возвращает |
|---|---|---|
| `finance_get_week` | `week_start` — необязательный понедельник `YYYY-MM-DD` | агрегаты недели по записанным операциям |
| `finance_get_snapshot` | — | текущий денежный и долговой снимок на дату |
| `finance_list_operations` | `date_from`, `date_to` (обязательны, не более 31 дня), `type`, `category`, `needs_review`, `cursor` | страница до 40 активных операций |
| `finance_list_categories` | — | `expense`, `income`, `archived_expense` |
| `finance_get_operation` | `id`, `include_deleted` (по умолчанию `false`) | операция, аннотации карты, `links`, `deleted` |
| `finance_list_personal_debts` | `status` (`open` / `closed`, необязательно), `archived` (по умолчанию `false`) | личные долги как в `GET /api/personal-debts` |
| `finance_get_personal_debt` | `id` | личный долг и журнал выдач и возвратов `payments`; архивный тоже читается |
| `finance_list_debts` | `status` (`active` / `closed`, необязательно), `archived` (по умолчанию `false`) | кредиты и кредитные карты с прогнозом и прогрессом как в `GET /api/debts` |
| `finance_get_debt` | `id` | кредит или карта с прогнозом и историей `history`; архивный тоже читается |
| `finance_get_debts_summary` | — | итоги, прогресс и кривая по месяцам как в `GET /api/debts/summary` |
| `finance_get_balance` | — | текущий остаток денег с якорем как в `GET /api/balance`; без якоря `{"has_anchor": false}` |
| `finance_get_balance_history` | `date_from`, `date_to` | дневные снимки остатка как в `GET /api/balance/history`; начало не позже конца, период короче 366 дней |
| `finance_get_budget` | `week_start` — необязательный понедельник `YYYY-MM-DD` | недельный бюджет как в `GET /api/budget`; не понедельник и будущая неделя отклоняются; чтение текущей недели может создать её снимок, как `GET /api/budget` |
| `finance_get_budget_settings` | — | сохранённые лимиты бюджета как в `GET /api/budget/settings` |
| `finance_list_subscriptions` | `status` (`active` / `cancelled`, по умолчанию `active`) | подписки как в `GET /api/subscriptions`: признак `due`, `monthly_cost`, `yearly_cost`, `month_expenses`, `share_percent` и `upcoming` |
| `finance_get_upcoming` | — | ближайшие платежи по подпискам и долгам за 7 дней как в `GET /api/upcoming`, включая `errors` недоступных источников |
| `finance_get_summary` | `month` — необязательный `YYYY-MM` | сводка за период как в `GET /api/summary`: итоги, средние за день, `review_count`, дни и категории; при заданном якоре остатка используется период от якоря, иначе месяц (по умолчанию текущий) |
| `finance_get_category_comparison` | `month` — необязательный `YYYY-MM` | сравнение категорий расходов с предыдущим периодом как в `GET /api/analytics/categories` |
| `finance_search_operations` | `date_from`, `date_to` (не более 3660 дней), `date`, `type`, `category`, `category_null`, `q` (до 100 символов), `needs_review`, `deleted`, `cursor` | поиск операций как в `GET /api/operations`: страница до 40 операций, `next_cursor`, итоги и аннотации карты |
| `finance_get_crypto` | — | криптоактивы, последние операции и видимость обзора как в `GET /api/crypto` |

Запись операций включается переменной `FINANCE_MCP_WRITE_ENABLED=1`; по
умолчанию она выключена (`0`). При `0` инструментов записи нет в
`tools/list`, а прямой вызов возвращает `isError: true` с
`{"error": "write_disabled"}` и ничего не меняет.

Инструменты записи (`readOnlyHint: false`, `idempotentHint: true`; у всех
обязательный `idempotency_key` — строка 8–100 символов из
`[A-Za-z0-9._:-]`):

| Инструмент | `destructiveHint` | Вход и поведение |
|---|---|---|
| `finance_create_operation` | `false` | обязательны `type` и `amount` (строкой); для расхода и дохода нужна `category`, для перевода — `transfer_direction`. Также `op_date`, `comment`, `account`, `transfer_direction`, `dry_run`, `allow_duplicate`. Валидация как в TMA. Если найден возможный дубль и `allow_duplicate` не `true`, ничего не создаётся: ответ `possible_duplicate` с `duplicate_id` и `duplicate`. Комментарий с `#кредитка_` идёт карточным путём и двигает долг карты. Новый расход отправляет уведомление о бюджете, как TMA. |
| `finance_update_operation` | `false` | обязательны `id` и `changes` (минимум одно поле из `operation_patch`), необязательные `expected` и `dry_run`. Строже TMA: итоговая дата не в будущем; если меняются категория или тип, итоговая категория расхода/дохода должна быть активной. Расхождение `expected` с текущими значениями — `conflict` без изменений. |
| `finance_confirm_operation` | `false` | `id`; снимает `needs_review`. Повтор безопасен. |
| `finance_delete_operation` | `true` | `id`, `confirm`. Без `confirm: true` ничего не удаляет и возвращает `confirmation_required` с предпросмотром `operation` (и `links`, если они есть). С `true` — мягкое удаление; уже удалённая операция отвечает `deleted: true`, `already_deleted: true`. `links` предупреждают, что связанные долги или крипта могут требовать отдельной правки. |
| `finance_restore_operation` | `false` | `id`; восстанавливает мягко удалённую операцию. Активная отвечает `restored: false`, `already_active: true`. |
| `finance_create_personal_debt` | `false` | обязательны `person`, `direction` (`owed_to_me` / `i_owe`), `principal` (строкой); также `opened_at`, `due_date`, `comment`, `dry_run`. Операций не создаёт и остаток денег не меняет. |
| `finance_update_personal_debt` | `false` | обязательны `id` и `changes` (минимум одно поле из `personal_debt_patch`), необязательные `expected` и `dry_run`. `principal` не может быть меньше остатка; расхождение `expected` — `conflict`. Закрытие (`status: closed` и при желании `balance: 0.00`) не создаёт операций и не меняет остаток денег. |
| `finance_set_personal_debt_archived` | `false` | `id`, `archived` (обязательный boolean), `dry_run`. Прячет или возвращает долг из архива, не меняя `status`, `balance` и историю; операций не создаёт. Повтор текущего состояния отвечает `already_archived` / `already_active`. |
| `finance_pay_personal_debt` | `false` | `id`, `amount` (строкой); также `date`, `cash_effect` (`movement` / `already_in_balance`, по умолчанию `movement`), `payment_type` (только `regular`), `dry_run`. `movement` создаёт перевод «Возврат долга: <person>» и меняет остаток денег; `already_in_balance` операцию не создаёт. Повтор с тем же ключом не создаёт второй платёж. |
| `finance_create_debt` | `false` | обязательны `creditor` и `principal` (строкой); `kind` (`loan` / `credit_card`, по умолчанию `loan`), для карты обязателен `card_tag`; также `loan_name`, `contract_ref`, `rate`, `min_payment`, `next_payment_amount`, `opened_at`, `next_payment_date`, `priority`, `due_date`, `maturity_date`, `dry_run`. Операций не создаёт и остаток денег не меняет. Повтор тега карты — `conflict`. |
| `finance_update_debt` | `false` | обязательны `id` и `changes` (минимум одно поле из `debt_patch`), необязательные `expected` и `dry_run`. `principal` не может быть меньше остатка; разные `due_date` и `maturity_date` — `invalid_tool_request`; расхождение `expected` — `conflict`. Операций не создаёт и остаток денег не меняет. |
| `finance_adjust_debt_balance` | `false` | `id`, `balance` (строкой), `reason` (обязателен); также `date` (по умолчанию сегодня), `dry_run`. Пишет одну запись `adjustment` в историю долга, операций не создаёт и остаток денег не меняет; остаток кредита 0 закрывает кредит. Остаток кредита больше `principal` — `invalid_tool_request`, у карты превышение допустимо; архивный долг — `debt_rule_violation`. `dry_run` показывает `before`, `after` и `difference`. |
| `finance_set_debt_archived` | `false` | `id`, `archived` (обязательный boolean), `dry_run`. Прячет или возвращает кредит или карту из архива, не меняя остаток, статус и историю; операций не создаёт. Повтор текущего состояния отвечает `already_archived` / `already_active`. |
| `finance_pay_debt` | `false` | `id`, `amount` (строкой); также `principal_amount` (необязательно, часть в теле), `date`, `payment_type` (`regular` / `early`), `cash_effect` (`movement` / `already_in_balance`, по умолчанию `movement`), `dry_run`. `movement` создаёт расход «Платёж по кредиту …» и меняет остаток денег; `already_in_balance` операцию не создаёт. Повтор с тем же ключом не создаёт второй платёж и операцию. |
| `finance_set_balance_anchor` | `false` | обязательны `amount` (строкой, допускается минус) и `idempotency_key`; также `anchor_date` (по умолчанию сегодня, не в будущем) и `dry_run`. Меняет точку отсчёта остатка денег; операции не создаёт и не меняет. Повтор с тем же ключом не переставляет якорь заново. `dry_run` показывает якорь и остаток до и новый якорь с расчётным остатком после. |
| `finance_update_budget_settings` | `false` | обязательны `overall_limit` (строкой) и `idempotency_key`; также `categories` (список уникальных `{category, limit}`, `limit` строкой или `null`) и `dry_run`. Меняет шаблон и снимок текущей недели; новый лимит можно задать только для активной категории или категории из текущих настроек, архивные можно сохранить или удалить. `dry_run` показывает настройки до и после. |
| `finance_create_subscription` | `false` | обязательны `title`, `amount` (строкой), `period` (`monthly` / `yearly`), `next_charge`; также `category`, `comment`, `dry_run`. Операций не создаёт и остаток денег не меняет. |
| `finance_update_subscription` | `false` | обязательны `id` и `changes` (минимум одно поле из `subscription_patch`), необязательные `expected` и `dry_run`. Возобновление отменённой (`status: active`) сдвигает `next_charge` вперёд, как TMA; расхождение `expected` — `conflict`. Операций не создаёт. |
| `finance_cancel_subscription` | `false` | `id`, `dry_run`. Переводит подписку в `cancelled` без физического удаления; повторная отмена отвечает `already_cancelled: true`, отсутствующая — `not_found`. Операций не создаёт. |
| `finance_charge_subscription` | `false` | обязательны `id` и `confirmed` (boolean); также `op_date` (по умолчанию `next_charge`) и `dry_run`. При `confirmed: true` создаёт расход «Подписки» (если его ещё нет за эту дату) и меняет остаток денег; при `confirmed: false` расход не создаёт. В обоих случаях сдвигает `next_charge` вперёд; повтор с тем же ключом не списывает второй раз. |
| `finance_create_crypto_transaction` | `false` | обязательны `asset` (латинский тикер), `quantity_delta` и `rub_amount` (строками); также `op_date` (по умолчанию сегодня), `comment`, `dry_run`. Положительная дельта — покупка (перевод рублей `out`), отрицательная — продажа (`in`); создаёт перевод со `source = "tma-крипта"` и двигает остаток актива, как `POST /api/crypto/transactions`. Продажа сверх остатка отклоняется. Повтор с тем же ключом не создаёт второй перевод и движение остатка. |
| `finance_set_crypto_holding` | `false` | обязательны `asset` и `quantity` (неотрицательная строка, `0` допустим); также `dry_run`. Устанавливает остаток актива; отсутствующий актив создаётся, как в TMA. Операций не создаёт и остаток денег не меняет. |
| `finance_delete_crypto_transaction` | `true` | `id`, `confirm`, `dry_run`. Без `confirm: true` ничего не удаляет и возвращает `confirmation_required` с предпросмотром операции и остатка. С `confirm: true` откатывает остаток актива и мягко удаляет связанный перевод рублей, как `DELETE /api/crypto/transactions/{id}`; повтор с новым ключом — `not_found`. |
| `finance_set_crypto_overview_visibility` | `false` | обязателен `visible` (boolean); также `dry_run`. Показывает или скрывает блок крипты в обзоре, как `PATCH /api/crypto/overview`. Операций не создаёт и балансы не меняет. |

`dry_run: true` у создания, правки и платежа операций, личных долгов и
кредитов, подписок, крипты, архивации, возврата, корректировки, установки якоря
остатка, списания подписки и правки настроек бюджета выполняет валидацию,
возвращает предпросмотр (для правки, архивации, возврата, корректировки, правки
подписок, настроек бюджета, остатка крипты и видимости обзора — состояние до и
после, для возврата, платежа по кредиту и списания подписки —
`operation_created`, для корректировки — `difference`, для якоря — состояние до
и после с расчётным остатком после, для криптооперации — операцию перевода и
прогноз остатка актива, для удаления криптооперации — откат остатка), но не
пишет данные и не сохраняет ключ идемпотентности.

Идемпотентность: ключ хранится в `api_idempotency` как
`mcp:<инструмент>:<idempotency_key>` 24 часа, как у TMA. Повтор с тем же
ключом и теми же аргументами возвращает сохранённый результат с
`"replayed": true` без второй записи; тот же ключ с другими аргументами —
`{"error": "idempotency_conflict"}`. Ошибки валидации ключ не занимают.
Коды ошибок инструментов: `invalid_tool_request`, `write_disabled`,
`not_found`, `possible_duplicate`, `confirmation_required`, `conflict`,
`idempotency_conflict`, `debt_rule_violation`, `card_not_found`,
`internal_error`; неизвестный инструмент возвращает JSON-RPC ошибку
`-32601`.

Аудит: каждая попытка вызова инструмента записи (успех, повтор, отказ,
ошибка, включая `dry_run`) пишет одну INFO-строку в лог:

```text
mcp_write tool=<имя> outcome=<ok|replayed|rejected|error> code=<код или -> operation_id=<id или -> key_hash=<8 шестнадцатеричных символов>
```

Для инструментов личных долгов, кредитов и кредитных карт вместо
`operation_id` пишутся `operation_id=-` и `entity_id=<id долга или ->`.
У инструментов остатка денег и бюджета `operation_id=-` без `entity_id`.
У инструментов подписок `operation_id` — id созданной операции списания или `-`.
У инструментов крипты пишутся `operation_id` (id перевода рублей по операции
крипты или `-`) и `entity_id` (id криптооперации или `-`).

`outcome` равен `ok` при успехе, `replayed` при повторе по ключу,
`rejected` при ошибке инструмента, `error` при `internal_error`. `code` —
код ошибки или `-`, `operation_id` — id операции или `-`, `key_hash` —
первые 8 символов SHA-256 ключа идемпотентности, или `-`, если ключ не передан или неверен. Токен, полный ключ, суммы,
комментарии, имена людей и заметки в лог не попадают.

### STDIO-мост

`python -m finance_mcp` из корня репозитория запускает локальный
STDIO-мост. Он не ходит в базу сам: `tools/list` и `tools/call`
проксируются на `POST {FINANCE_API_URL}/mcp` с тем же
`Authorization: Bearer <FINANCE_AGENT_TOKEN>`, а `initialize`,
`server/discover`, `ping` и `shutdown` обрабатываются локально. Список
инструментов определяет сервер: при `FINANCE_MCP_WRITE_ENABLED=0` это
двадцать инструментов чтения, при `1` — все сорок четыре.

Переменные окружения моста:

- `FINANCE_API_URL` — базовый URL сервера, по умолчанию
  `http://127.0.0.1:8080`. Вне loopback обязателен HTTPS, редиректы
  запрещены.
- `FINANCE_AGENT_TOKEN` — тот же секрет, что на сервере. Без него
  `tools/call` возвращает `integration_not_configured`, а `tools/list`
  показывает локальный список из двадцати инструментов чтения.

Пример для пользовательского `config.toml` Codex (учитывай, что инструменты
записи работают только при включённом на сервере `FINANCE_MCP_WRITE_ENABLED`;
если запись не нужна, убери двадцать четыре инструмента записи из `enabled_tools`):

```toml
[mcp_servers.finance_tracker]
command = "C:\\Python313\\python.exe"
args = ["-m", "finance_mcp"]
cwd = '<путь к репозиторию Finance-Tracker>'
enabled = true
enabled_tools = [
  "finance_get_week",
  "finance_get_snapshot",
  "finance_list_operations",
  "finance_list_categories",
  "finance_get_operation",
  "finance_list_personal_debts",
  "finance_get_personal_debt",
  "finance_list_debts",
  "finance_get_debt",
  "finance_get_debts_summary",
  "finance_get_balance",
  "finance_get_balance_history",
  "finance_get_budget",
  "finance_get_budget_settings",
  "finance_list_subscriptions",
  "finance_get_upcoming",
  "finance_get_summary",
  "finance_get_category_comparison",
  "finance_search_operations",
  "finance_get_crypto",
  "finance_create_operation",
  "finance_update_operation",
  "finance_confirm_operation",
  "finance_delete_operation",
  "finance_restore_operation",
  "finance_create_personal_debt",
  "finance_update_personal_debt",
  "finance_set_personal_debt_archived",
  "finance_pay_personal_debt",
  "finance_create_debt",
  "finance_update_debt",
  "finance_adjust_debt_balance",
  "finance_set_debt_archived",
  "finance_pay_debt",
  "finance_set_balance_anchor",
  "finance_update_budget_settings",
  "finance_create_subscription",
  "finance_update_subscription",
  "finance_cancel_subscription",
  "finance_charge_subscription",
  "finance_create_crypto_transaction",
  "finance_set_crypto_holding",
  "finance_delete_crypto_transaction",
  "finance_set_crypto_overview_visibility",
]
env_vars = ["FINANCE_AGENT_TOKEN"]

[mcp_servers.finance_tracker.env]
FINANCE_API_URL = "https://worker-production-08a9.up.railway.app"
```

`FINANCE_AGENT_TOKEN` должен быть в окружении пользователя, из которого
Codex запускает MCP; его значение совпадает с серверным. Не добавляй токен в
Git или файл проекта.

REST-маршруты `/api/integrations/finance/week`,
`/api/integrations/finance/snapshot` и
`/api/integrations/finance/operations` остаются read-only и доступны только
с тем же Bearer-токеном. Вызов `/api/budget` из интеграционного REST-моста
намеренно не используется, потому что чтение текущего бюджета может создать
недельный снимок; отдельный MCP-инструмент `finance_get_budget` ведёт себя как
`GET /api/budget` и тоже может создать снимок текущей недели. Snapshot относится к текущему состоянию: исторические остатки и
отдельные остатки по счетам в базе не хранятся.

Ограничения MCP:

- один владелец и один общий `FINANCE_AGENT_TOKEN` для чтения и записи:
  многопользовательского режима, OAuth и отдельных токенов на клиента нет;
- сервер без состояния: сессий, SSE-потока, серверных уведомлений, ресурсов
  и промптов нет;
- через MCP пишутся операции (создание, правка, подтверждение, мягкое
  удаление, восстановление), личные долги (создание, правка, архив/восстановление,
  возврат), кредиты и кредитные карты (создание, правка, корректировка остатка,
  архив/восстановление, платёж), подписки (создание, правка, отмена, списание),
  якорь остатка денег и настройки недельного бюджета; крипта напрямую не
  пишется; физического удаления нет.
  Исключение — комментарий с `#кредитка_` при создании операции идёт карточным
  путём и двигает долг карты.

## Проверки

Backend:

```bash
python -m ruff check finance_bot finance_mcp tests tools
python -m coverage run -m pytest
python -m coverage report --fail-under=75
```

TMA:

```bash
cd tma
npm ci --legacy-peer-deps
npm run typecheck
npm test
npm run build
```

Production bundle обновляется после `npm run build` и должен попасть в коммит
вместе с исходниками.

## Локальный запуск TMA

Фронтенд ходит в `/api/...`, поэтому сначала поднимаем backend, потом Vite:
API стартует тем же процессом, что и бот (шаг 3 выше), слушает
`0.0.0.0:$PORT` (по умолчанию `8080`), а Vite проксирует `/api` на
`http://localhost:8080` (`tma/vite.config.ts`).

1. Терминал 1 — backend, если ещё не запущен:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   python -m finance_bot.main
   ```

   Дождись `Запускаю polling`: к этому моменту API уже слушает порт.

2. Терминал 2 — dev-сервер TMA:

   ```bash
   cd tma
   npm ci --legacy-peer-deps
   npm run dev
   ```

3. Терминал 3 — подписанная dev-ссылка. Нужен заполненный `.env` в корне
   репозитория с `BOT_TOKEN` и `ALLOWED_USER_ID`:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   python tools/generate_tma_dev_init_data.py --base-url http://localhost:5173
   ```

   Скрипт подписывает `initData` локальным `BOT_TOKEN` и печатает готовый URL —
   открой его в браузере. Ссылка действует 24 часа, после этого API ответит
   `initData устарел`: сгенерируй новую. В ссылке лежит подписанный `initData`
   владельца, поэтому не публикуй её.

Если TMA показывает ошибку авторизации, проверь по порядку: backend запущен,
порт совпадает (`PORT` и прокси в `tma/vite.config.ts`), `ALLOWED_USER_ID`
совпадает с `--user-id` из ссылки (по умолчанию берётся из `.env`), ссылка
свежая.

Production bundle собирается командой `npm run build` и хранится в `tma/dist`;
его раздаёт тот же aiohttp-сервер.

Для просмотра всех пяти разделов без Telegram и без настоящей базы:

```bash
docker compose -f docker-compose.mock.yml up --build
```

Затем открой [http://localhost:8080](http://localhost:8080). Это development-only
профиль с отключённой авторизацией; не публикуй его наружу.

Гарантии mock-профиля:

- порт публикуется только на `127.0.0.1` — с других машин в сети он недоступен;
- оба контейнера запускаются с `FINANCE_TRACKER_MOCK=1`, а
  `tools/mock_tma_server.py` и `tools/seed_mock_database.py` откажутся работать
  без этой переменной, при наличии переменных Railway или с настоящим
  `BOT_TOKEN`;
- сервер раздаёт только базу, помеченную `settings.mock_database=1`, а
  `MOCK_RESET=1` не удалит файл без этой метки;
- внутри контейнера сервер слушает `MOCK_BIND_HOST=0.0.0.0` (нужно для
  проброса порта Docker), локально по умолчанию — `127.0.0.1`.

> ⚠️ Никогда не запускай скрипты из `tools/` с production-`.env`: mock-инструменты
> работают только с отдельной mock-базой.

## Резервные копии и восстановление

Каждую ночь (по умолчанию в `BACKUP_HOUR=4` по `TIMEZONE`) бот молча сохраняет
на сервере сжатую копию базы `finance_backup_ГГГГ-ММ-ДД.db.gz` в `BACKUP_DIR`
(по умолчанию `<папка DB_PATH>/backups/daily`, на Railway — `/data/backups/daily`
внутри Volume). В чат при этом ничего не приходит: файл отдаётся только по
запросу. Хранятся последние `BACKUP_RETENTION_DAYS` дней (по умолчанию 7).
Если бот был выключен в момент запуска задачи, пропущенный бэкап догоняется
примерно через минуту после старта. Перед каждой новой миграцией схемы рядом
с базой сохраняется снимок `<db_dir>/backups/pre-migration-v<N>-<UTC>.db`
(хранятся три последних).

### Команды

- `/backup` — копия за сегодня;
- `/backup вчера` — за вчера; дату можно задать явно: `/backup 22.09`,
  `/backup 22.09.2026`, `/backup 2026-09-22`;
- `/backup список` — все сохранённые копии с датами, размером и числом операций;
- `/backup сейчас` — создать свежую копию прямо сейчас и получить её.

Если за запрошенный день копии нет, бот присылает ближайшую (сначала более
раннюю) и пишет об этом в подписи.

> ⚠️ Ограничение: копии лежат на том же Railway Volume, что и база. Они защищают
> от неудачных миграций, багов и случайных удалений, но не от потери Volume или
> всего проекта Railway. Чтобы иметь копию вне сервера, периодически забирай её
> командой `/backup`.

### Локальное восстановление

```bash
gunzip finance_backup_2026-09-24.db.gz
sqlite3 finance.db "PRAGMA integrity_check"   # должно вывести ok
DB_PATH=./finance.db DB_REQUIRE_PERSISTENT_DIR=0 python -m finance_bot.main
```

### Восстановление на Railway

Файл можно положить на Volume через Railway CLI (`railway volume files`).
Останови сервис перед заменой базы, чтобы не было двух писателей и лишнего WAL:

```bash
gunzip finance_backup_2026-09-24.db.gz
sqlite3 finance.db "PRAGMA integrity_check"
railway volume files --volume <volume> list /
railway volume files --volume <volume> upload ./finance.db /finance.db --overwrite
```

Если в списке остались `finance.db-wal` или `finance.db-shm` от старой базы,
удали их через `railway volume browse /` (или `railway volume files delete`),
затем запусти сервис заново. После старта проверь `/health` и что в «Истории»
видны последние операции.

## Документация и участие

- [CONTRIBUTING.md](CONTRIBUTING.md) — локальная настройка и правила изменений;
- [SECURITY.md](SECURITY.md) — обращение с секретами и финансовыми данными;
- [CHANGELOG.md](CHANGELOG.md) — история стабильных релизов.

## Деплой

GitHub (`developer`) → Railway (auto-deploy после зелёного CI), web process задаётся в `Procfile`, Railway Volume
монтируется в `/data`. Для production нужны `DB_PATH=/data/finance.db` и
`TMA_URL` с публичным HTTPS-доменом Railway; `PORT` подставляет Railway.
Секреты хранятся только в variables Railway и локальном `.env`.

## Лицензия

Проект распространяется под [MIT License](LICENSE).
