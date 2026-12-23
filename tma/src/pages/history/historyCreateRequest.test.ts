import { describe, expect, it } from 'vitest'

import { claimHistoryCreateRequest } from './historyCreateRequest'

describe('claimHistoryCreateRequest', () => {
  it('opens on a pending Overview create request even when the counter did not change', () => {
    // History is lazy: on first mount its handled counter already equals createRequest.
    expect(claimHistoryCreateRequest(0, 0, true)).toEqual({ handledRequest: 0, open: true })
  })

  it('opens when the create counter increments while History is mounted', () => {
    expect(claimHistoryCreateRequest(0, 1, false)).toEqual({ handledRequest: 1, open: true })
  })

  it('does not reopen after a pending request was consumed', () => {
    const first = claimHistoryCreateRequest(0, 0, true)
    expect(first.open).toBe(true)
    expect(claimHistoryCreateRequest(first.handledRequest, 0, false)).toEqual({
      handledRequest: 0,
      open: false,
    })
  })

  it('does not reopen on remount with a stale create counter', () => {
    // A fresh History mount initializes its handled counter to the current createRequest.
    expect(claimHistoryCreateRequest(3, 3, false)).toEqual({ handledRequest: 3, open: false })
  })

  it('syncs the handled counter when pending and counter arrive together, so no second open follows', () => {
    const first = claimHistoryCreateRequest(1, 2, true)
    expect(first).toEqual({ handledRequest: 2, open: true })
    expect(claimHistoryCreateRequest(first.handledRequest, 2, false)).toEqual({
      handledRequest: 2,
      open: false,
    })
  })
})
