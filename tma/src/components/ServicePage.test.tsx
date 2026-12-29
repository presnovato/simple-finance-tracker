import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import { ServiceHelp } from './ServicePage'

vi.mock('tg-mini-app-uikit', () => ({
  TKButton: ({ children }: { children?: ReactNode }) => <button type="button">{children}</button>,
  TKInput: ({ label }: { label?: ReactNode }) => <input aria-label={String(label)} />,
  TKNoticeBar: ({ children }: { children?: ReactNode }) => <div role="status">{children}</div>,
  TKNativeField: ({ label }: { label?: ReactNode }) => <input aria-label={String(label)} />,
  TKSegmented: () => <div />,
  TKSpinner: ({ label }: { label?: string }) => <span>{label}</span>,
}))

const HELP_TEXT = `💰 Как записать расход

Отправь «такси 450» или «кофе 200». Я запишу операцию и пришлю подтверждение.

Можно отправить PDF-чек из Сбера, Т-Банка или Альфы, фото или скриншот чека ВТБ.

Чтобы исправить запись, ответь на подтверждение «это продукты, 540» или напиши «исправь сумму на 540» — покажу последние операции. Чтобы удалить, ответь «удали».

✍️ Ввод операций
/manual — добавить без ИИ
/cancel — отменить ручной ввод
/list — разобрать скриншот трат за день
/note текст — добавить заметку в ответ на подтверждение

📊 Деньги
/dashboard — посмотреть расходы
/budget — проверить бюджет на неделю
/balance — узнать баланс
/balance 15000 — задать новый баланс

💳 Платежи
Открой «Платежи» в приложении, чтобы добавить регулярный расход, подтвердить оплату или отменить запись.

⚙️ Настройки и данные
/remind 21:30 — задать время напоминания
/export — выгрузить операции или копию базы
/backup — получить копию базы за нужный день
`

const COMMANDS = [
  { name: 'manual', description: 'Ручной ввод операции без ИИ' },
  { name: 'dashboard', description: 'Сводка расходов' },
  { name: 'remind', description: 'Время вечернего напоминания' },
]

it('renders help sections, paragraphs and command lists as semantic markup', () => {
  const html = renderToStaticMarkup(<ServiceHelp text={HELP_TEXT} commands={COMMANDS} />)

  expect(html).toContain('<article class="service-help">')
  expect(html).toContain('<h2>💰 Как записать расход</h2>')
  expect(html).toContain('<h2>✍️ Ввод операций</h2>')
  expect(html).toContain('<h2>📊 Деньги</h2>')
  expect(html).toContain('<h2>💳 Платежи</h2>')
  expect(html).toContain('<h2>⚙️ Настройки и данные</h2>')
  expect(html).toContain('<p>Отправь «такси 450» или «кофе 200». Я запишу операцию и пришлю подтверждение.</p>')
  expect(html).toContain('<p>Открой «Платежи» в приложении, чтобы добавить регулярный расход, подтвердить оплату или отменить запись.</p>')
  expect(html).toContain('<ul class="service-help__command-list">')
  expect(html).toContain('<li><code>/manual</code> — добавить без ИИ</li>')
  expect(html).toContain('<li><code>/note</code> текст — добавить заметку в ответ на подтверждение</li>')
  expect(html).toContain('<li><code>/balance</code> 15000 — задать новый баланс</li>')
  expect(html).toContain('<li><code>/remind</code> 21:30 — задать время напоминания</li>')
  expect(html).toContain('<h2 id="service-commands-heading">Команды в чате с ботом</h2>')
  expect(html).toContain('<li><code>/dashboard</code> — Сводка расходов</li>')
})

it('formats markdown headings, emphasis, lists and inline code without injecting html', () => {
  const text = `# Справка

**Жирный** и *курсив*, _тоже курсив_ и \`код\`, команда /help.

- первый
- второй

1. один
2. два

> цитата

<script>alert(1)</script> <img src=x onerror=alert(1)>`

  const html = renderToStaticMarkup(<ServiceHelp text={text} commands={[]} />)

  expect(html).toContain('<h2>Справка</h2>')
  expect(html).toContain('<strong>Жирный</strong>')
  expect(html).toContain('<em>курсив</em>')
  expect(html).toContain('<em>тоже курсив</em>')
  expect(html).toContain('<code>код</code>')
  expect(html).toContain('<code>/help</code>')
  expect(html).toContain('<ul class="service-help__list"><li>первый</li><li>второй</li></ul>')
  expect(html).toContain('<ol class="service-help__list"><li>один</li><li>два</li></ol>')
  expect(html).toContain('<blockquote>цитата</blockquote>')
  expect(html).not.toContain('<script>')
  expect(html).not.toContain('<img')
  expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
  expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;')
  expect(html).not.toContain('<code>/script</code>')
  expect(html).toContain('Команды в чате с ботом')
})
