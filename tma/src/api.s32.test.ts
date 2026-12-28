import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ApiError,
  captureFile,
  captureText,
  confirmCaptureBatch,
  getHelp,
  getReminder,
  listBackups,
  saveReminder,
  sendBackup,
  sendExport,
} from './api'

vi.mock('./telegram', () => ({ telegramInitData: () => 'signed-init' }))

function mockFetch(body: unknown = {}, status = 200) {
  const fn = vi.fn(async () =>
    new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    }),
  )
  vi.stubGlobal('fetch', fn)
  return fn
}

function lastCall(fn: ReturnType<typeof mockFetch>) {
  const [url, options] = fn.mock.calls[fn.mock.calls.length - 1] as unknown as [string, RequestInit]
  return { url, options, headers: new Headers(options.headers) }
}

describe('S32 capture and service API', () => {
  beforeEach(() => { vi.restoreAllMocks() })
  afterEach(() => { vi.unstubAllGlobals() })

  it('sends text capture with owner initData and idempotency key', async () => {
    const fetchMock = mockFetch({ status: 'saved', saved: true })
    await captureText('такси 450', 'capture-key-1')
    const { url, options, headers } = lastCall(fetchMock)
    expect(url).toBe('/api/capture/text')
    expect(options.method).toBe('POST')
    expect(JSON.parse(String(options.body))).toEqual({ text: 'такси 450' })
    expect(headers.get('X-Telegram-Init-Data')).toBe('signed-init')
    expect(headers.get('Idempotency-Key')).toBe('capture-key-1')
  })

  it('uploads a file with mode flags and idempotency key', async () => {
    const fetchMock = mockFetch({ status: 'saved', saved: 1 })
    const file = new File(['%PDF-1.4 synthetic'], 'receipt.pdf', { type: 'application/pdf' })
    await captureFile(file, true, false, 'file-key-1')
    const { url, options, headers } = lastCall(fetchMock)
    expect(url).toBe('/api/capture/file')
    expect(options.method).toBe('POST')
    expect(options.body).toBeInstanceOf(FormData)
    const body = options.body as FormData
    expect((body.get('file') as File).name).toBe('receipt.pdf')
    expect(body.get('many')).toBe('1')
    expect(body.get('force')).toBe('0')
    expect(headers.get('Idempotency-Key')).toBe('file-key-1')
    expect(headers.get('Content-Type')).toBeNull()
  })

  it('confirms or cancels a duplicate batch through the shared endpoint', async () => {
    const fetchMock = mockFetch({ status: 'cancelled' })
    await confirmCaptureBatch('token-1', 'cancel', 'batch-key-1')
    const { url, options, headers } = lastCall(fetchMock)
    expect(url).toBe('/api/capture/batch/token-1')
    expect(JSON.parse(String(options.body))).toEqual({ action: 'cancel' })
    expect(headers.get('Idempotency-Key')).toBe('batch-key-1')
  })

  it('calls help, reminder, export and backup endpoints', async () => {
    let fetchMock = mockFetch({ text: 'help', commands: [] })
    await getHelp()
    expect(lastCall(fetchMock).url).toBe('/api/service/help')

    fetchMock = mockFetch({ time: '21:30' })
    await getReminder()
    expect(lastCall(fetchMock).url).toBe('/api/settings/reminder')

    fetchMock = mockFetch({ time: '22:00' })
    await saveReminder('22:00')
    let call = lastCall(fetchMock)
    expect(call.url).toBe('/api/settings/reminder')
    expect(call.options.method).toBe('PUT')
    expect(JSON.parse(String(call.options.body))).toEqual({ time: '22:00' })

    fetchMock = mockFetch({ status: 'sent' })
    await sendExport('7', 'csv', 'export-key-1')
    call = lastCall(fetchMock)
    expect(call.url).toBe('/api/export/send')
    expect(JSON.parse(String(call.options.body))).toEqual({ period: '7', format: 'csv' })
    expect(call.headers.get('Idempotency-Key')).toBe('export-key-1')

    fetchMock = mockFetch({ today: '2026-12-29', items: [] })
    await listBackups()
    expect(lastCall(fetchMock).url).toBe('/api/backup')

    fetchMock = mockFetch({ status: 'sent' })
    await sendBackup({ date: '2026-12-28' }, 'backup-key-1')
    call = lastCall(fetchMock)
    expect(call.url).toBe('/api/backup/send')
    expect(JSON.parse(String(call.options.body))).toEqual({ date: '2026-12-28' })
    expect(call.headers.get('Idempotency-Key')).toBe('backup-key-1')
  })

  it('does not treat an external browser without Telegram auth as signed in', async () => {
    mockFetch({ error: 'initData отсутствует' }, 401)
    await expect(getHelp()).rejects.toMatchObject({
      status: 401,
      message: 'Доступ запрещён. Открой приложение из Telegram под аккаунтом владельца.',
    })
    await expect(getHelp()).rejects.toBeInstanceOf(ApiError)
  })
})
