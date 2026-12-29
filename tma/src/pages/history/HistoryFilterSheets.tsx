import { Toast } from '../../components/Toast'
import {
  TKButton,
  TKChip,
  TKNoticeBar,
  TKNativeField,
  TKSheet,
} from 'tg-mini-app-uikit'

import { formatDay } from '../../format'
import type { Categories, OperationType } from '../../types'

export function HistoryFilterSheets({
  filterOpen,
  showDeleted,
  onToggleDeleted,
  periodOpen,
  category,
  categoryNull,
  type,
  date,
  needsReview,
  categoryChips,
  periodLabel,
  periodDraft,
  periodError,
  activeFilterCount,
  onCloseFilter,
  onClosePeriod,
  onCategory,
  onToggleCategoryNull,
  onDate,
  onToggleNeedsReview,
  onOpenPeriod,
  onPeriodDraft,
  onApplyPeriod,
  onClearPeriod,
  onClearFilters,
}: {
  filterOpen: boolean
  showDeleted: boolean
  onToggleDeleted: () => void
  periodOpen: boolean
  category: string
  categoryNull: boolean
  type: OperationType | ''
  date: string
  needsReview: boolean
  categoryChips: Array<{ value: string; type: 'расход' | 'доход'; label: string }>
  periodLabel: string
  periodDraft: { from: string; to: string }
  periodError: string
  activeFilterCount: number
  onCloseFilter: () => void
  onClosePeriod: () => void
  onCategory: (value: string, type: 'расход' | 'доход') => void
  onToggleCategoryNull: () => void
  onDate: (value: string) => void
  onToggleNeedsReview: () => void
  onOpenPeriod: () => void
  onPeriodDraft: (draft: { from: string; to: string }) => void
  onApplyPeriod: () => void
  onClearPeriod: () => void
  onClearFilters: () => void
}) {
  return (
    <>
      <TKSheet
        open={filterOpen}
        onClose={onCloseFilter}
        title="Фильтры истории"
      >
        <div className="history-filter-sheet">
          <section className="history-filter-section">
            <div className="history-filter-section-heading">
              <strong>Период</strong>
              {(periodLabel || date) && <span>{periodLabel || `День ${formatDay(date)}`}</span>}
            </div>
            <TKButton
              full
              variant="tonal"
              onClick={() => {
                onCloseFilter()
                onOpenPeriod()
              }}
            >
              {periodLabel ? `Изменить: ${periodLabel}` : 'Выбрать период'}
            </TKButton>
            {date && (
              <TKChip selected removable onClick={() => onDate('')} onRemove={() => onDate('')}>
                День · {formatDay(date)}
              </TKChip>
            )}
          </section>

          <section className="history-filter-section">
            <div className="history-filter-section-heading">
              <strong>Категория</strong>
              {(needsReview || categoryNull || category) && <span>{[needsReview ? 'На проверке' : null, categoryNull ? 'Без категории' : null, categoryChips.find((chip) => chip.value === category && chip.type === type)?.label || category || null].filter(Boolean).join(' · ')}</span>}
            </div>
            <div className="history-category-options">
              <TKChip selected={needsReview} onClick={onToggleNeedsReview}>
                На проверке
              </TKChip>
              <TKChip selected={categoryNull} onClick={onToggleCategoryNull}>
                Без категории
              </TKChip>
              {categoryChips.map((chip) => (
                <TKChip
                  key={`${chip.type}:${chip.value}`}
                  selected={category === chip.value && type === chip.type}
                  onClick={() => onCategory(category === chip.value && type === chip.type ? '' : chip.value, chip.type)}
                >
                  {chip.label}
                </TKChip>
              ))}
            </div>
          </section>

          <div className="history-category-options">
            <TKChip selected={showDeleted} onClick={onToggleDeleted}>Удалённые</TKChip>
          </div>

          {activeFilterCount > 0 && (
            <TKButton
              full
              variant="plain"
              onClick={() => {
                onClearFilters()
                onCloseFilter()
              }}
            >
              Сбросить фильтры
            </TKButton>
          )}
        </div>
      </TKSheet>

      <TKSheet
        open={periodOpen}
        onClose={onClosePeriod}
        title="Период истории"
      >
        <div className="history-period-form">
          <div className="history-period-fields">
            <TKNativeField
              type="date"
              label="От"
              value={periodDraft.from}
              onChange={(value) => onPeriodDraft({ ...periodDraft, from: value })}
            />
            <TKNativeField
              type="date"
              label="До"
              value={periodDraft.to}
              onChange={(value) => onPeriodDraft({ ...periodDraft, to: value })}
            />
          </div>
          {periodError && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{periodError}</TKNoticeBar></Toast>}
          <TKButton full variant="filled" onClick={onApplyPeriod}>Применить период</TKButton>
          {(periodDraft.from || periodDraft.to) && (
            <TKButton full variant="plain" onClick={onClearPeriod}>Очистить период</TKButton>
          )}
        </div>
      </TKSheet>
    </>
  )
}
