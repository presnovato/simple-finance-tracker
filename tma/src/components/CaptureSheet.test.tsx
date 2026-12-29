import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'

import { CaptureSheet } from './CaptureSheet'
import { ServicePage } from './ServicePage'

vi.mock('tg-mini-app-uikit', () => ({
  TKSheet: ({ title, children }: { title?: ReactNode; children?: ReactNode }) => (
    <section aria-label={String(title)}>{children}</section>
  ),
  TKButton: ({ children, onClick }: { children?: ReactNode; onClick?: () => void }) => (
    <button type="button" onClick={onClick}>{children}</button>
  ),
  TKNoticeBar: ({ children }: { children?: ReactNode }) => <div role="status">{children}</div>,
  TKTextarea: ({ label }: { label?: ReactNode }) => <textarea aria-label={String(label)} />,
  TKFileInput: ({ label, accept }: { label?: ReactNode; accept?: string }) => (
    <input aria-label={String(label)} accept={accept} />
  ),
  TKSegmented: ({ ariaLabel, options }: { ariaLabel?: string; options: Array<{ label: string }> }) => (
    <div role="radiogroup" aria-label={ariaLabel}>
      {options.map((item) => <span key={item.label}>{item.label}</span>)}
    </div>
  ),
  TKInput: ({ label }: { label?: ReactNode }) => <input aria-label={String(label)} />,
  TKNativeField: ({ label }: { label?: ReactNode }) => <input aria-label={String(label)} />,
  TKSpinner: ({ label }: { label?: string }) => <span>{label}</span>,
}))

it('offers text, single file and day-list capture modes from the computer', () => {
  const html = renderToStaticMarkup(
    <CaptureSheet open onClose={() => {}} onSaved={() => {}} onManual={() => {}} />,
  )
  expect(html).toContain('Быстрый ввод')
  expect(html).toContain('Текст')
  expect(html).toContain('Файл')
  expect(html).toContain('Записать')
  expect(html).toContain('Повторная отправка после сбоя не создаст вторую запись.')
  expect(html).not.toContain('Разобрать файл')
})

it('renders closed capture sheet without form controls', () => {
  const html = renderToStaticMarkup(
    <CaptureSheet open={false} onClose={() => {}} onSaved={() => {}} onManual={() => {}} />,
  )
  expect(html).not.toContain('Что записать')
})

it('shows the service page heading and sections for help, reminder, export and backup', () => {
  const html = renderToStaticMarkup(<ServicePage />)
  expect(html).toContain('<h1>Сервис</h1>')
  expect(html).toContain('role="tablist"')
  expect(html).toContain('role="tabpanel"')
  expect(html).toContain('Помощь')
  expect(html).toContain('Напоминание')
  expect(html).toContain('Выгрузка')
  expect(html).toContain('Копия')
  expect(html).toContain('Загружаю справку')
})
