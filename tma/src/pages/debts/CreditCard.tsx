import type { CSSProperties } from 'react'
import { TKButton, TKCard, TKProgress } from 'tg-mini-app-uikit'

import { ActionsButton } from './ActionsButton'
import { formatDay, formatMoney } from '../../format'
import type { Debt } from '../../types'
import { GREEN, PURPLE } from './debtTypes'
import { dueStatus, formatPercent } from './debtHelpers'


export function CreditCard({
  debt,
  onPay,
  onMore,
  onRestore,
}: {
  debt: Debt
  onPay: () => void
  onMore: () => void
  onRestore: () => void
}) {
  const paymentAmount = debt.next_payment_amount ?? debt.min_payment
  const paymentDue = debt.next_payment_date && debt.status === 'active' ? dueStatus(debt.next_payment_date) : null
  const dueDetails = debt.next_payment_date
    ? `${formatDay(debt.next_payment_date)} · ${paymentAmount ? formatMoney(paymentAmount) : 'Сумма не указана'}`
    : ''
  const balance = (
    <div className="credit-balance">
      <strong>{formatMoney(debt.balance)}</strong>
      {paymentDue && (
        <small className={`credit-due ${paymentDue.tone}`} title={dueDetails}
          aria-label={`${paymentDue.label}: ${dueDetails}`}>
          {paymentDue.label}
        </small>
      )}
    </div>
  )
  const actions = (
    <div className="credit-actions">
      {debt.archived ? (
        <TKButton size="sm" variant="surface" onClick={onRestore}>Восстановить</TKButton>
      ) : debt.status === 'active' && (
        <TKButton size="sm" variant="filled" onClick={onPay}>Внести платёж</TKButton>
      )}
      <ActionsButton onClick={onMore} />
    </div>
  )
  if (debt.kind === 'credit_card') {
    const limit = Number(debt.credit_limit)
    const used = limit > 0 ? Number(debt.balance) / limit * 100 : null
    const eyebrow = debt.status === 'closed'
      ? 'Закрыт'
      : debt.priority == null ? 'Кредитная карта' : `Приоритет №${debt.priority}`
    return (
      <TKCard className={debt.status === 'closed' ? 'credit-card closed' : 'credit-card'}>
        <div className="credit-card-head">
          <div>
            <span className="eyebrow">{eyebrow}</span>
            <h3>{debt.creditor}</h3>
          </div>
          {balance}
        </div>
        {used !== null && (
          <TKProgress
            value={Math.min(100, used)}
            label={`Использовано ${formatPercent(used)}% кредитного лимита`}
            size="sm"
            style={{ '--tk-accent': PURPLE, '--tk-accent-grad': PURPLE } as CSSProperties}
          />
        )}
        {(debt.minimum_payment_percent != null || debt.next_payment_amount != null) && (
          <div className="credit-meta">
            {debt.minimum_payment_percent != null
              ? <span>Минимум — {formatPercent(debt.minimum_payment_percent)}% от долга</span>
              : debt.next_payment_amount != null && <span>Минимум указан вручную</span>}
            {!debt.next_payment_date && debt.next_payment_amount && (
              <span>Минимальный платёж: {formatMoney(debt.next_payment_amount)}</span>
            )}
          </div>
        )}
        {actions}
      </TKCard>
    )
  }
  return (
    <TKCard className={debt.status === 'closed' ? 'credit-card closed' : 'credit-card'}>
      <div className="credit-card-head">
        <div>
          <span className="eyebrow">{debt.status === 'closed' ? 'Закрыт' : debt.priority == null ? 'Приоритет не задан' : `Приоритет №${debt.priority}`}</span>
          <h3>{debt.loan_name || debt.creditor}</h3>
        </div>
        {balance}
      </div>
      <TKProgress
        value={Number(debt.progress)}
        label={`${debt.creditor}: погашено ${debt.progress}%`}
        size="sm"
        style={{
          '--tk-accent': debt.status === 'closed' ? GREEN : PURPLE,
          '--tk-accent-grad': debt.status === 'closed' ? GREEN : PURPLE,
        } as CSSProperties}
      />
      {((!paymentDue && paymentAmount) || debt.status === 'closed') && (
        <div className="credit-meta">
          {!paymentDue && paymentAmount && <span>Платёж {formatMoney(paymentAmount)}</span>}
          {debt.status === 'closed' && <span>Погашен</span>}
        </div>
      )}
      {actions}
    </TKCard>
  )
}
