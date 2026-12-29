import { Toast } from './Toast'
import { useEffect, useRef, useState } from 'react'
import {
  TKButton,
  TKFileInput,
  TKNoticeBar,
  TKSegmented,
  TKSheet,
  TKTextarea,
} from 'tg-mini-app-uikit'

import {
  api,
  captureFile,
  captureText,
  confirmCaptureBatch,
  submissionKey,
  type SubmissionKey,
} from '../api'
import type { CaptureResponse } from '../types'

interface Props {
  open: boolean
  onClose: () => void
  onSaved: () => void
  onManual: (draft: CaptureResponse['draft']) => void
}

const MODE_OPTIONS = [
  { value: 'text', label: 'Текст' },
  { value: 'file', label: 'Файл' },
]

const FILE_MODE_OPTIONS = [
  { value: 'single', label: 'Один чек' },
  { value: 'list', label: 'Список за день' },
]

function resultTone(result: CaptureResponse | null) {
  if (!result) return 'accent'
  if (result.status === 'saved' && result.duplicate) return 'orange'
  if (result.status === 'saved') return 'green'
  if (result.status === 'needs_confirmation' || result.status === 'repeat_file') return 'orange'
  if (result.status === 'empty' || result.status === 'unrecognized') return 'orange'
  return 'red'
}

