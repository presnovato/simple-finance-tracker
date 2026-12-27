import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import { SubscriptionCalendar } from './SubscriptionCalendar'

it('shows only this month, totals cents and groups charges on the same date', () => {
  const charges = ['1.05', '2.50', '100.00'].map((amount, i) => ({
    amount, title: 'Service ' + i, subscription_id: i,
    charge_date: i === 2 ? '2027-01-01' : '2026-12-26',
  }))
  const html = renderToStaticMarkup(<SubscriptionCalendar today="2026-12-26" charges={charges} onOpen={() => {}} />)
  expect(html).toContain('3,55 ₽')
  expect(html).toContain('<sup>+1</sup>')
  expect(html).toContain('aria-current="date"')
  expect(html).not.toContain('Service 2')
})
