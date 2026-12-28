import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import type { PersonalDebt } from '../../types'
import { PersonalDebtCard } from './PersonalDebtCard'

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
  expect(owed).toContain('Получить возврат')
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
