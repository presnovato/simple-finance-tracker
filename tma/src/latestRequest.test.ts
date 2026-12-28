import { describe, expect, it } from 'vitest'

import { createLatestRequest } from './latestRequest'

describe('createLatestRequest', () => {
  it('accepts only the newest request', () => {
    const gate = createLatestRequest()
    const first = gate.next()
    const second = gate.next()

    expect(gate.isCurrent(first)).toBe(false)
    expect(gate.isCurrent(second)).toBe(true)
  })

  it('rejects a response after invalidation', () => {
    const gate = createLatestRequest()
    const token = gate.next()
    gate.invalidate()

    expect(gate.isCurrent(token)).toBe(false)
    expect(gate.isCurrent(gate.next())).toBe(true)
  })
})
