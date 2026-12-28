import { useRef } from 'react'
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { TKCard } from 'tg-mini-app-uikit'

import { chartSeriesLabel } from '../../chart'
import { formatDay, formatMoney, formatPeriodAxisDay, formatShortDay } from '../../format'
import type { HistoryPreset, Summary } from '../../types'
import {
  dayHistoryPreset,
  formatDayLabel,
  isDateInPeriod,
} from './overviewHelpers'

const EXPENSE_CHART = '#77e6b6'
const INCOME_CHART = '#68b8ff'

export function RhythmChart({
  summary,
  selectedDate,
  onOpenHistory,
}: {
  summary: Summary
  selectedDate: string | null
  onOpenHistory: (preset: HistoryPreset) => void
}) {
  const chartDays = summary.days.map((day) => ({
    ...day,
    expenseValue: Number(day.expense),
    incomeValue: Number(day.income),
  }))
  const hasChartData = chartDays.some((day) => day.expenseValue > 0 || day.incomeValue > 0)
  const dayStrip = useRef<HTMLDivElement | null>(null)

  const openDate = (opDate: string) => {
    if (!isDateInPeriod(opDate, summary.period_start, summary.period_end)) return
    const strip = dayStrip.current
    const button = strip?.querySelector<HTMLElement>(`[data-date="${opDate}"]`)
    if (strip && button) {
      const left = button.offsetLeft
      const right = left + button.offsetWidth
      if (left < strip.scrollLeft) strip.scrollLeft = left
      else if (right > strip.scrollLeft + strip.clientWidth) {
        strip.scrollLeft = right - strip.clientWidth
      }
    }
    onOpenHistory(dayHistoryPreset(opDate))
  }

  const handleBarClick = (entry: unknown) => {
    const row = entry as { op_date?: string; payload?: { op_date?: string } }
    const opDate = row.op_date || row.payload?.op_date
    if (opDate) openDate(opDate)
  }

  return (
    <TKCard className="overview-chart-card">
      <div className="chart-heading">
        <div>
          <h2>Динамика по дням</h2>
        </div>
        <div className="chart-averages">
          <span><i className="chart-average-dot chart-average-dot--expense" />Расход {formatMoney(summary.average_daily)}</span>
          <span><i className="chart-average-dot chart-average-dot--income" />Доход {formatMoney(summary.average_daily_income)}</span>
        </div>
      </div>
      {hasChartData ? (
        <>
          <div className="bar-chart" role="group" aria-label="Динамика расходов и доходов по дням. Нажми на столбец или выбери день кнопками ниже.">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={chartDays} margin={{ top: 12, right: 10, left: 0, bottom: 0 }}>
                <CartesianGrid vertical={false} stroke="#242834" strokeDasharray="3 6" />
                <XAxis
                  dataKey="op_date"
                  tickFormatter={formatPeriodAxisDay}
                  tick={{ fill: '#777e90', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  minTickGap={16}
                />
                <YAxis
                  tick={{ fill: '#777e90', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  width={60}
                />
                <Tooltip
                  cursor={{ fill: 'rgba(119, 230, 182, .08)' }}
                  contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12 }}
                  labelFormatter={(label) => formatDayLabel(String(label))}
                  formatter={(value, _name, item) => [
                    formatMoney(String(value)),
                    chartSeriesLabel(item.dataKey),
                  ]}
                />
                <ReferenceLine y={Number(summary.average_daily)} stroke="#ffca6a" strokeDasharray="5 5" />
                <Bar
                  dataKey="expenseValue"
                  name="Расход"
                  fill={EXPENSE_CHART}
                  radius={[5, 5, 2, 2]}
                  minPointSize={2}
                  onClick={handleBarClick}
                />
                <Bar
                  dataKey="incomeValue"
                  name="Доход"
                  fill={INCOME_CHART}
                  radius={[5, 5, 2, 2]}
                  minPointSize={2}
                  onClick={handleBarClick}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <div
            ref={dayStrip}
            className="rhythm-day-selectors"
            role="group"
            aria-label="Выбрать день для операций"
          >
            {chartDays.map((day) => {
              const available = isDateInPeriod(day.op_date, summary.period_start, summary.period_end)
              const selected = selectedDate === day.op_date
              return (
                <button
                  key={day.op_date}
                  type="button"
                  data-date={day.op_date}
                  className={selected ? 'is-selected' : ''}
                  disabled={!available}
                  aria-pressed={selected}
                  aria-label={`${formatDay(day.op_date)}: расход ${formatMoney(day.expense)}, доход ${formatMoney(day.income)}`}
                  onClick={() => openDate(day.op_date)}
                >
                  {formatShortDay(day.op_date)}
                </button>
              )
            })}
          </div>
        </>
      ) : (
        <div className="chart-empty">За выбранный период нет расходов и доходов для динамики.</div>
      )}
    </TKCard>
  )
}
