import { formatMoney } from '../../format'
import type { BudgetDailyPoint, BudgetResponse, HistoryPreset } from '../../types'

/**
 * API недельного бюджета аддитивно отдаёт расходы вне выбранных категорий.
 * Поля описаны локально, чтобы не расширять общий тип ответа.
 */
type BudgetWithOutside = BudgetResponse & {
  total_spent?: string
  outside_spent?: string
}

/** Расходы недели вне выбранных категорий или null, если API их не прислал. */
export function outsideSelectedSpent(budget: BudgetResponse): string | null {
  const extended = budget as BudgetWithOutside
  if (extended.outside_spent != null) return extended.outside_spent
  if (extended.total_spent == null) return null
  const outside = Number(extended.total_spent) - Number(budget.selected_spent ?? 0)
  return Number.isFinite(outside) ? String(outside) : null
}

export function periodComparison(current: string, previous?: string): string | undefined {
  if (previous === undefined) return undefined
  const delta = Number(current) - Number(previous)
  if (!Number.isFinite(delta)) return undefined
  if (delta === 0) return 'К прошлому месяцу: без изменений'
  return 'К прошлому месяцу: ' + (delta > 0 ? '+' : '−') + formatMoney(String(Math.abs(delta)))
}

export function progressValue(percent: string | null): number {
  return Math.min(100, Math.max(0, Number(percent) || 0))
}

export function budgetStatusColor(status: string | null): string {
  return status === 'exceeded' ? 'var(--red)' : status === 'warning' ? 'var(--yellow)' : 'var(--green)'
}

export function budgetRemainingLabel(value: string | null): string {
  if (value === null) return 'Без отдельного лимита'
  const amount = Number(value)
  return amount < 0 ? `Перерасход ${formatMoney(String(Math.abs(amount)))}` : `Остаток ${formatMoney(value)}`
}

export function todayIsoDate(): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Europe/Moscow',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(new Date())
  const values = Object.fromEntries(parts.map((part) => [part.type, part.value]))
  return `${values.year}-${values.month}-${values.day}`
}

export function formatDayLabel(value: string): string {
  return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long' })
    .format(new Date(`${value}T12:00:00`))
}

export function budgetDailySeries(daily: BudgetDailyPoint[]) {
  return daily.map((point) => ({
    ...point,
    spentValue: Number(point.spent),
    planValue: Number(point.plan),
    differenceValue: Number(point.difference),
  }))
}

export function budgetCategoryHistoryPreset(date: string, category: string | null): HistoryPreset {
  return {
    date,
    type: 'расход',
    ...(category === null ? { category_null: true } : { category }),
  }
}

/**
 * A category drilldown always keeps the analysed period and expense type,
 * so same-named income categories and operations from other periods do not
 * leak into the selected total.
 */
export function categoryHistoryPreset(
  category: string,
  periodStart: string,
  periodEnd: string,
): HistoryPreset {
  return {
    category,
    type: 'расход',
    date_from: periodStart,
    date_to: periodEnd,
  }
}

export function dayHistoryPreset(date: string): HistoryPreset {
  return { date }
}

export function isDateInPeriod(date: string, periodStart: string, periodEnd: string): boolean {
  return date >= periodStart && date <= periodEnd
}

export type ComparisonPeriodMode = 'anchor' | 'month'

export function comparisonPeriodQuery(
  mode: ComparisonPeriodMode,
  month: string,
  periodStart: string,
  periodEnd: string,
): { month: string } | { dateFrom: string; dateTo: string; sinceAnchor: true } {
  return mode === 'anchor'
    ? { dateFrom: periodStart, dateTo: periodEnd, sinceAnchor: true }
    : { month }
}

export function comparisonPeriodKey(
  mode: ComparisonPeriodMode,
  month: string,
  periodStart: string,
  periodEnd: string,
): string {
  return mode === 'anchor'
    ? `range:${periodStart}:${periodEnd}`
    : `month:${month}`
}
