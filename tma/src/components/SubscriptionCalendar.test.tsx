import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import { SubscriptionCalendar } from './SubscriptionCalendar'

it('shows only this month, totals cents and groups charges on the same date', () => {
  const charges = ['1.05', '2.50', '100.00'].map((amount, i) => ({
    amount, title: 'Service ' + i, subscription_id: i,
    charge_date: i === 2 ? '2027-01-01' : '2026-12-26',
  }))
  const html = renderToStaticMarkup(<SubscriptionCalendar today="2026-12-26" charges={charges} onOpen={() => {}} />)
  expect(html).not.toContain('data-navigated')
  expect(html).toContain('3,55 ₽')
  expect(html).toContain('<sup>+1</sup>')
  expect(html).toContain('aria-current="date"')
  expect(html).not.toContain('Service 2')
})

it('omits the month heading row while keeping navigation, day selection and charges', () => {
  const charges = [{
    amount: '1.05', title: 'Service 0', subscription_id: 0,
    charge_date: '2026-12-26',
  }]
  const html = renderToStaticMarkup(<SubscriptionCalendar today="2026-12-26" charges={charges} onOpen={() => {}} />)
  expect(html).not.toContain('sub-list-title')
  expect(html).not.toContain('Ближайшие платежи')
  expect(html).toContain('aria-label="Предыдущий месяц"')
  expect(html).toContain('aria-label="Следующий месяц"')
  expect(html).toContain('aria-pressed="false"')
  expect(html).toContain('Service 0')
})

it('hides the entire list with no placeholder when the month has no charges', () => {
  const html = renderToStaticMarkup(<SubscriptionCalendar today="2026-12-26" charges={[]} onOpen={() => {}} />)
  expect(html).not.toContain('sub-list')
  expect(html).not.toContain('списаний нет')
  expect(html).not.toContain('списаний больше нет')
  expect(html).toContain('aria-label="Предыдущий месяц"')
  expect(html).toContain('aria-label="Следующий месяц"')
  expect(html).toContain('aria-pressed="false"')
})
