import { Toast } from '../../components/Toast'
import { DateField } from '../../components/DateField'
import { useState } from 'react'
import { TKButton, TKInput, TKNoticeBar } from 'tg-mini-app-uikit'

import { api } from '../../api'
import type { Debt } from '../../types'

export function CreditForm({ debt, onSaved }: { debt?: Debt; onSaved: () => void }) {
  const [kind, setKind] = useState<'loan' | 'credit_card'>(debt?.kind ?? 'loan')
  const [cardTag, setCardTag] = useState(debt?.card_tag ?? '')
  const [creditLimit, setCreditLimit] = useState(debt?.credit_limit ?? '')
  const [minimumPercent, setMinimumPercent] = useState(debt?.minimum_payment_percent ?? '')
  const [form, setForm] = useState({
    creditor: debt?.creditor ?? '',
    loan_name: debt?.loan_name ?? '',
    contract_ref: debt?.contract_ref ?? '',
    principal: debt?.principal ?? '',
    rate: debt?.rate ?? '',
    next_payment_amount: debt?.minimum_payment_percent
      ? debt.min_payment ?? ''
      : debt?.next_payment_amount ?? debt?.min_payment ?? '',
    opened_at: debt?.opened_at ?? '',
    next_payment_date: debt?.next_payment_date ?? '',
    priority: debt?.priority == null ? '' : String(debt.priority),
    maturity_date: debt?.maturity_date ?? debt?.due_date ?? '',
  })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const readyToCreate = kind === 'credit_card'
    ? Boolean(form.creditor.trim() && cardTag.trim() && form.principal !== '' && Number(form.principal) >= 0)
    : Boolean(form.creditor.trim() && form.principal.trim() && Number(form.principal) > 0 && form.opened_at)

  const submit = async () => {
    if (kind === 'credit_card' && creditLimit && !(Number(creditLimit) > 0)) {
      setError('Кредитный лимит должен быть больше нуля')
      return
    }
    if (kind === 'loan' && !debt && !form.opened_at) {
      setError('Укажи дату начала кредита')
      return
    }
    setSaving(true)
    setError('')
    try {
      // При правке пустое необязательное поле отправляем как null, чтобы его можно было очистить.
      const payload: Record<string, string | null> = kind === 'credit_card'
        ? {
          creditor: form.creditor,
          credit_limit: creditLimit || null,
          min_payment: form.next_payment_amount || null,
          minimum_payment_percent: minimumPercent || null,
          next_payment_date: form.next_payment_date || null,
        }
        : Object.fromEntries(
          Object.entries(form)
            .filter(([key, value]) => value !== '' || (Boolean(debt) && key !== 'creditor' && key !== 'principal'))
            .map(([key, value]) => [key, value === '' ? null : value]),
        )
      if (kind === 'credit_card' && !debt) {
        payload.principal = form.principal
        payload.kind = 'credit_card'
        payload.card_tag = cardTag.trim()
      }
      if (kind === 'loan' && payload.next_payment_amount) {
        payload.min_payment = payload.next_payment_amount
      }
      await api<Debt>(debt ? `/api/debts/${debt.id}` : '/api/debts', {
        method: debt ? 'PATCH' : 'POST', body: JSON.stringify(payload),
      })
      onSaved()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="debt-form">
      {!debt && (
        <div className="debt-form-grid">
          <TKButton size="sm" variant={kind === 'loan' ? 'filled' : 'surface'} onClick={() => setKind('loan')}>Кредит</TKButton>
          <TKButton size="sm" variant={kind === 'credit_card' ? 'filled' : 'surface'} onClick={() => setKind('credit_card')}>Кредитная карта</TKButton>
        </div>
      )}
      <TKInput label="Банк или кредитор *" value={form.creditor} onChange={(value) => setForm({ ...form, creditor: value })} />
      {kind === 'credit_card' ? (
        <>
          <TKInput label="Тег карты * (латиница, кириллица, цифры, _ -)" value={cardTag} disabled={Boolean(debt)} onChange={setCardTag} />
          {debt ? (
            <p className="sheet-hint">Текущий долг: {debt.balance}</p>
          ) : (
            <TKInput label="Текущий долг *" inputMode="decimal" value={form.principal} onChange={(value) => setForm({ ...form, principal: value.replace(',', '.') })} />
          )}
          <TKInput label="Кредитный лимит" inputMode="decimal" value={creditLimit} onChange={(value) => setCreditLimit(value.trim().replace(',', '.'))} />
          <div className="debt-form-grid">
            <TKInput label="Минимум, % от долга" inputMode="decimal" value={minimumPercent} onChange={(value) => setMinimumPercent(value.replace(',', '.'))} />
            <TKInput label="Известная сумма минимума" inputMode="decimal" value={form.next_payment_amount} onChange={(value) => setForm({ ...form, next_payment_amount: value.replace(',', '.') })} />
          </div>
          <DateField label="Ближайшая дата оплаты" value={form.next_payment_date} onChange={(value) => setForm({ ...form, next_payment_date: value })} />
          <p className="sheet-hint">Покупка: «Продукты 3000 #кредитка_тег». Погашение: «Погашение 2000 #кредитка_тег». Покупка не списывает свои деньги; погашение считается расходом. Проценты и комиссии автоматически не считаются.</p>
        </>
      ) : (
        <>
          <div className="debt-form-grid">
            <TKInput label="Название кредита" value={form.loan_name} onChange={(value) => setForm({ ...form, loan_name: value })} />
            <TKInput label="Договор / последние 4 цифры" value={form.contract_ref} onChange={(value) => setForm({ ...form, contract_ref: value })} />
          </div>
          <TKInput label="Начальная сумма тела *" inputMode="decimal" value={form.principal} onChange={(value) => setForm({ ...form, principal: value.replace(',', '.') })} />
          <div className="debt-form-grid">
            <TKInput label="Ставка, % (справочно)" inputMode="decimal" value={form.rate} onChange={(value) => setForm({ ...form, rate: value.replace(',', '.') })} />
            <TKInput label="Ежемесячный платёж" inputMode="decimal" value={form.next_payment_amount} onChange={(value) => setForm({ ...form, next_payment_amount: value.replace(',', '.') })} />
          </div>
          <div className="debt-form-grid">
            <DateField label="Дата начала *" value={form.opened_at} onChange={(value) => setForm({ ...form, opened_at: value })} />
            <DateField label="Следующий платёж" value={form.next_payment_date} onChange={(value) => setForm({ ...form, next_payment_date: value })} />
          </div>
          <div className="debt-form-grid">
            <TKInput label="Приоритет (1 — выше)" inputMode="numeric" value={form.priority} onChange={(value) => setForm({ ...form, priority: value.replace(/\D/g, '') })} />
            <DateField label="Дата полного погашения" value={form.maturity_date} onChange={(value) => setForm({ ...form, maturity_date: value })} />
          </div>
          <p className="sheet-hint">* Обязательные поля. Остаток и прогресс считаются по телу кредита. Ставка хранится справочно и не начисляет проценты автоматически.</p>
        </>
      )}
      {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
      <TKButton full variant="filled" loading={saving} disabled={!debt && !readyToCreate} onClick={() => void submit()}>{debt ? 'Сохранить изменения' : kind === 'credit_card' ? 'Добавить карту' : 'Создать кредит'}</TKButton>
    </div>
  )
}
