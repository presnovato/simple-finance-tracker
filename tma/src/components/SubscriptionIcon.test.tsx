import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import { SubscriptionIcon, matchServiceSlug } from './SubscriptionIcon'

it('matches keywords anywhere with normalized case, spaces and punctuation', () => {
  expect(matchServiceSlug('Подписка OpenCode')).toBe('opencode')
  expect(matchServiceSlug('Мой  Яндекс+  (семейный)')).toBe('yandex-plus')
  expect(matchServiceSlug('Оплата:  ЧАТ   ГПТ!')).toBe('chatgpt')
  expect(matchServiceSlug('Т-Мобайл')).toBe('t-mobile')
  expect(matchServiceSlug('Списание Тинькофф')).toBe('t-bank')
})

it('maps aliases and prefers specific services over generic ones', () => {
  expect(matchServiceSlug('Tinkoff Pro')).toBe('t-bank')
  expect(matchServiceSlug('Telegram Premium')).toBe('telegram')
  expect(matchServiceSlug('Apple Music')).toBe('apple-music')
  expect(matchServiceSlug('Apple TV+')).toBe('apple-tv')
  expect(matchServiceSlug('Google One')).toBe('google-one')
  expect(matchServiceSlug('Яндекс Плюс')).toBe('yandex-plus')
})

it('does not match partial words and falls back to initials', () => {
  expect(matchServiceSlug('test2')).toBeUndefined()
  expect(matchServiceSlug('Pineapple')).toBeUndefined()
  const html = renderToStaticMarkup(<SubscriptionIcon title="Pineapple club" />)
  expect(html).not.toContain('/assets/services/')
  expect(html).toContain('>PC<')
})

it('renders the matched service asset', () => {
  const html = renderToStaticMarkup(<SubscriptionIcon title="Подписка T2" />)
  expect(html).toContain('/assets/services/t2.svg')
})
