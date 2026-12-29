import type { CSSProperties } from 'react'

// Local SVGs from https://dezigma.com/logos/<slug>/.
// More specific names must precede their parent brands.
const services: Record<string, string[]> = {
  youtube: ['youtube', 'ютуб', 'ютюб'],
  'yandex-plus': ['яндекс плюс', 'яндекс plus', 'yandex plus', 'yandex плюс'],
  yandex: ['яндекс', 'yandex'],
  notion: ['notion', 'ноушн', 'ноушен'],
  spotify: ['spotify', 'спотифай'],
  telegram: ['telegram', 'телеграм', 'телеграмм', 'тг', 'tg'],
  icloud: ['icloud', 'айклауд'],
  kinopoisk: ['кинопоиск', 'kinopoisk'],
  netflix: ['netflix', 'нетфликс'],
  'apple-music': ['apple music', 'эпл мьюзик', 'эппл мьюзик'],
  'apple-tv': ['apple tv', 'эпл тв', 'эппл тв'],
  apple: ['apple', 'эпл', 'эппл'],
  'google-one': ['google one', 'гугл ван'],
  google: ['google', 'гугл'],
  chatgpt: ['chatgpt', 'chat gpt', 'чат гпт', 'чатгпт', 'чат gpt', 'gpt'],
  't-mobile': ['т мобайл', 't mobile', 'тмобайл', 'tmobile', 'тинькофф мобайл', 'tinkoff mobile'],
  't-bank': ['tinkoff', 'тинькофф', 'тинькоф', 'т банк', 't bank', 'tbank', 'тбанк'],
  t2: ['t2', 'т2', 'теле2', 'tele2'],
  railway: ['railway', 'рейлвей', 'рэйлвей'],
  opencode: ['opencode', 'open code', 'опенкод', 'опен код'],
}

export function matchServiceSlug(title: string) {
  const words = title.toLowerCase().replaceAll('+', ' plus ').replace(/[^\p{L}\p{N}]+/gu, ' ')
  const name = ` ${words} `
  return Object.keys(services).find(slug => services[slug].some(key => name.includes(` ${key} `)))
}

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
  const slug = matchServiceSlug(title)
  const letters = initials(title)
  return (
    <span role="img" aria-label={title} style={{ ...iconStyle, backgroundColor: slug ? '#fff' : fallbackColor(title) }}>
      {slug
        ? <img src={`/assets/services/${slug}.svg`} alt="" style={{ width: '100%', height: '100%', objectFit: 'contain' }} />
        : <span style={{ fontSize: letters.length > 1 ? '42%' : '50%' }}>{letters}</span>}
    </span>
  )
}
