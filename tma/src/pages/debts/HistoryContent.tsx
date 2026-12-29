import { Toast } from '../../components/Toast'
import { useEffect, useMemo, useState } from 'react'
import { TKCell, TKEmptyState, TKListGroup, TKNoticeBar, TKSpinner } from 'tg-mini-app-uikit'

import { listDebtHistory, listPersonalDebtHistory } from '../../api'
import { formatDay, formatMoney } from '../../format'
import type { DebtHistoryEntry } from '../../types'
import { MetricTile } from '../overview/MetricTile'
import {
  personalDebtHistorySubtitle,
  personalDebtHistoryTitle,
  personalDebtTotalLabel,
} from './debtHelpers'
import type { DebtTarget } from './debtTypes'
import './HistoryContent.css'


function historyTitle(item: DebtHistoryEntry, target: DebtTarget): string {
  if (target.kind === 'personal') return personalDebtHistoryTitle(item, target.debt.direction)
  if (item.kind === 'adjustment') return 'Корректировка остатка'
  if (item.kind === 'card_movement') {
    return item.card_effect === 'purchase' ? 'Покупка по карте' : 'Погашение карты'
  }
  return item.payment_type === 'early' ? 'Досрочное погашение' : 'Обычный платёж'
}

function historySubtitle(item: DebtHistoryEntry, target: DebtTarget): string {
  if (target.kind === 'personal') {
    const subtitle = personalDebtHistorySubtitle(item)
    const datePrefix = `${formatDay(item.pay_date)} · `
    return subtitle.startsWith(datePrefix) ? subtitle.slice(datePrefix.length) : subtitle
  }
  if (item.kind === 'adjustment') {
    return `новый остаток${item.reason ? ` · ${item.reason}` : ''}`
  }
  if (item.kind === 'card_movement') {
    return `#кредитка_${target.debt.card_tag}${item.reason ? ` · ${item.reason}` : ''}`
  }
  return [
    item.principal_amount != null
      ? `в тело ${formatMoney(item.principal_amount)}`
      : 'тело не указано',
    item.interest_amount != null
      ? `проценты ${formatMoney(item.interest_amount)}`
      : null,
    item.cash_effect === 'already_in_balance'
      ? 'уже учтено в балансе'
      : null,
  ].filter(Boolean).join(' · ')
}

export function HistoryContent({ target }: { target: DebtTarget }) {
  const [items, setItems] = useState<DebtHistoryEntry[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    setItems([])
    const request = target.kind === 'credit'
      ? listDebtHistory(target.debt.id)
      : listPersonalDebtHistory(target.debt.id)
    void request
      .then((page) => {
        if (active) setItems(page.items)
      })
      .catch((reason) => {
        if (active) setError((reason as Error).message)
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [target])

  const groups = useMemo(() => {
    const byDate = new Map<string, DebtHistoryEntry[]>()
    for (const item of items) {
      const entries = byDate.get(item.pay_date)
      if (entries) entries.push(item)
      else byDate.set(item.pay_date, [item])
    }
    return [...byDate.entries()].sort(([left], [right]) => right.localeCompare(left))
  }, [items])

  if (loading) return <div className="debts-loader"><TKSpinner label="Загружаю историю" /></div>
  if (error) return <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>
  if (!items.length) {
    return (
      <TKEmptyState
        title="История пуста"
        text={target.kind === 'personal'
          ? 'Выдач и возвратов ещё нет.'
          : 'Платежей и корректировок ещё нет.'}
      />
    )
  }

  const principalLabel = target.kind === 'credit' && target.debt.kind === 'credit_card'
    ? 'Начальный долг карты'
    : target.kind === 'personal'
      ? personalDebtTotalLabel(target.debt.direction)
      : 'Исходная сумма'
  const balanceLabel = target.kind === 'credit' && target.debt.kind === 'credit_card'
    ? 'Текущий долг карты'
    : target.kind === 'personal' ? 'Текущий долг' : 'Текущий остаток тела'

  return (
    <div className="debt-history-sheet">
      <div className="debt-history-totals" aria-label="Сводка по долгу">
        <MetricTile label={principalLabel} value={formatMoney(target.debt.principal)} />
        <MetricTile label={balanceLabel} value={formatMoney(target.debt.balance)} />
      </div>
      <div className="history-groups">
        {groups.map(([payDate, entries]) => (
          <div className="history-group" key={payDate}>
            <TKListGroup
              separatorInset={16}
              title={(
                <span className="history-day-title">
                  <strong>{formatDay(payDate)}</strong>
                </span>
              )}
            >
              {entries.map((item) => (
                <TKCell
                  key={`${item.kind}-${item.id}`}
                  className="operation-cell debt-history-cell"
                  title={historyTitle(item, target)}
                  subtitle={historySubtitle(item, target)}
                  value={<b className="operation-amount debt-history-amount">{formatMoney(item.amount)}</b>}
                  wrap
                />
              ))}
            </TKListGroup>
          </div>
        ))}
        <div className="load-sentinel">
          <span className="load-end-label">Это вся история</span>
        </div>
      </div>
    </div>
  )
}
