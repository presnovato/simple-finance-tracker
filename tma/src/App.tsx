import { AppIcon } from './components/AppIcon'
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { TKButton, TKProvider, TKSheet } from 'tg-mini-app-uikit'
import { ServicePage } from './components/ServicePage'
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
  { id: 'service', label: 'Сервис' },
]

type HistoryReturn =
  | { kind: 'overview' }
  | { kind: 'budget'; weekStart: string }
  | null

function initialHistoryPreset(): HistoryPreset {
  const params = new URLSearchParams(window.location.search)
  return params.get('review') === '1' ? { needs_review: true } : {}
}

export default function App() {
  const [tab, setTab] = useState<Tab>(() => initialTab(window.location.search))
  const [overviewMounted, setOverviewMounted] = useState(tab === 'overview')
  const [overviewRefresh, setOverviewRefresh] = useState(0)
  const [historyPreset, setHistoryPreset] = useState<HistoryPreset>(initialHistoryPreset)
  const [budgetWeekStart, setBudgetWeekStart] = useState<string | null>(null)
  const [historyReturn, setHistoryReturn] = useState<HistoryReturn>(null)
  const [presetVersion, setPresetVersion] = useState(0)
  const [upcomingFocus, setUpcomingFocus] = useState<UpcomingFocus | null>(null)
  const [createRequest, setCreateRequest] = useState(0)
  const [pendingCreateTab, setPendingCreateTab] = useState<Tab | null>(null)
  const [debtCreateChoice, setDebtCreateChoice] = useState(false)
  const [debtCreateKind, setDebtCreateKind] = useState<'credit' | 'personal'>('credit')
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const overviewScroll = useRef(0)
  const returnFocus = useRef<HTMLElement | null>(null)
  const pendingFocus = useRef<'panel' | HTMLElement | null>(null)
  const panelRefs = useRef<Partial<Record<Tab, HTMLDivElement | null>>>({})

  useEffect(() => {
    try {
      window.localStorage.removeItem('finance-tracker:tma:v1:crypto-overview-hidden')
    } catch {
      // Storage may be unavailable in restricted browser contexts.
    }
  }, [])

  useEffect(() => {
    if (tab === 'overview' && !overviewMounted) setOverviewMounted(true)
  }, [overviewMounted, tab])

  useLayoutEffect(() => {
    const scroller = scrollRef.current
    if (scroller) {
      scroller.scrollTop = tab === 'overview' ? overviewScroll.current : 0
    }
    const pending = pendingFocus.current
    if (!pending) return
    pendingFocus.current = null
    const target = pending === 'panel' ? panelRefs.current[tab] : pending
    if (target && target.isConnected && !target.closest('[hidden]')) {
      target.focus({ preventScroll: true })
    } else {
      panelRefs.current[tab]?.focus({ preventScroll: true })
    }
  }, [tab])

  const rememberOverviewScroll = () => {
    if (tab === 'overview') {
      overviewScroll.current = scrollRef.current?.scrollTop ?? 0
    }
  }

  const clearFocusIntent = () => {
    returnFocus.current = null
    pendingFocus.current = null
  }

  const resetHistoryOnLeave = (next: Tab) => {
    if (tab === 'history' && next !== 'history') {
      setHistoryPreset({})
      setHistoryReturn(null)
    }
  }

  const clearPendingCreate = useCallback(() => setPendingCreateTab(null), [])

  const selectTab = (next: Tab) => {
    if (next === tab) return
    haptic()
    rememberOverviewScroll()
    resetHistoryOnLeave(next)
    if (next !== 'history') setPendingCreateTab(null)
    if (next === 'overview') setOverviewRefresh((value) => value + 1)
    clearFocusIntent()
    setUpcomingFocus(null)
    setTab(next)
  }

  const openUpcoming = (kind: UpcomingFocus['kind'], id: number) => {
    haptic()
    const next: Tab = kind === 'subscription' ? 'subs' : 'debts'
    if (next !== tab) {
      rememberOverviewScroll()
      resetHistoryOnLeave(next)
      clearFocusIntent()
      pendingFocus.current = 'panel'
    }
    setUpcomingFocus({ kind, id, nonce: Date.now() })
    setTab(next)
  }

  const create = () => {
    if (tab === 'overview') {
      haptic()
      rememberOverviewScroll()
      clearFocusIntent()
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
    rememberOverviewScroll()
    returnFocus.current = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    pendingFocus.current = 'panel'
    setPendingCreateTab(null)
    setHistoryReturn({ kind: 'overview' })
    setHistoryPreset(preset)
    setPresetVersion((value) => value + 1)
    setTab('history')
  }

  const openBudgetHistory = (preset: HistoryPreset, weekStart: string) => {
    rememberOverviewScroll()
    returnFocus.current = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    pendingFocus.current = 'panel'
    setPendingCreateTab(null)
    setBudgetWeekStart(weekStart)
    setHistoryReturn({ kind: 'budget', weekStart })
    setHistoryPreset(preset)
    setPresetVersion((value) => value + 1)
    setTab('history')
  }

  const returnToBudget = () => {
    if (!historyReturn || historyReturn.kind !== 'budget') return
    setBudgetWeekStart(historyReturn.weekStart)
    pendingFocus.current = returnFocus.current ?? 'panel'
    returnFocus.current = null
    setHistoryPreset({})
    setHistoryReturn(null)
    setPendingCreateTab(null)
    setOverviewRefresh((value) => value + 1)
    setUpcomingFocus(null)
    setTab('overview')
  }

  const returnToOverview = () => {
    if (!historyReturn || historyReturn.kind !== 'overview') return
    pendingFocus.current = returnFocus.current ?? 'panel'
    returnFocus.current = null
    setHistoryPreset({})
    setHistoryReturn(null)
    setPendingCreateTab(null)
    setOverviewRefresh((value) => value + 1)
    setUpcomingFocus(null)
    setTab('overview')
  }

  const showOverview = overviewMounted || tab === 'overview'

  return (
    <TKProvider theme="dark" accent={ACCENT} className={`app-shell app-shell--${tab}`}>
      <div ref={scrollRef} className="app-content">
        {showOverview && (
          <div
            ref={(node) => { panelRefs.current.overview = node }}
            className="app-panel"
            data-panel="overview"
            hidden={tab !== 'overview'}
            tabIndex={-1}
          >
            <Suspense fallback={<div className="page-state">Открываю раздел…</div>}>
              <OverviewPage
                openHistory={openHistory}
                openUpcoming={openUpcoming}
                openSubscriptions={() => selectTab('subs')}
                budgetWeekStart={budgetWeekStart}
                onBudgetWeekChange={setBudgetWeekStart}
                onBudgetDrilldown={openBudgetHistory}
                refreshToken={overviewRefresh}
              />
            </Suspense>
          </div>
        )}
        {tab !== 'overview' && (
          <div
            ref={(node) => { panelRefs.current[tab] = node }}
            className="app-panel"
            data-panel={tab}
            tabIndex={-1}
          >
            <Suspense fallback={<div className="page-state">Открываю раздел…</div>}>
              {tab === 'history' && (
                <HistoryPage
                  preset={historyPreset}
                  presetVersion={presetVersion}
                  createRequest={createRequest}
                  pendingCreate={pendingCreateTab === 'history'}
                  onPendingCreateHandled={clearPendingCreate}
                  onReturnToBudget={historyReturn?.kind === 'budget' ? returnToBudget : undefined}
                  onReturnToOverview={historyReturn?.kind === 'overview' ? returnToOverview : undefined}
                />
              )}
              {tab === 'debts' && <DebtsPage focus={upcomingFocus} createRequest={createRequest} createKind={debtCreateKind} />}
              {tab === 'subs' && <SubscriptionsPage focus={upcomingFocus} createRequest={createRequest} openUpcoming={openUpcoming} />}
              {tab === 'service' && <ServicePage />}
            </Suspense>
          </div>
        )}
      </div>

      {tab !== 'overview' && tab !== 'service' && (
        <button className="add-fab" type="button" aria-label="Добавить" onClick={create}>
          <AppIcon name="plus" size={25} />
        </button>
      )}

      <TKSheet open={debtCreateChoice} onClose={() => setDebtCreateChoice(false)} title="Что добавить">
        <div className="add-choice-list">
          <TKButton full variant="filled" onClick={() => createDebt('credit')}>Кредит или рассрочку</TKButton>
          <TKButton full variant="tonal" onClick={() => createDebt('personal')}>Личный долг</TKButton>
        </div>
      </TKSheet>

      <nav className="bottom-tabs bottom-tabs--five" aria-label="Разделы приложения">
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            className={tab === item.id ? 'active' : ''}
            aria-current={tab === item.id ? 'page' : undefined}
            onClick={() => selectTab(item.id)}
          >
            <AppIcon className="tab-icon" name={item.id} />
            {item.label}
          </button>
        ))}
      </nav>
    </TKProvider>
  )
}
