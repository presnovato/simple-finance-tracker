import { describe, expect, it } from 'vitest'

import { formatDay } from '../../format'
import type { Debt, DebtHistoryEntry } from '../../types'
import {
  buildUpcomingPayments,
  personalDebtAdvancePayload,
  personalDebtCreatePayload,
  personalDebtHistorySubtitle,
  personalDebtHistoryTitle,
  personalDebtTotalLabel,
} from './debtHelpers'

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

function historyEntry(overrides: Partial<DebtHistoryEntry> = {}): DebtHistoryEntry {
  return {
    id: 1,
    operation_id: 1,
    pay_date: '2026-11-05',
    amount: '5000.00',
    kind: 'advance',
    direction: 'out',
    cash_effect: 'movement',
    ...overrides,
  }
}

describe('personal debt ledger presentation', () => {
  it('keeps advance and partial return in one history with dates and directions', () => {
    const advance = historyEntry()
    const payment = historyEntry({
      id: 2,
      pay_date: '2026-11-06',
      amount: '1500.00',
      kind: 'payment',
      direction: 'in',
    })

    expect(personalDebtHistoryTitle(advance, 'owed_to_me')).toBe('Выдал в долг')
    expect(personalDebtHistorySubtitle(advance)).toBe(
      `${formatDay('2026-11-05')} · исходящий перевод`,
    )
    expect(personalDebtHistoryTitle(payment, 'owed_to_me')).toBe('Получил возврат')
    expect(personalDebtHistorySubtitle(payment)).toBe(
      `${formatDay('2026-11-06')} · входящий перевод`,
    )
    expect(personalDebtHistoryTitle(
      { ...advance, direction: 'in' }, 'i_owe',
    )).toBe('Взял в долг')
    expect(personalDebtHistoryTitle(
      { ...payment, direction: 'out' }, 'i_owe',
    )).toBe('Вернул долг')
    expect(personalDebtTotalLabel('owed_to_me')).toBe('Выдано всего')
    expect(personalDebtTotalLabel('i_owe')).toBe('Взято всего')
  })

  it('marks entries already accounted in the balance', () => {
    const advance = historyEntry({ cash_effect: 'already_in_balance' })
    expect(personalDebtHistorySubtitle(advance)).toContain('уже учтено в балансе')
  })

  it('builds create and advance payloads with cash effect and idempotency key', () => {
    expect(personalDebtCreatePayload(
      { person: 'Анна', direction: 'owed_to_me', principal: '5000', due_date: '' },
      'movement',
      'key-1',
    )).toEqual({
      person: 'Анна',
      direction: 'owed_to_me',
      principal: '5000',
      cash_effect: 'movement',
      idempotency_key: 'key-1',
    })
    expect(personalDebtAdvancePayload(
      '1500', '2026-11-06', 'already_in_balance', 'key-2',
    )).toEqual({
      amount: '1500',
      date: '2026-11-06',
      cash_effect: 'already_in_balance',
      idempotency_key: 'key-2',
    })
  })
})
