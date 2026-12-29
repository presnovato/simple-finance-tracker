import { Toast } from '../components/Toast'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  TKButton,
  TKChip,
  TKNoticeBar,
  TKSearch,
  TKSegmented,
  TKSheet,
} from 'tg-mini-app-uikit'

import { api, queryString } from '../api'
import { CaptureSheet } from '../components/CaptureSheet'
import { PageError } from '../components/PageState'
import { formatDay, formatMoney } from '../format'
import { haptic } from '../telegram'
import type {
  Categories,
  HistoryPreset,
  Operation,
  OperationPage,
  OperationType,
} from '../types'
import { HistoryFilterSheets } from './history/HistoryFilterSheets'
import { HistoryGroups } from './history/HistoryGroups'
import { claimHistoryCreateRequest } from './history/historyCreateRequest'
import { historyCategoryChips } from './history/historyHelpers'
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

const TYPE_OPTIONS = [
  { value: '', label: 'Все' },
  { value: 'расход', label: 'Расход' },
  { value: 'доход', label: 'Доход' },
  { value: 'перевод', label: 'Перевод' },
]

export function HistoryPage({
  preset,
  presetVersion,
  createRequest,
  pendingCreate = false,
  onPendingCreateHandled,
  onReturnToBudget,
  onReturnToOverview,
}: Props) {
  const [items, setItems] = useState<Operation[]>([])
  const [categories, setCategories] = useState<Categories>({ expense: [], income: [], archived_expense: [] })
  const [category, setCategory] = useState('')
  const [categoryNull, setCategoryNull] = useState(false)
  const [type, setType] = useState<OperationType | ''>('')
  const [date, setDate] = useState('')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [periodDraft, setPeriodDraft] = useState({ from: '', to: '' })
  const [periodError, setPeriodError] = useState('')
  const [filterSheetOpen, setFilterSheetOpen] = useState(false)
  const [periodSheetOpen, setPeriodSheetOpen] = useState(false)
  const [needsReview, setNeedsReview] = useState(false)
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
    const presetCategory = preset.category || ''
    if (preset.category_null || presetCategory === 'Без категории') {
      setCategory('')
      setCategoryNull(true)
    } else {
      setCategory(presetCategory)
      setCategoryNull(false)
    }
    setType(preset.type || '')
    setDate(preset.date || '')
    setDateFrom(preset.date_from || '')
    setDateTo(preset.date_to || '')
    setNeedsReview(Boolean(preset.needs_review))
  }, [presetVersion, preset.category, preset.category_null, preset.date, preset.date_from, preset.date_to, preset.needs_review, preset.type])

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(searchInput.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [searchInput])

  const filterQuery = useMemo(() => ({
    category: category || undefined,
    category_null: categoryNull ? true : undefined,
    type: type || undefined,
    date: date || undefined,
    since_anchor: preset.since_anchor && (date || dateFrom) === (preset.date || preset.date_from) || undefined,
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
    q: search || undefined,
    needs_review: needsReview ? true : undefined,
    deleted: showDeleted ? true : undefined,
  }), [preset.since_anchor, preset.date, preset.date_from, category, categoryNull, type, date, dateFrom, dateTo, search, needsReview, showDeleted])

  useEffect(() => {
    const version = ++requestVersion.current
    setItems([])
    setCursor(null)
    setLoading(true)
    setError('')
    api<OperationPage>(`/api/operations${queryString(filterQuery)}`)
      .then((page) => {
        if (version !== requestVersion.current) return
        setItems(page.items)
        setCursor(page.next_cursor)
      })
      .catch((reason: Error) => version === requestVersion.current && setError(reason.message))
      .finally(() => version === requestVersion.current && setLoading(false))
  }, [filterQuery, refreshVersion])

  const loadMore = useCallback(async () => {
    if (!cursor || loading || error) return
    const version = requestVersion.current
    setLoading(true)
    try {
      const page = await api<OperationPage>(
        `/api/operations${queryString({ ...filterQuery, before: cursor })}`,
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
      if (version === requestVersion.current) setLoading(false)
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

  const refreshHistory = () => {
    requestVersion.current += 1
    setRefreshVersion((value) => value + 1)
  }

  const replaceItem = () => {
    setEditing(null)
    setCreating(null)
    refreshHistory()
  }

  const changeOperation = async (operation: Operation, action: 'confirm' | 'delete' | 'restore') => {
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
  }

  const clearFilters = () => {
    setCategory('')
    setCategoryNull(false)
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
    setCategory('')
    setCategoryNull(false)
    setType('')
    setDate('')
    setDateFrom('')
    setDateTo('')
    setShowDeleted(false)
    setSearchInput('')
    setSearch('')
    setNeedsReview(true)
  }
  const hasFilters = Boolean(
    category || categoryNull || type || date || dateFrom || dateTo || needsReview || showDeleted || searchInput,
  )

  const openPeriodSheet = () => {
    setPeriodDraft({ from: dateFrom, to: dateTo })
    setPeriodError('')
    setPeriodSheetOpen(true)
  }

  const applyPeriod = () => {
    if (periodDraft.from && periodDraft.to && periodDraft.from > periodDraft.to) {
      setPeriodError('Начало периода не может быть позже конца.')
      return
    }
    setDate('')
    setDateFrom(periodDraft.from)
    setDateTo(periodDraft.to)
    setPeriodSheetOpen(false)
  }

  const clearPeriod = () => {
    setPeriodDraft({ from: '', to: '' })
    setDateFrom('')
    setDateTo('')
  }

  const categoryChips = historyCategoryChips(categories)
  const selectedCategoryLabel = categoryChips.find(
    (chip) => chip.value === category && chip.type === type,
  )?.label ?? category
  const periodLabel = dateFrom || dateTo
    ? dateFrom && dateTo
      ? `${formatDay(dateFrom)} — ${formatDay(dateTo)}`
      : `${dateFrom ? 'С' : 'По'} ${formatDay(dateFrom || dateTo)}`
    : ''
  const activeFilterCount = Number(needsReview) + Number(showDeleted)
    + Number(Boolean(dateFrom || dateTo))
    + Number(Boolean(date))
    + Number(Boolean(category))
    + Number(categoryNull)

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
          {hasFilters && (
            <TKButton size="sm" variant="plain" onClick={clearFilters}>Сбросить</TKButton>
          )}
        </div>
      </header>

      <div className="history-toolbar">
        <TKSearch
          value={searchInput}
          onChange={setSearchInput}
          placeholder="Комментарий"
          showCancelAction={false}
        />
        <TKButton size="sm" variant="tonal" onClick={() => setFilterSheetOpen(true)}>
          {activeFilterCount ? `Фильтры · ${activeFilterCount}` : 'Фильтры'}
        </TKButton>
      </div>

      <div className="history-filter-options">
        <TKSegmented
          full
          ariaLabel="Тип операции"
          options={TYPE_OPTIONS}
          value={type}
          onChange={(value) => setType(value as OperationType | '')}
        />
        {activeFilterCount > 0 && (
          <div className="history-active-filters">
            {showDeleted && (
              <TKChip selected removable onClick={() => setShowDeleted(false)} onRemove={() => setShowDeleted(false)}>
                Удалённые
              </TKChip>
            )}
            {needsReview && (
              <TKChip
                selected
                removable
                onClick={() => setNeedsReview(false)}
                onRemove={() => setNeedsReview(false)}
              >
                На проверке
              </TKChip>
            )}
            {periodLabel && (
              <TKChip selected removable onClick={openPeriodSheet} onRemove={clearPeriod}>
                {periodLabel}
              </TKChip>
            )}
            {date && (
              <TKChip selected removable onClick={() => setDate('')} onRemove={() => setDate('')}>
                День · {formatDay(date)}
              </TKChip>
            )}
            {category && (
              <TKChip selected removable onClick={() => setCategory('')} onRemove={() => setCategory('')}>
                {selectedCategoryLabel}
              </TKChip>
            )}
            {categoryNull && (
              <TKChip selected removable onClick={() => setCategoryNull(false)} onRemove={() => setCategoryNull(false)}>
                Без категории
              </TKChip>
            )}
          </div>
        )}
      </div>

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
          onConfirm={(operation) => void changeOperation(operation, 'confirm')}
          onDelete={(operation) => void changeOperation(operation, 'delete')}
          sentinelRef={sentinel}
        />
      )}

      <HistoryFilterSheets
        filterOpen={filterSheetOpen}
        showDeleted={showDeleted}
        onToggleDeleted={() => setShowDeleted((value) => !value)}
        periodOpen={periodSheetOpen}
        category={category}
        categoryNull={categoryNull}
        type={type}
        date={date}
        needsReview={needsReview}
        categoryChips={categoryChips}
        periodLabel={periodLabel}
        periodDraft={periodDraft}
        periodError={periodError}
        activeFilterCount={activeFilterCount}
        onCloseFilter={() => setFilterSheetOpen(false)}
        onClosePeriod={() => setPeriodSheetOpen(false)}
        onCategory={(value, categoryType) => {
          setCategory(value)
          if (value) {
            setCategoryNull(false)
            setType(categoryType)
          }
        }}
        onToggleCategoryNull={() => {
          setCategory('')
          setCategoryNull((value) => !value)
        }}
        onDate={setDate}
        onToggleNeedsReview={() => setNeedsReview((value) => !value)}
        onOpenPeriod={openPeriodSheet}
        onPeriodDraft={setPeriodDraft}
        onApplyPeriod={applyPeriod}
        onClearPeriod={clearPeriod}
        onClearFilters={clearFilters}
      />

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

      <TKSheet open={Boolean(creating)} onClose={() => setCreating(null)} title="Новая операция">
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
