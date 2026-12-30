import { describe, expect, it } from 'vitest'

import { summaryRequestMonths } from './overviewHelpers'

describe('overview summary requests', () => {
  it('plans the previous month alongside the current summary for calendar months', () => {
    expect(summaryRequestMonths('2026-01', null)).toEqual({
      current: '2026-01',
      previous: '2025-12',
    })
    expect(summaryRequestMonths('2026-12', 'month')).toEqual({
      current: '2026-12',
      previous: '2026-11',
    })
  })

  it('skips the comparison request when the period is already known to be anchored', () => {
    expect(summaryRequestMonths('2026-12', 'anchor')).toEqual({
      current: '2026-12',
      previous: null,
    })
  })
})
