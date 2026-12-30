import { Toast } from '../components/Toast'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  TKButton,
  TKChip,
  TKNoticeBar,
  TKSearch,
  TKSheet,
} from 'tg-mini-app-uikit'

import { api, queryString } from '../api'
import { CaptureSheet } from '../components/CaptureSheet'
import { PageError } from '../components/PageState'
import { formatDay, formatMoney, todayMonth } from '../format'
import { haptic } from '../telegram'
import type {
  Categories,
  HistoryPreset,
  HistoryFlow,
  HistorySlice,
  Operation,
  OperationPage,
  OperationType,
} from '../types'
import { HistoryPeriod, monthEnd, shortMonth } from './history/HistoryFilterSheets'
import { HistoryCategories, HistoryIcon } from './history/HistoryCategories'
import { HistoryTotals } from './history/HistoryTotals'
import { AppIcon } from '../components/AppIcon'
import './history/history.css'
import { HistoryGroups } from './history/HistoryGroups'
import { claimHistoryCreateRequest } from './history/historyCreateRequest'
import { historyCategoryChips, historyFiltersFromPreset } from './history/historyHelpers'
import { OperationEditor } from './history/OperationEditor'
import { ReviewQueueCard } from './overview/ReviewQueueCard'

interface Props {
  preset: HistoryPreset
  presetVersion: number
  createRequest: number
  pendingCreate?: boolean
  onPendingCreateHandled?: () => void
  onReturnToBudget?: () => void
  onReturnToOverview?: () => void
}

