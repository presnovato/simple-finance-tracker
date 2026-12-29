import { Toast } from '../../components/Toast'
import { useState } from 'react'
import { TKButton, TKInput, TKNoticeBar, TKSelect, TKSwitch, TKTextarea, TKNativeField } from 'tg-mini-app-uikit'

import { advancePersonalDebt, api } from '../../api'
import type { DebtCashEffect, PersonalDebt, PersonalDebtDirection } from '../../types'
import {
  paymentKey,
  personalDebtAdvancePayload,
  personalDebtCreatePayload,
  todayIso,
} from './debtHelpers'


export function PersonalDebtForm({
  debt,
  advanceDebt,
  initialDirection,
  onSaved,
}: {
  debt?: PersonalDebt
  advanceDebt?: PersonalDebt
  initialDirection: PersonalDebtDirection
  onSaved: () => void
}) {
  const [form, setForm] = useState({
    person: debt?.person ?? '',
    direction: debt?.direction ?? initialDirection,
    principal: debt?.principal ?? '',
    opened_at: debt?.opened_at ?? todayIso(),
    due_date: debt?.due_date ?? '',
    comment: debt?.comment ?? '',
  })
  const [advanceForm, setAdvanceForm] = useState({
    amount: '',
    date: todayIso(),
  })
  const [cashEffect, setCashEffect] = useState<DebtCashEffect>('movement')
  const [submissionKey, setSubmissionKey] = useState(() => paymentKey())
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const advanceMode = Boolean(advanceDebt)
  const targetDirection = advanceDebt?.direction ?? form.direction
  const payLabel = targetDirection === 'owed_to_me' ? 'Выдать ещё' : 'Занять ещё'
  const amountLabel = targetDirection === 'owed_to_me' ? 'Сумма выдачи' : 'Сумма займа'
  const cashHint = targetDirection === 'owed_to_me'
    ? 'Выдача уменьшит свои деньги и создаст исходящий перевод с пометкой «Долг».'
    : 'Получение займа увеличит свои деньги и создаст входящий перевод с пометкой «Долг».'

  const submit = async () => {
    if (advanceMode && (!advanceForm.amount || Number(advanceForm.amount) <= 0)) {
      setError('Укажи сумму больше нуля')
      return
    }
    setSaving(true)
    setError('')
    try {
      if (advanceDebt) {
        const payload = personalDebtAdvancePayload(
          advanceForm.amount,
          advanceForm.date,
          cashEffect,
          submissionKey,
        )
        await advancePersonalDebt(
          advanceDebt.id,
          payload.amount,
          payload.date,
          payload.idempotency_key,
          payload.cash_effect as DebtCashEffect,
        )
      } else {
        const payload = debt
          ? {
            person: form.person, comment: form.comment || null, due_date: form.due_date || null,
            ...(!debt.ledger_locked && {
              direction: form.direction, principal: form.principal, opened_at: form.opened_at,
            }),
          }
          : personalDebtCreatePayload(form, cashEffect, submissionKey)
        await api<PersonalDebt>(debt ? `/api/personal-debts/${debt.id}` : '/api/personal-debts', {
          method: debt ? 'PATCH' : 'POST', body: JSON.stringify(payload),
        })
      }
      setSubmissionKey(paymentKey())
      onSaved()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setSaving(false)
    }
  }

  if (advanceMode) {
    return (
      <div className="debt-form">
        <p className="sheet-hint">
          {advanceDebt?.person}: остаток {advanceDebt?.balance}. {cashHint}
        </p>
        <TKInput
          label={amountLabel}
          inputMode="decimal"
          value={advanceForm.amount}
          onChange={(value) => setAdvanceForm({ ...advanceForm, amount: value.replace(',', '.') })}
        />
        <TKNativeField
          type="date"
          label="Дата операции"
          value={advanceForm.date}
          onChange={(value) => setAdvanceForm({ ...advanceForm, date: value })}
        />
        <TKSwitch
          label="Деньги уже учтены в текущем балансе"
          checked={cashEffect === 'already_in_balance'}
          onChange={(checked) => setCashEffect(checked ? 'already_in_balance' : 'movement')}
        />
        {cashEffect === 'already_in_balance' && (
          <p className="sheet-hint">Запишет выдачу в историю без перевода: свои деньги не изменятся.</p>
        )}
        {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
        <TKButton full variant="filled" loading={saving} onClick={() => void submit()}>{payLabel}</TKButton>
      </div>
    )
  }

  return (
    <div className="debt-form">
      <TKInput label="Человек" value={form.person} onChange={(value) => setForm({ ...form, person: value })} />
      {debt?.ledger_locked ? (
        <p className="sheet-hint">Сумма, дата и направление долга связаны с историей переводов.</p>
      ) : (
        <>
          <TKSelect
            label="Направление"
            options={[{ value: 'owed_to_me', label: 'Мне должны' }, { value: 'i_owe', label: 'Я должен' }]}
            value={form.direction}
            onChange={(value) => setForm({ ...form, direction: value as PersonalDebtDirection })}
          />
          <TKInput label="Сумма" inputMode="decimal" value={form.principal} onChange={(value) => setForm({ ...form, principal: value.replace(',', '.') })} />
            <TKNativeField type="date" label="Дата" value={form.opened_at} onChange={(value) => setForm({ ...form, opened_at: value })} />
        </>
      )}
      <TKNativeField type="date" label="Срок (необязательно)" value={form.due_date} onChange={(value) => setForm({ ...form, due_date: value })} />
      <TKTextarea label="Комментарий" rows={2} value={form.comment} onChange={(value) => setForm({ ...form, comment: value })} />
      {!debt && (
        <>
          <TKSwitch
            label="Деньги уже учтены в текущем балансе"
            checked={cashEffect === 'already_in_balance'}
            onChange={(checked) => setCashEffect(checked ? 'already_in_balance' : 'movement')}
          />
          <p className="sheet-hint">
            {cashEffect === 'already_in_balance'
              ? 'Запишет долг и выдачу в историю без перевода: свои деньги не изменятся.'
              : cashHint}
          </p>
        </>
      )}
      {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
      <TKButton full variant="filled" loading={saving} onClick={() => void submit()}>{debt ? 'Сохранить изменения' : 'Добавить долг'}</TKButton>
    </div>
  )
}
