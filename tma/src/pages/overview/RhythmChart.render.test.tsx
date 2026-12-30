import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import type { Summary } from '../../types'
import { RhythmChart } from './RhythmChart'

vi.mock('tg-mini-app-uikit', () => ({
  TKCard: ({ children }: { children: ReactNode }) => <section>{children}</section>,
}))

vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  ComposedChart: ({ children, data }: { children: ReactNode; data: unknown }) => (
    <div data-chart={JSON.stringify(data)}>{children}</div>
  ),
  Bar: ({ dataKey, isAnimationActive }: { dataKey: string; isAnimationActive?: boolean }) => (
    <div data-bar={dataKey} data-animation={String(isAnimationActive)} />
  ),
  CartesianGrid: () => null,
  ReferenceLine: () => null,
  XAxis: () => null,
  YAxis: () => null,
  Tooltip: () => null,
  useActiveTooltipLabel: () => undefined,
}))

const summary: Summary = {
  month: '2026-12',
  period_mode: 'month',
  period_start: '2026-12-01',
  period_end: '2026-12-02',
  chart_start: '2026-12-01',
  chart_end: '2026-12-02',
  expense: '100.00',
  income: '50.00',
  transfer_in: '0.00',
  transfer_out: '0.00',
  balance: '50.00',
  average_daily: '50.00',
  average_daily_income: '25.00',
  review_count: 0,
  days: [
    { op_date: '2026-12-01', expense: '100.00', income: '50.00' },
    { op_date: '2026-12-02', expense: '0.00', income: '0.00' },
  ],
  categories: [],
}

it('renders converted rhythm bars without entrance animation', () => {
  const html = renderToStaticMarkup(
    <RhythmChart summary={summary} selectedDate={null} onOpenHistory={() => undefined} />,
  )
  expect(html.match(/data-animation="false"/g)).toHaveLength(2)
  expect(html).toContain('&quot;expenseValue&quot;:100')
  expect(html).toContain('&quot;incomeValue&quot;:50')
})
