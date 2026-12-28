import { describe, expect, it } from 'vitest'

import {
  categoryHistoryPreset,
  comparisonMonth,
  dayHistoryPreset,
  isDateInPeriod,
} from './overviewHelpers'

describe('analytics drilldowns keep the selected period', () => {
  it('opens expense operations for the category inside the analysed period', () => {
    expect(categoryHistoryPreset('Еда дома', '2026-12-01', '2026-12-28')).toEqual({
      category: 'Еда дома',
      type: 'расход',
      date_from: '2026-12-01',
      date_to: '2026-12-28',
    })
  })

  it('opens one day and respects period boundaries', () => {
    expect(dayHistoryPreset('2026-12-28')).toEqual({ date: '2026-12-28' })
    expect(isDateInPeriod('2026-12-01', '2026-12-01', '2026-12-28')).toBe(true)
    expect(isDateInPeriod('2026-12-28', '2026-12-01', '2026-12-28')).toBe(true)
    expect(isDateInPeriod('2026-11-30', '2026-12-01', '2026-12-28')).toBe(false)
    expect(isDateInPeriod('2026-12-29', '2026-12-01', '2026-12-28')).toBe(false)
  })

  it('only requests category comparisons for calendar months', () => {
    expect(comparisonMonth('month', '2026-12')).toBe('2026-12')
    expect(comparisonMonth('anchor', '2026-12')).toBeNull()
  })
})
