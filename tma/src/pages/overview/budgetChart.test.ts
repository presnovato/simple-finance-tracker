import { describe, expect, it } from 'vitest'

import { budgetCategoryHistoryPreset, budgetDailySeries } from './overviewHelpers'
import type { BudgetDailyPoint } from '../../types'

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
