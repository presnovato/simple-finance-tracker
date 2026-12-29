import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import type { Debt } from '../../types'
import { CreditForm } from './CreditForm'

const api = vi.hoisted(() => vi.fn())
vi.mock('../../api', () => ({ api }))
let submit: () => void
vi.mock('tg-mini-app-uikit', () => ({
  TKButton: ({ onClick }: { onClick: () => void }) => {
    submit = onClick
    return null
  },
  TKInput: () => null,
  TKNativeField: () => null,
}))

it('keeps the next loan payment and omits card terms when editing a loan', () => {
  const debt = { id: 7, kind: 'loan', creditor: 'Bank', next_payment_amount: '450', min_payment: '200' } as Debt
  renderToStaticMarkup(<CreditForm debt={debt} onSaved={() => {}} />)
  submit()
  const payload = JSON.parse(api.mock.calls[0][1].body)
  expect(payload.next_payment_amount).toBe('450')
  expect(payload).not.toHaveProperty('minimum_payment_percent')
  expect(payload).not.toHaveProperty('credit_limit')
})

it.each([null, '100000.00'])('keeps the card limit %s separate from the debt', (credit_limit) => {
  const debt = { id: 8, kind: 'credit_card', creditor: 'Bank', credit_limit, balance: '24000.00' } as Debt
  renderToStaticMarkup(<CreditForm debt={debt} onSaved={() => {}} />)
  submit()
  const payload = JSON.parse(api.mock.calls.at(-1)![1].body)
  expect(payload.credit_limit).toBe(credit_limit)
  expect(payload).not.toHaveProperty('principal')
})
