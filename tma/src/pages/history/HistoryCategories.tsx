import { useEffect, useMemo, useRef, useState } from 'react'
import { TKButton, TKSearch } from 'tg-mini-app-uikit'
import { AppIcon } from '../../components/AppIcon'

const sprite = new URL('./categories.svg', import.meta.url).href
const icons: Record<string, string> = {
  'Жильё': 'home-03', 'Быт': 'cleaning-bucket', 'Еда дома': 'shopping-basket-01',
  'Продукты': 'shopping-basket-01', 'Еда вне дома': 'restaurant-01', 'Готовая еда': 'restaurant-01',
  'Транспорт': 'bus-01', 'Здоровье': 'briefcase-medical', 'Лекарства': 'medicine-01',
  'Досуг': 'game-controller-01', 'Кафе/Досуг': 'coffee-01', 'Люди и подарки': 'gift',
  'Подарки': 'gift', 'Покупки и техника': 'shopping-bag-01', 'Финансовые обязательства': 'wallet-01',
  'Подписки': 'calendar-03', 'Зарплата': 'briefcase-dollar', 'Реклама': 'megaphone-01',
  'Услуги': 'tools', 'Переводы': 'arrow-data-transfer-horizontal',
}

export function HistoryIcon({ name }: { name: string }) {
  return <svg width="20" height="20" aria-hidden="true"><use href={`${sprite}#${name}`} /></svg>
}

export interface CategoryOption {
  key: string
  label: string
  value: string
}

export function HistoryCategories({ options, selected, onApply, onClose }: {
  options: CategoryOption[]
  selected: string[]
  onApply: (keys: string[]) => void
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [query, setQuery] = useState('')
  const [draft, setDraft] = useState(selected)
  useEffect(() => {
    const node = dialog.current!
    node.showModal()
    return () => node.close()
  }, [])
  const { visibleCount, groups, neutral } = useMemo(() => {
    const needle = query.trim().toLowerCase()
    const visible = options.filter(option => option.label.toLowerCase().includes(needle))
    return {
      visibleCount: visible.length,
      groups: [
        { title: 'Расход', options: visible.filter(option => option.key.startsWith('расход:')) },
        { title: 'Доход', options: visible.filter(option => option.key.startsWith('доход:')) },
      ],
      neutral: visible.filter(option => !option.key.startsWith('расход:') && !option.key.startsWith('доход:')),
    }
  }, [options, query])
  const renderOption = (option: CategoryOption) => {
    const checked = draft.includes(option.key)
    return (
      <button key={option.key} role="checkbox" aria-checked={checked}
        onClick={() => setDraft(checked ? draft.filter(key => key !== option.key) : [...draft, option.key])}>
        <span className="history-pictogram"><HistoryIcon name={icons[option.value] ?? 'grid-view'} /></span>
        <span>{option.label}</span>
        <span className="history-check">{checked && <HistoryIcon name="tick-02" />}</span>
      </button>
    )
  }
  return (
    <dialog className="history-categories" aria-label="Категории" ref={dialog} onCancel={onClose}>
      <header>
        <button aria-label="Назад" onClick={onClose} autoFocus><AppIcon name="chevronLeft" /></button>
        <h2>Категории</h2>
        {!!draft.length && <button onClick={() => setDraft([])}>Сбросить</button>}
      </header>
      <TKSearch value={query} onChange={setQuery} placeholder="Поиск" showCancelAction={false} />
      <div className="history-categories-list">
        {groups.map(group => group.options.length > 0 && (
          <section key={group.title}>
            <h3>{group.title}</h3>
            {group.options.map(renderOption)}
          </section>
        ))}
        {!!neutral.length && <section>{neutral.map(renderOption)}</section>}
        {!visibleCount && <p>Категории не найдены</p>}
      </div>
      <TKButton full variant="filled" onClick={() => onApply(draft)}>Показать операции</TKButton>
    </dialog>
  )
}
