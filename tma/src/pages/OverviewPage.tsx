import { AppIcon } from '../components/AppIcon'
import { Toast } from '../components/Toast'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { TKButton, TKNoticeBar, TKSheet } from 'tg-mini-app-uikit'

import { api, getBudget, queryString } from '../api'
import { PageError, PageLoading } from '../components/PageState'
import { formatDay, formatMoney, monthTitle, shiftMonth, todayMonth } from '../format'
import { createLatestRequest } from '../latestRequest'
import type {
  BudgetResponse,
  CashBalance,
  HistoryPreset,
  Summary,
} from '../types'
import { AnalyticsBlock } from './overview/AnalyticsBlock'
import { AnchorForm } from './overview/AnchorForm'
import { BudgetCard } from './overview/BudgetCard'
import { BudgetSettingsForm } from './overview/BudgetSettingsForm'
import { CashForecastCard } from './overview/CashForecastCard'
import { LiquidityMetricTile } from './overview/LiquidityMetricTile'
import { MetricTile } from './overview/MetricTile'
import { RhythmChart } from './overview/RhythmChart'
import { UpcomingPaymentsCard } from './overview/UpcomingPaymentsCard'
import { periodComparison, summaryRequestMonths } from './overview/overviewHelpers'

interface Props {
  openHistory: (preset: HistoryPreset) => void
  openUpcoming: (kind: 'subscription' | 'debt' | 'personal_debt', id: number) => void
  openSubscriptions: () => void
  budgetWeekStart: string | null
  onBudgetWeekChange: (weekStart: string) => void
  onBudgetDrilldown: (preset: HistoryPreset, weekStart: string) => void
  refreshToken?: number
}

