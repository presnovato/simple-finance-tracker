import { Toast } from '../../components/Toast'
import { DateField } from '../../components/DateField'
import { useState } from 'react'
import { TKButton, TKInput, TKNoticeBar } from 'tg-mini-app-uikit'

import { adjustCashBalance, ApiError, submissionKey, updateCashBalance, type SubmissionKey } from '../../api'
import { formatMoney } from '../../format'
import type { CashBalance } from '../../types'
import { todayIsoDate } from './overviewHelpers'

export function AnchorForm({
  balance,
  saving,
  setSaving,
  onConflict,
  onSaved,
}: {
  balance: CashBalance | null
  saving: boolean
  setSaving: (saving: boolean) => void
  onConflict: (balance: CashBalance) => void
  onSaved: (balance: CashBalance) => void
}) {
  const [amount, setAmount] = useState(balance?.amount || '')
  const [anchorDate, setAnchorDate] = useState(balance?.anchor_date || todayIsoDate())
  const [mode, setMode] = useState<'anchor' | 'adjustment'>(balance?.has_anchor ? 'adjustment' : 'anchor')
  const [attempt, setAttempt] = useState<SubmissionKey | null>(null)
  const [error, setError] = useState('')

  async function submit() {
    if (!amount.trim()) {
      setError('Укажи сумму')
      return
    }
    setSaving(true)
    setError('')
    try {
      if (mode === 'adjustment' && balance?.has_anchor) {
        const expected = balance.amount || '0'
        const request = submissionKey(attempt, { amount, expected })
        setAttempt(request)
        const next = await adjustCashBalance(amount, expected, request.key)
        setAttempt(null)
        onSaved({ has_anchor: true, amount: next.amount, anchor_date: next.anchor_date, anchor_amount: next.anchor_amount })
      } else {
        onSaved(await updateCashBalance(amount.replace(',', '.'), anchorDate))
      }
    } catch (reason) {
      if (balance && reason instanceof ApiError && reason.status === 409 && reason.currentBalance?.anchor_date) {
        onConflict(reason.currentBalance)
        setAnchorDate(reason.currentBalance.anchor_date)
        setAttempt(null)
        setError('Остаток изменился. Проверь новую разницу и подтверди корректировку.')
      } else {
        setError((reason as Error).message)
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="debt-form">
      {balance?.has_anchor && (
        <div className="history-active-filters">
          <TKButton size="sm" variant={mode === 'adjustment' ? 'filled' : 'tonal'} onClick={() => { setMode('adjustment'); setAmount(balance.amount || '') }}>Корректировка</TKButton>
          <TKButton size="sm" variant={mode === 'anchor' ? 'filled' : 'tonal'} onClick={() => { setMode('anchor'); setAmount(balance.anchor_amount || '') }}>Новое начало</TKButton>
        </div>
      )}
      {mode === 'adjustment' && balance?.has_anchor && (
        <p className="sheet-hint">Сейчас {formatMoney(balance.amount || '0')}. Дата начала периода не изменится.</p>
      )}
      <TKInput
        label={mode === 'adjustment' ? 'Фактический остаток' : 'Сумма на руках'}
        inputMode="decimal"
        value={amount}
        onChange={(value) => setAmount(value.replace(',', '.'))}
      />
      {mode === 'anchor' && <DateField label="Дата пересчёта" value={anchorDate} onChange={setAnchorDate} />}
      {mode === 'adjustment' && balance?.has_anchor && amount.trim() && Number.isFinite(Number(amount.replace(',', '.'))) && (
        <p className="sheet-hint">Разница: {Number(amount.replace(',', '.')) - Number(balance.amount || '0') >= 0 ? '+' : '−'}{formatMoney(Math.abs(Number(amount.replace(',', '.')) - Number(balance.amount || '0')).toFixed(2))}</p>
      )}
      {mode === 'anchor' && <p className="sheet-hint">Укажи фактический остаток на эту дату. Операции после неё будут добавляться и вычитаться автоматически.</p>}
      {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
      <TKButton full variant="filled" loading={saving} onClick={() => void submit()}>{mode === 'adjustment' ? 'Записать корректировку' : 'Сохранить остаток'}</TKButton>
    </div>
  )
}
