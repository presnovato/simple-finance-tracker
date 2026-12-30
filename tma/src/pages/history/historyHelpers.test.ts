import { describe, expect, it } from 'vitest'

import { calculateDayTotals, historyCategoryChips, historyFiltersFromPreset } from './historyHelpers'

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

describe('historyFiltersFromPreset', () => {
  it('derives the initial category and review filters without a second mount request', () => {
    expect(historyFiltersFromPreset({
      category: 'Еда',
      needs_review: true,
      date_from: '2026-01-01',
      date_to: '2026-01-31',
    })).toEqual({
      groups: ['расход:Еда', 'доход:Еда'],
      type: '',
      useAnchor: false,
      date: '',
      dateFrom: '2026-01-01',
      dateTo: '2026-01-31',
      needsReview: true,
    })
  })

  it('keeps the preset type for uncategorized filters and anchors only with a date', () => {
    expect(historyFiltersFromPreset({
      category_null: true,
      type: 'расход',
      since_anchor: true,
      date: '2026-02-03',
    })).toMatchObject({
      groups: ['none'],
      type: 'расход',
      useAnchor: true,
      date: '2026-02-03',
    })
    expect(historyFiltersFromPreset({ since_anchor: true }).useAnchor).toBe(false)
  })

  it('clears the type when a named category preset already scopes both flows', () => {
    expect(historyFiltersFromPreset({
      category: 'Зарплата',
      type: 'доход',
      date_from: '2026-03-01',
    })).toMatchObject({
      groups: ['доход:Зарплата'],
      type: '',
      useAnchor: false,
    })
  })
})