export function OverviewPage({
  openHistory,
  openUpcoming,
  openSubscriptions,
  budgetWeekStart,
  onBudgetWeekChange,
  onBudgetDrilldown,
  refreshToken = 0,
}: Props) {
  const [month, setMonth] = useState(todayMonth())
  const [summary, setSummary] = useState<Summary | null>(null)
  const [previousSummary, setPreviousSummary] = useState<Summary | null>(null)
  const [cashBalance, setCashBalance] = useState<CashBalance | null>(null)
  const [cashBalanceError, setCashBalanceError] = useState('')
  const [savingBalance, setSavingBalance] = useState(false)
  const [anchorSheetOpen, setAnchorSheetOpen] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [balanceRefreshPending, setBalanceRefreshPending] = useState(false)
  const [summaryRefresh, setSummaryRefresh] = useState(0)
  const [budget, setBudget] = useState<BudgetResponse | null>(null)
  const [budgetError, setBudgetError] = useState('')
  const [budgetLoading, setBudgetLoading] = useState(true)
  const [budgetRefresh, setBudgetRefresh] = useState(0)
  const [budgetSheetOpen, setBudgetSheetOpen] = useState(false)
  const [selectedCategory, setSelectedCategory] = useState<string | null>(null)
  const [selectedDate, setSelectedDate] = useState<string | null>(null)
  const summaryRequests = useRef(createLatestRequest())
  const budgetRequests = useRef(createLatestRequest())
  const initialRefreshToken = useRef(refreshToken)

  useEffect(() => {
    if (refreshToken === initialRefreshToken.current) return
    initialRefreshToken.current = refreshToken
    setSummaryRefresh((value) => value + 1)
    setBudgetRefresh((value) => value + 1)
  }, [refreshToken])

  useEffect(() => {
    const token = summaryRequests.current.next()
    setLoading(true)
    setError('')
    // Read the last known mode only to skip a comparison request for anchor
    // mode. Keeping it out of the dependency list avoids refetching summary
    // when its own response updates state.
    const requestMonths = summaryRequestMonths(month, summary?.period_mode ?? null)
    const previousRequest = requestMonths.previous
      ? api<Summary>(
        `/api/summary${queryString({ month: requestMonths.previous })}`,
      ).catch(() => null)
      : null
    api<Summary>(`/api/summary${queryString({ month: requestMonths.current })}`)
      .then((data) => {
        if (!summaryRequests.current.isCurrent(token)) return
        setSummary(data)
        setBalanceRefreshPending(false)
        // Comparison is optional: it must never delay the current period or
        // keep loading active if the previous-month request fails or hangs.
        if (data.period_mode !== 'month' || !previousRequest) {
          setPreviousSummary(null)
          return
        }
        void previousRequest.then((previous) => {
          if (summaryRequests.current.isCurrent(token)) {
            setPreviousSummary(previous)
          }
        })
      })
      .catch((reason: Error) => {
        if (summaryRequests.current.isCurrent(token)) setError(reason.message)
      })
      .finally(() => {
        if (summaryRequests.current.isCurrent(token)) setLoading(false)
      })
    return () => { summaryRequests.current.invalidate() }
  }, [month, summaryRefresh])

  useEffect(() => {
    let active = true
    setCashBalanceError('')
    api<CashBalance>('/api/balance')
      .then((data) => active && setCashBalance(data))
      .catch((reason: Error) => active && setCashBalanceError(reason.message))
    return () => { active = false }
  }, [summaryRefresh])

  useEffect(() => {
    const token = budgetRequests.current.next()
    setBudgetLoading(true)
    setBudgetError('')
    getBudget(budgetWeekStart || undefined)
      .then((data) => {
        if (budgetRequests.current.isCurrent(token)) setBudget(data)
      })
      .catch((reason: Error) => {
        if (budgetRequests.current.isCurrent(token)) setBudgetError(reason.message)
      })
      .finally(() => {
        if (budgetRequests.current.isCurrent(token)) setBudgetLoading(false)
      })
    return () => { budgetRequests.current.invalidate() }
  }, [budgetRefresh, budgetWeekStart])

  const periodReady = !balanceRefreshPending && summary !== null && (summary.period_mode === 'anchor' || summary.month === month)
  const periodMode = summary?.period_mode
  const budgetMatches = Boolean(
    budget && (!budgetWeekStart ? budget.is_current : budget.week_start === budgetWeekStart),
  )
  const monthLabel = useMemo(() => monthTitle(month), [month])

  const changeMonth = (next: string) => {
    if (next === month) return
    setLoading(true)
    setError('')
    setPreviousSummary(null)
    setSelectedCategory(null)
    setSelectedDate(null)
    setMonth(next)
  }

  const selectBudgetWeek = useCallback((weekStart: string) => {
    setBudgetLoading(true)
    setBudgetError('')
    setBudget(null)
    onBudgetWeekChange(weekStart)
  }, [onBudgetWeekChange])

  const openDrilldown = useCallback((preset: HistoryPreset) => {
    if (preset.category) {
      setSelectedCategory(preset.category)
      setSelectedDate(null)
    }
    if (preset.date) {
      setSelectedDate(preset.date)
      setSelectedCategory(null)
    }
    openHistory({ ...preset, since_anchor: preset.since_anchor ?? (periodMode === 'anchor') })
  }, [openHistory, periodMode])

  const openBudgetSettings = useCallback(() => setBudgetSheetOpen(true), [])
  const openUpcomingItem = useCallback(
    (kind: 'subscription' | 'debt' | 'personal_debt', id: number) => openUpcoming(kind, id),
    [openUpcoming],
  )
  const openBudgetHistory = useCallback((preset: HistoryPreset) => {
    if (budget) onBudgetDrilldown(preset, budget.week_start)
  }, [budget, onBudgetDrilldown])

  return (
    <div className="page overview-page" aria-busy={loading || budgetLoading || undefined}>
      <OverviewHeading />

      {balanceRefreshPending ? null : summary?.period_mode === 'anchor' ? (
        <div className="period-heading">
          <strong>С {formatDay(summary.period_start)} по {formatDay(summary.period_end)}</strong>
        </div>
      ) : (
        <div className="month-controls">
          <button type="button" className="app-icon-button"
            aria-label="Предыдущий месяц"
            onClick={() => changeMonth(shiftMonth(month, -1))}
          ><AppIcon name="chevronLeft" /></button>
          <div className="month-period-title">
            <strong>{monthLabel}</strong>
          </div>
          <button type="button" className="app-icon-button"
            aria-label="Следующий месяц"
            disabled={month >= todayMonth()}
            onClick={() => changeMonth(shiftMonth(month, 1))}
          ><AppIcon name="chevronRight" /></button>
        </div>
      )}

      {!periodReady && loading && (
        <div className="overview-loading">
          <PageLoading label="Загружаю сводку" />
        </div>
      )}
      {!periodReady && error && (
        <PageError message={error} onRetry={() => setSummaryRefresh((value) => value + 1)} />
      )}

      <div hidden={!periodReady} className="overview-period">
        {summary && (
          <>
            {error && (
              <Toast><TKNoticeBar
                className="notification-toast" role="alert" aria-live="assertive" tone="red"
                action={(
                  <TKButton size="sm" variant="plain" onClick={() => setSummaryRefresh((value) => value + 1)}>
                    Повторить
                  </TKButton>
                )}
              >
                {error}
              </TKNoticeBar></Toast>
            )}

            <div className="summary-metrics">
              <MetricTile
                className="metric-income"
                label="Доход"
                value={formatMoney(summary.income)}
                note={periodComparison(summary.income, previousSummary?.income)}
              />
              <MetricTile
                className="metric-expense"
                label="Расход"
                value={formatMoney(summary.expense)}
                note={periodComparison(summary.expense, previousSummary?.expense)}
              />
              <MetricTile
                className={`balance-tile${Number(summary.balance) < 0 ? ' metric-expense' : ''}`}
                label="Баланс"
                value={formatMoney(summary.balance)}
              />
              <LiquidityMetricTile
                balance={cashBalance}
                error={cashBalanceError}
                saving={savingBalance}
                onOpen={() => setAnchorSheetOpen(true)}
              />
            </div>
          </>
        )}

        <div className="overview-workspace">
          <div className="overview-column overview-column--primary">
            <UpcomingPaymentsCard
              refreshToken={summaryRefresh}
              onOpen={openUpcomingItem}
              onOpenSubscriptions={openSubscriptions}
            />
            {!budgetMatches && !budgetError && (
              <div className="overview-budget-loading">
                <PageLoading label="Загружаю бюджет" />
              </div>
            )}
            {budgetError && !budgetMatches && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{budgetError}</TKNoticeBar></Toast>}
            {budgetMatches && budget && (
              <BudgetCard
                budget={budget}
                onConfigure={openBudgetSettings}
                onSelectWeek={selectBudgetWeek}
                onOpenHistory={openBudgetHistory}
              />
            )}
            {budgetError && budgetMatches && (
              <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{budgetError}</TKNoticeBar></Toast>
            )}
          </div>

          <div className="overview-column overview-column--dynamics">
            {summary && (
              <RhythmChart
                summary={summary}
                selectedDate={selectedDate}
                onOpenHistory={openDrilldown}
              />
            )}
            <CashForecastCard refreshToken={summaryRefresh + budgetRefresh} />
          </div>

          <div className="overview-column overview-column--details">
            {summary && (
              <AnalyticsBlock
                periodReady={periodReady}
                refreshToken={summaryRefresh}
                month={summary.month}
                periodMode={summary.period_mode}
                selectedCategory={selectedCategory}
                onOpenHistory={openDrilldown}
              />
            )}
          </div>
        </div>
      </div>

      <TKSheet
        open={budgetSheetOpen}
        onClose={() => setBudgetSheetOpen(false)}
        title="Настройка недельного бюджета"
      >
        {budgetSheetOpen && (
          <BudgetSettingsForm
            onSaved={() => {
              setBudgetSheetOpen(false)
              setBudgetRefresh((value) => value + 1)
            }}
          />
        )}
      </TKSheet>

      <TKSheet
        open={anchorSheetOpen}
        onClose={() => setAnchorSheetOpen(false)}
        title={cashBalance?.has_anchor ? 'Сверка остатка' : 'Задать начальный остаток'}
      >
        {anchorSheetOpen && <AnchorForm
          balance={cashBalance}
          saving={savingBalance}
          setSaving={setSavingBalance}
          onConflict={setCashBalance}
          onSaved={(next) => {
            summaryRequests.current.invalidate()
            setBalanceRefreshPending(true)
            setCashBalance(next)
            setAnchorSheetOpen(false)
            setSelectedCategory(null)
            setSelectedDate(null)
            setLoading(true)
            setError('')
            setPreviousSummary(null)
            setSummaryRefresh((value) => value + 1)
          }}
        />}
      </TKSheet>
    </div>
  )
}

function OverviewHeading() {
  return (
    <header className="page-heading">
      <div>
        <h1 className="visually-hidden">Обзор</h1>
      </div>
    </header>
  )
}
