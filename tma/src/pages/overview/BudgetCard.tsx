import { useState } from 'react'
import { TKButton, TKCard, TKIcon, TKIconButton, TKProgress } from 'tg-mini-app-uikit'

import { formatDay, formatMoney } from '../../format'
import type { BudgetResponse, HistoryPreset } from '../../types'
import {
  budgetRemainingLabel,
  budgetStatusColor,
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
  const [openDay, setOpenDay] = useState('')
  const hasCategories = categories.length > 0
  const previousWeekStart = budget.previous_week_start
  const nextWeekStart = budget.next_week_start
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
              <h3 id="budget-daily-title">Расход по дням</h3>
              <p>Накопленный расход и план к концу дня</p>
              <div className="budget-daily-list">
                {budget.daily.map((day) => {
                  const isOpen = openDay === day.date
                  const difference = Number(day.difference)
                  return (
                    <div className="budget-daily-item" key={day.date}>
                      <button
                        type="button"
                        className="budget-daily-summary"
                        aria-expanded={isOpen}
                        onClick={() => setOpenDay(isOpen ? '' : day.date)}
                      >
                        <span className="budget-daily-date">{formatDay(day.date)}</span>
                        <span className="budget-daily-values">
                          <strong>{formatMoney(day.spent)}</strong>
                          <span>из {formatMoney(day.plan)}</span>
                          <span className={difference > 0 ? 'budget-daily-over' : 'budget-daily-under'}>
                            {difference > 0 ? '+' : difference < 0 ? '−' : ''}{formatMoney(String(Math.abs(difference)))} {difference > 0 ? 'выше' : difference < 0 ? 'ниже' : 'по плану'}
                          </span>
                        </span>
                      </button>
                      {isOpen && (
                        <div className="budget-daily-categories">
                          {day.categories.length ? day.categories.map((item) => (
                            <button
                              type="button"
                              key={item.category ?? 'uncategorized'}
                              onClick={() => onOpenHistory({
                                date: day.date,
                                ...(item.category ? { category: item.category } : { category_null: true }),
                                type: 'расход',
                              })}
                            >
                              <span>{item.category || 'Без категории'}</span>
                              <strong>{formatMoney(item.spent)}</strong>
                            </button>
                          )) : <span>Расходов выбранных категорий нет</span>}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            </section>
          )}
        </>
      )}
    </TKCard>
  )
}
