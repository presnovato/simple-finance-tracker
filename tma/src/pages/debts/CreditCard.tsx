import type { CSSProperties } from 'react'
import { TKButton, TKCard, TKProgress } from 'tg-mini-app-uikit'

import { formatDay, formatMoney } from '../../format'
import type { Debt } from '../../types'
import { GREEN, PURPLE } from './debtTypes'
import { dueStatus, formatPercent, repaidPrincipalAmount } from './debtHelpers'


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
  const paymentDue = debt.next_payment_date ? dueStatus(debt.next_payment_date) : null
  if (debt.kind === 'credit_card') {
    return (
      <TKCard className="credit-card">
        <div className="credit-card-head">
          <div>
            <span className="eyebrow">Кредитная карта</span>
            <h3>{debt.creditor}</h3>
            <span className="credit-card-subtitle">#кредитка_{debt.card_tag}</span>
          </div>
          <strong>{formatMoney(debt.balance)}</strong>
        </div>
        <div className="credit-meta">
          {debt.next_payment_date && (
            <span className={`debt-due-status ${paymentDue?.tone}`}>
              <strong>{paymentDue?.label}</strong>
              <span>{formatDay(debt.next_payment_date)} · {debt.next_payment_amount ? formatMoney(debt.next_payment_amount) : 'Сумма не указана'}</span>
            </span>
          )}
          {debt.minimum_payment_percent != null
            ? <span>Минимум — {formatPercent(debt.minimum_payment_percent)}% от долга</span>
            : debt.next_payment_amount != null && <span>Минимум указан вручную</span>}
          {!debt.next_payment_date && debt.next_payment_amount && (
            <span>Минимальный платёж: {formatMoney(debt.next_payment_amount)}</span>
          )}
        </div>
        <p className="sheet-hint">Покупки и погашения записывай сообщением с тегом карты. Покупка не списывает свои деньги; погашение записывается как расход.</p>
        {!debt.archived ? (
          <div className="credit-actions"><TKButton size="sm" variant="surface" onClick={onMore}>Ещё</TKButton></div>
        ) : (
          <div className="credit-actions">
            <TKButton size="sm" variant="surface" onClick={onRestore}>Восстановить</TKButton>
            <TKButton size="sm" variant="surface" onClick={onMore}>Ещё</TKButton>
          </div>
        )}
      </TKCard>
    )
  }
  const paymentAmount = debt.next_payment_amount ?? debt.min_payment
  const loanPaymentDue = debt.next_payment_date && debt.status === 'active'
    ? paymentDue
    : null
  return (
    <TKCard className={debt.status === 'closed' ? 'credit-card closed' : 'credit-card'}>
      <div className="credit-card-head">
        <div>
          <span className="eyebrow">{debt.status === 'closed' ? 'Закрыт' : debt.priority == null ? 'Приоритет не задан' : `Приоритет №${debt.priority}`}</span>
          <h3>{debt.loan_name || debt.creditor}</h3>
          {(debt.loan_name || debt.contract_ref) && (
            <span className="credit-card-subtitle">
              {debt.loan_name ? debt.creditor : null}
              {debt.contract_ref ? `${debt.loan_name ? ' · ' : ''}договор ${debt.contract_ref}` : null}
            </span>
          )}
        </div>
        <strong>{formatMoney(debt.balance)}</strong>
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
      <div className="credit-progress-caption">
        Погашено тела {formatMoney(repaidPrincipalAmount(debt.principal, debt.balance))} ({formatPercent(debt.progress)}%)
      </div>
      <div className="credit-meta">
        {loanPaymentDue && debt.next_payment_date && (
          <span className={`debt-due-status ${loanPaymentDue.tone}`}>
            <strong>{loanPaymentDue.label}</strong>
            <span>{formatDay(debt.next_payment_date)} · {paymentAmount ? formatMoney(paymentAmount) : 'сумма не указана'}</span>
          </span>
        )}
        {!loanPaymentDue && paymentAmount && <span>Платёж {formatMoney(paymentAmount)}</span>}
        {debt.status === 'closed' && <span>Погашен</span>}
      </div>
      {!debt.archived && debt.status === 'active' && (
        <div className="credit-actions">
          <TKButton size="sm" variant="filled" onClick={onPay}>Внести платёж</TKButton>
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
