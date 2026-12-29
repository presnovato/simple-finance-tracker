import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import type { UpcomingPayment } from '../../types'
import { PaymentTotal } from './UpcomingPaymentsCard'

vi.mock('../../api', () => ({}))
vi.mock('tg-mini-app-uikit', () => ({}))

it('distinguishes a lower bound from a complete sum and an unknown total', () => {
  const known: UpcomingPayment = { kind: 'debt', id: 1, name: 'Банк', date: '2026-09-14', amount: '100.00' }
  const unknown = { ...known, id: 2, amount: null }
  const total = (items: UpcomingPayment[], incomplete = false) => renderToStaticMarkup(
    <PaymentTotal title="Неделя" items={items} incomplete={incomplete} />,
  ).replace(/\s/g, '')
  expect(total([known])).not.toContain('Платежей')
  expect(total([known])).toContain('<strong>100₽</strong>')
  expect(total([known, unknown])).toContain('<strong>от100₽</strong>')
  expect(total([known], true)).toContain('<strong>от100₽</strong>')
  expect(total([unknown])).toContain('<strong>—</strong>')
  expect(total([], true)).toContain('<strong>—</strong>')
})
