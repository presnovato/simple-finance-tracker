import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import type { Debt } from '../../types'
import { CreditCard } from './CreditCard'

vi.mock('../../components/AppIcon', () => ({
  AppIcon: ({ name }: { name: string }) => <svg data-icon={name} />,
}))

vi.mock('tg-mini-app-uikit', () => ({
  TKCard: ({ children, className }: { children: ReactNode; className?: string }) => (
    <div className={className}>{children}</div>
  ),
  TKButton: ({ children, onClick }: { children: ReactNode; onClick?: () => void }) => (
    <button type="button" onClick={onClick}>{children}</button>
  ),
  TKProgress: ({ label }: { label?: string }) => <div role="progressbar" aria-label={label} />,
}))

function debt(overrides: Partial<Debt> = {}): Debt {
  return {
    id: 1,
    kind: 'credit_card',
    card_tag: 'card',
    creditor: 'Банк',
    loan_name: null,
    contract_ref: null,
    principal: '100000.00',
    balance: '40000.00',
    rate: null,
    min_payment: null,
    next_payment_amount: '5000.00',
    minimum_payment_percent: '5',
    credit_limit: '100000.00',
    opened_at: '2026-11-01',
    next_payment_date: null,
    payment_day: null,
    priority: null,
    due_date: null,
    maturity_date: null,
    status: 'active',
    archived: false,
    created_at: '2026-11-01',
    forecast_date: null,
    payment_count: 0,
    history_count: 0,
    progress: '0.00',
    ...overrides,
  }
}

function renderCard(value: Debt): string {
  return renderToStaticMarkup(
    <CreditCard
      debt={value}
      onPay={() => {}}
      onMore={() => {}}
      onRestore={() => {}}
    />,
  )
}

it('shows payment and accessible gear actions for an active credit card', () => {
  const html = renderCard(debt())
  expect(html).toContain('Кредитная карта')
  expect(html).toContain('Внести платёж')
  expect(html).toContain('aria-label="Действия"')
  expect(html).toContain('data-icon="service"')
  expect(html).not.toContain('>Ещё<')
})

it('shows priority on a credit card when set', () => {
  const html = renderCard(debt({ priority: 3 }))
  expect(html).toContain('Приоритет №3')
  expect(renderCard(debt())).not.toContain('Приоритет')
})

it('keeps restore and gear actions for archived and closed cards without payment', () => {
  const archived = renderCard(debt({ archived: true }))
  expect(archived).toContain('Восстановить')
  expect(archived).toContain('aria-label="Действия"')
  expect(archived).not.toContain('Внести платёж')

  const closed = renderCard(debt({ status: 'closed' }))
  expect(closed).toContain('Закрыт')
  expect(closed).toContain('aria-label="Действия"')
  expect(closed).not.toContain('Внести платёж')
})

it('keeps loan payment, priority and gear actions unchanged', () => {
  const html = renderCard(debt({ kind: 'loan', loan_name: 'Ипотека', credit_limit: null, priority: 2 }))
  expect(html).toContain('Ипотека')
  expect(html).toContain('Приоритет №2')
  expect(html).toContain('Внести платёж')
  expect(html).toContain('aria-label="Действия"')
  expect(html).toContain('data-icon="service"')
  expect(html).not.toContain('>Ещё<')
})
