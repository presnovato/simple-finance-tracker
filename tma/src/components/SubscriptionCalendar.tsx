import { AppIcon } from './AppIcon'
import { useRef, useState } from 'react'
import { formatDay, formatMoney, monthTitle, shiftMonth } from '../format'
import type { UpcomingCharge } from '../types'
import { SubscriptionIcon } from './SubscriptionIcon'
import './SubscriptionCalendar.css'

type Props = { today: string; charges: UpcomingCharge[]; onOpen: (id: number) => void }

export function SubscriptionCalendar({ today, charges, onOpen }: Props) {
  const [offset, setOffset] = useState(0)
  const [selected, select] = useState('')
  const touch = useRef<React.Touch | null>(null)
  const month = shiftMonth(today.slice(0, 7), offset)
  const first = new Date(month + '-01T12:00:00')
  const days = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate()
  const items = charges.filter(item => item.charge_date.startsWith(month + '-'))
  const visible = selected ? items.filter(item => item.charge_date === selected) : items
  const cents = items.reduce((sum, { amount }) => {
    const [whole, fraction = ''] = amount.split('.')
    return sum + Number(whole) * 100 + Number(fraction.padEnd(2, '0'))
  }, 0)

  function move(step: number) {
    if (offset + step < 0 || offset + step > 12) return
    setOffset(offset + step)
    select('')
  }

  return (
    <section className="sub-calendar" aria-label="Календарь списаний">
      <div className="sub-total" aria-live="polite">
        <strong key={month}>{formatMoney(cents / 100)}</strong>
        {offset ? 'К оплате за ' + first.toLocaleString('ru', { month: 'long' }) : 'Осталось оплатить в этом месяце'}
      </div>
      <div className="sub-sheet"
        onTouchStart={e => { touch.current = e.touches.length === 1 ? e.touches[0] : null }}
        onTouchEnd={e => {
          if (!touch.current) return
          const end = e.changedTouches[0]
          const dx = touch.current.clientX - end.clientX
          if (Math.abs(dx) > Math.max(50, Math.abs(touch.current.clientY - end.clientY))) move(Math.sign(dx))
          touch.current = null
        }}>
        <div className="sub-month">
          <b>{monthTitle(month)}</b>
          <button aria-label="Предыдущий месяц" disabled={!offset} onClick={() => move(-1)}><AppIcon name="chevronLeft" /></button>
          <button aria-label="Следующий месяц" disabled={offset === 12} onClick={() => move(1)}><AppIcon name="chevronRight" /></button>
        </div>
        <div className="sub-grid" key={month}>
          {['Пн','Вт','Ср','Чт','Пт','Сб','Вс'].map(label => <small key={label}>{label}</small>)}
          {Array.from({ length: days }, (_, index) => {
            const date = month + '-' + String(index + 1).padStart(2, '0')
            const group = items.filter(item => item.charge_date === date)
            return (
              <button key={date} style={index ? undefined : { gridColumnStart: (first.getDay() + 6) % 7 + 1 }}
                disabled={date < today} aria-current={date === today ? 'date' : undefined}
                aria-label={[formatDay(date), ...group.map(item => item.title)].join(', ')}
                aria-pressed={date === selected} onClick={() => select(selected === date ? '' : date)}>
                {group.length ? <>
                  <span className="sub-mark"><SubscriptionIcon title={group[0].title} /></span>
                  <span className="sub-day">{index + 1}</span>
                  {group.length > 1 && <sup>+{group.length - 1}</sup>}
                </> : index + 1}
              </button>
            )
          })}
        </div>
      </div>
      <div className="sub-list-title">
        <h2>{selected ? formatDay(selected) : offset ? 'Платежи за месяц' : 'Ближайшие платежи'}</h2>
        {(selected || offset > 0) && <button onClick={() => selected ? select('') : move(-offset)}>
          {selected ? 'Все списания' : 'Текущий месяц'}
        </button>}
      </div>
      <div className="sub-list" aria-live="polite">
        {visible.map(item => (
          <button key={item.charge_date + ':' + item.subscription_id} onClick={() => onOpen(item.subscription_id)}>
            <span className="sub-mark"><SubscriptionIcon title={item.title} /></span>
            <span>{item.title}<small>{item.charge_date === today && 'Сегодня · '}{formatDay(item.charge_date)}</small></span>
            <b>{formatMoney(item.amount)}</b>
          </button>
        ))}
        {!visible.length && <p>{selected ? 'На этот день списаний нет' : 'В этом месяце списаний больше нет'}</p>}
      </div>
    </section>
  )
}
