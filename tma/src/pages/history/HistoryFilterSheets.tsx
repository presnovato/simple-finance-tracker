import { useState } from 'react'
import { TKButton, TKChip, TKNoticeBar, TKSegmented, TKSheet } from 'tg-mini-app-uikit'

import { AppIcon } from '../../components/AppIcon'
import { DateField } from '../../components/DateField'
import { Toast } from '../../components/Toast'
import { todayMonth } from '../../format'
import type { OperationType } from '../../types'

const months = ['Янв', 'Фев', 'Мар', 'Апр', 'Май', 'Июн', 'Июл', 'Авг', 'Сен', 'Окт', 'Ноя', 'Дек']

export function shortMonth(month: string) {
  return months[Number(month.slice(5)) - 1] + ' ' + month.slice(0, 4)
}

export function monthEnd(month: string) {
  const [year, number] = month.split('-').map(Number)
  return month + '-' + new Date(year, number, 0).getDate()
}

export function HistoryPeriod({ from, to, onApply, onClose }: {
  from: string
  to: string
  onApply: (from: string, to: string) => void
  onClose: () => void
}) {
  const [year, setYear] = useState(Number((from || to || todayMonth()).slice(0, 4)))
  const [start, setStart] = useState(from)
  const [end, setEnd] = useState(to)
  const [custom, setCustom] = useState(false)
  const [error, setError] = useState(false)
  return (
    <TKSheet open onClose={onClose} title="Период">
      <div className="history-period-form">
        <div className="history-year">
          <button aria-label="Предыдущий год" onClick={() => setYear(year - 1)}><AppIcon name="chevronLeft" /></button>
          <strong>{year}</strong>
          <button aria-label="Следующий год" onClick={() => setYear(year + 1)}><AppIcon name="chevronRight" /></button>
        </div>
        <div className="history-months">
          {months.map((label, index) => {
            const month = year + '-' + String(index + 1).padStart(2, '0')
            return <button key={month} aria-pressed={from === month + '-01' && to === monthEnd(month)}
              onClick={() => onApply(month + '-01', monthEnd(month))}>{label}</button>
          })}
        </div>
        <TKButton full variant="tonal" onClick={() => onApply('', '')}>Всё время</TKButton>
        {custom ? <>
          <div className="history-period-fields">
            <DateField label="От" value={start} onChange={setStart} />
            <DateField label="До" value={end} onChange={setEnd} />
          </div>
          {error && <Toast><TKNoticeBar tone="red" role="alert">Начало периода не может быть позже конца.</TKNoticeBar></Toast>}
          <TKButton full onClick={() => {
            if (start && end && start > end) setError(true)
            else onApply(start, end)
          }}>Применить период</TKButton>
        </> : <TKButton full variant="plain" onClick={() => setCustom(true)}>Другой период</TKButton>}
      </div>
    </TKSheet>
  )
}

export function HistoryFilters({ open, onClose, type, setType, needsReview, onToggleReview, deleted, onToggleDeleted, onClear }: {
  open: boolean
  onClose: () => void
  type: OperationType | ''
  setType: (type: OperationType | '') => void
  needsReview: boolean
  onToggleReview: () => void
  deleted: boolean
  onToggleDeleted: () => void
  onClear: () => void
}) {
  return (
    <TKSheet open={open} onClose={onClose} title="Фильтры">
      <div className="history-filter-sheet">
        <TKSegmented full ariaLabel="Тип операции" value={type} onChange={value => setType(value as OperationType | '')}
          options={[
            { value: '', label: 'Все' }, { value: 'расход', label: 'Расход' },
            { value: 'доход', label: 'Доход' }, { value: 'перевод', label: 'Перевод' },
          ]} />
        <div className="history-category-options">
          <TKChip selected={needsReview} onClick={onToggleReview}>На проверке</TKChip>
          <TKChip selected={deleted} onClick={onToggleDeleted}>Удалённые</TKChip>
        </div>
        <TKButton full variant="plain" onClick={() => { onClear(); onClose() }}>Сбросить фильтры</TKButton>
      </div>
    </TKSheet>
  )
}
