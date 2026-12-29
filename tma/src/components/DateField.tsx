import { AppIcon } from './AppIcon'
import './DateField.css'

export function formatFullDate(value: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return ''
  const [year, month, day] = value.split('-')
  const date = new Date(`${value}T00:00:00Z`)
  if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== value) return ''
  return `${day}.${month}.${year}`
}

export function DateField({
  label,
  value,
  max,
  onChange,
}: {
  label: string
  max?: string
  value: string
  onChange: (value: string) => void
}) {
  return (
    <label className="date-field">
      <span>{label}</span>
      <span className="date-field-control">
        <span className="date-field-value">{formatFullDate(value) || 'ДД.ММ.ГГГГ'}</span>
        <span className="date-field-icon" aria-hidden="true"><AppIcon name="calendarDays" /></span>
        <input
          aria-label={label}
          type="date"
          lang="ru-RU"
          onClick={({ currentTarget }) => {
            try { currentTarget.showPicker?.() } catch { /* Embedded browsers may only allow the native picker. */ }
          }}
          max={max}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      </span>
    </label>
  )
}
