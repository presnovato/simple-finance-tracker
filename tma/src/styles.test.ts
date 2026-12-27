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
    expect(styles).toMatch(/div:has\(> :is\(input[^{}]+textarea\)\)\s*\{[^}]*outline: 1px solid/)
    expect(styles).toMatch(/div:has\(> :is\(input, textarea\)\):focus-within\s*\{[^}]*outline: 2px solid/)
  })
})
