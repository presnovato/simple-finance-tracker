import { Toast } from '../../components/Toast'
import { useEffect, useRef, useState } from 'react'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { TKCard, TKIcon, TKNoticeBar, TKSpinner } from 'tg-mini-app-uikit'

import { getBalanceHistory, getCategoryComparison } from '../../api'
import { formatDay, formatMoney, formatPeriodAxisDay } from '../../format'
import { createLatestRequest } from '../../latestRequest'
import type {
  BalanceHistoryPoint,
  BalanceHistoryResponse,
  CategoryComparisonResponse,
  HistoryPreset,
} from '../../types'
import {
  categoryHistoryPreset,
  comparisonMonth,
  formatDayLabel,
  todayIsoDate,
} from './overviewHelpers'

const HISTORY_DAYS = 90
const CASH_CHART = '#68b8ff'
const WIDE_QUERY = '(min-width: 1100px)'

function shiftDays(iso: string, days: number): string {
  const [year, month, day] = iso.split('-').map(Number)
  return new Date(Date.UTC(year, month - 1, day + days)).toISOString().slice(0, 10)
}

function buildCashSeries(
  from: string,
  to: string,
  points: BalanceHistoryPoint[],
): Array<{ date: string; amountValue: number | null }> {
  const byDate = new Map(points.map((point) => [point.date, Number(point.amount)]))
  const series: Array<{ date: string; amountValue: number | null }> = []
  let cursor = from
  while (cursor <= to) {
    const value = byDate.get(cursor)
    series.push({ date: cursor, amountValue: value === undefined ? null : value })
    cursor = shiftDays(cursor, 1)
  }
  return series
}

function initialOpen(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false
  }
  return window.matchMedia(WIDE_QUERY).matches
}

interface Props {
  periodReady: boolean
  refreshToken: number
  month: string
  periodMode: 'anchor' | 'month'
  selectedCategory: string | null
  onOpenHistory: (preset: HistoryPreset) => void
}

export function AnalyticsBlock({
  periodReady,
  refreshToken,
  month,
  periodMode,
  selectedCategory,
  onOpenHistory,
}: Props) {
  const [open, setOpen] = useState(initialOpen)
  const [comparison, setComparison] = useState<CategoryComparisonResponse | null>(null)
  const [cash, setCash] = useState<BalanceHistoryResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const requests = useRef(createLatestRequest())
  const compareMonth = comparisonMonth(periodMode, month)

  useEffect(() => {
    if (!open || !periodReady) return
    const token = requests.current.next()
    setLoading(true)
    setError('')
    setComparison(null)
    setCash(null)
    const to = todayIsoDate()
    const from = shiftDays(to, -(HISTORY_DAYS - 1))
    Promise.all([
      compareMonth ? getCategoryComparison(compareMonth) : null,
      getBalanceHistory(from, to),
    ])
      .then(([nextComparison, nextCash]) => {
        if (!requests.current.isCurrent(token)) return
        setComparison(nextComparison)
        setCash(nextCash)
      })
      .catch((reason: Error) => {
        if (requests.current.isCurrent(token)) setError(reason.message)
      })
      .finally(() => {
        if (requests.current.isCurrent(token)) setLoading(false)
      })
    return () => { requests.current.invalidate() }
  }, [open, periodReady, compareMonth, refreshToken])

  const categories = comparison?.categories ?? []
  const cashSeries = cash ? buildCashSeries(cash.date_from, cash.date_to, cash.items) : []
  const hasCash = Boolean(cash && cash.items.length)

  return (
    <TKCard className="analytics-card">
      <button
        type="button"
        className="category-disclosure-trigger"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="category-disclosure-copy">
          <span className="eyebrow">Аналитика</span>
          <span className="category-disclosure-title">{compareMonth ? 'Сравнение и деньги на руках' : 'Деньги на руках'}</span>
        </span>
        <span className="category-disclosure-summary">
          <TKIcon
            name="chevronDown"
            size={20}
            strokeWidth={2.2}
            className={`disclosure-icon${open ? ' is-open' : ''}`}
          />
        </span>
      </button>

      {open && (
        <div className="analytics-content">
          {loading && <TKSpinner label="Считаю аналитику" />}
          {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
          {!loading && !error && compareMonth && comparison?.month === compareMonth && (
            <section className="analytics-section">
              <div className="analytics-section-heading">
                <h3>Расходы по категориям к прошлому периоду</h3>
                <p className="analytics-hint">
                  {formatDay(comparison.period_start)} — {formatDay(comparison.period_end)}
                  {' · '}сравнение с {formatDay(comparison.previous_start)} — {formatDay(comparison.previous_end)}
                </p>
              </div>
              {categories.length === 0 && (
                <p className="category-breakdown-empty">В выбранном периоде расходов нет.</p>
              )}
              {categories.map((item) => {
                const change = Number(item.change)
                const selected = selectedCategory === item.category
                return (
                  <button
                    type="button"
                    className={`analytics-row${selected ? ' is-selected' : ''}`}
                    key={item.category}
                    aria-current={selected ? 'true' : undefined}
                    onClick={() => onOpenHistory(categoryHistoryPreset(
                      item.category,
                      comparison.period_start,
                      comparison.period_end,
                    ))}
                  >
                    <span className="analytics-row-label">{item.category}</span>
                    <span className="analytics-row-values">
                      <strong>{formatMoney(item.current)}</strong>
                      <span>было {formatMoney(item.previous)}</span>
                    </span>
                    <span className={`analytics-row-change ${change > 0 ? 'negative' : change < 0 ? 'positive' : ''}`}>
                      {item.appeared
                        ? 'появилась'
                        : `${change > 0 ? '+' : ''}${formatMoney(item.change)}${item.percent !== null ? ` · ${item.percent}%` : ''}`}
                    </span>
                  </button>
                )
              })}
            </section>
          )}
          {!loading && !error && cash && (
            <section className="analytics-section">
              {compareMonth && <h3>Деньги на руках</h3>}
              <p className="analytics-hint">
                Только счета и наличные; долги не входят. Разрывы — дни без снимка.
              </p>
              {hasCash ? (
                <div
                  className="analytics-chart"
                  role="img"
                  aria-label="Деньги на руках за последние 90 дней"
                >
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={cashSeries} margin={{ top: 12, right: 10, left: 0, bottom: 0 }}>
                      <CartesianGrid vertical={false} stroke="#242834" strokeDasharray="3 6" />
                      <XAxis
                        dataKey="date"
                        tickFormatter={formatPeriodAxisDay}
                        tick={{ fill: '#777e90', fontSize: 11 }}
                        axisLine={false}
                        tickLine={false}
                        minTickGap={28}
                      />
                      <YAxis
                        tick={{ fill: '#777e90', fontSize: 11 }}
                        axisLine={false}
                        tickLine={false}
                        width={60}
                      />
                      <Tooltip
                        contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12 }}
                        labelFormatter={(label) => formatDayLabel(String(label))}
                        formatter={(value) => [formatMoney(String(value)), 'Деньги на руках']}
                      />
                      <Line
                        type="monotone"
                        dataKey="amountValue"
                        stroke={CASH_CHART}
                        strokeWidth={2}
                        dot={false}
                        connectNulls={false}
                        isAnimationActive={false}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <p className="category-breakdown-empty">
                  История начнёт накапливаться с момента включения функции.
                </p>
              )}
            </section>
          )}
        </div>
      )}
    </TKCard>
  )
}
