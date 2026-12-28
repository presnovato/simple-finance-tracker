import { describe, expect, it } from 'vitest'

import type { Debt } from '../../types'
import { buildUpcomingPayments } from './debtHelpers'

function credit(overrides: Partial<Debt> = {}): Debt {
  return {
    id: 1,
    kind: 'loan',
    creditor: 'Банк',
    loan_name: 'Кредит',
    status: 'active',
    archived: false,
    next_payment_date: '2026-09-20',
    next_payment_amount: '1000.00',
    min_payment: null,
    ...overrides,
  } as Debt
}

describe('buildUpcomingPayments', () => {
  it('uses the supplied server date for overdue, +6, +7 and +30 boundaries', () => {
    const payments = buildUpcomingPayments([
      credit({ id: 1, next_payment_date: '2026-09-13' }),
      credit({ id: 2, next_payment_date: '2026-09-20' }),
      credit({ id: 3, next_payment_date: '2026-09-21' }),
      credit({ id: 4, next_payment_date: '2026-10-13' }),
      credit({ id: 5, next_payment_date: '2026-10-14' }),
    ], [], '2026-09-14')

    expect(payments.map((payment) => [payment.key, payment.days])).toEqual([
      ['credit-1', -1], ['credit-2', 6], ['credit-3', 7], ['credit-4', 29],
    ])
  })

  it('keeps a calculated zero distinct from a missing card minimum', () => {
    const [payment] = buildUpcomingPayments([
      credit({ kind: 'credit_card', next_payment_amount: '0.00', minimum_payment_percent: '5.00' }),
    ], [], '2026-09-14')
    expect(payment.amount).toBe(0)
  })

  it('does not invent a card payment amount from an unspecified minimum', () => {
    const [payment] = buildUpcomingPayments([
      credit({ kind: 'credit_card', next_payment_amount: null, min_payment: '5000.00' }),
    ], [], '2026-09-14')

    expect(payment.amount).toBeNull()
    expect(payment.subtitle).toContain('Кредитная карта')
  })
})
