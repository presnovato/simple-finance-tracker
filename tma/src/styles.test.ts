// @ts-expect-error Vitest runs in Node; @types/node is not a web dependency.
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const styles = readFileSync(new URL('./styles.css', import.meta.url), 'utf8')

describe('mobile action and sheet layout', () => {
  it('keeps the global action in layout flow and unavailable while a modal sheet is open', () => {
    expect(styles).toMatch(/\.add-fab\s*\{[^}]*position:\s*relative;/s)
    expect(styles).toMatch(/\.app-shell:has\(\[aria-modal="true"\]\)\s+\.add-fab\s*\{[^}]*opacity:\s*0;[^}]*pointer-events:\s*none;/s)
  })

  it('keeps sheet content scrollable above the safe area and gives form fields a visible focus target', () => {
    expect(styles).toMatch(/\.sheet\s*\{[^}]*max-height:\s*calc\(94dvh[^}]*overflow-y:\s*auto;[^}]*overscroll-behavior:\s*contain;[^}]*safe-area-inset-bottom/s)
    expect(styles).toContain('.app-shell :is(.history-editor-form, .debt-form, .crypto-form, .subscription-form, .budget-settings-form) :is(input, textarea, select) { min-height: 48px; padding: 12px; border: 1px solid #3a4352;')
    expect(styles).toContain('.app-shell :is(.history-editor-form, .debt-form, .crypto-form, .subscription-form, .budget-settings-form) :is(input, textarea, select):focus-visible { outline: 2px solid var(--green);')
  })
})
