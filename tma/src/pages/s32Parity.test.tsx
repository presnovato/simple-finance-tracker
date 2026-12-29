// @ts-expect-error Vitest runs in Node; @types/node is not a web dependency.
import { readFileSync } from 'node:fs'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import { SubscriptionCalendar } from '../components/SubscriptionCalendar'
import { comparisonMonth } from './overview/overviewHelpers'

const subscriptionsPage = readFileSync(
  new URL('./SubscriptionsPage.tsx', import.meta.url),
  'utf8',
)

it('keeps the payment calendar visible even when there are no active subscriptions', () => {
  expect(subscriptionsPage).not.toMatch(/active\.length\s*>\s*0\s*&&\s*\(\s*<SubscriptionCalendar/)
  const html = renderToStaticMarkup(
    <SubscriptionCalendar today="2026-12-29" charges={[]} onOpen={() => {}} />,
  )
  expect(html).toContain('Календарь списаний')
  expect(html).toContain('aria-label="Предыдущий месяц"')
  expect(html).toContain('aria-label="Следующий месяц"')
  expect(html).not.toContain('sub-list')
  expect(html).not.toContain('списаний больше нет')
})

it('keeps removed overview-style blocks off the Платежи page', () => {
  expect(subscriptionsPage).not.toContain('UpcomingPaymentsCard')
  expect(subscriptionsPage).not.toContain('Отменённые платежи')
  expect(subscriptionsPage).not.toContain('subscription-archive')
  expect(subscriptionsPage).not.toContain('subscription-metric')
  expect(subscriptionsPage).not.toMatch(/label="В месяц"/)
  expect(subscriptionsPage).not.toMatch(/label="В год"/)
})

it('hides category comparison in anchor mode and keeps it for calendar months', () => {
  expect(comparisonMonth('anchor', '2026-12')).toBeNull()
  expect(comparisonMonth('month', '2026-12')).toBe('2026-12')
})
