import type { CSSProperties } from 'react'

const services: Record<string, { color: string; mark: 'youtube' | 'yandex' | 'notion' | 'spotify' | 'telegram' | 'icloud' | 'kinopoisk' | 'netflix' | 'apple' | 'google' | 'chatgpt' }> = {
  'youtube premium': { color: '#f21b30', mark: 'youtube' },
  youtube: { color: '#f21b30', mark: 'youtube' },
  'яндекс плюс': { color: '#e7402d', mark: 'yandex' },
  'yandex plus': { color: '#e7402d', mark: 'yandex' },
  yandex: { color: '#e7402d', mark: 'yandex' },
  notion: { color: '#fff', mark: 'notion' },
  spotify: { color: '#1ed760', mark: 'spotify' },
  'telegram premium': { color: '#239cdd', mark: 'telegram' },
  telegram: { color: '#239cdd', mark: 'telegram' },
  'icloud+': { color: '#498afa', mark: 'icloud' },
  icloud: { color: '#498afa', mark: 'icloud' },
  кинопоиск: { color: '#ff641d', mark: 'kinopoisk' },
  kinopoisk: { color: '#ff641d', mark: 'kinopoisk' },
  netflix: { color: '#e50914', mark: 'netflix' },
  'apple music': { color: '#fa243c', mark: 'apple' },
  'apple tv': { color: '#171717', mark: 'apple' },
  'google one': { color: '#4285f4', mark: 'google' },
  chatgpt: { color: '#10a37f', mark: 'chatgpt' },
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

function Mark({ type }: { type: (typeof services)[string]['mark'] }) {
  const common = { width: '68%', height: '68%', viewBox: '0 0 24 24', fill: 'none', 'aria-hidden': true as const }

  switch (type) {
    case 'youtube':
      return <svg {...common}><path fill="white" d="M21.6 7.2a2.8 2.8 0 0 0-2-2C17.8 4.7 12 4.7 12 4.7s-5.8 0-7.6.5a2.8 2.8 0 0 0-2 2A29 29 0 0 0 2 12a29 29 0 0 0 .4 4.8 2.8 2.8 0 0 0 2 2c1.8.5 7.6.5 7.6.5s5.8 0 7.6-.5a2.8 2.8 0 0 0 2-2A29 29 0 0 0 22 12a29 29 0 0 0-.4-4.8ZM10 15.5v-7l6 3.5-6 3.5Z" /></svg>
    case 'yandex':
      return <span style={{ fontSize: '68%', fontWeight: 800 }}>Я</span>
    case 'notion':
      return <span style={{ color: '#111', fontFamily: 'Georgia, serif', fontSize: '76%', fontWeight: 700 }}>N</span>
    case 'spotify':
      return <svg {...common} stroke="#111" strokeWidth="2.2" strokeLinecap="round"><path d="M2.5 7.2c6.2-2.6 12.9-2.1 19 1M4 12c5.4-2 11-1.5 16.2 1M5.2 16.5c4.3-1.3 8.8-.9 13 1" /></svg>
    case 'telegram':
      return <svg {...common}><path fill="white" d="M1.3 11.1 22.5 2.7c.7-.3 1.3.2 1.1 1L20 21.1c-.2.9-.8 1.1-1.5.6l-6.1-4.5-3 2.9c-.4.4-.8.4-.9-.2l.4-5.1L19.6 6c.5-.4 0-.6-.6-.2L6.2 13.9l-5-1.6c-.8-.3-.8-.8.1-1.2Z" /></svg>
    case 'icloud':
      return <svg {...common}><path fill="white" d="M18.7 10a6.7 6.7 0 0 0-12.9-1.7A5.3 5.3 0 0 0 6 18.8h12.5a4.4 4.4 0 0 0 .2-8.8Z" /></svg>
    case 'kinopoisk':
      return <span style={{ fontSize: '68%', fontWeight: 800 }}>К</span>
    case 'netflix':
      return <span style={{ fontFamily: 'Arial Narrow, Arial, sans-serif', fontSize: '76%', fontWeight: 900, transform: 'scaleX(.76)' }}>N</span>
    case 'apple':
      return <svg {...common} viewBox="0 0 24 24"><path fill="white" d="M16.7 12.8c0-2 1.6-3 1.7-3.1a3.7 3.7 0 0 0-2.9-1.6c-1.2-.1-2.4.7-3 .7s-1.6-.7-2.7-.7A4 4 0 0 0 6.5 10c-1.5 2.6-.4 6.4 1.1 8.5.7 1 1.5 2.1 2.6 2.1 1 0 1.5-.7 2.7-.7s1.6.7 2.7.7 1.8-1 2.5-2a9 9 0 0 0 1.2-2.4 3.5 3.5 0 0 1-2.6-3.4ZM14.8 6.8a3.5 3.5 0 0 0 .8-2.6 3.6 3.6 0 0 0-2.4 1.2 3.2 3.2 0 0 0-.8 2.5 3 3 0 0 0 2.4-1.1Z" /></svg>
    case 'google':
      return <span style={{ fontSize: '76%', fontWeight: 700 }}>G</span>
    case 'chatgpt':
      return <svg {...common} stroke="white" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3.3a4 4 0 0 0-3.9 3.1 4 4 0 0 0-3.5 5.8 4 4 0 0 0 2 6.3 4 4 0 0 0 7.5 1.1 4 4 0 0 0 5.5-4.4 4 4 0 0 0-1-6.6A4 4 0 0 0 12 3.3Z" /><path d="m8.1 6.4 7.8 4.5v6.8M4.6 12.2l7.5 4.3 5.9-3.4M6.6 18.5v-9l5.9-3.4m5.9 12.4-7.8-4.5V7.2m11.4 7.9-7.5-4.3-5.9 3.4" /></svg>
  }
}

export function SubscriptionIcon({ title }: { title: string }) {
  const service = services[title.trim().toLocaleLowerCase()]
  const color = service?.color ?? fallbackColor(title)

  return (
    <span role="img" aria-label={title} style={{ ...iconStyle, backgroundColor: color }}>
      {service ? <Mark type={service.mark} /> : <span style={{ fontSize: initials(title).length > 1 ? '42%' : '50%' }}>{initials(title)}</span>}
    </span>
  )
}
