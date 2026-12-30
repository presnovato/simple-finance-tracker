import type { Categories, HistoryPreset, Operation, OperationType } from '../../types'

export interface HistoryPresetFilters {
  groups: string[]
  type: OperationType | ''
  useAnchor: boolean
  date: string
  dateFrom: string
  dateTo: string
  needsReview: boolean
}

export function historyFiltersFromPreset(preset: HistoryPreset): HistoryPresetFilters {
  const uncategorized = Boolean(preset.category_null || preset.category === 'Без категории')
  const category = preset.category
  return {
    groups: uncategorized ? ['none'] : category
      ? (preset.type ? [preset.type] : ['расход', 'доход']).map(kind => kind + ':' + category)
      : [],
    type: category && !uncategorized ? '' : preset.type || '',
    useAnchor: Boolean(preset.since_anchor && (preset.date || preset.date_from)),
    date: preset.date || '',
    dateFrom: preset.date_from || '',
    dateTo: preset.date_to || '',
    needsReview: Boolean(preset.needs_review),
  }
}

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

type DailyOperation = Pick<Operation, 'amount' | 'type' | 'card_effect' | 'balance_adjustment'>
  & Partial<Pick<Operation, 'transfer_direction'>>

export function calculateDayTotals(operations: DailyOperation[]) {
  return operations.reduce(
    (result, operation) => {
      if (operation.card_effect === 'purchase') return result
      const amount = Number(operation.amount)
      if (operation.type === 'расход') result.expense += amount
      if (operation.type === 'доход') result.income += amount
      if (operation.type === 'перевод') {
        result.transfer += amount
        if (!operation.balance_adjustment && operation.transfer_direction !== 'self') {
          if (operation.transfer_direction === 'in') result.income += amount
          else result.expense += amount
        }
      }
      return result
    },
    { expense: 0, income: 0, transfer: 0 },
  )
}
