import { AppIcon } from '../../components/AppIcon'
import { Toast } from '../../components/Toast'
import { memo, useEffect, useRef, useState } from 'react'
import { TKCard, TKNoticeBar, TKSpinner } from 'tg-mini-app-uikit'

import { getCategoryComparison } from '../../api'
import { formatDay, formatMoney } from '../../format'
import { createLatestRequest } from '../../latestRequest'
import type {
  CategoryComparisonResponse,
  HistoryPreset,
} from '../../types'
import {
  categoryHistoryPreset,
  comparisonMonth,
} from './overviewHelpers'

const WIDE_QUERY = '(min-width: 1100px)'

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

export const AnalyticsBlock = memo(function AnalyticsBlock({
  periodReady,
  refreshToken,
  month,
  periodMode,
  selectedCategory,
  onOpenHistory,
}: Props) {
  const [open, setOpen] = useState(initialOpen)
  const [comparison, setComparison] = useState<CategoryComparisonResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const requests = useRef(createLatestRequest())
  const compareMonth = comparisonMonth(periodMode, month)

  useEffect(() => {
    if (!open || !periodReady || !compareMonth) return
    const token = requests.current.next()
    setLoading(true)
    setError('')
    setComparison(null)
    getCategoryComparison(compareMonth)
      .then((nextComparison) => {
        if (!requests.current.isCurrent(token)) return
        setComparison(nextComparison)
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
  if (!compareMonth) return null

  return (
    <TKCard className="analytics-card">
      <button
        type="button"
        className="category-disclosure-trigger"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="category-disclosure-copy">
          <span className="category-disclosure-title">Сравнение по категориям</span>
        </span>
        <span className="category-disclosure-summary">
          <AppIcon
            name="chevronDown"
            size={20}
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
        </div>
      )}
    </TKCard>
  )
})
