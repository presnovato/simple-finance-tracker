import { MetricTile } from './MetricTile'
import { AppIcon } from '../../components/AppIcon'
import { trimEmptyStart } from '../../chart'
import { DateField, formatFullDate } from '../../components/DateField'
import { Toast } from '../../components/Toast'
import { memo, useEffect, useMemo, useRef, useState } from 'react'
import {
  CartesianGrid, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer,
  Tooltip, XAxis, YAxis,
} from 'recharts'
import { TKButton, TKCard, TKNoticeBar, TKSegmented, TKSheet, TKSpinner } from 'tg-mini-app-uikit'

import {
  addExpectedFlow, getCashForecast,
  saveCashReserve, submissionKey, transferCashReserve,
  type CashForecast, type SubmissionKey,
} from '../../api'
import { formatMoney, formatPeriodAxisDay, formatRubles } from '../../format'
import { createLatestRequest } from '../../latestRequest'
import { todayIsoDate } from './overviewHelpers'

type ForecastPayment = CashForecast['obligations'][number]

type ForecastChartPoint = {
  date: string
  forecast: number | null
  free: number | null
  reserve: number | null
}

const ForecastChart = memo(function ForecastChart({
  chart,
  points,
  payments,
  today,
  freeBalance,
}: {
  chart: ForecastChartPoint[]
  points: CashForecast['points']
  payments: ForecastPayment[]
  today: string
  freeBalance: string | null
}) {
  const paymentsByDate = useMemo(() => {
    const byDate = new Map<string, ForecastPayment[]>()
    for (const item of payments) {
      const existing = byDate.get(item.date)
      if (existing) existing.push(item)
      else byDate.set(item.date, [item])
    }
    return byDate
  }, [payments])

  return (
    <div className="cash-forecast-chart" role="img" aria-label="Свободный остаток и резерв: история и прогноз">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={chart} margin={{ top: 12, right: 10, left: 0, bottom: 0 }}>
          <CartesianGrid vertical={false} stroke="#242834" strokeDasharray="3 6" />
          <XAxis dataKey="date" interval="preserveStartEnd" tickFormatter={formatPeriodAxisDay} tick={{ fill: '#777e90', fontSize: 11 }} axisLine={false} tickLine={false} minTickGap={28} />
          <YAxis tick={{ fill: '#777e90', fontSize: 11 }} axisLine={false} tickLine={false} width={60} />
          <Tooltip contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12 }} labelFormatter={(value) => {
            const dayPayments = paymentsByDate.get(String(value))
            return <>
              {formatFullDate(String(value))}
              {dayPayments?.map((item, index) => (
                <span className="forecast-payment" key={index}>{item.title} · −{formatMoney(item.amount)}</span>
              ))}
            </>
          }} formatter={(value, name) => [value == null ? 'Нет данных' : formatMoney(String(value)), name === 'free' ? 'Свободно · факт' : name === 'forecast' ? 'Свободно · прогноз' : 'Заначка и брони']} />
          {points.map(point => point.ordinary !== null && paymentsByDate.has(point.date) && (
            <ReferenceDot key={point.date} x={point.date} y={Number(point.ordinary)} r={3.5} fill="#ffca6a" stroke="#171a22" />
          ))}
          <ReferenceLine x={today} stroke="#ffca6a" strokeDasharray="4 4" />
          {freeBalance !== null && <ReferenceDot x={today} y={Number(freeBalance)} ifOverflow="extendDomain" r={4} fill="#68b8ff" stroke="none" />}
          <Line type="linear" dataKey="forecast" stroke="#68b8ff" strokeDasharray="5 4" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
          <Line type="linear" dataKey="free" name="free" stroke="#68b8ff" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
          <Line type="linear" dataKey="reserve" name="reserve" stroke="#c19cff" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
})

