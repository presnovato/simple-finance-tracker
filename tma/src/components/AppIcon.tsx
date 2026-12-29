import { createContext, useContext, useState, type ReactNode } from 'react'
import type { Tab } from '../tab'

const sprite = new URL('./icons.svg', import.meta.url).href

const packs = { tabler: 'Tabler', ph: 'Phosphor', hugeicons: 'Hugeicons', 'material-symbols': 'Material Symbols' }
type Pack = keyof typeof packs
type Name = Tab | 'edit' | 'chevronLeft' | 'chevronRight' | 'chevronDown' | 'plus' | 'calendarDays' | 'x'
const key = 'finance.iconPack'
const Icons = createContext<{ pack: Pack; choose: (pack: Pack) => void }>({ pack: 'tabler', choose: () => {} })

export function IconProvider({ children }: { children: ReactNode }) {
  const [pack, setPack] = useState<Pack>(() => {
    try {
      const saved = localStorage.getItem(key)
      if (saved && Object.hasOwn(packs, saved)) return saved as Pack
    } catch { /* Storage may be disabled in WebView. */ }
    return 'tabler'
  })
  function choose(next: Pack) {
    setPack(next)
    try { localStorage.setItem(key, next) } catch { /* Keep the choice for this session. */ }
  }
  return <Icons.Provider value={{ pack, choose }}>{children}</Icons.Provider>
}

export function AppIcon({ name, size = 20, className, preview }: {
  name: Name; size?: number; className?: string; preview?: Pack
}) {
  const { pack } = useContext(Icons)
  return <svg aria-hidden="true" width={size} height={size} className={className}>
    <use href={`${sprite}#${preview ?? pack}-${name}`} />
  </svg>
}

export function IconPicker() {
  const { pack, choose } = useContext(Icons)
  return <fieldset className="icon-picker">
    <legend>Иконки</legend>
    {(Object.keys(packs) as Pack[]).map(id => (
      <button key={id} type="button" aria-pressed={id === pack} onClick={() => choose(id)}>
        <span><AppIcon name="overview" preview={id} /><AppIcon name="subs" preview={id} /><AppIcon name="service" preview={id} /></span>
        {packs[id]}
      </button>
    ))}
  </fieldset>
}
