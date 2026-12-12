# Участие в проекте

Спасибо за интерес к Finance Tracker. Небольшие исправления и улучшения можно
предлагать через pull request.

## Ветки и pull request

- Рабочая ветка — `developer`: от неё создавай отдельные ветки под задачи и в
  неё же мержи готовое. Из `developer` Railway деплоит сервис.
- Pull request открывай в `main` — это защищённая стабильная ветка, прямые пуши
  в неё не делаем. Мерж — только после зелёного CI (`backend`, `tma`, `secrets`).
- Перед началом работы подтяни актуальные изменения: `git fetch origin` и
  ветку от свежего `origin/developer`.

## Перед отправкой изменений

1. Создай отдельную ветку от актуального `developer`.
2. Скопируй `.env.example` в локальный `.env` и заполни своими значениями
   (`BOT_TOKEN` dev-бота, `ALLOWED_USER_ID`). `.env` в `.gitignore`: не
   коммить его, не вставляй реальные токены и ключи в код, тесты и описание PR.
3. Не добавляй `.env`, базу SQLite, токены, персональные финансовые данные и
   внутренние документы из `docs/`.
4. Для backend запусти:

   ```bash
   python -m ruff check finance_bot finance_mcp tests tools
   python -m coverage run -m pytest
   python -m coverage report --fail-under=75
   ```

5. Для TMA запусти из `tma/`:

   ```bash
   npm ci --legacy-peer-deps
   npm run typecheck
   npm test
   npm run build
   ```

Если изменился frontend, включи обновлённый `tma/dist/` в тот же pull request:
production-сервер раздаёт этот bundle.

## Проверка секретов

Перед коммитом полезно прогнать локальную проверку — она ищет токены
Telegram-бота, ключи OpenRouter и приватные ключи и печатает находки с
маскированными значениями:

```bash
python tools/check_secrets.py          # все файлы из git ls-files
python tools/check_secrets.py tma/dist # конкретные пути
```

Скрипт завершается с кодом 1 при находке. В CI ту же роль выполняет job
`secrets` с gitleaks по всей истории.

## Принципы изменений

- Деньги обрабатываются через `Decimal` и integer-копейки в SQLite.
- Ручной сценарий должен оставаться работоспособным без AI.
- API должен сохранять owner-only защиту и валидацию входных данных.
- Для TMA проверяй узкий мобильный viewport и клавиатурные/семантические состояния
  интерактивных элементов.
- В описании pull request укажи причину изменения, проверенные команды и
  известные ограничения.
