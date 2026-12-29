import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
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

type HelpBlock =
  | { type: 'heading'; level: number; text: string }
  | { type: 'paragraph'; text: string }
  | { type: 'commands' | 'list' | 'ordered' | 'quote'; items: string[] }

const INLINE_PATTERN = /(`[^`\n]+`|\*\*[^*\n]+\*\*|(?<![\p{L}\p{N}_])__[^_\n]+__(?![\p{L}\p{N}_])|\*[^*\n]+\*|(?<![\p{L}\p{N}_])_[^_\n]+_(?![\p{L}\p{N}_])|(?<![\p{L}\p{N}_:/<>&])\/[A-Za-z0-9_]+)/gu
const MARKDOWN_HEADING = /^(#{1,6})\s+(.+?)\s*#*\s*$/
const EMOJI_HEADING = /^(?:[\p{Extended_Pictographic}\u2600-\u27BF]\uFE0F?\s*){1,4}\S/u
const COMMAND_LINE = /^\/[A-Za-z0-9_]+(?:\s|$)/
const UNORDERED_ITEM = /^\s*[-*•]\s+(.+)$/
const ORDERED_ITEM = /^\s*\d+[.)]\s+(.+)$/

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = []
  let last = 0
  for (const match of text.matchAll(INLINE_PATTERN)) {
    const start = match.index ?? 0
    if (start > last) nodes.push(text.slice(last, start))
    const token = match[0]
    const key = `${keyPrefix}-${start}`
    if (token.startsWith('`')) {
      nodes.push(<code key={key}>{token.slice(1, -1)}</code>)
    } else if (token.startsWith('**') || token.startsWith('__')) {
      nodes.push(<strong key={key}>{renderInline(token.slice(2, -2), key)}</strong>)
    } else if (token.startsWith('*') || token.startsWith('_')) {
      nodes.push(<em key={key}>{renderInline(token.slice(1, -1), key)}</em>)
    } else {
      nodes.push(<code key={key}>{token}</code>)
    }
    last = start + token.length
  }
  if (last < text.length) nodes.push(text.slice(last))
  return nodes
}

function parseHelpText(text: string): HelpBlock[] {
  const blocks: HelpBlock[] = []
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
  let paragraph: string[] = []

  const pushParagraph = () => {
    if (!paragraph.length) return
    blocks.push({ type: 'paragraph', text: paragraph.join('\n') })
    paragraph = []
  }
  const pushListItem = (type: 'commands' | 'list' | 'ordered' | 'quote', item: string) => {
    pushParagraph()
    const current = blocks[blocks.length - 1]
    if (current?.type === type) current.items.push(item)
    else blocks.push({ type, items: [item] })
  }

  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line) {
      pushParagraph()
      continue
    }
    const markdownHeading = MARKDOWN_HEADING.exec(line)
    if (markdownHeading) {
      pushParagraph()
      blocks.push({
        type: 'heading',
        level: Math.min(6, markdownHeading[1].length + 1),
        text: markdownHeading[2],
      })
      continue
    }
    if (EMOJI_HEADING.test(line)) {
      pushParagraph()
      blocks.push({ type: 'heading', level: 2, text: line })
      continue
    }
    if (COMMAND_LINE.test(line)) {
      pushListItem('commands', line)
      continue
    }
    const unordered = UNORDERED_ITEM.exec(line)
    if (unordered) {
      pushListItem('list', unordered[1])
      continue
    }
    const ordered = ORDERED_ITEM.exec(line)
    if (ordered) {
      pushListItem('ordered', ordered[1])
      continue
    }
    const quote = /^>\s?(.*)$/.exec(line)
    if (quote) {
      pushListItem('quote', quote[1])
      continue
    }
    paragraph.push(line)
  }
  pushParagraph()
  return blocks
}

function HelpHeading({ level, text }: { level: number; text: string }) {
  const Tag = `h${Math.min(6, Math.max(2, level))}` as 'h2' | 'h3' | 'h4' | 'h5' | 'h6'
  return <Tag>{renderInline(text, 'help-heading')}</Tag>
}

function HelpBlocks({ blocks }: { blocks: HelpBlock[] }) {
  return (
    <>
      {blocks.map((block, index) => {
        if (block.type === 'paragraph') {
          return <p key={index}>{renderInline(block.text, `p-${index}`)}</p>
        }
        if (block.type === 'quote') {
          return <blockquote key={index}>{renderInline(block.items.join(' '), `q-${index}`)}</blockquote>
        }
        if (block.type === 'list' || block.type === 'ordered') {
          const List = block.type === 'list' ? 'ul' : 'ol'
          return (
            <List key={index} className="service-help__list">
              {block.items.map((item, itemIndex) => (
                <li key={itemIndex}>{renderInline(item, `l-${index}-${itemIndex}`)}</li>
              ))}
            </List>
          )
        }
        if (block.type !== 'commands') return null
        return (
          <ul key={index} className="service-help__command-list">
            {block.items.map((item, itemIndex) => (
              <li key={itemIndex}>{renderInline(item, `c-${index}-${itemIndex}`)}</li>
            ))}
          </ul>
        )
      })}
    </>
  )
}

export function ServiceHelp({ text, commands }: Pick<HelpResponse, 'text' | 'commands'>) {
  const groups: Array<{ heading?: Extract<HelpBlock, { type: 'heading' }>; blocks: HelpBlock[] }> = []
  for (const block of parseHelpText(text)) {
    if (block.type === 'heading') groups.push({ heading: block, blocks: [] })
    else {
      if (!groups.length) groups.push({ blocks: [] })
      groups[groups.length - 1].blocks.push(block)
    }
  }

  return (
    <article className="service-help">
      {groups.map((group, index) => (
        <section key={index} className="service-help__section">
          {group.heading && <HelpHeading level={group.heading.level} text={group.heading.text} />}
          <HelpBlocks blocks={group.blocks} />
        </section>
      ))}
      <section
        className="service-help__section service-help__section--commands"
        aria-labelledby="service-commands-heading"
      >
        <h2 id="service-commands-heading">Команды в чате с ботом</h2>
        <ul className="service-help__command-list">
          {commands.map((command) => (
            <li key={command.name}>
              <code>/{command.name}</code> — {renderInline(command.description, `cmd-${command.name}`)}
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
        <TKNoticeBar tone="red">{error}</TKNoticeBar>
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