export function HistoryPage({
  preset: requestedPreset,
  presetVersion,
  createRequest,
  pendingCreate = false,
  onPendingCreateHandled,
  onReturnToBudget,
  onReturnToOverview,
}: Props) {
  const preset = useMemo<HistoryPreset>(() => {
    if (Object.keys(requestedPreset).length) return requestedPreset
    const month = todayMonth()
    return { date_from: month + '-01', date_to: monthEnd(month) }
  }, [requestedPreset])
  const [initialFilters] = useState(() => historyFiltersFromPreset(preset))
  const [items, setItems] = useState<Operation[]>([])
  const [categories, setCategories] = useState<Categories>({ expense: [], income: [], archived_expense: [] })
  const [groups, setGroups] = useState<string[]>(initialFilters.groups)
  const [categoryOpen, setCategoryOpen] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [flow, setFlow] = useState<HistoryFlow | null>(null)
  const [breakdown, setBreakdown] = useState<HistorySlice[]>()
  const [useAnchor, setUseAnchor] = useState(initialFilters.useAnchor)
  const [type, setType] = useState<OperationType | ''>(initialFilters.type)
  const [date, setDate] = useState(initialFilters.date)
  const [dateFrom, setDateFrom] = useState(initialFilters.dateFrom)
  const [dateTo, setDateTo] = useState(initialFilters.dateTo)
  const [periodSheetOpen, setPeriodSheetOpen] = useState(false)
  const [needsReview, setNeedsReview] = useState(initialFilters.needsReview)
  const [showDeleted, setShowDeleted] = useState(false)
  const [searchInput, setSearchInput] = useState('')
  const [search, setSearch] = useState('')
  const [cursor, setCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [reviewCount, setReviewCount] = useState(0)
  const [error, setError] = useState('')
  const [refreshVersion, setRefreshVersion] = useState(0)
  const [editing, setEditing] = useState<Operation | null>(null)
  const [creating, setCreating] = useState<Record<string, unknown> | null>(null)
  const [captureOpen, setCaptureOpen] = useState(false)
  const [undo, setUndo] = useState<Operation[]>([])
  const requestVersion = useRef(0)
  const activeActions = useRef(new Set<number>())
  const loadMoreInFlight = useRef(false)
  const sentinel = useRef<HTMLDivElement | null>(null)
  const handledCreateRequest = useRef(createRequest)

  useEffect(() => {
    const claim = claimHistoryCreateRequest(
      handledCreateRequest.current,
      createRequest,
      pendingCreate,
    )
    if (!claim.open) return
    handledCreateRequest.current = claim.handledRequest
    setCreating({})
    if (pendingCreate) onPendingCreateHandled?.()
  }, [createRequest, onPendingCreateHandled, pendingCreate])

  useEffect(() => {
    api<Categories>('/api/categories').then(setCategories).catch(() => undefined)
  }, [])

  useEffect(() => {
    api<{ review_count: number }>('/api/summary')
      .then((summary) => setReviewCount(summary.review_count))
      .catch(() => undefined)
  }, [refreshVersion])

  useEffect(() => {
    const next = historyFiltersFromPreset(preset)
    setGroups(current => (
      current.length === next.groups.length && current.every((group, index) => group === next.groups[index])
        ? current
        : next.groups
    ))
    setType(next.type)
    setFlow(null)
    setUseAnchor(next.useAnchor)
    setDate(next.date)
    setDateFrom(next.dateFrom)
    setDateTo(next.dateTo)
    setNeedsReview(next.needsReview)
  }, [presetVersion, preset.since_anchor, preset.category, preset.category_null, preset.date, preset.date_from, preset.date_to, preset.needs_review, preset.type])

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(searchInput.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [searchInput])

  const filterQuery = useMemo(() => {
    const params = new URLSearchParams(queryString({
      type: type || undefined,
      flow: flow || undefined,
      date: date || undefined,
      since_anchor: useAnchor || undefined,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
      q: search || undefined,
      needs_review: needsReview || undefined,
      deleted: showDeleted || undefined,
    }))
    groups.forEach(group => params.append('group', group))
    return params.toString()
  }, [useAnchor, groups, type, flow, date, dateFrom, dateTo, search, needsReview, showDeleted])

  useEffect(() => {
    const controller = new AbortController()
    const version = ++requestVersion.current
    loadMoreInFlight.current = false
    sentinel.current?.closest('.app-content')?.scrollTo(0, 0)
    setItems([])
    setBreakdown(undefined)
    setCursor(null)
    setLoading(true)
    setError('')
    api<OperationPage>(`/api/operations?breakdown=1&${filterQuery}`, { signal: controller.signal })
      .then((page) => {
        if (controller.signal.aborted || version !== requestVersion.current) return
        setBreakdown(page.breakdown)
        setItems(page.items)
        setCursor(page.next_cursor)
      })
      .catch((reason: Error) => {
        if (controller.signal.aborted || version !== requestVersion.current) return
        setError(reason.message)
      })
      .finally(() => {
        if (!controller.signal.aborted && version === requestVersion.current) setLoading(false)
      })
    return () => controller.abort()
  }, [filterQuery, refreshVersion])

  const loadMore = useCallback(async () => {
    if (!cursor || loading || error || loadMoreInFlight.current) return
    loadMoreInFlight.current = true
    const version = requestVersion.current
    setLoading(true)
    try {
      const page = await api<OperationPage>(
        `/api/operations?before=${encodeURIComponent(cursor)}&${filterQuery}`,
      )
      if (version !== requestVersion.current) return
      setItems((current) => {
        const known = new Set(current.map((item) => item.id))
        return [...current, ...page.items.filter((item) => !known.has(item.id))]
          .sort((left, right) => right.op_date.localeCompare(left.op_date) || right.id - left.id)
      })
      setCursor(page.next_cursor)
    } catch (reason) {
      if (version === requestVersion.current) setError((reason as Error).message)
    } finally {
      if (version === requestVersion.current) {
        loadMoreInFlight.current = false
        setLoading(false)
      }
    }
  }, [cursor, filterQuery, loading, error])

  useEffect(() => {
    const node = sentinel.current
    if (!node) return
    const scrollRoot = node.closest('.app-content')
    const observer = new IntersectionObserver(
      ([entry]) => entry.isIntersecting && void loadMore(),
      {
        root: scrollRoot instanceof Element ? scrollRoot : null,
        rootMargin: '240px',
      },
    )
    observer.observe(node)
    return () => observer.disconnect()
  }, [loadMore])

  const dismissUndo = useCallback((id: number) => {
    setUndo((current) => current.filter((item) => item.id !== id))
  }, [])

  const refreshHistory = useCallback(() => {
    requestVersion.current += 1
    setRefreshVersion((value) => value + 1)
  }, [])

  const replaceItem = useCallback(() => {
    setEditing(null)
    setCreating(null)
    refreshHistory()
  }, [refreshHistory])

  const changeOperation = useCallback(async (operation: Operation, action: 'confirm' | 'delete' | 'restore') => {
    const { id } = operation
    if (activeActions.current.has(id)) return
    activeActions.current.add(id)
    try {
      const path = `/api/operations/${id}`
      if (action === 'delete') {
        await api(path, { method: 'DELETE' })
        setItems((current) => current.filter((item) => item.id !== id))
        setUndo((current) => [...current, operation])
      } else {
        await api(`${path}/${action}`, { method: 'POST' })
        if (action === 'restore') dismissUndo(id)
      }
      setEditing((current) => current?.id === id ? null : current)
      refreshHistory()
      haptic('medium')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      activeActions.current.delete(id)
    }
  }, [dismissUndo, refreshHistory])

  const confirmOperation = useCallback((operation: Operation) => {
    void changeOperation(operation, 'confirm')
  }, [changeOperation])

  const deleteOperation = useCallback((operation: Operation) => {
    void changeOperation(operation, 'delete')
  }, [changeOperation])

  const selectBreakdownCategory = useCallback((row: HistorySlice) => {
    setGroups([row.type === 'перевод' ? 'transfer' : row.category ? row.type + ':' + row.category : 'none'])
  }, [])

  const clearFilters = () => {
    setGroups([])
    setUseAnchor(false)
    setFlow(null)
    setSearchOpen(false)
    setType('')
    setDate('')
    setDateFrom('')
    setDateTo('')
    setNeedsReview(false)
    setShowDeleted(false)
    setSearchInput('')
    setSearch('')
  }

  const openReviewQueue = () => {
    clearFilters()
    setNeedsReview(true)
  }
  const hasFilters = Boolean(groups.length || type || flow || date || dateFrom || dateTo || needsReview || showDeleted || searchInput)
  const month = dateFrom.slice(0, 7)
  const periodLabel = date ? formatDay(date)
    : month && dateFrom === month + '-01' && dateTo === monthEnd(month) && !useAnchor ? shortMonth(month)
    : dateFrom && dateTo ? `${formatDay(dateFrom)} — ${formatDay(dateTo)}`
    : dateFrom ? 'С ' + formatDay(dateFrom) : dateTo ? 'По ' + formatDay(dateTo) : 'Всё время'
  const options = useMemo(() => [
    ...historyCategoryChips(categories).map(chip => ({ ...chip, key: chip.type + ':' + chip.value })),
    { key: 'transfer', label: 'Переводы', value: 'Переводы' },
    { key: 'none', label: 'Без категории', value: '' },
  ], [categories])
  const groupLabel = groups.length === 1
    ? options.find(option => option.key === groups[0])?.label ?? groups[0].split(':').slice(1).join(':')
    : groups.length ? `Выбрано: ${groups.length}` : 'Категории'

  return (
    <div className="page history-page">
      <header className="page-heading">
        <div>
          <h1 className="visually-hidden">История</h1>
        </div>
        <div className="page-heading-actions">
          {onReturnToOverview && (
            <TKButton size="sm" variant="plain" onClick={onReturnToOverview}>
              К обзору
            </TKButton>
          )}
          {onReturnToBudget && (
            <TKButton size="sm" variant="plain" onClick={onReturnToBudget}>
              К бюджету недели
            </TKButton>
          )}
        </div>
      </header>

      <div className="history-toolbar">
        <button className="history-pick" aria-label={`Период: ${periodLabel}`} aria-pressed={Boolean(date || dateFrom || dateTo)}
          onClick={() => setPeriodSheetOpen(true)}>
          <span>{periodLabel}</span><AppIcon name="chevronDown" size={16} />
        </button>
        <button className="history-pick" aria-label={`Категории: ${groupLabel}`} aria-pressed={!!groups.length}
          onClick={() => setCategoryOpen(true)}>
          <span>{groupLabel}</span><AppIcon name="chevronDown" size={16} />
        </button>
        <button aria-label="Поиск по комментарию" aria-expanded={searchOpen}
          onClick={() => { setSearchOpen(!searchOpen); setSearchInput(''); setSearch('') }}>
          <HistoryIcon name="search-01" />
        </button>
        {searchOpen && <TKSearch value={searchInput} onChange={setSearchInput} placeholder="Комментарий" showCancelAction={false} />}
      </div>
      {(searchOpen || showDeleted || needsReview || type) && (
        <div className="history-active-filters">
          {searchOpen && !showDeleted && <TKChip onClick={() => setShowDeleted(true)}>Удалённые</TKChip>}
          {showDeleted && <TKChip selected removable onClick={() => setShowDeleted(false)} onRemove={() => setShowDeleted(false)}>Удалённые</TKChip>}
          {needsReview && <TKChip selected removable onClick={() => setNeedsReview(false)} onRemove={() => setNeedsReview(false)}>На проверке</TKChip>}
          {type && <TKChip selected removable onClick={() => setType('')} onRemove={() => setType('')}>{type}</TKChip>}
        </div>
      )}
      <HistoryTotals data={breakdown} flow={flow} onFlow={setFlow} onCategory={selectBreakdownCategory} />

      <ReviewQueueCard count={reviewCount} onOpen={openReviewQueue} />

      {error && !items.length && (
        <PageError message={error} onRetry={refreshHistory} />
      )}
      {error && items.length > 0 && (
        <Toast><TKNoticeBar
          className="notification-toast" role="alert" aria-live="assertive" tone="red"
          action={<TKButton size="sm" variant="plain" onClick={refreshHistory}>Обновить</TKButton>}
        >
          {error}
        </TKNoticeBar></Toast>
      )}

      {(!error || items.length > 0) && (
        <HistoryGroups
          items={items}
          loading={loading}
          cursor={cursor}
          hasFilters={hasFilters}
          onOpen={setEditing}
          onConfirm={confirmOperation}
          onDelete={deleteOperation}
          sentinelRef={sentinel}
        />
      )}

      {categoryOpen && <HistoryCategories options={options} selected={groups}
        onClose={() => setCategoryOpen(false)}
        onApply={keys => {
          setGroups(keys)
          setCategoryOpen(false)
          setType('')
          setFlow(null)
        }} />}
      {periodSheetOpen && <HistoryPeriod from={date || dateFrom} to={date || dateTo}
        onClose={() => setPeriodSheetOpen(false)}
        onApply={(from, to) => {
          setDate('')
          setUseAnchor(false)
          setDateFrom(from)
          setDateTo(to)
          setPeriodSheetOpen(false)
        }} />}
      <TKSheet
        open={Boolean(editing)}
        onClose={() => setEditing(null)}
        title={showDeleted ? 'Удалённая операция' : 'Редактировать'}
      >
        {editing && showDeleted && (
          <div className="history-editor-form">
            <p>
              {formatMoney(editing.amount)}
              {' · '}
              {editing.type}
              {editing.type === 'перевод' && editing.transfer_direction === 'in' ? ' · входящий' : ''}
              {editing.type === 'перевод' && editing.transfer_direction === 'out' ? ' · исходящий' : ''}
              {editing.type === 'перевод' && editing.transfer_direction === 'self' ? ' · между своими' : ''}
              {editing.category ? ` · ${editing.category}` : ''}
            </p>
            {editing.comment && <p>{editing.comment}</p>}
            <p>{formatDay(editing.op_date)}</p>
            <TKButton full variant="filled" onClick={() => void changeOperation(editing, 'restore')}>
              Вернуть
            </TKButton>
          </div>
        )}
        {editing && !showDeleted && (
          editing.balance_adjustment ? (
            <div className="history-editor-form">
              <p>Корректировка · {formatMoney(editing.amount)}</p>
              <p>{formatDay(editing.op_date)}</p>
              <TKButton full variant="destructive" onClick={() => void changeOperation(editing, 'delete')}>Отменить корректировку</TKButton>
            </div>
          ) : (
          <OperationEditor
            key={editing.id}
            operation={editing}
            categories={categories}
            onSaved={replaceItem}
            onConfirm={() => void changeOperation(editing, 'confirm')}
            onDelete={() => void changeOperation(editing, 'delete')}
          />
          )
        )}
      </TKSheet>

      {undo.length > 0 && (
        <Toast><div className="undo-toast">
          {undo.map((item) => (
            <UndoNotice key={item.id} operation={item} onDismiss={dismissUndo}
              onRestore={() => void changeOperation(item, 'restore')} />
          ))}
        </div></Toast>
      )}

      <TKSheet testId="history-create" open={Boolean(creating)} onClose={() => setCreating(null)} title="Новая операция">
        {creating && <OperationEditor
          draft={creating}
          onCapture={() => {
            setCreating(null)
            setCaptureOpen(true)
          }}
          operation={null}
          categories={categories}
          onSaved={replaceItem}
        />}
      </TKSheet>

      <CaptureSheet
        open={captureOpen}
        onClose={() => setCaptureOpen(false)}
        onSaved={refreshHistory}
        onManual={(draft) => {
          setCaptureOpen(false)
          setCreating(draft ?? {})
        }}
      />
    </div>
  )
}

function UndoNotice({ operation, onDismiss, onRestore }: {
  operation: Operation
  onDismiss: (id: number) => void
  onRestore: () => void
}) {
  useEffect(() => {
    const timer = window.setTimeout(() => onDismiss(operation.id), 5_000)
    return () => window.clearTimeout(timer)
  }, [operation.id, onDismiss])

  return (
    <TKNoticeBar tone="accent" action={<TKButton size="sm" variant="plain" onClick={onRestore}>Отменить</TKButton>}>
      Операция удалена · {formatMoney(operation.amount)}
    </TKNoticeBar>
  )
}
