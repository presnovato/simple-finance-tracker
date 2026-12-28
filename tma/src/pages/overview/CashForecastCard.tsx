import { useEffect, useMemo, useRef, useState } from 'react'
import {
  CartesianGrid, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer,
  Tooltip, XAxis, YAxis,
} from 'recharts'
import { TKButton, TKCard, TKNoticeBar, TKSpinner } from 'tg-mini-app-uikit'

import {
  addExpectedIncome, getCashForecast, linkExpectedIncome,
  saveCashReserve, submissionKey, transferCashReserve,
  type CashForecast, type SubmissionKey,
} from '../../api'
import { formatMoney, formatPeriodAxisDay } from '../../format'
import { createLatestRequest } from '../../latestRequest'
import { todayIsoDate } from './overviewHelpers'

export function CashForecastCard({ refreshToken = 0 }: { refreshToken?: number }) {
  const [data, setData] = useState<CashForecast | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [scenario, setScenario] = useState<'ordinary' | 'saving'>('ordinary')
  const [reserve, setReserve] = useState('')
  const [included, setIncluded] = useState<'yes' | 'no' | ''>('')
  const [amount, setAmount] = useState('')
  const [incomeAmount, setIncomeAmount] = useState('')
  const incomeSubmission = useRef<SubmissionKey | null>(null)
  const [incomeDate, setIncomeDate] = useState(todayIsoDate())
  const [title, setTitle] = useState('')
  const [linkIds, setLinkIds] = useState<Record<number, string>>({})
  const transferSubmission = useRef<SubmissionKey | null>(null)
  const requests = useRef(createLatestRequest())

  const refresh = async () => {
    const token = requests.current.next()
    try {
      const next = await getCashForecast()
      if (!requests.current.isCurrent(token)) return
      setData(next)
      setReserve(next.reserve ?? '')
      setIncluded(next.reserve === null ? '' : next.reserve_included_in_balance ? 'yes' : 'no')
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

  const chart = useMemo(() => {
    if (!data) return []
    return [
      ...data.history.map((point) => ({ date: point.date, forecast: null, free: point.free === null ? null : Number(point.free), reserve: point.reserve === null ? null : Number(point.reserve) })),
      ...data.points.map((point) => ({ date: point.date, free: null, forecast: point[scenario] === null ? null : Number(point[scenario]), reserve: data.reserve === null ? null : Number(data.reserve) })),
    ]
  }, [data, scenario])

  const save = async (action?: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try { await action?.(); await refresh() } catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }

  const transfer = (direction: 'in' | 'out') => {
    const payload = { direction, amount }
    const next = submissionKey(transferSubmission.current, payload)
    transferSubmission.current = next
    void save(async () => {
      await transferCashReserve(direction, amount, next.key)
      setAmount('')
      transferSubmission.current = null
    })
  }

  const createIncome = () => void save(async () => {
    const next = submissionKey(incomeSubmission.current, { incomeDate, incomeAmount, title })
    incomeSubmission.current = next
    await addExpectedIncome(incomeDate, incomeAmount, title, next.key)
    incomeSubmission.current = null
    setIncomeAmount('')
    setTitle('')
  })

  const points = data?.points ?? []
  const minimum = points.reduce<{ value: string; date: string } | null>((lowest, point) => {
    const value = point[scenario]
    return value !== null && (lowest === null || Number(value) < Number(lowest.value)) ? { value, date: point.date } : lowest
  }, null)
  const end = points.at(-1)?.[scenario] ?? null

  return (
    <TKCard className="cash-forecast-card">
      <div className="chart-heading">
        <div><h2>Факт и прогноз денег</h2><p className="cash-forecast-hint">90 дней истории и 90 дней вперёд</p></div>
      </div>
      {error && <TKNoticeBar tone="red">{error}</TKNoticeBar>}
      {error && <TKButton size="sm" variant="surface" loading={busy} onClick={() => void save()}>Повторить загрузку</TKButton>}
      {!data && !error && <TKSpinner label="Загружаю прогноз" />}
      {data && <>
        <div className="cash-forecast-switch" role="group" aria-label="Сценарий трат">
          <TKButton size="sm" variant={scenario === 'ordinary' ? 'filled' : 'surface'} onClick={() => setScenario('ordinary')}>Обычный расход</TKButton>
          <TKButton size="sm" variant={scenario === 'saving' ? 'filled' : 'surface'} onClick={() => setScenario('saving')}>Экономия 20%</TKButton>
        </div>
        <p className="cash-forecast-hint">Дневная норма: {data.daily_norm ? formatMoney(Number(data.daily_norm) * (scenario === 'saving' ? 0.8 : 1)) : 'не задана в недельном бюджете'}. Обязательные платежи и поступления одинаковы в обоих сценариях.</p>
        {(data.free_balance === null || data.daily_norm === null) && <p className="chart-empty">{data.free_balance === null ? 'Задай начальный остаток в блоке «Ликвидность», чтобы построить прогноз.' : 'Настрой недельный лимит, чтобы рассчитать дневную норму.'}</p>}
        <div className="cash-forecast-summary">
          <span>Свободно сейчас</span><strong>{data.free_balance === null ? '—' : formatMoney(data.free_balance)}</strong>
          <span>Заначка и брони</span><strong>{data.reserve === null ? '—' : formatMoney(data.reserve)}</strong>
        </div>
        <p className="cash-forecast-hint">Синяя линия показывает свободные деньги. Пунктир — прогноз на конец дня. Фиолетовая линия — резерв.</p>
        {chart.length > 0 && <div className="cash-forecast-chart" role="img" aria-label="Свободный остаток и резерв: история и прогноз">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={chart} margin={{ top: 12, right: 10, left: 0, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="#242834" strokeDasharray="3 6" />
              <XAxis dataKey="date" tickFormatter={formatPeriodAxisDay} tick={{ fill: '#777e90', fontSize: 11 }} axisLine={false} tickLine={false} minTickGap={28} />
              <YAxis tick={{ fill: '#777e90', fontSize: 11 }} axisLine={false} tickLine={false} width={60} />
              <Tooltip labelFormatter={(value) => String(value)} formatter={(value, name) => [value == null ? 'Нет данных' : formatMoney(String(value)), name === 'free' ? 'Свободно · факт' : name === 'forecast' ? 'Свободно · прогноз' : 'Заначка и брони']} />
              <ReferenceLine x={data.today} stroke="#ffca6a" strokeDasharray="4 4" label={{ value: 'Сегодня', position: 'insideTopRight', fill: '#ffca6a', fontSize: 10 }} />
              {data.free_balance !== null && <ReferenceDot x={data.today} y={Number(data.free_balance)} ifOverflow="extendDomain" r={4} fill="#68b8ff" stroke="none" />}
              <Line type="linear" dataKey="forecast" stroke="#68b8ff" strokeDasharray="5 4" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
              <Line type="linear" dataKey="free" name="free" stroke="#68b8ff" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
              <Line type="linear" dataKey="reserve" name="reserve" stroke="#c19cff" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>}
        <div className="cash-forecast-summary">
          <span>Минимум · {minimum?.date ?? (scenario === 'ordinary' ? 'обычный расход' : 'экономия 20%')}</span><strong>{minimum ? formatMoney(minimum.value) : '—'}</strong>
          <span>Через 90 дней</span><strong>{end ? formatMoney(end) : '—'}</strong>
        </div>
        <div className="cash-forecast-controls" aria-label="Контрольные даты">
          {[0, 1, 2, 30, 60, 90].map((day) => {
            const point = points[day]
            return <div key={day}><span>{day === 0 ? 'Сегодня к вечеру' : point?.date}</span><b>{point?.[scenario] ? formatMoney(point[scenario]!) : '—'}</b></div>
          })}
        </div>
        {data.obligations.length > 0 && <div className="cash-forecast-events"><h3>Обязательные платежи</h3>{data.obligations.map((item, index) => <div key={`${item.kind}-${item.date}-${index}`}><span>{item.date} · {item.title}</span><b>{formatMoney(item.amount)}</b></div>)}</div>}
        <p className="cash-forecast-hint">Баланс берётся из «Денег на руках» и не считается балансом карты. Пустые участки означают, что данных нет.</p>
        <section className="cash-forecast-form" aria-label="Настройка резерва">
          <h3>Заначка и брони</h3>
          {data.reserve === null ? <>
            <label>Текущий резерв<input inputMode="decimal" value={reserve} onChange={(event) => setReserve(event.target.value)} placeholder="0.00" /></label>
            <label>Резерв входит в «Деньги на руках»?<select value={included} onChange={(event) => setIncluded(event.target.value as 'yes' | 'no' | '')}><option value="">Выбери вариант</option><option value="yes">Да, вычти его из свободных денег</option><option value="no">Нет, остаток указан отдельно</option></select></label>
            <TKButton size="sm" loading={busy} disabled={included === '' || !reserve} onClick={() => void save(() => saveCashReserve(reserve, included === 'yes'))}>Сохранить остаток</TKButton>
          </> : <p className="cash-forecast-hint">Текущий резерв: {formatMoney(data.reserve)}. Меняй сумму переводами, чтобы сохранить историю.</p>}
          {data.reserve !== null && <div className="cash-forecast-actions">
            <label>Сумма перевода<input inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} placeholder="0.00" /></label>
            <TKButton size="sm" loading={busy} disabled={!amount} onClick={() => transfer('in')}>В резерв</TKButton>
            <TKButton size="sm" variant="surface" loading={busy} disabled={!amount} onClick={() => transfer('out')}>Из резерва</TKButton>
          </div>}
          {data.transfers.slice(-5).reverse().map((item) => <small className="cash-forecast-transfer" key={item.id}>{item.date} · {item.direction === 'in' ? 'Пополнение' : 'Вывод'} · {formatMoney(item.amount)}</small>)}
        </section>
        <section className="cash-forecast-form" aria-label="Ожидаемое поступление">
          <h3>Ожидаемые поступления</h3>
          <label>Название<input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={120} /></label>
          <label>Дата<input type="date" value={incomeDate} onChange={(event) => setIncomeDate(event.target.value)} /></label>
          <label>Сумма<input inputMode="decimal" value={incomeAmount} onChange={(event) => setIncomeAmount(event.target.value)} /></label>
          <TKButton size="sm" loading={busy} disabled={!title || !incomeAmount} onClick={createIncome}>Добавить поступление</TKButton>
          {data.incomes.map((income) => <div className="cash-forecast-income" key={income.id}>
            <span>{income.date} · {income.title} · {formatMoney(income.amount)}</span>
            {income.operation_id ? <small>Связано с операцией #{income.operation_id}</small> : <label>Операция дохода №<input inputMode="numeric" value={linkIds[income.id] ?? ''} onChange={(event) => setLinkIds((current) => ({ ...current, [income.id]: event.target.value }))} /></label>}
            {!income.operation_id && <TKButton size="sm" variant="surface" loading={busy} disabled={!linkIds[income.id]} onClick={() => void save(() => linkExpectedIncome(income.id, Number(linkIds[income.id])))}>Связать с фактом</TKButton>}
          </div>)}
        </section>
      </>}
    </TKCard>
  )
}
