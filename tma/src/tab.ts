export type Tab = 'overview' | 'history' | 'debts' | 'subs'

export function initialTab(search: string): Tab {
  const requested = new URLSearchParams(search).get('tab')
  if (requested === 'crypto') return 'overview'
  return requested === 'history' || requested === 'debts' || requested === 'subs'
    ? requested
    : 'overview'
}
