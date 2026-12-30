import { memo } from 'react'
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { TKSpinner } from 'tg-mini-app-uikit'

import { formatDay, formatMoney } from '../../format'
import type { DebtSummary } from '../../types'
import { formatChartAxis } from './debtHelpers'
import { GREEN, PURPLE, type DebtChartPoint } from './debtTypes'

const series = [
  { key: 'loans_actual', name: 'Кредиты · факт', color: GREEN, forecast: false },
  { key: 'loans_forecast', name: 'Кредиты · примерный прогноз', color: GREEN, forecast: true },
  { key: 'cards_actual', name: 'Кредитки · факт', color: PURPLE, forecast: false },
  { key: 'cards_forecast', name: 'Кредитки · прогноз', color: PURPLE, forecast: true },
] as const

export const DebtPayoffChart = memo(function DebtPayoffChart({ summary, loading, error }: {
  summary: DebtSummary | null
  loading: boolean
  error: string | undefined
}) {
  const points: DebtChartPoint[] = (summary?.curve ?? []).map((point) => ({
    ...point,
    label: formatDay(point.date),
  }))

  const current = points[0]
  const visible = series.filter(({ key }) => points.some((point) => point[key] != null))

  return (
    <>
      {loading ? <div className="debt-inline-loading"><TKSpinner label="Загружаю график погашения" /></div> : error ? (
        <p className="debt-chart-note">График не загрузился. Повтори загрузку, чтобы увидеть остатки.</p>
      ) : summary?.active_count ? points.length ? (
        <div className="debt-chart" role="img" aria-label={`Сегодня и прогноз на шесть месяцев. ${visible.map(item => item.name).join(', ')}`}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={points} margin={{ top: 22, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="#242834" strokeDasharray="3 6" />
              <XAxis dataKey="label" tickFormatter={(label: string) => label.slice(0, 5)} interval="preserveStartEnd" minTickGap={12} tick={{ fill: '#777e90', fontSize: 10 }} axisLine={false} tickLine={false} />
              <YAxis tick={{ fill: '#777e90', fontSize: 10 }} tickFormatter={formatChartAxis} axisLine={false} tickLine={false} width={70} />
              <ReferenceLine x={current?.label} stroke="#f4b95f" strokeDasharray="4 4" label={{ value: 'Сегодня', fill: '#f4b95f', fontSize: 10, position: 'top' }} />
              <Tooltip
                contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12 }}
                formatter={(value, name) => [value == null ? 'Нет данных' : formatMoney(Number(value)), String(name)]}
              />
              {visible.map(({ key, name, color, forecast }) => (
                <Line key={key} name={name} type="linear"
                  dataKey={(point: DebtChartPoint) => point[key] == null ? null : Number(point[key])}
                  stroke={color} strokeWidth={forecast ? 2 : 3} strokeDasharray={forecast ? '6 5' : undefined}
                  dot={false} connectNulls={false} isAnimationActive={false} />
              ))}
              {current && visible.map(({ key, color }) => current[key] == null ? null : (
                <ReferenceDot key={key} x={current.label} y={Number(current[key])} r={4} fill={color} stroke="none" />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      ) : <p className="debt-chart-note">Нет данных для графика.</p> : <p className="debt-chart-note">Нет активных кредитов и кредитных карт.</p>}
    </>
  )
})
