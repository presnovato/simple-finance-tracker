import { describe, expect, it } from 'vitest'

import { historySwipeDirection } from './historySwipe'

describe('historySwipeDirection', () => {
  it('recognizes deliberate horizontal swipes in either direction', () => {
    expect(historySwipeDirection(180, 100, 110, 115)).toBe('left')
    expect(historySwipeDirection(110, 100, 180, 112)).toBe('right')
  })

  it('ignores taps, short movement, and vertical scrolling', () => {
    expect(historySwipeDirection(100, 100, 120, 105)).toBeNull()
    expect(historySwipeDirection(100, 100, 180, 180)).toBeNull()
    expect(historySwipeDirection(100, 100, 155, 100)).toBeNull()
  })
})
