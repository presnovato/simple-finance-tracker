import { useRef, type PointerEvent, type RefObject } from 'react'
import { TKCell, TKEmptyState, TKListGroup, TKSpinner } from 'tg-mini-app-uikit'

import { formatDay, formatMoney } from '../../format'
import type { Operation } from '../../types'
import { calculateDayTotals, compareOperations, formatDayNet } from './historyHelpers'
import { historySwipeDirection } from './historySwipe'

const EXPENSE = '#ff7f8e'
const INCOME = '#77e6b6'

export function HistoryGroups({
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
  const pointerStart = useRef<{ id: number; x: number; y: number } | null>(null)
  const suppressClick = useRef(false)
  const groups = new Map<string, Operation[]>()
  for (const item of [...items].sort(compareOperations)) {
    groups.set(item.op_date, [...(groups.get(item.op_date) || []), item])
  }

  return (
    <div className="history-groups">
      {[...groups.entries()].map(([opDate, operations]) => {
        const dayTotals = calculateDayTotals(operations)
        const dayNet = dayTotals.income - dayTotals.expense
        return (
          <div className="history-group" key={opDate}>
            <TKListGroup
              separatorInset={16}
              title={(
                <span className="history-day-title">
                  <strong>{formatDay(opDate)}</strong>
                  <span className={`history-day-net ${dayNet > 0 ? 'positive' : dayNet < 0 ? 'negative' : ''}`}>
                    {formatDayNet(dayNet)}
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
                    : operation.transfer_direction === 'in' ? '+' : ''
                const color = operation.balance_adjustment ? 'var(--tk-text-2)' : operation.type === 'расход' ? EXPENSE : operation.type === 'доход' ? INCOME : 'var(--tk-text-2)'
                const transferLabel = operation.type === 'перевод' && operation.transfer_direction === 'self'
                  ? 'между своими'
                  : null
                return (
                  <div
                    key={operation.id}
                    className="operation-swipe"
                    onPointerDown={(event: PointerEvent<HTMLDivElement>) => {
                      if (event.button !== 0) return
                      pointerStart.current = { id: event.pointerId, x: event.clientX, y: event.clientY }
                      suppressClick.current = false
                    }}
                    onPointerUp={(event: PointerEvent<HTMLDivElement>) => {
                      const start = pointerStart.current
                      pointerStart.current = null
                      if (!start || start.id !== event.pointerId) return
                      const direction = historySwipeDirection(start.x, start.y, event.clientX, event.clientY)
                      if (!direction) return
                      suppressClick.current = true
                      if (direction === 'left' && operation.needs_review) onConfirm(operation)
                      if (direction === 'right') onDelete(operation)
                    }}
                    onPointerCancel={() => { pointerStart.current = null }}
                    onClickCapture={(event) => {
                      if (!suppressClick.current) return
                      suppressClick.current = false
                      event.preventDefault()
                      event.stopPropagation()
                    }}
                  >
                    <TKCell
                      className={`operation-cell${operation.needs_review ? ' needs-review' : ''}`}
                      title={operation.comment || operation.category || 'Без описания'}
                      subtitle={[operation.note ? '📝' : null, operation.comment ? operation.category : null, transferLabel, operation.card_effect === 'purchase' ? `Покупка · #кредитка_${operation.card_tag}` : operation.card_effect === 'repayment' ? `Погашение карты · #кредитка_${operation.card_tag}` : null, operation.balance_adjustment ? null : operation.type].filter(Boolean).join(' · ')}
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
          text={hasFilters ? 'Измени или сбрось фильтры.' : 'Нажми «+ Операция» или отправь боту «такси 450».'}
        />
      )}

      <div ref={sentinelRef} className="load-sentinel">
        {loading ? <TKSpinner label="Загружаю" /> : cursor ? null : items.length ? (
          <span className="load-end-label">Это вся история</span>
        ) : null}
      </div>
    </div>
  )
}
