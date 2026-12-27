import { describe, expect, it } from 'vitest'

import { historyCategoryChips } from './historyHelpers'

describe('historyCategoryChips', () => {
  it('keeps same-named income and expense filters separate', () => {
    expect(historyCategoryChips({
      expense: ['Прочее'],
      income: ['Прочее'],
      archived_expense: [],
    })).toEqual([
      { value: 'Прочее', type: 'расход', label: 'Прочее · расход' },
      { value: 'Прочее', type: 'доход', label: 'Прочее · доход' },
    ])
  })
})
