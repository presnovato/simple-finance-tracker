import { TKButton, TKCard } from 'tg-mini-app-uikit'

import { ActionsButton } from './ActionsButton'
import { formatDay, formatMoney } from '../../format'
import type { PersonalDebt } from '../../types'
import { dueStatus, isStale } from './debtHelpers'


export function PersonalDebtCard({
  id,
  className,
  debt,
  onPay,
  onAdvance,
  onMore,
  onRestore,
}: {
  id?: string
  className?: string
  debt: PersonalDebt
  onPay: () => void
  onAdvance: () => void
  onMore: () => void
  onRestore: () => void
}) {
  const payLabel = debt.direction === 'owed_to_me' ? 'Возврат' : 'Погасить долг'
  const advanceLabel = debt.direction === 'owed_to_me' ? 'Выдать ещё' : 'Занять ещё'
  const due = debt.due_date && debt.status === 'open' && !debt.archived
    ? dueStatus(debt.due_date)
    : null
  return (
    <TKCard id={id} className={[isStale(debt) ? 'personal-debt-card stale' : 'personal-debt-card', className].filter(Boolean).join(' ')}>
      <div className="personal-debt-head">
        <div>
          {debt.status === 'closed' && <span className="eyebrow">Закрыт</span>}
          <h3>{debt.person}</h3>
        </div>
        <strong>{formatMoney(debt.balance)}</strong>
      </div>
      {due && debt.due_date && (
        <div className={`debt-due-status ${due.tone}`}>
          <strong>{due.label}</strong>
          <span>{formatDay(debt.due_date)}</span>
        </div>
      )}
      {!debt.archived && debt.status === 'open' && (
        <div className="credit-actions">
          <TKButton size="sm" variant="filled" onClick={onPay}>{payLabel}</TKButton>
          <TKButton size="sm" variant="surface" onClick={onAdvance}>{advanceLabel}</TKButton>
          <ActionsButton onClick={onMore} />
        </div>
      )}
      {!debt.archived && debt.status === 'closed' && (
        <div className="credit-actions">
          <ActionsButton onClick={onMore} />
        </div>
      )}
      {debt.archived && (
        <div className="credit-actions">
          <TKButton size="sm" variant="surface" onClick={onRestore}>Восстановить</TKButton>
          <ActionsButton onClick={onMore} />
        </div>
      )}
    </TKCard>
  )
}
