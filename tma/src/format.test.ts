import { describe, expect, it } from 'vitest'

import { formatPeriodAxisDay } from './format'

describe('formatPeriodAxisDay', () => {
  it('shows compact day and month labels for every day of a dense chart', () => {
    for (const day of ['2026-12-01', '2026-12-03', '2026-12-28', '2026-12-31']) {
      expect(formatPeriodAxisDay(day)).toMatch(/\d+\s+дек/)
    }
  })

  it('keeps a non-date value readable', () => {
    expect(formatPeriodAxisDay('Сегодня')).toBe('Сегодня')
  })
})
