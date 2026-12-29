import { describe, expect, it } from 'vitest'

import { initialTab } from './tab'

describe('initial tab', () => {
  it('redirects the removed tab to overview', () => {
    expect(initialTab('?tab=crypto')).toBe('overview')
  })

  it('keeps supported tabs and defaults unknown tabs to overview', () => {
    expect(initialTab('?tab=history')).toBe('history')
    expect(initialTab('?tab=service')).toBe('service')
    expect(initialTab('?tab=unknown')).toBe('overview')
  })
})
