import { useImperativeHandle, useRef, type Ref } from 'react'
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  useActiveTooltipLabel,
} from 'recharts'
import { TKCard } from 'tg-mini-app-uikit'

import { chartSeriesLabel } from '../../chart'
import { formatMoney, formatPeriodAxisDay } from '../../format'
import type { HistoryPreset, Summary } from '../../types'
import {
  dayHistoryPreset,
  formatDayLabel,
  isDateInPeriod,
} from './overviewHelpers'

const EXPENSE_CHART = '#77e6b6'
const INCOME_CHART = '#68b8ff'

function ActiveDay({ target }: { target: Ref<string> }) {
  const label = useActiveTooltipLabel()
  useImperativeHandle(target, () => typeof label === 'string' ? label : '', [label])
  return null
}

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
  const activeDay = useRef<string>(null)

  const openDate = (opDate: string) => {
    if (!isDateInPeriod(opDate, summary.period_start, summary.period_end)) return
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
        <div
          className="bar-chart"
          role="group"
          aria-label="Динамика расходов и доходов по дням. Нажми на столбец или выбери день стрелками и нажми Enter."
          onKeyDown={(event) => {
            if (event.key === 'Enter' && activeDay.current) openDate(activeDay.current)
          }}
        >
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart accessibilityLayer data={chartDays} margin={{ top: 12, right: 10, left: 0, bottom: 0 }}>
              <ActiveDay target={activeDay} />
              {selectedDate && <ReferenceLine x={selectedDate} stroke="#777e90" strokeDasharray="3 4" />}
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
      ) : (
        <div className="chart-empty">За выбранный период нет расходов и доходов для динамики.</div>
      )}
    </TKCard>
  )
}
