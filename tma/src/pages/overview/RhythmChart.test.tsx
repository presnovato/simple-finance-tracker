import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import type { Summary } from '../../types'
import { RhythmChart } from './RhythmChart'

vi.mock('tg-mini-app-uikit', () => ({
  TKCard: ({ children }: { children: ReactNode }) => <section>{children}</section>,
}))

const summary: Summary = {
  month: '2026-12',
  period_mode: 'anchor',
  period_start: '2026-12-01',
  period_end: '2026-12-02',
  chart_start: '2026-12-01',
  chart_end: '2026-12-03',
  expense: '100.00',
  income: '0.00',
  transfer_in: '0.00',
  transfer_out: '0.00',
  balance: '100.00',
  average_daily: '50.00',
  average_daily_income: '0.00',
  review_count: 0,
  days: [
    { op_date: '2026-12-01', expense: '100.00', income: '0.00' },
    { op_date: '2026-12-02', expense: '0.00', income: '0.00' },
    { op_date: '2026-12-03', expense: '0.00', income: '0.00' },
  ],
  categories: [{ category: 'Еда дома', total: '100.00' }],
}

it('keeps keyboard navigation on the chart without a separate day picker', () => {
  const html = renderToStaticMarkup(
    <RhythmChart summary={summary} selectedDate="2026-12-01" onOpenHistory={() => undefined} />,
  )
  expect(html).toContain('выбери день стрелками и нажми Enter')
  expect(html).not.toContain('rhythm-day-selectors')
})

it('keeps the empty month state without an empty day picker', () => {
  const html = renderToStaticMarkup(
    <RhythmChart
      summary={{
        ...summary,
        expense: '0.00',
        average_daily: '0.00',
        days: summary.days.map((day) => ({ ...day, expense: '0.00' })),
      }}
      selectedDate={null}
      onOpenHistory={() => undefined}
    />,
  )
  expect(html).toContain('За выбранный период нет расходов и доходов для динамики.')
  expect(html).not.toContain('Выбрать день для операций')
})
