# Finance Tracker

Owner-only Telegram-бот и Telegram Mini App для личного учёта финансов.
Данные хранятся в SQLite, а интерфейс TMA объединяет обзор, историю, долги,
криптоактивы и подписки.

**Статус:** 1.2.0
**Лицензия:** [MIT](LICENSE)

## Возможности

- Ручной ввод без ИИ: команда `/manual` запускает пошаговый сценарий в Telegram;
  в TMA новую операцию можно добавить из «Истории».
- Опциональный AI-захват: текст, фото и PDF чеков разбираются через OpenRouter;
  без `OPENROUTER_API_KEY` ручной режим и TMA продолжают работать.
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
- `FINANCE_AGENT_TOKEN` — отдельный секрет для read-only MCP (см. ниже), не `BOT_TOKEN`;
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

## Read-only MCP

В `finance_mcp/` находится локальный STDIO-коннектор для Codex. Он предоставляет
недельные агрегаты, текущий денежный и долговой снимок и страницу операций с
фильтрами; STDIO поддерживает актуальный protocol discovery и legacy `initialize`
handshake. Операционные и TMA write-маршруты коннектору не открыты.

Для включения API задай на сервисе переменную `FINANCE_AGENT_TOKEN` отдельным
случайным секретом; не используй `BOT_TOKEN`. В Codex настрой локальный сервер
`finance_mcp` с `FINANCE_API_URL=https://<домен>` и передай токен через
`env_vars = ["FINANCE_AGENT_TOKEN"]`. Не добавляй значение токена в Git или
файл проекта. Вне локальной разработки коннектор требует HTTPS.

Пример записи в пользовательском `config.toml` после публикации API:

```toml
[mcp_servers.finance_tracker]
command = "C:\\Python313\\python.exe"
args = ["-m", "finance_mcp"]
cwd = 'D:\~ Quantified Self Project\Finance Tracker\Finance-Tracker-public-snapshot'
enabled = true
enabled_tools = [
  "finance_get_week",
  "finance_get_snapshot",
  "finance_list_operations",
]
env_vars = ["FINANCE_AGENT_TOKEN"]

[mcp_servers.finance_tracker.env]
FINANCE_API_URL = "https://<домен-Railway>"
```

`FINANCE_AGENT_TOKEN` нужно задать в окружении пользователя, из которого Codex
запускает MCP. Значение должно совпадать с серверной переменной. До публикации
API и проверки реальной недели эту запись не включать.

Поддерживаются только `GET /api/integrations/finance/week`,
`GET /api/integrations/finance/snapshot` и
`GET /api/integrations/finance/operations`. Финансовый snapshot относится к
текущему состоянию; исторические остатки и отдельные остатки по счетам в базе
не хранятся. Вызов `/api/budget` из интеграции намеренно не используется,
потому что чтение текущего бюджета может создать недельный снимок.

Удалённый MCP-эндпоинт `POST /mcp` (Streamable HTTP, без сессий и SSE)
предоставляет те же три инструмента чтения и использует тот же
`Authorization: Bearer <FINANCE_AGENT_TOKEN>`. Он включён по умолчанию;
`FINANCE_MCP_HTTP_ENABLED=0` выключает `/mcp` (404), не затрагивая `/health`,
API и TMA. Запросы с заголовком `Origin` допускаются только для перечисленных
через запятую в `FINANCE_MCP_ALLOWED_ORIGINS`; запросы без `Origin` разрешены.
Пакеты JSON-RPC не поддерживаются, запросы ограничены 64 КиБ и 60 запросами
в минуту на процесс.

Инструменты записи операций (`finance_create_operation`, `finance_update_operation`,
`finance_confirm_operation`, `finance_delete_operation`, `finance_restore_operation`)
по умолчанию выключены: при `FINANCE_MCP_WRITE_ENABLED=0` их нет в `tools/list`,
а прямой вызов возвращает `write_disabled`. Установи `FINANCE_MCP_WRITE_ENABLED` в `1`,
чтобы включить их в `/mcp`; каждый вызов записи требует `idempotency_key`.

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
