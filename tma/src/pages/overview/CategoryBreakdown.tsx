import { AppIcon } from '../../components/AppIcon'
import { useState } from 'react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { TKCard, TKProgress, TKSegmented } from 'tg-mini-app-uikit'

import { formatMoney } from '../../format'
import type { HistoryPreset, Summary } from '../../types'
import { categoryHistoryPreset } from './overviewHelpers'

const COLORS = ['#77e6b6', '#9f8cff', '#ffca6a', '#ff7f8e', '#68b8ff', '#c7e36d']

export function CategoryBreakdown({
  summary,
  open,
  onToggle,
  onOpenHistory,

  selectedCategory,
}: {
  summary: Summary
  open: boolean
  onToggle: () => void
  onOpenHistory: (preset: HistoryPreset) => void
  selectedCategory: string | null
}) {
  const [period, setPeriod] = useState('all')
  const range = summary.category_windows?.[period]
  const categories = range?.categories ?? summary.categories
  const total = Number(range?.total ?? summary.expense)
  const chartCategories = categories
    .filter((category) => Number(category.total) > 0)
    .map((category) => ({ ...category, amount: Number(category.total) }))

  return (
    <TKCard className="category-breakdown-card">
      <button
        type="button"
        className="category-disclosure-trigger"
        aria-controls="category-breakdown-list"
        aria-expanded={open}
        onClick={onToggle}
      >
        <span className="category-disclosure-copy">
          <span className="category-disclosure-title">Расходы по категориям</span>
        </span>
        <span className="category-disclosure-summary">
          <AppIcon
            name="chevronDown"
            size={20}
            className={`disclosure-icon${open ? ' is-open' : ''}`}
          />
        </span>
      </button>

      <div className="category-breakdown-content">
        {summary.category_windows && <TKSegmented
          full
          ariaLabel="Период расходов"
          options={[
            { value: '7', label: '7 дн' },
            { value: '30', label: '30 дн' },
            { value: 'all', label: 'Весь период' },
          ]}
          value={period}
          onChange={setPeriod}
        />}
        {!categories.length && <p className="category-breakdown-empty">За этот период расходов нет.</p>}
        {chartCategories.length > 0 && (
          <div className="category-pie" role="img" aria-label={`Расходы по категориям: ${formatMoney(String(total))}`}>
            <div className="category-pie-center" aria-hidden="true">
              <strong>{formatMoney(String(total))}</strong>
            </div>
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={chartCategories}
                  dataKey="amount"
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
                    <Cell key={category.category} fill={COLORS[index % COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip
                  contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12 }}
                  formatter={(value, name) => [formatMoney(String(value)), String(name)]}
                />
              </PieChart>
            </ResponsiveContainer>
          </div>
        )}

        {open && (
          <div id="category-breakdown-list" className="category-breakdown-list">
            {categories.map((category, index) => {
              const percent = total ? Number(category.total) / total * 100 : 0
              const color = COLORS[index % COLORS.length]
              const selected = selectedCategory === category.category
              return (
                <button
                  key={category.category}
                  type="button"
                  className={`category-breakdown-row${selected ? ' is-selected' : ''}`}
                  aria-current={selected ? 'true' : undefined}
                  onClick={() => onOpenHistory({
                    ...categoryHistoryPreset(category.category, range?.start ?? summary.period_start, range?.end ?? summary.period_end),
                    since_anchor: !range && summary.period_mode === 'anchor',
                  })}
                >
                  <span className="category-breakdown-values">
                    <span className="category-breakdown-label">
                      <i className="category-breakdown-swatch" style={{ background: color }} aria-hidden="true" />
                      <b>{category.category}</b>
                    </span>
                    <strong>{formatMoney(category.total)}</strong>
                  </span>
                  <TKProgress
                    value={Math.max(percent, 2)}
                    label={`${category.category}: ${Math.round(percent)}%`}
                    size="sm"
                    style={{
                      ['--tk-accent' as string]: color,
                      ['--tk-accent-grad' as string]: color,
                    }}
                  />
                </button>
              )
            })}
          </div>
        )}
      </div>
    </TKCard>
  )
}
