import { useEffect, useRef, useState } from 'react'
import {
  TKButton,
  TKInput,
  TKNoticeBar,
  TKNativeField,
  TKSegmented,
  TKSheet,
  TKSpinner,
} from 'tg-mini-app-uikit'

import {
  getHelp,
  getReminder,
  listBackups,
  saveReminder,
  sendBackup,
  sendExport,
  submissionKey,
  type SubmissionKey,
} from '../api'
import type {
  BackupItem,
  HelpResponse,
  ServiceActionResponse,
} from '../types'

type Section = 'help' | 'reminder' | 'export' | 'backup'

const SECTIONS = [
  { value: 'help', label: 'Помощь' },
  { value: 'reminder', label: 'Напоминание' },
  { value: 'export', label: 'Выгрузка' },
  { value: 'backup', label: 'Копия' },
]

const PERIOD_OPTIONS = [
  { value: '1', label: '1 день' },
  { value: '7', label: '7 дней' },
  { value: '30', label: '30 дней' },
  { value: 'all', label: 'Все' },
]

const FORMAT_OPTIONS = [
  { value: 'csv', label: 'CSV' },
  { value: 'md', label: 'Markdown' },
]

function formatBackupDate(value: string): string {
  const [year, month, day] = value.split('-')
  return day && month && year ? `${day}.${month}.${year}` : value
}

export function ServiceSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [section, setSection] = useState<Section>('help')

  return (
    <TKSheet open={open} onClose={onClose} title="Сервис">
      {open && (
        <div className="service-sheet">
          <div className="service-nav" role="tablist" aria-label="Разделы сервиса">
            {SECTIONS.map((item) => (
              <button
                key={item.value}
                type="button"
                role="tab"
                aria-selected={section === item.value}
                className={section === item.value ? 'active' : ''}
                onClick={() => setSection(item.value as Section)}
              >
                {item.label}
              </button>
            ))}
          </div>
          {section === 'help' && <HelpSection />}
          {section === 'reminder' && <ReminderSection />}
          {section === 'export' && <ExportSection />}
          {section === 'backup' && <BackupSection />}
        </div>
      )}
    </TKSheet>
  )
}

function HelpSection() {
  const [data, setData] = useState<HelpResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = () => {
    setLoading(true)
    setError('')
    getHelp()
      .then(setData)
      .catch((reason) => setError((reason as Error).message))
      .finally(() => setLoading(false))
  }

  useEffect(() => { load() }, [])

  if (loading) return <div className="service-loading"><TKSpinner label="Загружаю справку" /></div>
  if (error) {
    return (
      <div className="service-form">
        <TKNoticeBar tone="red">{error}</TKNoticeBar>
        <TKButton full variant="tonal" onClick={load}>Повторить</TKButton>
      </div>
    )
  }
  if (!data) return null
  return (
    <div className="service-form">
      <p className="service-help-text">{data.text}</p>
      <div className="service-commands">
        <h3>Команды в чате с ботом</h3>
        {data.commands.map((command) => (
          <p key={command.name}>
            <code>/{command.name}</code> — {command.description}
          </p>
        ))}
      </div>
    </div>
  )
}

function ReminderSection() {
  const [time, setTime] = useState('')
  const [saved, setSaved] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true)
    getReminder()
      .then((data) => {
        if (!active) return
        setTime(data.time)
        setSaved(data.time)
      })
      .catch((reason) => active && setError((reason as Error).message))
      .finally(() => active && setLoading(false))
    return () => { active = false }
  }, [])

  async function submit() {
    const value = time.trim()
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(value)) {
      setError('Укажи время в формате ЧЧ:ММ, например 21:30.')
      return
    }
    setBusy(true)
    setError('')
    try {
      const data = await saveReminder(value)
      setTime(data.time)
      setSaved(data.time)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (loading) return <div className="service-loading"><TKSpinner label="Загружаю напоминание" /></div>

  return (
    <div className="service-form">
      <p className="sheet-hint">
        Вечерний пинг приходит раз в день в это время. Повторной рассылки нет.
      </p>
      <TKInput
        label="Время напоминания"
        placeholder="21:30"
        value={time}
        onChange={(value) => setTime(value)}
        hint={saved ? `Сохранено: ${saved}` : undefined}
      />
      {error && <TKNoticeBar tone="red">{error}</TKNoticeBar>}
      {saved && !error && <TKNoticeBar tone="green">⏰ Напоминание сохранено: {saved}</TKNoticeBar>}
      <TKButton full variant="filled" loading={busy} onClick={() => void submit()}>
        Сохранить время
      </TKButton>
    </div>
  )
}