export const CashForecastCard = memo(function CashForecastCard({ refreshToken = 0 }: { refreshToken?: number }) {
  const [data, setData] = useState<CashForecast | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const [reserve, setReserve] = useState('')
  const [included, setIncluded] = useState<'yes' | 'no' | ''>('')
  const [amount, setAmount] = useState('')
  const [kind, setKind] = useState<'incomes' | 'expenses'>('incomes')
  const expense = kind === 'expenses'
  const [plannedAmount, setPlannedAmount] = useState('')
  const plannedSubmission = useRef<SubmissionKey | null>(null)
  const [plannedDate, setPlannedDate] = useState(todayIsoDate())
  const [monthly, setMonthly] = useState(false)
  const [title, setTitle] = useState('')
  const transferSubmission = useRef<SubmissionKey | null>(null)
  const requests = useRef(createLatestRequest())

  const refresh = async () => {
    const token = requests.current.next()
    try {
      const next = await getCashForecast()
      if (!requests.current.isCurrent(token)) return
      setData(next)
      setError('')
    } catch (reason) {
      if (requests.current.isCurrent(token)) setError((reason as Error).message)
    }
  }
  useEffect(() => {
    void refresh()
    return () => { requests.current.invalidate() }
    // refreshToken is the only trigger; form actions call refresh directly.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshToken])

  const chart = useMemo<ForecastChartPoint[]>(() => {
    if (!data) return []
    return trimEmptyStart([
      ...data.history.map((point) => ({ date: point.date, forecast: null, free: point.free === null ? null : Number(point.free), reserve: point.reserve === null ? null : Number(point.reserve) })),
      ...data.points.slice(0, 31).map((point) => ({ date: point.date, free: null, forecast: point.ordinary === null ? null : Number(point.ordinary), reserve: data.reserve === null ? null : Number(data.reserve) })),
    ])
  }, [data])

  const save = async (action?: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try { await action?.(); await refresh() } catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }

  const transfer = (direction: 'in' | 'out' | 'set') => {
    if (data?.reserve == null) return
    const payload = direction === 'set'
      ? { balance: reserve.trim().replace(',', '.'), expected: data.reserve }
      : { direction, amount: amount.trim().replace(',', '.') }
    const next = submissionKey(transferSubmission.current, payload)
    transferSubmission.current = next
    void save(async () => {
      await transferCashReserve(payload, next.key)
      if (direction === 'set') setReserve('')
      else setAmount('')
      transferSubmission.current = null
    })
  }

  const initializeReserve = () => void save(async () => {
    await saveCashReserve(reserve.trim().replace(',', '.'), included === 'yes')
    setReserve('')
  })

  const createFlow = () => void save(async () => {
    const value = plannedAmount.trim().replace(',', '.')
    const next = submissionKey(plannedSubmission.current, { kind, plannedDate, value, title, monthly })
    plannedSubmission.current = next
    await addExpectedFlow(kind, plannedDate, value, title.trim(), next.key, monthly)
    setMonthly(false)
    plannedSubmission.current = null
    setPlannedAmount('')
    setTitle('')
  })

  const { points, payments, minimum, end } = useMemo(() => {
    const nextPoints: CashForecast['points'] = data?.points.slice(0, 31) ?? []
    const nextPayments: ForecastPayment[] = data?.obligations.filter(
      item => item.kind === 'subscription' || item.kind === 'expected_expense',
    ) ?? []
    const nextMinimum = nextPoints.reduce<{ value: string; date: string } | null>((lowest, point) => {
      const value = point.ordinary
      return value !== null && (lowest === null || Number(value) < Number(lowest.value)) ? { value, date: point.date } : lowest
    }, null)
    return {
      points: nextPoints,
      payments: nextPayments,
      minimum: nextMinimum,
      end: nextPoints.at(-1)?.ordinary ?? null,
    }
  }, [data])

  return (
    <TKCard className="cash-forecast-card">
      <div className="category-disclosure-trigger">
        <span className="category-disclosure-title">Факт и прогноз денег</span>
        <button type="button" className="app-icon-button" aria-label="Настроить прогноз" aria-haspopup="dialog"
          disabled={!data} onClick={() => setOpen(true)}>
          <AppIcon name="edit" />
        </button>
      </div>
      {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
      {error && <TKButton size="sm" variant="surface" loading={busy} onClick={() => void save()}>Повторить загрузку</TKButton>}
      {!data && !error && <TKSpinner label="Загружаю прогноз" />}
      {data && <>
        {(data.free_balance === null || data.daily_norm === null) && <p className="chart-empty">{data.free_balance === null ? 'Нет начального остатка' : 'Не задан недельный лимит'}</p>}
        {chart.length > 0 && (
          <ForecastChart
            chart={chart}
            points={points}
            payments={payments}
            today={data.today}
            freeBalance={data.free_balance}
          />
        )}
        <div className="cash-forecast-summary">
          <MetricTile label="Свободно сейчас" value={formatRubles(data.free_balance)} />
          <MetricTile label="Заначка и брони" value={formatRubles(data.reserve)} />
          <MetricTile label={minimum ? 'Минимум · ' + formatFullDate(minimum.date) : 'Минимум'} value={formatRubles(minimum?.value ?? null)} />
          <MetricTile label="Через 30 дней" value={formatRubles(end)} />
        </div>
        <TKSheet open={open} onClose={() => setOpen(false)} title="Настройки прогноза">
          <section className="cash-forecast-form" aria-label="Настройка резерва">
            <h3>Заначка и брони</h3>
            {data.reserve === null ? <>
              <label>Текущий резерв<input inputMode="decimal" value={reserve} onChange={(event) => setReserve(event.target.value)} placeholder="0.00" /></label>
              <label>Резерв входит в «Деньги на руках»?<select value={included} onChange={(event) => setIncluded(event.target.value as 'yes' | 'no' | '')}><option value="">Выбери вариант</option><option value="yes">Да, вычти его из свободных денег</option><option value="no">Нет, остаток указан отдельно</option></select></label>
              <TKButton size="sm" loading={busy} disabled={included === '' || !reserve} onClick={initializeReserve}>Сохранить остаток</TKButton>
            </> : <div className="reserve-balance">
              <label>Новый остаток<input inputMode="decimal" value={reserve} onChange={(event) => setReserve(event.target.value)} placeholder={formatMoney(data.reserve)} /></label>
              <TKButton size="sm" loading={busy} disabled={!reserve.trim()} onClick={() => transfer('set')}>Сохранить</TKButton>
            </div>}
            {data.reserve !== null && <div className="cash-forecast-actions">
              <label>Сумма перевода<input inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} placeholder="0.00" /></label>
              <TKButton size="sm" loading={busy} disabled={!amount} onClick={() => transfer('in')}>В резерв</TKButton>
              <TKButton size="sm" variant="surface" loading={busy} disabled={!amount} onClick={() => transfer('out')}>Из резерва</TKButton>
            </div>}
          </section>
          <section className="cash-forecast-form" aria-label={expense ? 'Ожидаемая трата' : 'Ожидаемое поступление'}>
            <TKSegmented
              full
              ariaLabel="Тип ожидаемой операции"
              options={[
                { value: 'incomes', label: 'Ожидаемые поступления' },
                { value: 'expenses', label: 'Ожидаемые траты' },
              ]}
              value={kind}
              onChange={(value) => setKind(value === 'expenses' ? 'expenses' : 'incomes')}
            />
            <label>Название<input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={120} /></label>
            <label>Повторение
              <select value={monthly ? 'monthly' : 'once'} onChange={(event) => setMonthly(event.target.value === 'monthly')}>
                <option value="once">Один раз</option>
                <option value="monthly">Ежемесячно</option>
              </select>
            </label>
            <DateField label={monthly ? 'Первая дата' : 'Дата'} value={plannedDate} onChange={setPlannedDate} />
            <label>Сумма<input inputMode="decimal" value={plannedAmount} onChange={(event) => setPlannedAmount(event.target.value)} /></label>
            <TKButton size="sm" loading={busy} disabled={busy || !title.trim() || !plannedAmount.trim()} onClick={createFlow}>{expense ? 'Добавить трату' : 'Добавить поступление'}</TKButton>
          </section>
        </TKSheet>
      </>}
    </TKCard>
  )
})
