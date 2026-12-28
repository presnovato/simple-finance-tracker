import { TKButton, TKCard } from 'tg-mini-app-uikit'

import { formatDay, formatMoney } from '../../format'
import type { PersonalDebt } from '../../types'
import { dueStatus, isStale, personalSubtitle } from './debtHelpers'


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
  const payLabel = debt.direction === 'owed_to_me' ? 'Получить возврат' : 'Погасить долг'
  const advanceLabel = debt.direction === 'owed_to_me' ? 'Выдать ещё' : 'Занять ещё'
  const due = debt.due_date && debt.status === 'open' && !debt.archived
    ? dueStatus(debt.due_date)
    : null
  return (
    <TKCard id={id} className={[isStale(debt) ? 'personal-debt-card stale' : 'personal-debt-card', className].filter(Boolean).join(' ')}>
      <div className="personal-debt-head">
        <div>
          <span className="eyebrow">{debt.status === 'closed' ? 'Закрыт' : debt.direction === 'owed_to_me' ? 'Мне должны' : 'Я должен'}</span>
          <h3>{debt.person}</h3>
        </div>
        <strong>{formatMoney(debt.balance)}</strong>
      </div>
      <p className="personal-debt-subtitle">{personalSubtitle(debt)}</p>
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
          <TKButton size="sm" variant="surface" onClick={onMore}>Ещё</TKButton>
        </div>
      )}
      {!debt.archived && debt.status === 'closed' && (
        <div className="credit-actions">
          <TKButton size="sm" variant="surface" onClick={onMore}>Ещё</TKButton>
        </div>
      )}
      {debt.archived && (
        <div className="credit-actions">
          <TKButton size="sm" variant="surface" onClick={onRestore}>Восстановить</TKButton>
          <TKButton size="sm" variant="surface" onClick={onMore}>Ещё</TKButton>
        </div>
      )}
    </TKCard>
  )
}
