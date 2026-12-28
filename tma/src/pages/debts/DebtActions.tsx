import { TKButton } from 'tg-mini-app-uikit'

import type { DebtTarget } from './debtTypes'


export function DebtActions({
  target,
  onTransition,
  onEdit,
  onAdjust,
  onHistory,
  onArchive,
  onDelete,
}: {
  target: DebtTarget
  onTransition: (next: () => void) => void
  onEdit: () => void
  onAdjust?: () => void
  onHistory: () => void
  onArchive: () => void
  onDelete: () => void
}) {
  const active = target.kind === 'credit'
    ? target.debt.status === 'active'
    : target.debt.status === 'open'
  const archived = target.debt.archived
  const hasHistory = target.kind === 'credit'
    ? target.debt.history_count == null || target.debt.history_count > 0
    : target.debt.ledger_locked !== false

  return (
    <div className="debt-action-sheet">
      {!archived && <TKButton full variant="surface" onClick={() => onTransition(onEdit)}>Изменить</TKButton>}
      {active && onAdjust && <TKButton full variant="surface" onClick={() => onTransition(onAdjust)}>Уточнить остаток</TKButton>}
      <TKButton full variant="surface" onClick={() => onTransition(onHistory)}>История</TKButton>
      {!archived && <TKButton full variant="surface" onClick={() => onTransition(onArchive)}>В архив</TKButton>}
      {hasHistory && target.kind === 'credit' && target.debt.kind === 'credit_card' && (
        <small>Карту с операциями можно только архивировать. Удалённые операции можно восстановить.</small>
      )}
      {!hasHistory && (
        <TKButton full variant="destructive" onClick={onDelete}>Удалить запись</TKButton>
      )}
    </div>
  )
}
