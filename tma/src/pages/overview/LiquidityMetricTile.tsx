import { formatMoney } from '../../format'
import type { CashBalance } from '../../types'

export function LiquidityMetricTile({
  balance,
  error,
  saving,
  onOpen,
}: {
  balance: CashBalance | null
  error: string
  saving: boolean
  onOpen: () => void
}) {
  const hasAnchor = Boolean(balance?.has_anchor && balance.amount && balance.anchor_date)

  return (
    <button
      type="button"
      className="metric-tile liquidity-tile"
      aria-label={hasAnchor ? `На руках ${formatMoney(balance!.amount!)}. Сверить остаток` : 'Задать начальный остаток'}
      disabled={saving}
      onClick={onOpen}
    >
      <span className="metric-label">На руках</span>
      <strong className="metric-value">{hasAnchor ? formatMoney(balance!.amount!) : '—'}</strong>
      {error && <span className="metric-error">{error}</span>}
    </button>
  )
}
