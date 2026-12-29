import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import type { PersonalDebt } from '../../types'
import { PersonalDebtCard } from './PersonalDebtCard'

vi.mock('../../components/AppIcon', () => ({
  AppIcon: ({ name }: { name: string }) => <svg data-icon={name} />,
}))

vi.mock('tg-mini-app-uikit', () => ({
  TKCard: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  TKButton: ({ children, onClick }: { children: ReactNode; onClick: () => void }) => (
    <button type="button" onClick={onClick}>{children}</button>
  ),
}))

function debt(overrides: Partial<PersonalDebt> = {}): PersonalDebt {
  return {
    id: 1,
    person: 'Анна',
    direction: 'owed_to_me',
    principal: '5000.00',
    balance: '3500.00',
    opened_at: '2026-11-05',
    due_date: null,
    comment: null,
    status: 'open',
    archived: false,
    operation_id: 1,
    payment_count: 1,
    history_count: 2,
    ...overrides,
  }
}

it('shows return and advance actions for an active personal debt', () => {
  const owed = renderToStaticMarkup(
    <PersonalDebtCard
      debt={debt()}
      onPay={() => {}}
      onAdvance={() => {}}
      onMore={() => {}}
      onRestore={() => {}}
    />,
  )
  expect(owed).toContain('Возврат')
  expect(owed).toContain('Выдать ещё')

  const reverse = renderToStaticMarkup(
    <PersonalDebtCard
      debt={debt({ direction: 'i_owe' })}
      onPay={() => {}}
      onAdvance={() => {}}
      onMore={() => {}}
      onRestore={() => {}}
    />,
  )
  expect(reverse).toContain('Погасить долг')
  expect(reverse).toContain('Занять ещё')
})

it('uses accessible gear action buttons and omits the direction eyebrow', () => {
  const owed = renderToStaticMarkup(
    <PersonalDebtCard
      debt={debt()}
      onPay={() => {}}
      onAdvance={() => {}}
      onMore={() => {}}
      onRestore={() => {}}
    />,
  )
  expect(owed).not.toContain('Мне должны')
  expect(owed).not.toContain('Я должен')
  expect(owed).toContain('aria-label="Действия"')
  expect(owed).toContain('data-icon="service"')
  expect(owed).not.toContain('>Ещё<')

  const closed = renderToStaticMarkup(
    <PersonalDebtCard
      debt={debt({ status: 'closed' })}
      onPay={() => {}}
      onAdvance={() => {}}
      onMore={() => {}}
      onRestore={() => {}}
    />,
  )
  expect(closed).toContain('Закрыт')
  expect(closed).toContain('aria-label="Действия"')
  expect(closed).not.toContain('Возврат')
  expect(closed).not.toContain('Выдать ещё')

  const archived = renderToStaticMarkup(
    <PersonalDebtCard
      debt={debt({ archived: true })}
      onPay={() => {}}
      onAdvance={() => {}}
      onMore={() => {}}
      onRestore={() => {}}
    />,
  )
  expect(archived).toContain('Восстановить')
  expect(archived).toContain('aria-label="Действия"')
  expect(archived).not.toContain('Возврат')
  expect(archived).not.toContain('Выдать ещё')
})
