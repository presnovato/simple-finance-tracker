import { useState } from 'react'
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
import { TKButton, TKCard, TKIcon, TKIconButton, TKProgress } from 'tg-mini-app-uikit'

import { formatDay, formatMoney, formatShortDay } from '../../format'
import type { BudgetResponse, HistoryPreset } from '../../types'
import {
  budgetCategoryHistoryPreset,
  budgetDailySeries,
  budgetRemainingLabel,
  budgetStatusColor,
  formatDayLabel,
  outsideSelectedSpent,
  progressValue,
} from './overviewHelpers'

export function BudgetCard({
  budget,
  onConfigure,
  onSelectWeek,
  onOpenHistory,
}: {
  budget: BudgetResponse
  onConfigure: () => void
  onSelectWeek: (weekStart: string) => void
  onOpenHistory: (preset: HistoryPreset) => void
}) {
  const overall = budget.overall
  const categories = budget.categories || []
  const [categoriesOpen, setCategoriesOpen] = useState(false)
  const [selectedDate, setSelectedDate] = useState('')
  const hasCategories = categories.length > 0
  const previousWeekStart = budget.previous_week_start
  const nextWeekStart = budget.next_week_start
  const activeDate = budget.daily?.some((day) => day.date === selectedDate)
    ? selectedDate
    : budget.daily?.[0]?.date ?? ''
  const outsideSpent = outsideSelectedSpent(budget)
  const outsideValue =
    outsideSpent !== null && Number(outsideSpent) > 0 ? outsideSpent : null

  function toggleCategories() {
    if (hasCategories) setCategoriesOpen((value) => !value)
  }

  return (
    <TKCard className="overview-budget-card">
      <div className="budget-heading">
        <div>
          <h2>Недельный бюджет</h2>
          <span className="budget-week-label">
            {formatDay(budget.week_start)} — {formatDay(budget.week_end)}
          </span>
        </div>
        <div className="budget-heading-actions">
          {previousWeekStart && (
            <TKIconButton size="md" variant="surface" icon="chevronLeft" label="Предыдущая неделя" onClick={() => onSelectWeek(previousWeekStart)} />
          )}
          {nextWeekStart && (
            <TKIconButton size="md" variant="surface" icon="chevronRight" label="Следующая неделя" onClick={() => onSelectWeek(nextWeekStart)} />
          )}
          {budget.is_current && budget.configured && (
            <TKIconButton
              size="md"
              variant="surface"
              icon="edit"
              label="Настроить бюджет"
              onClick={onConfigure}
            />
          )}
        </div>
      </div>

      {!budget.configured ? (
        <div className="budget-empty">
          <p>Задай лимит на неделю. Лимиты по категориям можно добавить позже.</p>
          {budget.is_current && <TKButton variant="filled" onClick={onConfigure}>Настроить бюджет</TKButton>}
        </div>
      ) : (
        <>
          {overall ? (
            <div
              className={`budget-overall budget-status-${overall.status}${hasCategories ? ' budget-overall-clickable' : ''}`}
              role={hasCategories ? 'button' : undefined}
              tabIndex={hasCategories ? 0 : undefined}
              aria-expanded={hasCategories ? categoriesOpen : undefined}
              aria-controls={hasCategories ? 'budget-category-list' : undefined}
              onClick={hasCategories ? toggleCategories : undefined}
              onKeyDown={hasCategories ? (event) => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault()
                  toggleCategories()
                }
              } : undefined}
            >
              <div className="budget-value-row budget-overall-main">
                <span className="budget-overall-label">Остаток</span>
                <span className="budget-overall-value">
                  <strong>{formatMoney(overall.remaining)}</strong>
                  {hasCategories && (
                    <TKIcon
                      name="chevronDown"
                      size={18}
                      strokeWidth={2.2}
                      className={`disclosure-icon${categoriesOpen ? ' is-open' : ''}`}
                    />
                  )}
                </span>
              </div>
              <div className="budget-value-row budget-subvalue">
                <span>Потрачено</span>
                <strong>{formatMoney(overall.spent)} из {formatMoney(overall.limit)}</strong>
              </div>
              {outsideValue !== null && (
                <div className="budget-value-row budget-subvalue">
                  <span>Вне выбранных категорий</span>
                  <strong>{formatMoney(outsideValue)}</strong>
                </div>
              )}
              <TKProgress
                value={progressValue(overall.percent)}
                label={`Общий бюджет: ${overall.percent}%`}
                size="sm"
              />
              {outsideValue !== null && (
                <div className="budget-value-row budget-subvalue">
                  <span>Остаток и процент считаются по выбранным категориям</span>
                </div>
              )}
            </div>
          ) : (
            <div className="budget-category-only">
              <span>Общий лимит не задан</span>
              <strong>{formatMoney(budget.selected_spent || '0')}</strong>
              {outsideValue !== null && (
                <>
                  <span>Вне выбранных категорий</span>
                  <strong>{formatMoney(outsideValue)}</strong>
                </>
              )}
            </div>
          )}

          {categoriesOpen && (
            <div id="budget-category-list" className="budget-category-list">
              {categories.map((category) => (
                <div className="budget-category-row" key={category.category}>
                  <div className="budget-value-row">
                    <span>{category.category}</span>
                    <strong>
                      {category.limit
                        ? `${formatMoney(category.spent)} из ${formatMoney(category.limit)}`
                        : `${formatMoney(category.spent)} · без отдельного лимита`}
                    </strong>
                  </div>
                  {category.limit ? (
                    <>
                      <div className="budget-value-row budget-subvalue">
                        <span>{category.percent}%</span>
                        <strong>{budgetRemainingLabel(category.remaining)}</strong>
                      </div>
                      <TKProgress
                        value={progressValue(category.percent)}
                        label={`${category.category}: ${category.percent}%`}
                        size="sm"
                        style={{
                          ['--tk-accent' as string]: budgetStatusColor(category.status),
                          ['--tk-accent-grad' as string]: budgetStatusColor(category.status),
                        }}
                      />
                    </>
                  ) : (
                    <div className="budget-value-row budget-subvalue">
                      <span>Отдельный лимит не задан</span>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {budget.daily && (
            <section className="budget-daily" aria-labelledby="budget-daily-title">
              <div className="budget-daily-heading">
                <h3 id="budget-daily-title">План и расход по дням</h3>
                <div className="budget-daily-legend" aria-hidden="true">
                  <span><i className="budget-daily-dot budget-daily-dot--spent" />Факт</span>
                  <span><i className="budget-daily-dot budget-daily-dot--plan" />План</span>
                </div>
              </div>
              <div className="budget-daily-chart" role="group" aria-label="График накопленного расхода и плана по дням недели">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart
                    data={budgetDailySeries(budget.daily)}
                    margin={{ top: 12, right: 8, left: 0, bottom: 0 }}
                    accessibilityLayer
                  >
                    <CartesianGrid vertical={false} stroke="#242834" strokeDasharray="3 6" />
                    <XAxis dataKey="date" tickFormatter={formatShortDay} tick={{ fill: '#777e90', fontSize: 10 }} axisLine={false} tickLine={false} interval={0} />
                    <YAxis tickFormatter={(value) => `${value}`} tick={{ fill: '#777e90', fontSize: 9 }} axisLine={false} tickLine={false} width={40} />
                    <Tooltip
                      contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12, fontSize: 11 }}
                      labelFormatter={(label) => formatDayLabel(String(label))}
                      formatter={(value, name) => [formatMoney(String(value)), name === 'spentValue' ? 'Факт' : 'План']}
                    />
                    {activeDate && <ReferenceLine x={activeDate} stroke="#777e90" strokeDasharray="3 4" />}
                    <Line
                      type="monotone"
                      dataKey="spentValue"
                      name="Факт"
                      stroke="#77e6b6"
                      strokeWidth={2.5}
                      dot={{ r: 3, fill: '#77e6b6', strokeWidth: 0 }}
                      activeDot={{ r: 5 }}
                      isAnimationActive={false}
                      onClick={(entry: unknown) => {
                        const row = entry as { date?: string; payload?: { date?: string } }
                        const date = row.date ?? row.payload?.date
                        if (date) setSelectedDate(date)
                      }}
                    />
                    <Line
                      type="monotone"
                      dataKey="planValue"
                      name="План"
                      stroke="#ffca6a"
                      strokeWidth={2}
                      strokeDasharray="5 4"
                      dot={{ r: 2, fill: '#ffca6a', strokeWidth: 0 }}
                      isAnimationActive={false}
                      onClick={(entry: unknown) => {
                        const row = entry as { date?: string; payload?: { date?: string } }
                        const date = row.date ?? row.payload?.date
                        if (date) setSelectedDate(date)
                      }}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
              <div className="budget-daily-selectors" role="group" aria-label="Выбрать день для деталей расходов">
                {budget.daily.map((day) => {
                  const difference = Number(day.difference)
                  const label = `${formatDay(day.date)}: факт ${formatMoney(day.spent)}, план ${formatMoney(day.plan)}, ${difference > 0 ? 'выше' : difference < 0 ? 'ниже' : 'по плану'} на ${formatMoney(String(Math.abs(difference)))}`
                  return (
                    <button
                      type="button"
                      key={day.date}
                      className={day.date === activeDate ? 'is-selected' : ''}
                      aria-label={label}
                      aria-pressed={day.date === activeDate}
                      onClick={() => setSelectedDate(day.date)}
                    >
                      {formatShortDay(day.date)}
                    </button>
                  )
                })}
              </div>
              {(() => {
                const day = budget.daily.find((item) => item.date === activeDate) ?? budget.daily[0]
                if (!day) return null
                const difference = Number(day.difference)
                return (
                  <div className="budget-daily-detail" aria-live="polite">
                    <div className="budget-daily-detail-heading">
                      <strong>{formatDay(day.date)}</strong>
                      <span className={difference > 0 ? 'budget-daily-over' : difference < 0 ? 'budget-daily-under' : ''}>
                        {difference > 0 ? '+' : difference < 0 ? '−' : ''}{formatMoney(String(Math.abs(difference)))} {difference > 0 ? 'выше плана' : difference < 0 ? 'ниже плана' : 'по плану'}
                      </span>
                    </div>
                    <div className="budget-daily-values"><span>Факт {formatMoney(day.spent)}</span><span>План {formatMoney(day.plan)}</span></div>
                    <div className="budget-daily-categories">
                      {day.categories.length ? day.categories.map((item) => (
                        <button
                          type="button"
                          key={item.category ?? 'uncategorized'}
                          onClick={() => onOpenHistory(budgetCategoryHistoryPreset(day.date, item.category))}
                        >
                          <span>{item.category || 'Без категории'}</span>
                          <strong>{formatMoney(item.spent)}</strong>
                        </button>
                      )) : <span>Расходов выбранных категорий нет</span>}
                    </div>
                  </div>
                )
              })()}
            </section>
          )}
        </>
      )}
    </TKCard>
  )
}
