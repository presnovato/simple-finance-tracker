// Same split as finance_bot/core/debts.py estimate_principal.
// interest = 0 when the annual rate is missing or 0;
// otherwise balance * rate / 1200, rounded half away from zero to 0.01.
// principal = clamp(amount - interest, 0, balance).

type Scaled = { units: bigint; scale: number }

function parseScaled(value: string): Scaled | null {
  const trimmed = value.trim().replace(',', '.').replace(/\.$/, '')
  if (!trimmed) return null
  const match = /^(\d+)(?:\.(\d+))?$/.exec(trimmed)
  if (!match) return null
  const fraction = match[2] ?? ''
  const digits = `${match[1]}${fraction}`.replace(/^0+/, '') || '0'
  return { units: BigInt(digits), scale: fraction.length }
}

function align(value: Scaled, scale: number): bigint {
  return value.units * 10n ** BigInt(scale - value.scale)
}

function formatScaled(units: bigint, scale: number): string {
  const factor = 10n ** BigInt(scale)
  const whole = units / factor
  const fraction = (units % factor).toString().padStart(scale, '0').replace(/0+$/, '')
  return fraction ? `${whole}.${fraction}` : whole.toString()
}

function divideHalfUp(numerator: bigint, denominator: bigint): bigint {
  const negative = numerator < 0n
  const absolute = negative ? -numerator : numerator
  const quotient = absolute / denominator
  const remainder = absolute % denominator
  const rounded = remainder * 2n >= denominator ? quotient + 1n : quotient
  return negative ? -rounded : rounded
}

function monthlyInterestCents(balance: Scaled, annualRate: string | null | undefined): Scaled {
  const none = { units: 0n, scale: 2 }
  if (annualRate == null || !annualRate.trim()) return none
  const rate = parseScaled(annualRate)
  if (!rate || rate.units === 0n) return none
  const numerator = balance.units * rate.units * 100n
  const denominator = 10n ** BigInt(balance.scale + rate.scale) * 1200n
  return { units: divideHalfUp(numerator, denominator), scale: 2 }
}

export function estimatePrincipalAmount(
  amount: string,
  balance: string,
  annualRate: string | null | undefined,
): string | null {
  const payment = parseScaled(amount)
  const outstanding = parseScaled(balance)
  if (!payment || !outstanding) return null
  const interest = monthlyInterestCents(outstanding, annualRate)
  const scale = Math.max(payment.scale, outstanding.scale, interest.scale)
  let principal = align(payment, scale) - align(interest, scale)
  if (principal < 0n) principal = 0n
  const cap = align(outstanding, scale)
  if (principal > cap) principal = cap
  return formatScaled(principal, scale)
}

/** Balance left after the principal portion. An empty portion changes nothing. */
export function balanceAfterPrincipal(balance: string, principal: string): string {
  if (!principal.trim()) return balance
  const outstanding = parseScaled(balance)
  const portion = parseScaled(principal)
  if (!outstanding || !portion) return balance
  const scale = Math.max(outstanding.scale, portion.scale)
  const remaining = align(outstanding, scale) - align(portion, scale)
  if (remaining <= 0n) return '0'
  return formatScaled(remaining, scale)
}
