export function chartSeriesLabel(dataKey: unknown): 'Расход' | 'Доход' {
  return dataKey === 'expenseValue' ? 'Расход' : 'Доход'
}

type CashPoint = { free: number | null; reserve: number | null; forecast: number | null }

export function trimEmptyStart<T extends CashPoint>(points: T[]): T[] {
  const first = points.findIndex(p => p.free !== null || p.reserve !== null || p.forecast !== null)
  return first === -1 ? [] : points.slice(first)
}
