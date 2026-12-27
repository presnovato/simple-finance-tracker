import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, expect, it, vi } from 'vitest'

import { AnchorForm } from './AnchorForm'

vi.mock('../../telegram', () => ({ telegramInitData: () => 'test' }))

let submit: () => void
vi.mock('tg-mini-app-uikit', () => ({
  TKButton: ({ full, onClick }: { full?: boolean, onClick: () => void }) => {
    if (full) submit = onClick
    return null
  },
  TKInput: () => null,
}))

afterEach(() => { vi.unstubAllGlobals() })

it('refreshes a stale balance and waits for another confirmation before retrying', async () => {
  const current = { has_anchor: true, amount: '29000.00', anchor_amount: '31000.00', anchor_date: '2026-12-02' }
  const post = vi.fn()
    .mockResolvedValueOnce(Response.json({ error: 'stale', current_balance: current }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ amount: '29000.00' }))
  vi.stubGlobal('fetch', post)
  const setSaving = vi.fn()
  const onConflict = vi.fn()
  const onSaved = vi.fn()
  const balance = { has_anchor: true, amount: '30000.00', anchor_date: '2026-12-01' }
  const render = (current: typeof balance) => renderToStaticMarkup(
    <AnchorForm balance={current} saving={false} setSaving={setSaving} onConflict={onConflict} onSaved={onSaved} />,
  )
  render(balance)
  submit()
  await vi.waitFor(() => expect(onConflict).toHaveBeenCalledWith(current))
  expect(setSaving.mock.calls).toEqual([[true], [false]])
  expect(onSaved).not.toHaveBeenCalled()
  expect(render(onConflict.mock.calls[0][0]).replace(/\s/g, '')).toContain('Сейчас29000₽')
  expect(post).toHaveBeenCalledTimes(1)
  submit()
  await vi.waitFor(() => expect(onSaved).toHaveBeenCalledOnce())
  expect(JSON.parse(post.mock.calls[1][1].body).expected_amount).toBe('29000.00')
})
