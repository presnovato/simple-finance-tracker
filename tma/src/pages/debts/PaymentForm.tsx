import { Toast } from '../../components/Toast'
import { DateField } from '../../components/DateField'
import { useRef, useState } from 'react'
import { TKButton, TKInput, TKNoticeBar, TKSelect, TKSwitch } from 'tg-mini-app-uikit'

import { api, payDebt, payPersonalDebt } from '../../api'
import { formatMoney } from '../../format'
import type { DebtCashEffect, DebtPaymentType } from '../../types'
import type { DebtTarget } from './debtTypes'
import { paymentKey, todayIso } from './debtHelpers'
import { balanceAfterPrincipal, estimatePrincipalAmount } from './principalEstimate'


export function PaymentForm({ target, onSaved }: { target: DebtTarget; onSaved: () => void }) {
  const balance = target.debt.balance
  const isCard = target.kind === 'credit' && target.debt.kind === 'credit_card'
  const isLoan = target.kind === 'credit' && !isCard
  const initialAmount = target.kind === 'credit'
    ? target.debt.next_payment_amount ?? target.debt.min_payment ?? balance
    : balance
  const [amount, setAmount] = useState(initialAmount)
  const [date, setDate] = useState(todayIso())
  const [paymentType, setPaymentType] = useState<DebtPaymentType>('regular')
  const [principalAmount, setPrincipalAmount] = useState(
    isLoan ? estimatePrincipalAmount(initialAmount, balance, target.debt.rate) ?? '' : '',
  )
  const principalEdited = useRef(false)
  const [cashEffect, setCashEffect] = useState<DebtCashEffect>('movement')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [idempotencyKey] = useState(paymentKey)
  const isPersonal = target.kind === 'personal'
  const saveLabel = target.kind === 'credit'
    ? `Записать платёж · остаток ${formatMoney(balanceAfterPrincipal(balance, isCard ? amount : principalAmount))}`
    : target.debt.direction === 'owed_to_me' ? 'Записать возврат' : 'Записать погашение'

  const submit = async () => {
    if (!amount || Number(amount) <= 0) {
      setError(isPersonal ? 'Укажи сумму возврата' : 'Укажи сумму платежа')
      return
    }
    if (!isLoan && Number(amount) > Number(balance)) {
      setError(`Платёж не может быть больше остатка ${formatMoney(balance)}`)
      return
    }
    if (isLoan && principalAmount.trim()) {
      if (Number(principalAmount) > Number(amount)) {
        setError('Часть платежа в тело не может быть больше суммы платежа')
        return
      }
      if (Number(principalAmount) > Number(balance)) {
        setError(`Часть платежа в тело не может быть больше остатка ${formatMoney(balance)}`)
        return
      }
    }
    setSaving(true)
    setError('')
    try {
      if (isCard) {
        await api(`/api/debts/${target.debt.id}/repay`, {
          method: 'POST', body: JSON.stringify({ amount, date, idempotency_key: idempotencyKey }),
        })
      } else if (target.kind === 'credit') {
        await payDebt(
          target.debt.id,
          amount,
          date,
          idempotencyKey,
          paymentType,
          cashEffect,
          principalAmount.trim() || undefined,
        )
      } else {
        await payPersonalDebt(target.debt.id, amount, date, idempotencyKey, cashEffect)
      }
      onSaved()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="debt-form">
      <TKInput
        label={isPersonal ? 'Сумма возврата' : 'Сумма платежа'}
        inputMode="decimal"
        value={amount}
        onChange={(value) => {
          const nextAmount = value.replace(',', '.')
          setAmount(nextAmount)
          if (isLoan && !principalEdited.current) {
            setPrincipalAmount(estimatePrincipalAmount(nextAmount, balance, target.debt.rate) ?? '')
          }
        }}
      />
      <div className="payment-quick-actions">
        <TKButton
          size="sm"
          variant="surface"
          onClick={() => {
            setAmount(balance)
            if (isLoan) {
              principalEdited.current = false
              setPrincipalAmount(balance)
            }
          }}
        >{isLoan ? 'Весь остаток тела' : 'Весь остаток'}</TKButton>
      </div>
      {isLoan && (
        <>
          <TKInput
            label="В тело кредита (если известно)"
            inputMode="decimal"
            value={principalAmount}
            onChange={(value) => {
              principalEdited.current = true
              setPrincipalAmount(value.replace(',', '.'))
            }}
          />
          <p className="sheet-hint">Сумма платежа может включать проценты. В тело подставлена оценка по ставке. Если очистить это поле, остаток тела не изменится.</p>
          <TKSelect
            label="Тип платежа"
            options={[
              { value: 'regular', label: 'Обычный платёж' },
              { value: 'early', label: 'Досрочное погашение' },
            ]}
            value={paymentType}
            onChange={(value) => setPaymentType(value as DebtPaymentType)}
          />
          {paymentType === 'early' && (
            <p className="sheet-hint">Если внести досрочный платёж до даты очередного платежа, следующий регулярный платёж перенесётся на месяц.</p>
          )}
        </>
      )}
      <DateField label="Дата платежа" value={date} onChange={setDate} />
      {!isCard && <TKSwitch
        label="Деньги уже учтены в текущем балансе"
        checked={cashEffect === 'already_in_balance'}
        onChange={(checked) => setCashEffect(checked ? 'already_in_balance' : 'movement')}
      />}
      {cashEffect === 'already_in_balance' && (
        <p className="sheet-hint">
          {isPersonal
            ? 'Запишет возврат в историю, но не создаст перевод и не изменит свои деньги.'
            : 'Запишет платёж в историю, но не создаст расход. Тело уменьшится только на указанную часть.'}
        </p>
      )}
      {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
      <TKButton full variant="filled" loading={saving} onClick={() => void submit()}>{saveLabel}</TKButton>
    </div>
  )
}
