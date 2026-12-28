export interface LatestRequest {
  next(): number
  isCurrent(token: number): boolean
  invalidate(): void
}

/**
 * A small request sequence gate: only the response for the newest request
 * may update the screen. Older responses are ignored even if they resolve
 * later or reject after the view has moved on.
 */
export function createLatestRequest(): LatestRequest {
  let current = 0
  return {
    next() {
      current += 1
      return current
    },
    isCurrent(token: number) {
      return token === current
    },
    invalidate() {
      current += 1
    },
  }
}
