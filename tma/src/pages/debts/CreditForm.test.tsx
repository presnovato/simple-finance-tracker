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
})
