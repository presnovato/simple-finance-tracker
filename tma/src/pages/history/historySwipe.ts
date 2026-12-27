export type HistorySwipeDirection = 'left' | 'right'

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
