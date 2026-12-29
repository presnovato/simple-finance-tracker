import { describe, expect, it } from 'vitest'

import { formatFullDate } from './components/DateField'
import { formatPeriodAxisDay } from './format'

describe('formatPeriodAxisDay', () => {
  it('shows full dates for every day of a dense chart', () => {
    for (const day of ['2026-12-01', '2026-12-03', '2026-12-28', '2026-12-31']) {
      expect(formatPeriodAxisDay(day)).toBe(formatFullDate(day))
    }
  })

  it('keeps a non-date value readable', () => {
    expect(formatPeriodAxisDay('Сегодня')).toBe('Сегодня')
  })
})
