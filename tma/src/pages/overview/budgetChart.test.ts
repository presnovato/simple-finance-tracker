import { createElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { BudgetCard } from './BudgetCard'
import { vi, describe, expect, it } from 'vitest'

import { budgetCategoryHistoryPreset, budgetDailySeries } from './overviewHelpers'
import type { BudgetDailyPoint } from '../../types'

vi.mock('tg-mini-app-uikit', () => ({
  TKCard: ({ children }: { children: ReactNode }) => children,
  TKIcon: () => null,
  TKIconButton: () => null,
}))

const point: BudgetDailyPoint = {
  date: '2026-12-28',
  spent: '1500.00',
  plan: '2000.00',
  difference: '-500.00',
  categories: [{ category: 'Еда дома', spent: '1500.00' }],
}

describe('weekly budget chart data', () => {
  it('converts actual, plan, and difference values for the chart without changing API strings', () => {
    expect(budgetDailySeries([point])).toEqual([{
      ...point,
      spentValue: 1500,
      planValue: 2000,
      differenceValue: -500,
    }])
    expect(point.spent).toBe('1500.00')
  })

  it('opens expense history for the selected date and handles uncategorized expenses', () => {
    expect(budgetCategoryHistoryPreset(point.date, 'Еда дома')).toEqual({
      date: '2026-12-28',
      type: 'расход',
      category: 'Еда дома',
    })
    expect(budgetCategoryHistoryPreset(point.date, null)).toEqual({
      date: '2026-12-28',
      type: 'расход',
      category_null: true,
    })
  })
})

it('places week navigation around seven dates and disables unavailable weeks', () => {
  const daily = ['12-28', '12-29', '12-30', '12-31', '01-01', '01-02', '01-03']
    .map((day) => ({ ...point, date: (day.startsWith('12') ? '2026-' : '2027-') + day }))
  const html = renderToStaticMarkup(createElement(BudgetCard, {
    budget: {
      configured: true, is_current: true, week_start: point.date, week_end: '2027-01-03',
      previous_week_start: '2026-12-21', next_week_start: null, daily,
    },
    onConfigure: vi.fn(), onSelectWeek: vi.fn(), onOpenHistory: vi.fn(),
  }))
  const strip = html.split('class="budget-daily-selectors"')[1].split('</div>')[0]
  expect(strip.match(/aria-pressed=/g)).toHaveLength(7)
  expect(strip).toMatch(/Предыдущая неделя.*28\.12\.2026.*03\.01\.2027.*Следующая неделя" disabled/)
  expect(html).not.toContain('budget-daily-heading')
})
