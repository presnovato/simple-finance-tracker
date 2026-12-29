import { describe, expect, it } from 'vitest'
import { chartSeriesLabel, trimEmptyStart } from './chart'

describe('chartSeriesLabel', () => {
  it('maps the expense data key to the expense label', () => {
    expect(chartSeriesLabel('expenseValue')).toBe('Расход')
  })

  it('uses the income label for the income data key', () => {
    expect(chartSeriesLabel('incomeValue')).toBe('Доход')
  })
})

it('trims only leading empty days and keeps zero balances', () => {
  const empty = { free: null, forecast: null, reserve: null }
  for (const key of ['free', 'reserve', 'forecast']) {
    const zero = { ...empty, [key]: 0 }
    expect(trimEmptyStart([empty, zero, empty, zero])).toEqual([zero, empty, zero])
  }
  expect(trimEmptyStart([empty])).toEqual([])
})