export function CaptureSheet({ open, onClose, onSaved, onManual }: Props) {
  const [mode, setMode] = useState<'text' | 'file'>('text')
  const [text, setText] = useState('')
  const [fileMode, setFileMode] = useState<'single' | 'list'>('single')
  const [files, setFiles] = useState<File[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<CaptureResponse | null>(null)
  const submission = useRef<SubmissionKey | null>(null)
  const confirmSubmission = useRef<SubmissionKey | null>(null)

  useEffect(() => {
    if (!open) return
    setError('')
    setResult(null)
    submission.current = null
    confirmSubmission.current = null
  }, [open])

  async function submitText() {
    const value = text.trim()
    if (!value) {
      setError('Напиши операцию, например «такси 450».')
      return
    }
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const request = submissionKey(submission.current, { kind: 'text', text: value })
      submission.current = request
      const response = await captureText(value, request.key)
      submission.current = null
      setResult(response)
      if (response.status === 'saved' && Number(response.saved) > 0) onSaved()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function submitFile(forceRepeat = false) {
    const file = files[0]
    if (!file) {
      setError('Выбери PDF-чек или изображение.')
      return
    }
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const payload = {
        kind: 'file',
        name: file.name,
        size: file.size,
        lastModified: file.lastModified,
        many: fileMode === 'list',
        force: forceRepeat,
      }
      const request = submissionKey(submission.current, payload)
      submission.current = request
      const response = await captureFile(file, fileMode === 'list', forceRepeat, request.key)
      submission.current = null
      setResult(response)
      if (response.status === 'saved' && Number(response.saved) > 0) onSaved()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function resolveBatch(action: 'save' | 'cancel') {
    if (!result?.token) return
    setBusy(true)
    setError('')
    try {
      const request = submissionKey(confirmSubmission.current, {
        token: result.token,
        action,
      })
      confirmSubmission.current = request
      const response = await confirmCaptureBatch(result.token, action, request.key)
      confirmSubmission.current = null
      setResult(response)
      if (response.status === 'saved' && Number(response.saved) > 0) onSaved()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function removeDuplicate() {
    const opId = result?.operation?.id
    if (!opId) return
    setBusy(true)
    setError('')
    try {
      await api(`/api/operations/${opId}`, { method: 'DELETE' })
      setResult({
        status: 'saved',
        saved: 0,
        message: 'Дубль удалён. Вернуть можно в «Истории» → «Фильтры» → «Удалённые».',
      })
      onSaved()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function resetForNext() {
    setResult(null)
    setError('')
    setFiles([])
    setText('')
    submission.current = null
    confirmSubmission.current = null
  }

  function handleClose() {
    if (busy) return
    resetForNext()
    onClose()
  }

  const duplicateOperation = Boolean(
    result?.status === 'saved' && result.duplicate && result.operation?.id,
  )

  return (
    <TKSheet open={open} onClose={handleClose} title="Быстрый ввод">
      {open && (
      <div className="capture-sheet">
        <TKSegmented
          full
          ariaLabel="Способ ввода"
          options={MODE_OPTIONS}
          value={mode}
          onChange={(value) => {
            setMode(value as 'text' | 'file')
            setError('')
            setResult(null)
            submission.current = null
          }}
        />

        {mode === 'text' ? (
          <TKTextarea
            label="Что записать"
            rows={3}
            value={text}
            onChange={(value) => setText(value)}
            placeholder="Например: такси 450 или кофе 200"
            maxLength={4000}
          />
        ) : (
          <>
            <TKSegmented
              full
              ariaLabel="Режим разбора файла"
              options={FILE_MODE_OPTIONS}
              value={fileMode}
              onChange={(value) => {
                setFileMode(value as 'single' | 'list')
                setResult(null)
                submission.current = null
              }}
            />
            <TKFileInput
              label="Чек или скриншот"
              hint="PDF-чек банка или изображение. До 20 МБ."
              accept="application/pdf,image/*"
              preview={false}
              dropZone
              onFilesChange={setFiles}
            />
          </>
        )}

        {error && <Toast><TKNoticeBar className="notification-toast" role="alert" aria-live="assertive" tone="red">{error}</TKNoticeBar></Toast>}
        {result && (
          <Toast><div className="capture-result notification-toast" role={resultTone(result) === 'red' ? 'alert' : 'status'} aria-live={resultTone(result) === 'red' ? 'assertive' : 'polite'}>
            <TKNoticeBar role={resultTone(result) === 'red' ? 'alert' : 'status'} aria-live={resultTone(result) === 'red' ? 'assertive' : 'polite'} tone={resultTone(result)}>
              {result.message || 'Готово.'}
            </TKNoticeBar>
            {result.details && result.details.length > 0 && (
              <div className="capture-details">
                {result.details.map((line, index) => (
                  <p key={index}>{line}</p>
                ))}
              </div>
            )}
            {result.status === 'repeat_file' && (
              <div className="capture-actions">
                <TKButton
                  full
                  variant="filled"
                  loading={busy}
                  onClick={() => void submitFile(true)}
                >
                  Записать ещё раз
                </TKButton>
                <TKButton full variant="surface" disabled={busy} onClick={resetForNext}>
                  Не нужно
                </TKButton>
              </div>
            )}
            {result.status === 'needs_confirmation' && (
              <div className="capture-actions">
                <TKButton
                  full
                  variant="filled"
                  loading={busy}
                  onClick={() => void resolveBatch('save')}
                >
                  Сохранить всё
                </TKButton>
                <TKButton
                  full
                  variant="surface"
                  disabled={busy}
                  onClick={() => void resolveBatch('cancel')}
                >
                  Отмена
                </TKButton>
              </div>
            )}
            {duplicateOperation && (
              <div className="capture-actions">
                <TKButton
                  full
                  variant="surface"
                  loading={busy}
                  onClick={() => void removeDuplicate()}
                >
                  Удалить дубль
                </TKButton>
              </div>
            )}
            {result.status === 'saved' && Number(result.saved) > 0 && (
              <TKButton full variant="filled" onClick={handleClose}>
                Готово
              </TKButton>
            )}
            {['saved', 'replayed', 'cancelled', 'gone', 'empty', 'correction'].includes(result.status)
              && !(result.status === 'saved' && Number(result.saved) > 0) && (
              <TKButton full variant="tonal" onClick={resetForNext}>
                Новый ввод
              </TKButton>
            )}
            {(result.status === 'llm_unavailable' || result.status === 'unrecognized' || result.draft) && (
              <TKButton full variant="tonal" onClick={() => onManual(result.draft)}>
                Записать вручную
              </TKButton>
            )}
            {result.status === 'error' && (
              <TKButton full variant="tonal" onClick={resetForNext}>
                Попробовать снова
              </TKButton>
            )}
          </div></Toast>
        )}

        {!result && (
          <TKButton
            full
            variant="filled"
            loading={busy}
            onClick={() => (mode === 'text' ? void submitText() : void submitFile())}
          >
            {mode === 'text' ? 'Записать' : 'Разобрать файл'}
          </TKButton>
        )}
        {!result && (
          <p className="sheet-hint">
            Повторная отправка после сбоя не создаст вторую запись.
            {' '}Ручная форма — кнопка «+».
          </p>
        )}
      </div>
      )}
    </TKSheet>
  )
}
