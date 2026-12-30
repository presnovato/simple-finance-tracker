import { memo, useMemo, useRef, type PointerEvent, type RefObject } from 'react'
import { TKCell, TKEmptyState, TKListGroup, TKSpinner } from 'tg-mini-app-uikit'

import { formatDay, formatMoney, formatRubles } from '../../format'
import type { Operation } from '../../types'
import { calculateDayTotals, compareOperations } from './historyHelpers'
import { finishHistorySwipe, type SwipeStart } from './historySwipe'

const EXPENSE = '#ff7f8e'
const INCOME = '#77e6b6'

export const HistoryGroups = memo(function HistoryGroups({
  items,
  loading,
  cursor,
  hasFilters,
  onOpen,
  onConfirm,
  onDelete,
  sentinelRef,
}: {
  items: Operation[]
  loading: boolean
  cursor: string | null
  hasFilters: boolean
  onOpen: (operation: Operation) => void
  onConfirm: (operation: Operation) => void
  onDelete: (operation: Operation) => void
  sentinelRef: RefObject<HTMLDivElement | null>
}) {
  const pointerStart = useRef<SwipeStart | null>(null)
  const suppressClick = useRef<number | null>(null)
  const groups = useMemo(() => {
    const byDate = new Map<string, Operation[]>()
    for (const item of [...items].sort(compareOperations)) {
      const day = byDate.get(item.op_date)
      if (day) day.push(item)
      else byDate.set(item.op_date, [item])
    }
    return [...byDate.entries()].map(([opDate, operations]) => ({
      opDate,
      operations,
      dayTotals: calculateDayTotals(operations),
    }))
  }, [items])

  return (
    <div className="history-groups">
      {groups.map(({ opDate, operations, dayTotals }) => {
        const dayNet = dayTotals.income - dayTotals.expense
        const tone = dayNet >= 0.5 ? 'positive' : dayNet <= -0.5 ? 'negative' : ''
        return (
          <div className="history-group" key={opDate}>
            <TKListGroup
              separatorInset={16}
              title={(
                <span className="history-day-title">
                  <strong>{formatDay(opDate)}</strong>
                  <span className={`history-day-net ${tone}`}>
                    {tone === 'positive' && '+'}{formatRubles(dayNet)}
                  </span>
                </span>
              )}
            >
              {operations.map((operation) => {
                const sign = operation.balance_adjustment
                  ? operation.transfer_direction === 'in' ? '+' : '−'
                  : operation.type === 'расход'
                  ? '−'
                  : operation.type === 'доход'
                    ? '+'
                    : operation.transfer_direction === 'in' ? '+' : operation.transfer_direction === 'self' ? '' : '−'
                const color = operation.balance_adjustment ? 'var(--tk-text-2)' : operation.type === 'расход' ? EXPENSE : operation.type === 'доход' ? INCOME : 'var(--tk-text-2)'
                const transferLabel = operation.type === 'перевод' && operation.transfer_direction === 'self'
                  ? 'между своими'
                  : null
                return (
                  <div
                    key={operation.id}
                    className="operation-swipe"
                    onPointerDown={(event: PointerEvent<HTMLDivElement>) => {
                      pointerStart.current = null
                      if (event.button !== 0 || operation.deleted_at) return
                      pointerStart.current = { id: event.pointerId, row: operation.id, x: event.clientX, y: event.clientY }
                      suppressClick.current = null
                    }}
                    onPointerUp={(event: PointerEvent<HTMLDivElement>) => {
                      const direction = finishHistorySwipe(pointerStart.current, event, operation)
                      pointerStart.current = null
                      if (!direction) return
                      suppressClick.current = operation.id
                      if (direction === 'left' && operation.needs_review) onConfirm(operation)
                      if (direction === 'right') onDelete(operation)
                    }}
                    onPointerCancel={() => { pointerStart.current = null }}
                    onClickCapture={(event) => {
                      if (event.detail === 0 || suppressClick.current !== operation.id) return
                      suppressClick.current = null
                      event.preventDefault()
                      event.stopPropagation()
                    }}
                  >
                    <TKCell
                      className={`operation-cell${operation.needs_review ? ' needs-review' : ''}`}
                      title={operation.comment || operation.category || 'Без описания'}
                      subtitle={[operation.note ? '📝' : null, operation.comment && operation.comment !== operation.category ? operation.category : null, operation.debt_related ? 'Долг' : null, transferLabel, operation.card_effect === 'purchase' ? `Покупка · #кредитка_${operation.card_tag}` : operation.card_effect === 'repayment' ? `Погашение карты · #кредитка_${operation.card_tag}` : null].filter(Boolean).join(' · ')}
                      onClick={() => onOpen(operation)}
                      value={<b className={`operation-amount ${operation.type}`} style={{ color }}>{sign}{formatMoney(operation.amount)}</b>}
                    />
                  </div>
                )
              })}
            </TKListGroup>
          </div>
        )
      })}

      {!loading && !items.length && (
        <TKEmptyState
          title={hasFilters ? 'Ничего не найдено' : 'История пока пуста'}
        />
      )}

      <div ref={sentinelRef} className="load-sentinel">
        {loading ? <TKSpinner label="Загружаю" /> : cursor ? null : items.length ? (
          <span className="load-end-label">Это вся история</span>
        ) : null}
      </div>
    </div>
  )
})
