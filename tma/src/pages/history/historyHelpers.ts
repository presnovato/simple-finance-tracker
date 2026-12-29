import { formatRubles } from '../../format'
import type { Categories, Operation } from '../../types'

export function historyCategoryChips(
  categories: Categories,
): Array<{ value: string; type: 'расход' | 'доход'; label: string }> {
  const expenseValues = new Set([...categories.expense, ...categories.archived_expense])
  return [
    ...categories.expense.map((value) => ({
      value,
      type: 'расход' as const,
      label: categories.income.includes(value) ? `${value} · расход` : value,
    })),
    ...categories.archived_expense.map((value) => ({
      value,
      type: 'расход' as const,
      label: `${value}${categories.income.includes(value) ? ' · расход' : ''} · архив`,
    })),
    ...categories.income.map((value) => ({
      value,
      type: 'доход' as const,
      label: expenseValues.has(value) ? `${value} · доход` : value,
    })),
  ]
}

export function compareOperations(left: Operation, right: Operation): number {
  return right.op_date.localeCompare(left.op_date) || right.id - left.id
}

export function calculateDayTotals(operations: Pick<Operation, 'amount' | 'type' | 'card_effect'>[]) {
  return operations.reduce(
    (result, operation) => {
      if (operation.card_effect === 'purchase') return result
      const amount = Number(operation.amount)
      if (operation.type === 'расход') result.expense += amount
      if (operation.type === 'доход') result.income += amount
      if (operation.type === 'перевод') result.transfer += amount
      return result
    },
    { expense: 0, income: 0, transfer: 0 },
  )
}

function roundedDayNet(value: number): number {
  return Math.round(value)
}

export function formatDayNet(value: number): string {
  const rounded = roundedDayNet(value)
  if (rounded === 0) return formatRubles(0)
  return `${rounded > 0 ? '+' : ''}${formatRubles(rounded)}`
}

export function dayNetTone(value: number): '' | 'positive' | 'negative' {
  const rounded = roundedDayNet(value)
  return rounded > 0 ? 'positive' : rounded < 0 ? 'negative' : ''
}
