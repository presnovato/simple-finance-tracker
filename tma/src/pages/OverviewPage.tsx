import { Toast } from '../components/Toast'
import { useEffect, useRef, useState } from 'react'
import { TKButton, TKIconButton, TKNoticeBar, TKSheet } from 'tg-mini-app-uikit'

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
import { CategoryBreakdown } from './overview/CategoryBreakdown'
import { LiquidityMetricTile } from './overview/LiquidityMetricTile'
import { MetricTile } from './overview/MetricTile'
import { RhythmChart } from './overview/RhythmChart'
import { UpcomingPaymentsCard } from './overview/UpcomingPaymentsCard'
import { periodComparison } from './overview/overviewHelpers'

const SHOW_CATEGORY_BREAKDOWN = true

interface Props {
  openHistory: (preset: HistoryPreset) => void
  openUpcoming: (kind: 'subscription' | 'debt' | 'personal_debt', id: number) => void
  budgetWeekStart: string | null
  onBudgetWeekChange: (weekStart: string) => void
  onBudgetDrilldown: (preset: HistoryPreset, weekStart: string) => void
  refreshToken?: number
}

export function OverviewPage({
  openHistory,
  openUpcoming,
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
  const [categoriesOpen, setCategoriesOpen] = useState(true)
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
    setPreviousSummary(null)
    api<Summary>(`/api/summary${queryString({ month })}`)
      .then(async (data) => {
        if (!summaryRequests.current.isCurrent(token)) return
        setSummary(data)
        setBalanceRefreshPending(false)
        if (data.period_mode !== 'month') return
        try {
          const previous = await api<Summary>(
            `/api/summary${queryString({ month: shiftMonth(month, -1) })}`,
          )
          if (!summaryRequests.current.isCurrent(token)) return
          setPreviousSummary(previous)
        } catch {
          // The comparison note is optional; the current period stays visible.
        }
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
  const categoryTotal = Number(summary?.expense || 0)
  const budgetMatches = Boolean(
    budget && (!budgetWeekStart ? budget.is_current : budget.week_start === budgetWeekStart),
  )

  const changeMonth = (next: string) => {
    if (next === month) return
    setLoading(true)
    setError('')
    setPreviousSummary(null)
    setSelectedCategory(null)
    setSelectedDate(null)
    setMonth(next)
  }

  const selectBudgetWeek = (weekStart: string) => {
    setBudgetLoading(true)
    setBudgetError('')
    setBudget(null)
    onBudgetWeekChange(weekStart)
  }

  const openDrilldown = (preset: HistoryPreset) => {
    if (preset.category) {
      setSelectedCategory(preset.category)
      setSelectedDate(null)
    }
    if (preset.date) {
      setSelectedDate(preset.date)
      setSelectedCategory(null)
    }
    openHistory({ ...preset, since_anchor: summary?.period_mode === 'anchor' })
  }

  return (
    <div className="page overview-page" aria-busy={loading || budgetLoading || undefined}>
      <OverviewHeading />

      {balanceRefreshPending ? null : summary?.period_mode === 'anchor' ? (
        <div className="period-heading">
          <span className="eyebrow">С начального остатка</span>
          <strong>С {formatDay(summary.period_start)} по {formatDay(summary.period_end)}</strong>
        </div>
      ) : (
        <div className="month-controls">
          <TKIconButton
            size="md"
            variant="surface"
            icon="chevronLeft"
            label="Предыдущий месяц"
            onClick={() => changeMonth(shiftMonth(month, -1))}
          />
          <div className="month-period-title">
            <strong>{monthTitle(month)}</strong>
          </div>
          <TKIconButton
            size="md"
            variant="surface"
            icon="chevronRight"
            label="Следующий месяц"
            disabled={month >= todayMonth()}
            onClick={() => changeMonth(shiftMonth(month, 1))}
          />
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

      {summary && (
        <div hidden={!periodReady} className="overview-period">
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
              label="Баланс периода"
              value={formatMoney(summary.balance)}
              note={Number(summary.transfer_in) || Number(summary.transfer_out)
                ? 'доходы − расходы ± переводы'
                : 'доходы − расходы'}
            />
            <LiquidityMetricTile
              balance={cashBalance}
              error={cashBalanceError}
              saving={savingBalance}
              onOpen={() => setAnchorSheetOpen(true)}
            />
          </div>

          <div className="overview-workspace">
            <div className="overview-column overview-column--primary">
              <UpcomingPaymentsCard refreshToken={summaryRefresh} onOpen={(kind, id) => openUpcoming(kind, id)} />
              {!budgetMatches && !budgetError && (
                <div className="overview-budget-loading">
                  <PageLoading label="Загружаю бюджет" />
                </div>
              )}
              {budgetError && !budgetMatches && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{budgetError}</TKNoticeBar></Toast>}
              {budgetMatches && budget && (
                <BudgetCard
                  budget={budget}
                  onConfigure={() => setBudgetSheetOpen(true)}
                  onSelectWeek={selectBudgetWeek}
                  onOpenHistory={(preset) => onBudgetDrilldown(preset, budget.week_start)}
                />
              )}
              {budgetError && budgetMatches && (
                <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{budgetError}</TKNoticeBar></Toast>
              )}
            </div>

            <div className="overview-column overview-column--dynamics">
              <RhythmChart
                summary={summary}
                selectedDate={selectedDate}
                onOpenHistory={openDrilldown}
              />
              <CashForecastCard refreshToken={summaryRefresh + budgetRefresh} />
            </div>

            <div className="overview-column overview-column--details">
              {SHOW_CATEGORY_BREAKDOWN && (
                <CategoryBreakdown
                  categories={summary.categories}
                  total={categoryTotal}
                  open={categoriesOpen}
                  onToggle={() => setCategoriesOpen((value) => !value)}
                  onOpenHistory={openDrilldown}
                  periodStart={summary.period_start}
                  periodEnd={summary.period_end}
                  selectedCategory={selectedCategory}
                />
              )}
              <AnalyticsBlock
                periodReady={periodReady}
                refreshToken={summaryRefresh}
                month={summary.month}
                periodMode={summary.period_mode}
                selectedCategory={selectedCategory}
                onOpenHistory={openDrilldown}
              />
            </div>
          </div>
        </div>
      )}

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
