import { Toast } from './Toast'
import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import {
  TKButton,
  TKInput,
  TKNoticeBar,
  TKNativeField,
  TKSegmented,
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
import './ServiceHelp.css'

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

function renderInline(text: string) {
  return text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|_[^_]+_|\/[a-z][a-z0-9_]*)/gi).map((token, i, parts) => {
    if (i % 2 === 0) return token
    if (token.startsWith('/')) {
      return /[\w:/<]$/.test(parts[i - 1]) ? token : <code key={i}>{token}</code>
    }
    if (token.startsWith('`')) return <code key={i}>{token.slice(1, -1)}</code>
    if (token.startsWith('**')) return <strong key={i}>{token.slice(2, -2)}</strong>
    return <em key={i}>{token.slice(1, -1)}</em>
  })
}

function helpBlock(block: string, key: number) {
  const lines = block.split('\n')
  if (lines.every(line => line.startsWith('/'))) {
    return <ul key={key} className="service-help__command-list">
      {lines.map((line, i) => <li key={i}>{renderInline(line)}</li>)}
    </ul>
  }
  const ordered = /^\d+[.)]\s+/
  const marker = ordered.test(block) ? ordered : /^[-*•]\s+/
  if (lines.every(line => marker.test(line))) {
    const List = marker === ordered ? 'ol' : 'ul'
    return <List key={key} className="service-help__list">
      {lines.map((line, i) => <li key={i}>{renderInline(line.replace(marker, ''))}</li>)}
    </List>
  }
  if (block.startsWith('> ')) return <blockquote key={key}>{renderInline(block.replace(/^> /gm, ''))}</blockquote>
  return <p key={key}>{renderInline(block)}</p>
}

export function ServiceHelp({ text, commands }: Pick<HelpResponse, 'text' | 'commands'>) {
  // Bot help uses emoji headings and blank lines between paragraphs.
  const heading = /^(?:#{1,6}\s+|\p{Extended_Pictographic})/u
  const sections = text.trim().replace(/\r\n?/g, '\n').split(/\n+(?=#{1,6}\s+|\p{Extended_Pictographic})/u)
  return (
    <article className="service-help">
      {sections.map((section, index) => {
        const [title, ...rest] = section.split('\n')
        const hasTitle = heading.test(title)
        const content = hasTitle ? rest.join('\n').trim() : section
        return (
          <section key={index} className="service-help__section">
            {hasTitle && <h2>{renderInline(title.replace(/^#+\s+/, ''))}</h2>}
            {content && content.split(/\n{2,}/).map(helpBlock)}
          </section>
        )
      })}
      <section
        className="service-help__section service-help__section--commands"
        aria-labelledby="service-commands-heading"
      >
        <h2 id="service-commands-heading">Команды в чате с ботом</h2>
        <ul className="service-help__command-list">
          {commands.map((command) => (
            <li key={command.name}>
              <code>/{command.name}</code> — {renderInline(command.description)}
            </li>
          ))}
        </ul>
      </section>
    </article>
  )
}

export function ServicePage() {
  const [section, setSection] = useState<Section>('help')
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([])

  const select = (index: number) => {
    const item = SECTIONS[index]
    if (!item) return
    setSection(item.value as Section)
    tabRefs.current[index]?.focus()
  }

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const last = SECTIONS.length - 1
    let next: number | null = null
    if (event.key === 'ArrowRight') next = index === last ? 0 : index + 1
    else if (event.key === 'ArrowLeft') next = index === 0 ? last : index - 1
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = last
    if (next === null) return
    event.preventDefault()
    select(next)
  }

  return (
    <div className="page service-page">
      <header className="page-heading">
        <div>
          <h1>Сервис</h1>
        </div>
      </header>
      <div className="service-sheet">
        <div className="service-nav" role="tablist" aria-label="Разделы сервиса">
          {SECTIONS.map((item, index) => (
            <button
              key={item.value}
              ref={(node) => { tabRefs.current[index] = node }}
              type="button"
              role="tab"
              id={`service-tab-${item.value}`}
              aria-selected={section === item.value}
              aria-controls="service-tabpanel"
              tabIndex={section === item.value ? 0 : -1}
              className={section === item.value ? 'active' : ''}
              onClick={() => setSection(item.value as Section)}
              onKeyDown={(event) => onKeyDown(event, index)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div
          id="service-tabpanel"
          role="tabpanel"
          aria-labelledby={`service-tab-${section}`}
          tabIndex={0}
        >
          {section === 'help' && <HelpSection />}
          {section === 'reminder' && <ReminderSection />}
          {section === 'export' && <ExportSection />}
          {section === 'backup' && <BackupSection />}
        </div>
      </div>
    </div>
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
        <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>
        <TKButton full variant="tonal" onClick={load}>Повторить</TKButton>
      </div>
    )
  }
  if (!data) return null
  return (
    <div className="service-form">
      <ServiceHelp text={data.text} commands={data.commands} />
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
        onChange={(value) => { setTime(value); setSaved('') }}
      />
      {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
      {saved && !error && <Toast><TKNoticeBar className="notification-toast" role="status" aria-live="polite" tone="green">⏰ Напоминание сохранено: {saved}</TKNoticeBar></Toast>}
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
      {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
      {result && (
        <Toast><TKNoticeBar className="notification-toast" role={sent ? 'status' : 'alert'} aria-live={sent ? 'polite' : 'assertive'} tone={sent ? 'green' : 'red'}>
          {result.message || result.error || 'Не удалось отправить файл.'}
        </TKNoticeBar></Toast>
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
      submission.current = null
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
      {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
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
        <Toast><TKNoticeBar className="notification-toast" role={sent ? 'status' : 'alert'} aria-live={sent ? 'polite' : 'assertive'} tone={sent ? 'green' : 'red'}>
          {result.message || result.error || 'Не удалось получить копию.'}
        </TKNoticeBar></Toast>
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
