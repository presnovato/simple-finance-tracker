import { describe, expect, it } from 'vitest'

import { finishHistorySwipe, historySwipeDirection } from './historySwipe'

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

it('requires the same pointer and active row at both ends of a swipe', () => {
  const start = { id: 5, row: 12, x: 10, y: 10 }
  const event = { pointerId: 5, clientX: 110, clientY: 12 }
  const row = { id: 12, deleted_at: null }
  expect(finishHistorySwipe(start, event, row)).toBe('right')
  expect(finishHistorySwipe(start, event, { ...row, id: 13 })).toBeNull()
  expect(finishHistorySwipe(start, event, { ...row, deleted_at: '2026-12-27' })).toBeNull()
  expect(finishHistorySwipe(start, { ...event, pointerId: 6 }, row)).toBeNull()
  expect(finishHistorySwipe(null, event, row)).toBeNull()
})
