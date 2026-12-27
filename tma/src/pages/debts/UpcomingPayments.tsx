import { TKButton, TKCard } from 'tg-mini-app-uikit'

import { formatDay, formatMoney } from '../../format'
import type { DebtTarget, UpcomingPayment } from './debtTypes'

export function UpcomingPayments({
  payments,
  onPay,
}: {
  payments: UpcomingPayment[]
  onPay: (target: DebtTarget) => void
}) {
  const visiblePayments = payments.slice(0, 5)

  return (
    <TKCard className="debt-priority-card">
      <div className="debt-priority-heading">
        <div>
          <span className="eyebrow">Кредиты и карты</span>
          <h3>Даты платежей</h3>
        </div>
      </div>
      {visiblePayments.length ? (
        <div className="upcoming-payment-list">
          {visiblePayments.map((payment) => (
            <div className={`upcoming-payment-row ${payment.due.tone}`} key={payment.key}>
              <div className="upcoming-payment-copy">
                <strong>{payment.title}</strong>
                <span>{payment.subtitle} · {formatDay(payment.date)}</span>
              </div>
              <div className="upcoming-payment-amount">
                <strong>{payment.amount == null ? 'Сумма не указана' : formatMoney(payment.amount)}</strong>
                <span>{payment.due.label}</span>
              </div>
              <TKButton size="sm" variant="tonal" onClick={() => onPay(payment.target)}>Внести</TKButton>
            </div>
          ))}
        </div>
      ) : (
        <p className="debt-priority-empty">На ближайшие 30 дней нет платежей с указанным сроком.</p>
      )}
      {payments.length > visiblePayments.length && (
        <span className="debt-priority-more">Показаны ближайшие 5 платежей</span>
      )}
    </TKCard>
  )
}
