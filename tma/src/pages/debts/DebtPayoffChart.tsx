import {
  CartesianGrid,
  Line,
  LineChart,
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
            <span><i style={{ background: GREEN }} />Кредиты · факт</span>
            <span style={{ color: GREEN }}><i className="forecast" />Кредиты · прогноз</span>
            <span><i style={{ background: PURPLE }} />Кредитки · факт</span>
            <span style={{ color: PURPLE }}><i className="forecast" />Кредитки · прогноз</span>
          </div>
          <div className="debt-chart" role="img" aria-label="Остаток кредитов и кредитных карт за 90 дней до сегодня и прогноз на 90 дней вперёд. Сплошные линии показывают факт, пунктирные — прогноз. Пропуски означают, что данных недостаточно.">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={points} margin={{ top: 8, right: 4, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="#242834" strokeDasharray="3 6" />
                <XAxis dataKey="label" interval={29} tick={{ fill: '#777e90', fontSize: 10 }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fill: '#777e90', fontSize: 10 }} tickFormatter={formatChartAxis} axisLine={false} tickLine={false} width={70} />
                <ReferenceLine x={points.find((point) => point.date === today)?.label} stroke="#f4b95f" strokeDasharray="4 4" label={{ value: 'Сегодня', fill: '#f4b95f', fontSize: 10, position: 'insideTopRight' }} />
                <Tooltip
                  contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12 }}
                  formatter={(value, name) => [value == null ? 'Нет данных' : formatMoney(Number(value)), String(name)]}
                />
                <Line name="Кредиты · факт" type="linear" dataKey={(point: DebtChartPoint) => point.loans_actual === null ? null : Number(point.loans_actual)} stroke={GREEN} strokeWidth={3} dot={false} connectNulls={false} />
                <Line name="Кредиты · прогноз" type="linear" dataKey={(point: DebtChartPoint) => point.loans_forecast === null ? null : Number(point.loans_forecast)} stroke={GREEN} strokeWidth={2} strokeDasharray="6 5" dot={false} connectNulls={false} />
                <Line name="Кредитки · факт" type="linear" dataKey={(point: DebtChartPoint) => point.cards_actual === null ? null : Number(point.cards_actual)} stroke={PURPLE} strokeWidth={3} dot={false} connectNulls={false} />
                <Line name="Кредитки · прогноз" type="linear" dataKey={(point: DebtChartPoint) => point.cards_forecast === null ? null : Number(point.cards_forecast)} stroke={PURPLE} strokeWidth={2} strokeDasharray="6 5" dot={false} connectNulls={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </>
      ) : <p className="debt-chart-note">Нет данных для графика.</p> : <p className="debt-chart-note">Нет активных кредитов и кредитных карт.</p>}
    </TKCard>
  )
}
