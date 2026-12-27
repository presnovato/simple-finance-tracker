export type HistorySwipeDirection = 'left' | 'right'

export interface SwipeStart {
  id: number
  row: number
  x: number
  y: number
}

export function finishHistorySwipe(
  start: SwipeStart | null,
  event: Pick<PointerEvent, 'pointerId' | 'clientX' | 'clientY'>,
  operation: { id: number; deleted_at: string | null },
): HistorySwipeDirection | null {
  if (!start || start.id !== event.pointerId || start.row !== operation.id || operation.deleted_at) return null
  return historySwipeDirection(start.x, start.y, event.clientX, event.clientY)
}

export function historySwipeDirection(
  startX: number,
  startY: number,
  endX: number,
  endY: number,
): HistorySwipeDirection | null {
  const dx = endX - startX
  const dy = endY - startY
  if (Math.abs(dx) < 56 || Math.abs(dx) < Math.abs(dy) * 1.4) return null
  return dx < 0 ? 'left' : 'right'
}
