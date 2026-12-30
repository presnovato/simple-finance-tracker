import { AppIcon } from '../../components/AppIcon'
import { memo, useCallback, useMemo, useState } from 'react'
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
import { TKButton, TKCard, TKProgress } from 'tg-mini-app-uikit'

import { formatDay, formatMoney, formatShortDay } from '../../format'
import type { BudgetDailyPoint, BudgetResponse, HistoryPreset } from '../../types'
import {
  budgetDailySeries,
  budgetRemainingLabel,
  budgetStatusColor,
  formatDayLabel,
  outsideSelectedSpent,
  progressValue,
} from './overviewHelpers'

const weekday = new Intl.DateTimeFormat('ru-RU', { weekday: 'short' })

function formatWeekdayTick(date: string): string {
  return weekday.format(new Date(`${date}T12:00:00`))
}

const BudgetDailyChart = memo(function BudgetDailyChart({
  daily,
  activeDate,
  onSelectDate,
}: {
  daily: BudgetDailyPoint[]
  activeDate: string
  onSelectDate: (date: string) => void
}) {
  return (
    <div className="budget-daily-chart" role="group" aria-label="График накопленного расхода и плана по дням недели">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart
          data={daily}
          margin={{ top: 12, right: 0, left: 0, bottom: 0 }}
          onClick={({ activeLabel }) => {
            if (typeof activeLabel === 'string') onSelectDate(activeLabel)
          }}
          accessibilityLayer
        >
          <CartesianGrid vertical={false} stroke="#242834" strokeDasharray="3 6" />
          <XAxis dataKey="date" height={22} tickFormatter={formatWeekdayTick} tick={{ fill: '#777e90', fontSize: 10 }} axisLine={false} tickLine={false} interval={0} />
          <YAxis tickFormatter={(value) => `${value}`} tick={{ fill: '#777e90', fontSize: 9 }} axisLine={false} tickLine={false} width={40} />
          <Tooltip
            contentStyle={{ background: '#171a22', border: '1px solid #2d3240', borderRadius: 12, fontSize: 11 }}
            labelFormatter={(label) => formatDayLabel(String(label))}
            formatter={(value) => formatMoney(String(value))}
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
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
})

export const BudgetCard = memo(function BudgetCard({
  budget,
  onConfigure,
  onSelectWeek,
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
  const dailySeries = useMemo(() => budgetDailySeries(budget.daily ?? []), [budget.daily])
  const selectDate = useCallback((date: string) => setSelectedDate(date), [])
  const outsideSpent = outsideSelectedSpent(budget)
  const outsideValue =
    outsideSpent !== null && Number(outsideSpent) > 0 ? outsideSpent : null

  const categoryList = hasCategories && (
    <div id="budget-category-list" className="budget-category-list">
      {categories.map((category) => (
        <div className="budget-category-row" key={category.category}>
          <div className="budget-value-row">
            <span>{category.category}</span>
            <strong>
              {category.limit
                ? `${formatMoney(category.spent)} из ${formatMoney(category.limit)}`
                : formatMoney(category.spent)}
            </strong>
          </div>
          {category.limit && (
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
          )}
        </div>
      ))}
    </div>
  )

  function toggleCategories() {
    if (hasCategories) setCategoriesOpen((value) => !value)
  }

  return (
    <TKCard className="overview-budget-card">
      <div className="budget-heading">
        <div>
          <h2>Недельный бюджет</h2>
        </div>
        <div className="budget-heading-actions">
          {budget.is_current && budget.configured && (
            <button type="button" className="app-icon-button"
              aria-label="Настроить бюджет"
              onClick={onConfigure}
            ><AppIcon name="edit" /></button>
          )}
        </div>
      </div>

      {!budget.daily?.length && (previousWeekStart || nextWeekStart) && (
        <div className="budget-value-row">
          {previousWeekStart && <TKButton variant="plain" onClick={() => onSelectWeek(previousWeekStart)}>Предыдущая неделя</TKButton>}
          {nextWeekStart && <TKButton variant="plain" onClick={() => onSelectWeek(nextWeekStart)}>Следующая неделя</TKButton>}
        </div>
      )}
      {!budget.configured ? (
        <div className="budget-empty">
          <p>Задай лимит на неделю. Лимиты по категориям можно добавить позже.</p>
          {budget.is_current && <TKButton variant="filled" onClick={onConfigure}>Настроить бюджет</TKButton>}
        </div>
      ) : (
        <>
          {budget.daily && budget.daily.length > 0 && (
            <section
              className="budget-daily"
              aria-label={`Недельный бюджет ${formatDay(budget.week_start)} — ${formatDay(budget.week_end)}: план и расход по дням`}
            >
              <BudgetDailyChart
                daily={dailySeries}
                activeDate={activeDate}
                onSelectDate={selectDate}
              />
              <div className="budget-daily-selectors" role="group" aria-label="Выбрать день для деталей расходов">
                <button type="button" aria-label="Предыдущая неделя" disabled={!previousWeekStart}
                  onClick={() => previousWeekStart && onSelectWeek(previousWeekStart)}>
                  <AppIcon name="chevronLeft" size={18} />
                </button>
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
                <button type="button" aria-label="Следующая неделя" disabled={!nextWeekStart}
                  onClick={() => nextWeekStart && onSelectWeek(nextWeekStart)}>
                  <AppIcon name="chevronRight" size={18} />
                </button>
              </div>
            </section>
          )}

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
              <TKProgress
                value={progressValue(overall.percent)}
                label={`Общий бюджет: ${overall.percent}%`}
                size="sm"
                style={{
                  ['--tk-accent' as string]: budgetStatusColor(overall.status),
                  ['--tk-accent-grad' as string]: budgetStatusColor(overall.status),
                }}
              />
              <div className="budget-value-row budget-overall-main">
                <span className="budget-overall-label">Остаток</span>
                <span className="budget-overall-value">
                  <strong>{formatMoney(overall.remaining)} из {formatMoney(overall.limit)}</strong>
                  {hasCategories && (
                    <AppIcon
                      name="chevronDown"
                      size={18}
                      className={`disclosure-icon${categoriesOpen ? ' is-open' : ''}`}
                    />
                  )}
                </span>
              </div>
              <div className="budget-value-row budget-subvalue">
                <span>Потрачено</span>
                <strong>{formatMoney(overall.spent)}</strong>
              </div>
              {categoriesOpen && categoryList}
              {outsideValue !== null && (
                <div className="budget-value-row budget-subvalue">
                  <span>Вне выбранных категорий</span>
                  <strong>{formatMoney(outsideValue)}</strong>
                </div>
              )}
            </div>
          ) : (
            <div className="budget-category-only">
              <span>Общий лимит не задан</span>
              <strong>{formatMoney(budget.selected_spent || '0')}</strong>
              {categoryList}
              {outsideValue !== null && (
                <>
                  <span>Вне выбранных категорий</span>
                  <strong>{formatMoney(outsideValue)}</strong>
                </>
              )}
            </div>
          )}
        </>
      )}
    </TKCard>
  )
})