function ExportSection() {
  const [period, setPeriod] = useState('30')
  const [format, setFormat] = useState('csv')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<ServiceActionResponse | null>(null)
  const submission = useRef<SubmissionKey | null>(null)

  async function submit() {
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const request = submissionKey(submission.current, { period, format })
      submission.current = request
      const response = await sendExport(period, format, request.key)
      submission.current = null
      setResult(response)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const sent = result?.status === 'sent'

  return (
    <div className="service-form">
      <p className="sheet-hint">
        Файл придёт в чат с ботом. Выгрузку видит только владелец.
      </p>
      <TKSegmented
        full
        ariaLabel="Период выгрузки"
        options={PERIOD_OPTIONS}
        value={period}
        onChange={(value) => {
          setPeriod(value)
          submission.current = null
          setResult(null)
        }}
      />
      <TKSegmented
        full
        ariaLabel="Формат выгрузки"
        options={FORMAT_OPTIONS}
        value={format}
        onChange={(value) => {
          setFormat(value)
          submission.current = null
          setResult(null)
        }}
      />
      {error && <TKNoticeBar tone="red">{error}</TKNoticeBar>}
      {result && (
        <TKNoticeBar tone={sent ? 'green' : 'red'}>
          {result.message || result.error || 'Не удалось отправить файл.'}
        </TKNoticeBar>
      )}
      <TKButton full variant="filled" loading={busy} onClick={() => void submit()}>
        Отправить в чат
      </TKButton>
    </div>
  )
}

function BackupSection() {
  const [items, setItems] = useState<BackupItem[]>([])
  const [today, setToday] = useState('')
  const [date, setDate] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<ServiceActionResponse | null>(null)
  const submission = useRef<SubmissionKey | null>(null)

  const load = () => {
    setLoading(true)
    setError('')
    listBackups()
      .then((data) => {
        setItems(data.items)
        setToday(data.today)
        setDate((current) => current || data.items[0]?.date || data.today)
      })
      .catch((reason) => setError((reason as Error).message))
      .finally(() => setLoading(false))
  }

  useEffect(() => { load() }, [])

  function pick(item: BackupItem) {
    setDate(item.date)
    submission.current = null
    setResult(null)
  }

  async function requestCopy(payload: { date?: string; now?: boolean }) {
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const request = submissionKey(submission.current, payload)
      submission.current = request
      const response = await sendBackup(payload, request.key)
      if (response.status === 'sent' || response.status === 'failed') {
        submission.current = null
      }
      setResult(response)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (loading) return <div className="service-loading"><TKSpinner label="Загружаю копии" /></div>

  const sent = result?.status === 'sent'

  return (
    <div className="service-form">
      <p className="sheet-hint">
        Копия отправляется в чат с ботом. Если за дату копии нет, бот пришлёт ближайшую или объяснит отсутствие.
      </p>
      {error && <TKNoticeBar tone="red">{error}</TKNoticeBar>}
      {items.length > 0 && (
        <div className="backup-list">
          <h3>Сохранённые копии</h3>
          {items.map((item) => (
            <button
              key={item.date}
              type="button"
              className={date === item.date ? 'backup-item active' : 'backup-item'}
              aria-pressed={date === item.date}
              onClick={() => pick(item)}
            >
              <strong>{formatBackupDate(item.date)}</strong>
              <span>{item.size_label} · {item.operations_count} операций</span>
            </button>
          ))}
        </div>
      )}
      {items.length === 0 && (
        <p className="sheet-hint">Сохранённых копий пока нет. Можно создать свежую.</p>
      )}
      <TKNativeField
        type="date"
        label="Копия за дату"
        value={date || today}
        max={today || undefined}
        onChange={(value) => {
          setDate(value)
          submission.current = null
          setResult(null)
        }}
      />
      {result && (
        <TKNoticeBar tone={sent ? 'green' : 'red'}>
          {result.message || result.error || 'Не удалось получить копию.'}
        </TKNoticeBar>
      )}
      <TKButton
        full
        variant="filled"
        loading={busy}
        onClick={() => void requestCopy({ date: date || today })}
      >
        Отправить копию за дату
      </TKButton>
      <TKButton
        full
        variant="tonal"
        loading={busy}
        onClick={() => void requestCopy({ now: true })}
      >
        Создать свежую копию
      </TKButton>
    </div>
  )
}
