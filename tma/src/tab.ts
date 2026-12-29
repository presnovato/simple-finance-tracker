export type Tab = 'overview' | 'history' | 'debts' | 'subs' | 'service'

export function initialTab(search: string): Tab {
  const requested = new URLSearchParams(search).get('tab')
  if (requested === 'crypto') return 'overview'
  return requested === 'history' || requested === 'debts' || requested === 'subs' || requested === 'service'
    ? requested
    : 'overview'
}
