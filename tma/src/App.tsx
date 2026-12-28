import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { TKButton, TKProvider, TKSheet } from 'tg-mini-app-uikit'
import { haptic } from './telegram'
import type { HistoryPreset, UpcomingFocus } from './types'
import { initialTab, type Tab } from './tab'

const ACCENT = '#77e6b6'

const OverviewPage = lazy(() => import('./pages/OverviewPage').then((module) => ({ default: module.OverviewPage })))
const HistoryPage = lazy(() => import('./pages/HistoryPage').then((module) => ({ default: module.HistoryPage })))
const DebtsPage = lazy(() => import('./pages/DebtsPage').then((module) => ({ default: module.DebtsPage })))
const SubscriptionsPage = lazy(() => import('./pages/SubscriptionsPage').then((module) => ({ default: module.SubscriptionsPage })))

const tabs: { id: Tab; label: string }[] = [
  { id: 'overview', label: 'Обзор' },
  { id: 'history', label: 'История' },
  { id: 'debts', label: 'Долги' },
  { id: 'subs', label: 'Платежи' },
]

function initialHistoryPreset(): HistoryPreset {
  const params = new URLSearchParams(window.location.search)
  return params.get('review') === '1' ? { needs_review: true } : {}
}

export default function App() {
  const [tab, setTab] = useState<Tab>(() => initialTab(window.location.search))
  const [historyPreset, setHistoryPreset] = useState<HistoryPreset>(initialHistoryPreset)
  const [budgetWeekStart, setBudgetWeekStart] = useState<string | null>(null)
  const [historyReturnWeek, setHistoryReturnWeek] = useState<string | null>(null)
  const [presetVersion, setPresetVersion] = useState(0)
  const [upcomingFocus, setUpcomingFocus] = useState<UpcomingFocus | null>(null)
  const [createRequest, setCreateRequest] = useState(0)
  const [pendingCreateTab, setPendingCreateTab] = useState<Tab | null>(null)
  const [debtCreateChoice, setDebtCreateChoice] = useState(false)
  const [debtCreateKind, setDebtCreateKind] = useState<'credit' | 'personal'>('credit')

  useEffect(() => {
    try {
      window.localStorage.removeItem('finance-tracker:tma:v1:crypto-overview-hidden')
    } catch {
      // Storage may be unavailable in restricted browser contexts.
    }
  }, [])

  const clearPendingCreate = useCallback(() => setPendingCreateTab(null), [])

  const selectTab = (next: Tab) => {
    haptic()
    if (next !== 'history') setPendingCreateTab(null)
    if (tab === 'history' && next !== tab) {
      setHistoryPreset({})
      setHistoryReturnWeek(null)
    }
    setUpcomingFocus(null)
    setTab(next)
  }

  const openUpcoming = (kind: UpcomingFocus['kind'], id: number) => {
    haptic()
    setUpcomingFocus({ kind, id, nonce: Date.now() })
    setTab(kind === 'subscription' ? 'subs' : 'debts')
  }

  const create = () => {
    if (tab === 'overview') {
      setHistoryPreset({})
      setPresetVersion((value) => value + 1)
      setPendingCreateTab('history')
      setTab('history')
    } else if (tab === 'debts') {
      setDebtCreateChoice(true)
    } else {
      setCreateRequest((value) => value + 1)
    }
  }

  const createDebt = (kind: 'credit' | 'personal') => {
    setDebtCreateKind(kind)
    setDebtCreateChoice(false)
    setCreateRequest((value) => value + 1)
  }

  const openHistory = (preset: HistoryPreset) => {
    setHistoryReturnWeek(null)
    setHistoryPreset(preset)
    setPresetVersion((value) => value + 1)
    selectTab('history')
  }

  const openBudgetHistory = (preset: HistoryPreset, weekStart: string) => {
    setBudgetWeekStart(weekStart)
    setHistoryReturnWeek(weekStart)
    setHistoryPreset(preset)
    setPresetVersion((value) => value + 1)
    setTab('history')
  }

  const returnToBudget = () => {
    if (!historyReturnWeek) return
    setBudgetWeekStart(historyReturnWeek)
    selectTab('overview')
  }

  return (
    <TKProvider theme="dark" accent={ACCENT} className="app-shell">
      <div key={tab} className="app-content">
        <Suspense fallback={<div className="page-state">Открываю раздел…</div>}>
          {tab === 'overview' && (
            <OverviewPage
              openHistory={openHistory}
              openUpcoming={openUpcoming}
              budgetWeekStart={budgetWeekStart}
              onBudgetWeekChange={setBudgetWeekStart}
              onBudgetDrilldown={openBudgetHistory}
            />
          )}
          {tab === 'history' && (
            <HistoryPage
              preset={historyPreset}
              presetVersion={presetVersion}
              createRequest={createRequest}
              pendingCreate={pendingCreateTab === 'history'}
              onPendingCreateHandled={clearPendingCreate}
              onReturnToBudget={historyReturnWeek ? returnToBudget : undefined}
            />
          )}
          {tab === 'debts' && <DebtsPage focus={upcomingFocus} createRequest={createRequest} createKind={debtCreateKind} />}
          {tab === 'subs' && <SubscriptionsPage focus={upcomingFocus} createRequest={createRequest} openUpcoming={openUpcoming} />}
        </Suspense>
      </div>

      <button className="add-fab" type="button" aria-label="Добавить" onClick={create}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
      </button>

      <TKSheet open={debtCreateChoice} onClose={() => setDebtCreateChoice(false)} title="Что добавить">
        <div className="add-choice-list">
          <TKButton full variant="filled" onClick={() => createDebt('credit')}>Кредит или рассрочку</TKButton>
          <TKButton full variant="tonal" onClick={() => createDebt('personal')}>Личный долг</TKButton>
        </div>
      </TKSheet>

      <nav className="bottom-tabs" aria-label="Разделы приложения">
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            className={tab === item.id ? 'active' : ''}
            aria-current={tab === item.id ? 'page' : undefined}
            onClick={() => selectTab(item.id)}
          >
            <TabIcon name={item.id} />
            {item.label}
          </button>
        ))}
      </nav>
    </TKProvider>
  )
}

