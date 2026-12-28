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
import { TKCard, TKSpinner } from 'tg-mini-app-uikit'

import { formatMoney } from '../../format'
import type { DebtSummary } from '../../types'
import { formatChartAxis } from './debtHelpers'
import { GREEN, PURPLE, type DebtChartPoint } from './debtTypes'

const series = [
  { key: 'loans_actual', name: 'Кредиты · факт', color: GREEN, forecast: false },
  { key: 'loans_forecast', name: 'Кредиты · примерный прогноз', color: GREEN, forecast: true },
  { key: 'cards_actual', name: 'Кредитки · факт', color: PURPLE, forecast: false },
  { key: 'cards_forecast', name: 'Кредитки · прогноз', color: PURPLE, forecast: true },
] as const

export function DebtPayoffChart({ summary, loading, error, today }: {
  summary: DebtSummary | null
  loading: boolean
  error: string | undefined
  today: string
}) {
  const points: DebtChartPoint[] = (summary?.curve ?? []).map((point) => ({
    ...point,
    label: new Date(`${point.date}T00:00:00`).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' }),
  }))

  const current = points.find((point) => point.date === today)
  const visible = series.filter(({ key }) => points.some((point) => point[key] != null))

  return (
    <TKCard className="debt-total-chart">
      <div className="card-heading">
        <div><span className="eyebrow">Погашение</span><h3>Остаток долга</h3></div>
      </div>
      {loading ? <div className="debt-inline-loading"><TKSpinner label="Загружаю график погашения" /></div> : error ? (
        <p className="debt-chart-note">График не загрузился. Повтори загрузку, чтобы увидеть остатки.</p>
      ) : summary?.active_count ? points.length ? (
        <>
          <div className="debt-chart-legend" aria-label="Легенда графика">
            {visible.map(({ key, name, color, forecast }) => (
              <span key={key} style={{ color }}>
                <i className={forecast ? 'forecast' : undefined} style={{ background: color }} />{name}
              </span>
            ))}
          </div>
          <div className="debt-chart" role="img" aria-label="Остаток кредитов и кредитных карт за 90 дней до сегодня и прогноз на 90 дней вперёд. Сплошные линии показывают факт, пунктирные — прогноз. Прогноз по кредитам примерный. Пропуски означают, что данных недостаточно.">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={points} margin={{ top: 8, right: 4, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="#242834" strokeDasharray="3 6" />
                <XAxis dataKey="label" interval="preserveStartEnd" minTickGap={12} tick={{ fill: '#777e90', fontSize: 10 }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fill: '#777e90', fontSize: 10 }} tickFormatter={formatChartAxis} axisLine={false} tickLine={false} width={70} />
                <ReferenceLine x={current?.label} stroke="#f4b95f" strokeDasharray="4 4" label={{ value: 'Сегодня', fill: '#f4b95f', fontSize: 10, position: 'insideTopRight' }} />
                <Tooltip
                  contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12 }}
                  formatter={(value, name) => [value == null ? 'Нет данных' : formatMoney(Number(value)), String(name)]}
                />
                {visible.map(({ key, name, color, forecast }) => (
                  <Line key={key} name={name} type="linear"
                    dataKey={(point: DebtChartPoint) => point[key] == null ? null : Number(point[key])}
                    stroke={color} strokeWidth={forecast ? 2 : 3} strokeDasharray={forecast ? '6 5' : undefined}
                    dot={false} connectNulls={false} />
                ))}
                {current && visible.map(({ key, color }) => current[key] == null ? null : (
                  <ReferenceDot key={key} x={current.label} y={Number(current[key])} r={4} fill={color} stroke="none" />
                ))}
              </LineChart>
            </ResponsiveContainer>
          </div>
        </>
      ) : <p className="debt-chart-note">Нет данных для графика.</p> : <p className="debt-chart-note">Нет активных кредитов и кредитных карт.</p>}
    </TKCard>
  )
}
