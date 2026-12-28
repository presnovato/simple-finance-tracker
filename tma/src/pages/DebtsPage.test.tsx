import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import type { DebtSummary } from '../types'
import { DebtPayoffChart } from './debts/DebtPayoffChart'

vi.mock('tg-mini-app-uikit', () => ({
  TKCard: ({ children }: { children: ReactNode }) => <section>{children}</section>,
  TKSpinner: ({ label }: { label: string }) => <span>{label}</span>,
}))

const summary: DebtSummary = {
  total_principal: '72000.00', total_balance: '72000.00', card_balance: '48000.00',
  total_paid: '0.00', progress: '0.00', active_count: 2, closed_count: 0,
  curve: [{
    date: '2026-12-26', loans_actual: '72000.00', cards_actual: '48000.00',
    loans_forecast: null, cards_forecast: null,
  }, {
    date: '2026-12-27', loans_actual: null, cards_actual: null,
    loans_forecast: '72000.00', cards_forecast: '48000.00',
  }],
}

it('shows distinct accessible fact and forecast labels for loans and cards', () => {
  const html = renderToStaticMarkup(<DebtPayoffChart summary={summary} loading={false} error={undefined} today="2026-12-26" />)
  expect(html).toContain('Кредиты · факт')
  expect(html).toContain('Кредиты · примерный прогноз')
  expect(html).toContain('Кредитки · факт')
  expect(html).toContain('Кредитки · прогноз')
  expect(html).toContain('Сплошные линии показывают факт')
})

it('keeps the chart in loading and empty states', () => {
  expect(renderToStaticMarkup(<DebtPayoffChart summary={null} loading={true} error={undefined} today="" />)).toContain('Загружаю график погашения')
  expect(renderToStaticMarkup(<DebtPayoffChart summary={{ ...summary, active_count: 0, curve: [] }} loading={false} error={undefined} today="" />)).toContain('Нет активных кредитов и кредитных карт.')
})

it('shows only the available card fact when the schedule and loan are absent', () => {
  const card = { ...summary, curve: [{ ...summary.curve[0], loans_actual: null }] }
  const html = renderToStaticMarkup(<DebtPayoffChart summary={card} loading={false} error={undefined} today="2026-12-26" />)
  expect(html).toContain('Кредитки · факт')
  expect(html).not.toContain('Кредиты ·')
  expect(html).not.toContain('Кредитки · прогноз')
})
