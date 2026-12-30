// @ts-expect-error Vitest runs in Node; @types/node is not a web dependency.
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const styles = readFileSync(new URL('./styles.css', import.meta.url), 'utf8')

describe('mobile action and sheet layout', () => {
  it('keeps panel width stable when switching between short and long tabs', () => {
    expect(styles).toMatch(/\.app-content\s*\{[^}]*scrollbar-gutter:\s*stable;/)
  })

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

describe('S32 desktop service and capture sheets', () => {
  it('keeps a fifth service action in the bottom navigation without overflow', () => {
    expect(styles).toMatch(/\.bottom-tabs--five\s*\{[^}]*grid-template-columns:\s*repeat\(5,\s*minmax\(0,\s*1fr\)\);/s)
    expect(styles).toMatch(/\.service-nav\s*\{[^}]*display:\s*grid;[^}]*grid-template-columns:\s*repeat\(4,\s*minmax\(0,\s*1fr\)\);/s)
    expect(styles).toMatch(/\.service-sheet,\s*\.capture-sheet\s*\{[^}]*display:\s*grid;/s)
  })
})

describe('wide-screen analytics layout and keyboard focus', () => {
  it('keeps a readonly hidden panel out of layout and adds a clear focus ring', () => {
    expect(styles).toMatch(/\.app-panel\[hidden\]\s*\{[^}]*display:\s*none;/)
    expect(styles).toMatch(/:is\(button[^{}]*\[role="button"\][^{}]*\):focus-visible\s*\{[^}]*outline:\s*2px solid var\(--green\);/)
  })

  it('stacks analytics columns on mobile and places budget, dynamics and details side by side on wide screens', () => {
    expect(styles).toMatch(/\.overview-workspace\s*\{[^}]*display:\s*grid;/)
    expect(styles).toMatch(/@media \(min-width:\s*1100px\)\s*\{[\s\S]*\.app-shell--overview\s*\{[^}]*--page-max:\s*1360px;[\s\S]*\.overview-workspace\s*\{[^}]*grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\)/s)
    expect(styles).not.toContain('.rhythm-day-selectors')
    expect(styles).toMatch(/\.overview-review-card,[^{]+\{[^}]*margin-bottom:\s*18px;/)
  })
})