function TabIcon({ name }: { name: Tab }) {
  if (name === 'overview') {
    return (
      <svg className="tab-icon" viewBox="0 0 20 20" width="20" height="20" fill="currentColor" aria-hidden="true">
        <path d="M2.5 2.5h6v6h-6v-6Zm9 0h6v3.5h-6V2.5Zm0 6.5h6v8.5h-6V9Zm-9 2.5h6v6h-6v-6Z" />
      </svg>
    )
  }
  if (name === 'history') {
    return (
      <svg className="tab-icon" viewBox="0 0 20 20" width="20" height="20" fill="currentColor" aria-hidden="true">
        <path d="M3.5 4a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3ZM7 4.75h10v1.5H7v-1.5ZM3.5 8.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3ZM7 9.25h10v1.5H7v-1.5ZM3.5 13a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3ZM7 13.75h10v1.5H7v-1.5Z" />
      </svg>
    )
  }
  if (name === 'subs') {
    return (
      <svg className="tab-icon" viewBox="0 0 20 20" width="20" height="20" fill="currentColor" aria-hidden="true">
        <path d="M10 2.2a2.5 2.5 0 0 1 2.5 2.5v.8h1.8A2.7 2.7 0 0 1 17 8.2v6.1a2.7 2.7 0 0 1-2.7 2.7H5.7A2.7 2.7 0 0 1 3 14.3V8.2a2.7 2.7 0 0 1 2.7-2.7h1.8v-.8A2.5 2.5 0 0 1 10 2.2Zm0 1.7A.8.8 0 0 0 9.2 4.7v.8h1.6v-.8a.8.8 0 0 0-.8-.8ZM6.5 9.1a1 1 0 1 0 0 2 1 1 0 0 0 0-2Zm7 0a1 1 0 1 0 0 2 1 1 0 0 0 0-2Z" />
      </svg>
    )
  }
  return (
    <svg className="tab-icon" viewBox="0 0 20 20" width="20" height="20" fill="currentColor" aria-hidden="true">
      <path d="m7.6 3.2 1.4 1.4-2.4 2.4H13a4.5 4.5 0 0 1 0 9H8v-2h5a2.5 2.5 0 0 0 0-5H6.6L9 11.4l-1.4 1.4L2.8 8l4.8-4.8Z" />
    </svg>
  )
}
