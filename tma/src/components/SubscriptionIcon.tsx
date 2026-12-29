import type { CSSProperties } from 'react'

// Local SVGs from https://dezigma.com/logos/<slug>/.
const services = new Map([
  ['youtube premium', 'youtube'], ['youtube', 'youtube'],
  ['яндекс плюс', 'yandex-plus'], ['yandex plus', 'yandex-plus'], ['yandex', 'yandex'],
  ['notion', 'notion'], ['spotify', 'spotify'],
  ['telegram premium', 'telegram'], ['телеграм премиум', 'telegram'], ['telegram', 'telegram'],
  ['icloud+', 'icloud'], ['icloud', 'icloud'], ['кинопоиск', 'kinopoisk'], ['kinopoisk', 'kinopoisk'],
  ['netflix', 'netflix'], ['apple music', 'apple-music'], ['apple tv', 'apple-tv'], ['apple', 'apple'],
  ['google one', 'google-one'], ['google', 'google'], ['chatgpt', 'chatgpt'], ['chatgpt plus', 'chatgpt'],
  ['tinkoff pro', 't-bank'], ['т-банк', 't-bank'], ['т-мобайл', 't-mobile'], ['t2', 't2'],
  ['railway', 'railway'], ['opencode', 'opencode'],
])

const iconStyle: CSSProperties = {
  width: '100%',
  height: '100%',
  aspectRatio: '1',
  display: 'grid',
  placeItems: 'center',
  overflow: 'hidden',
  borderRadius: '28%',
  color: '#fff',
  fontFamily: 'Arial, sans-serif',
  fontWeight: 700,
  lineHeight: 1,
  userSelect: 'none',
  flexShrink: 0,
}

function initials(title: string) {
  const words = title.trim().split(/\s+/u).filter(Boolean)
  return (words.length > 1
    ? words.slice(0, 2).map((word) => Array.from(word)[0]).join('')
    : Array.from(words[0] ?? '?').slice(0, 2).join('')
  ).toLocaleUpperCase()
}

function fallbackColor(title: string) {
  const palette = ['#6c63d9', '#188c82', '#c45b77', '#4778c7', '#bb762c', '#7050a8', '#43815a']
  const hash = Array.from(title.toLocaleLowerCase()).reduce((value, char) => (value * 31 + char.codePointAt(0)!) >>> 0, 7)
  return palette[hash % palette.length]
}

export function SubscriptionIcon({ title }: { title: string }) {
  const name = title.trim().toLowerCase().replace(/^подписка\s+/u, '').replace(/\s*\([^)]*\)$/u, '').trim()
  const slug = services.get(name)
  const letters = initials(title)
  return (
    <span role="img" aria-label={title} style={{ ...iconStyle, backgroundColor: slug ? '#fff' : fallbackColor(title) }}>
      {slug
        ? <img src={`/assets/services/${slug}.svg`} alt="" style={{ width: '100%', height: '100%', objectFit: 'contain' }} />
        : <span style={{ fontSize: letters.length > 1 ? '42%' : '50%' }}>{letters}</span>}
    </span>
  )
}
