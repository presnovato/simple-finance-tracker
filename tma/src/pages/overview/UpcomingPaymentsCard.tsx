import { AppIcon } from '../../components/AppIcon'
import { Toast } from '../../components/Toast'
import { memo, useEffect, useMemo, useRef, useState } from 'react'
import { TKCard, TKCell, TKNoticeBar } from 'tg-mini-app-uikit'

import { getUpcoming } from '../../api'
import { formatDay, formatMoney } from '../../format'
import { createLatestRequest } from '../../latestRequest'
import type { UpcomingPayment, UpcomingResponse } from '../../types'

const sourceNames: Record<string, string> = {
  subscriptions: 'регулярные платежи',
  debts: 'кредиты и карты',
  personal_debts: 'личные долги',
}

export const UpcomingPaymentsCard = memo(function UpcomingPaymentsCard({
  onOpen,
  onOpenSubscriptions,
  refreshToken = 0,
  defaultOpen = false,
  includeContext = false,
}: {
  onOpen: (kind: UpcomingPayment['kind'], id: number) => void
  onOpenSubscriptions?: () => void
  refreshToken?: number
  defaultOpen?: boolean
  includeContext?: boolean
}) {
  const [data, setData] = useState<UpcomingResponse | null>(null)
  const [error, setError] = useState('')
  const [open, setOpen] = useState(defaultOpen)
  const requests = useRef(createLatestRequest())

  useEffect(() => {
    const token = requests.current.next()
    setError('')
    getUpcoming(includeContext)
      .then((result) => {
        if (requests.current.isCurrent(token)) setData(result)
      })
      .catch((reason: Error) => {
        if (requests.current.isCurrent(token)) {
          setData(null)
          setError(reason.message)
        }
      })
    return () => { requests.current.invalidate() }
  }, [includeContext, refreshToken])

  const items = data?.items ?? []
  const incomplete = Boolean(data?.errors?.length)
  const laterItems = useMemo(
    () => (data?.next_30_days ?? []).filter((item) => item.date > (data?.date_to ?? '')),
    [data],
  )

  return (
    <TKCard className="upcoming-payments-card">
      <button
        type="button"
        className="category-disclosure-trigger"
        aria-expanded={includeContext ? open : undefined}
        onClick={includeContext ? () => setOpen(value => !value) : onOpenSubscriptions}
      >
        <span className="category-disclosure-copy">
          <span className="category-disclosure-title">{includeContext ? 'На контроле' : 'Платежи на 7 дней'}</span>
        </span>
        <span className="category-disclosure-summary">
          {(items.length > 0 || (!includeContext && data && !incomplete)) && <b className="upcoming-count">{items.length}</b>}
          <AppIcon
            name={includeContext ? 'chevronDown' : 'chevronRight'}
            size={20}
            className={`disclosure-icon${includeContext && open ? ' is-open' : ''}`}
          />
        </span>
      </button>
      {(includeContext ? open : !!(items.length || error || !data || incomplete)) && (
        <div className="upcoming-payments-list">
          {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">Не удалось загрузить ближайшие платежи: {error}</TKNoticeBar></Toast>}
          {!data && !error && <p role="status">Загружаю платежи…</p>}
          {includeContext && data && (
            <div className="debt-obligation-grid" aria-label="Сводка платежей">
              <PaymentTotal incomplete={incomplete} title="Просрочено" items={data.overdue ?? []} />
              <PaymentTotal incomplete={incomplete} title="Ближайшие 7 дней" items={items} />
              <PaymentTotal incomplete={incomplete} title="Ближайшие 30 дней" items={data.next_30_days ?? []} />
            </div>
          )}
          {items.map((item) => <PaymentRow key={itemKey(item)} item={item} onOpen={onOpen} />)}
          {includeContext && data?.overdue?.length ? (
            <details className="upcoming-context-group">
              <summary>Просроченные платежи ({data.overdue.length})</summary>
              {data.overdue.map((item) => <PaymentRow key={itemKey(item)} item={item} onOpen={onOpen} />)}
            </details>
          ) : null}
          {includeContext && laterItems.length ? (
            <details className="upcoming-context-group">
              <summary>Дни 8–30 ({laterItems.length})</summary>
              {laterItems.map((item) => <PaymentRow key={itemKey(item)} item={item} onOpen={onOpen} />)}
            </details>
          ) : null}
          {data?.errors?.length ? (
            <TKNoticeBar tone="orange">
              Нет данных: {data.errors.map((source) => sourceNames[source] ?? source).join(', ')}. Список неполный.
            </TKNoticeBar>
          ) : null}
        </div>
      )}
    </TKCard>
  )
})

export function PaymentTotal({ title, items, incomplete }: {
  title: string
  items: UpcomingPayment[]
  incomplete: boolean
}) {
  const knownCents = items.reduce((total, item) => (
    total + (item.amount === null ? 0 : Math.round(Number(item.amount) * 100))
  ), 0)
  const unknown = items.filter((item) => item.amount === null).length
  const partial = incomplete || unknown > 0
  const amount = formatMoney(knownCents / 100)
  return (
    <div>
      <span>{title}</span>
      <strong>{partial ? (items.length === unknown ? '—' : `от ${amount}`) : amount}</strong>
    </div>
  )
}

function PaymentRow({
  item,
  onOpen,
}: {
  item: UpcomingPayment
  onOpen: (kind: UpcomingPayment['kind'], id: number) => void
}) {
  const type = {
    subscription: 'регулярный платёж',
    debt: 'кредит или карта',
    personal_debt: 'личный долг',
  }[item.kind]
  return (
    <TKCell
      title={item.name}
      subtitle={`${formatDay(item.date)} · ${type}`}
      value={item.amount === null ? 'сумма не указана' : formatMoney(item.amount)}
      onClick={() => onOpen(item.kind, item.id)}
      wrap
    />
  )
}

function itemKey(item: UpcomingPayment): string {
  return `${item.kind}-${item.id}-${item.date}`
}
