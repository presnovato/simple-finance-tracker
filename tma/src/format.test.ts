import { describe, expect, it } from 'vitest'

import { formatPeriodAxisDay, formatRubles } from './format'

it('rounds summary amounts without confusing zero with missing data', () => {
  expect(formatRubles(null)).toBe('—')
  expect(formatRubles('0.00')).toBe('0 ₽')
  expect(formatRubles(-0.49)).toBe('0 ₽')
  expect(formatRubles('-12.50')).toBe('−13 ₽')
  expect(formatRubles('12.50')).toBe('13 ₽')
})

describe('formatPeriodAxisDay', () => {
  it('shows day and month for every day of a dense chart', () => {
    for (const day of ['2026-12-01', '2026-12-03', '2026-12-28', '2026-12-31']) {
      expect(formatPeriodAxisDay(day)).toBe(day.slice(-2) + '.12')
    }
  })

  it('keeps a non-date value readable', () => {
    expect(formatPeriodAxisDay('Сегодня')).toBe('Сегодня')
  })
})
