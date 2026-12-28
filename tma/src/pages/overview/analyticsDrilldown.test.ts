import { describe, expect, it } from 'vitest'

import {
  categoryHistoryPreset,
  comparisonPeriodKey,
  comparisonPeriodQuery,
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

  it('asks the API for the calendar month or for the anchor period range', () => {
    expect(comparisonPeriodQuery('month', '2026-12', '2026-12-01', '2026-12-28')).toEqual({
      month: '2026-12',
    })
    expect(comparisonPeriodQuery('anchor', '2026-12', '2026-11-20', '2026-12-28')).toEqual({
      sinceAnchor: true,
      dateFrom: '2026-11-20',
      dateTo: '2026-12-28',
    })
    expect(comparisonPeriodKey('month', '2026-12', '2026-12-01', '2026-12-28')).toBe('month:2026-12')
    expect(comparisonPeriodKey('anchor', '2026-12', '2026-11-20', '2026-12-28')).toBe('range:2026-11-20:2026-12-28')
  })
})
