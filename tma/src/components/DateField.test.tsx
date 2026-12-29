import { describe, expect, it } from 'vitest'

import { formatFullDate } from './DateField'

describe('DateField', () => {
  it('formats valid ISO dates as DD.MM.YYYY', () => {
    expect(formatFullDate('2024-02-29')).toBe('29.02.2024')
    expect(formatFullDate('2023-02-29')).toBe('')
    expect(formatFullDate('2026-99-99')).toBe('')
    expect(formatFullDate('')).toBe('')
  })
})
