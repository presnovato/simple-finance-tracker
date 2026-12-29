import { describe, expect, it } from 'vitest'

import { calculateDayTotals, historyCategoryChips } from './historyHelpers'

it('counts only the repayment in the daily expense total', () => {
  expect(calculateDayTotals([
    { amount: '5000', type: 'расход', card_effect: 'purchase' },
    { amount: '2000', type: 'расход', card_effect: 'repayment' },
  ])).toEqual({ expense: 2000, income: 0, transfer: 0 })
})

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

it('counts external transfers in the daily balance but skips internal moves and adjustments', () => {
  const transfer = { type: 'перевод', amount: '10.50' } as const
  expect(calculateDayTotals([
    { ...transfer, transfer_direction: 'in' },
    { ...transfer, transfer_direction: 'out' },
    { ...transfer, transfer_direction: 'self' },
    { ...transfer, transfer_direction: 'in', balance_adjustment: true },
    { ...transfer, transfer_direction: null },
  ])).toMatchObject({ income: 10.5, expense: 21 })
})
