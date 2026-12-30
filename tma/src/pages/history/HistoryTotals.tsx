import { memo, useMemo } from 'react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { TKProgress } from 'tg-mini-app-uikit'

import { AppIcon } from '../../components/AppIcon'
import { formatMoney, formatRubles } from '../../format'
import type { HistoryFlow, HistorySlice } from '../../types'
import { MetricTile } from '../overview/MetricTile'

const COLORS = ['#77e6b6', '#9f8cff', '#ffca6a', '#ff7f8e', '#68b8ff', '#c7e36d']

export const HistoryTotals = memo(function HistoryTotals({ data, flow, onFlow, onCategory }: {
  data: HistorySlice[] | undefined
  flow: HistoryFlow | null
  onFlow: (flow: HistoryFlow | null) => void
  onCategory: (row: HistorySlice) => void
}) {
  const { sums, chartCategories } = useMemo(() => {
    const totals = { expense: 0, income: 0 }
    for (const row of data ?? []) totals[row.flow] += row.cents
    const categories = (data ?? []).filter(row => row.flow === flow && row.cents > 0)
      .map(row => ({
        ...row,
        category: row.type === 'перевод' ? 'Переводы' : row.category || 'Без категории',
        row,
      }))
    return { sums: totals, chartCategories: categories }
  }, [data, flow])
  const total = flow ? sums[flow] : 0
  const title = flow === 'expense' ? 'Расходы' : 'Доходы'
  return (
    <>
      <div className="history-totals">
        {(['expense', 'income'] as const).map(key => (
          <button key={key} aria-expanded={flow === key}
            onClick={() => onFlow(flow === key ? null : key)}>
            <MetricTile className={`metric-${key}`} label={key === 'expense' ? 'Расходы' : 'Доходы'}
              value={formatRubles(data ? sums[key] / 100 : null)} />
          </button>
        ))}
      </div>
      {flow && data && (total ? (
        <section className="category-breakdown-content">
          <div className="category-pie" role="img" aria-label={`${title} по категориям: ${formatMoney(total / 100)}`}>
            <div className="category-pie-center" aria-hidden="true">
              <strong>{formatRubles(total / 100)}</strong>
            </div>
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={chartCategories}
                  dataKey="cents"
                  nameKey="category"
                  cx="50%"
                  cy="50%"
                  innerRadius="54%"
                  outerRadius="80%"
                  paddingAngle={2}
                  stroke="none"
                  isAnimationActive={false}
                >
                  {chartCategories.map((category, index) => (
                    <Cell key={category.type + category.category} fill={COLORS[index % COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip
                  isAnimationActive={false}
                  contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12 }}
                  formatter={(value, name) => [formatMoney(Number(value) / 100), String(name)]}
                />
              </PieChart>
            </ResponsiveContainer>
          </div>
          <details className="history-legend" key={flow}>
            <summary aria-label={`По категориям · ${chartCategories.length}`}>
              <AppIcon name="chevronDown" size={18} />
            </summary>
            <div className="category-breakdown-list">
              {chartCategories.map(({ category, cents, row }, index) => {
                const color = COLORS[index % COLORS.length]
                const percent = cents / total * 100
                return (
                  <button key={row.type + category} className="category-breakdown-row" onClick={() => onCategory(row)}>
                    <span className="category-breakdown-values">
                      <span className="category-breakdown-label">
                        <i className="category-breakdown-swatch" style={{ background: color }} aria-hidden="true" />
                        <b>{category}</b>
                      </span>
                      <strong>{formatMoney(cents / 100)}</strong>
                    </span>
                    <TKProgress value={percent} label={`${category}: ${Math.round(percent)}%`} size="sm"
                      style={{ ['--tk-accent' as string]: color, ['--tk-accent-grad' as string]: color }} />
                  </button>
                )
              })}
            </div>
          </details>
        </section>
      ) : <p className="history-no-flow">{flow === 'expense' ? 'Нет расходов' : 'Нет доходов'}</p>)}
    </>
  )
})
