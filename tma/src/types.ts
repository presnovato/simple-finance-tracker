export type OperationType = 'расход' | 'доход' | 'перевод'
export type TransferDirection = 'in' | 'out' | 'self'

export interface OperationCreatePayload {
  type: OperationType
  amount: string
  op_date?: string
  category?: string
  comment?: string
  account?: string
  transfer_direction?: TransferDirection
}

interface TelegramHapticFeedback {
  impactOccurred?: (kind: 'light' | 'medium') => void
}

interface TelegramWebApp {
  initData?: string
  ready?: () => void
  expand?: () => void
  setHeaderColor?: (color: string) => void
  setBackgroundColor?: (color: string) => void
  HapticFeedback?: TelegramHapticFeedback
}

declare global {
  interface Window {
    Telegram?: {
      WebApp?: TelegramWebApp
    }
  }
}

export interface Operation {
  id: number
  created_at: string
  op_date: string
  type: OperationType
  amount: string
  category: string | null
  comment: string | null
  note: string | null
  account: string | null
  transfer_direction: TransferDirection | null
  source: string | null
  needs_review: boolean
  tg_message_id: number | null
  deleted_at: string | null
  subscription_id: number | null
  card_effect?: 'purchase' | 'repayment'
  card_tag?: string | null
  card_label?: string | null
  balance_adjustment?: boolean
  debt_related?: boolean
  debt_kind?: 'advance' | 'payment'
  debt_direction?: 'in' | 'out'
  debt_person?: string | null
  personal_debt_id?: number
}

export interface SummaryDay {
  op_date: string
  expense: string
  income: string
}

export interface SummaryCategory {
  category: string
  total: string
}

export interface Summary {
  month: string
  period_mode: 'anchor' | 'month'
  period_start: string
  period_end: string
  chart_start: string
  chart_end: string
  expense: string
  income: string
  transfer_in: string
  transfer_out: string
  balance: string
  average_daily: string
  average_daily_income: string
  review_count: number
  days: SummaryDay[]
  categories: SummaryCategory[]
  category_windows?: Record<string, { start: string; end: string; categories: SummaryCategory[]; total: string }>
}

export interface CashBalance {
  has_anchor: boolean
  amount?: string
  anchor_date?: string
  anchor_amount?: string
}

export interface CashAdjustment extends CashBalance {
  amount: string
  difference: string
  operation_id: number | null
}

export type HistoryFlow = 'income' | 'expense'

export interface HistorySlice {
  type: OperationType
  flow: HistoryFlow
  category: string | null
  cents: number
}

export interface OperationPage {
  breakdown?: HistorySlice[]
  items: Operation[]
  next_cursor: string | null
  totals?: OperationTotals
}

export interface OperationTotals {
  total_count: number
  expense: string
  income: string
  transfer: string
}

export interface Categories {
  expense: string[]
  income: string[]
  archived_expense: string[]
}

export type BudgetStatus = 'ok' | 'warning' | 'exceeded'

export interface BudgetCategory {
  category: string
  limit: string | null
  spent: string
  remaining: string | null
  percent: string | null
  status: BudgetStatus | null
}

export interface BudgetOverall {
  limit: string
  spent: string
  remaining: string
  percent: string
  status: BudgetStatus
}

export interface BudgetDailyPoint {
  date: string
  spent: string
  plan: string
  difference: string
  categories: Array<{ category: string | null; spent: string }>
}

export interface BudgetResponse {
  configured: boolean
  week_start: string
  week_end: string
  is_current: boolean
  selected_spent?: string
  category_limits_total?: string
  overall?: BudgetOverall | null
  categories?: BudgetCategory[]
  daily?: BudgetDailyPoint[]
  previous_week_start: string | null
  next_week_start: string | null
}

export interface BudgetSettings {
  overall_limit: string | null
  categories: Array<{ category: string; limit: string | null }>
}

export interface HistoryPreset {
  since_anchor?: boolean
  date?: string
  date_from?: string
  date_to?: string
  category?: string
  category_null?: boolean
  type?: OperationType
  needs_review?: boolean
}

export interface Debt {
  id: number
  kind: 'loan' | 'credit_card'
  card_tag: string | null
  creditor: string
  loan_name: string | null
  contract_ref: string | null
  principal: string
  balance: string
  rate: string | null
  min_payment: string | null
  next_payment_amount: string | null
  minimum_payment_percent: string | null
  credit_limit?: string | null
  opened_at: string | null
  next_payment_date: string | null
  payment_day: number | null
  priority: number | null
  due_date: string | null
  maturity_date: string | null
  status: 'active' | 'closed'
  archived: boolean
  created_at: string
  forecast_date: string | null
  payment_count: number
  history_count?: number
  progress: string
}

export interface DebtPage {
  items: Debt[]
}

export interface DebtSummary {
  total_principal: string
  total_balance: string
  card_balance: string
  total_paid: string
  progress: string
  active_count: number
  closed_count: number
  curve: Array<{
    date: string
    loans_actual: string | null
    cards_actual: string | null
    loans_forecast: string | null
    cards_forecast: string | null
  }>
}

export type PersonalDebtDirection = 'owed_to_me' | 'i_owe'

export interface PersonalDebt {
  ledger_locked?: boolean
  id: number
  person: string
  direction: PersonalDebtDirection
  principal: string
  balance: string
  opened_at: string
  due_date: string | null
  comment: string | null
  status: 'open' | 'closed'
  archived: boolean
  operation_id: number | null
  payment_count?: number
  history_count?: number
}

export interface DebtHistoryEntry {
  id: number
  debt_id?: number
  personal_debt_id?: number
  operation_id: number | null
  pay_date: string
  amount: string
  principal_amount?: string | null
  interest_amount?: string | null
  kind: 'advance' | 'payment' | 'adjustment' | 'card_movement'
  direction?: 'in' | 'out'
  payment_type?: 'regular' | 'early'
  card_effect?: 'purchase' | 'repayment' | null
  cash_effect?: DebtCashEffect
  reason?: string | null
}

export type DebtPaymentType = 'regular' | 'early'
export type DebtCashEffect = 'movement' | 'already_in_balance'

export interface DebtHistoryPage {
  items: DebtHistoryEntry[]
}

export interface PersonalDebtPage {
  items: PersonalDebt[]
}

export type SubscriptionPeriod = 'monthly' | 'yearly'

export interface Subscription {
  id: number
  title: string
  amount: string
  period: SubscriptionPeriod
  next_charge: string
  category: string | null
  comment: string | null
  status: 'active' | 'cancelled'
  due: boolean
  created_at: string
}

export interface UpcomingCharge {
  subscription_id: number
  title: string
  amount: string
  charge_date: string
}

export interface SubscriptionsResponse {
  items: Subscription[]
  monthly_cost: string
  yearly_cost: string | null
  month_expenses: string | null
  share_percent: string | null
  today?: string
  calendar?: UpcomingCharge[]
  upcoming: UpcomingCharge[]
}

export interface ChargeSubscriptionResponse {
  subscription: Subscription
  operation_id: number | null
}

export interface Subscription {
  id: number
  title: string
  amount: string
  period: SubscriptionPeriod
  next_charge: string
  category: string | null
  comment: string | null
  status: 'active' | 'cancelled'
  due: boolean
  created_at: string
}

export interface UpcomingCharge {
  subscription_id: number
  title: string
  amount: string
  charge_date: string
}

export interface SubscriptionsResponse {
  items: Subscription[]
  monthly_cost: string
  yearly_cost: string | null
  month_expenses: string | null
  share_percent: string | null
  today?: string
  calendar?: UpcomingCharge[]
  upcoming: UpcomingCharge[]
}

export interface ChargeSubscriptionResponse {
  subscription: Subscription
  operation_id: number | null
}

export interface UpcomingPayment {
  kind: 'subscription' | 'debt' | 'personal_debt'
  id: number
  name: string
  amount: string | null
  date: string
}

export interface UpcomingResponse {
  date_from: string
  date_to: string
  items: UpcomingPayment[]
  errors: string[]
  overdue?: UpcomingPayment[]
  next_30_days?: UpcomingPayment[]
}

export interface UpcomingFocus {
  kind: 'subscription' | 'debt' | 'personal_debt'
  id: number
  nonce: number
}

export interface CategoryComparison {
  category: string
  current: string
  previous: string
  change: string
  percent: string | null
  appeared: boolean
}

export interface CategoryComparisonResponse {
  month: string
  period_start: string
  period_end: string
  previous_start: string
  previous_end: string
  categories: CategoryComparison[]
}

export interface BalanceHistoryPoint {
  date: string
  amount: string
}

export interface BalanceHistoryResponse {
  date_from: string
  date_to: string
  items: BalanceHistoryPoint[]
}

export interface CaptureResponse {
  status: string
  saved?: boolean | number
  message?: string
  duplicate?: boolean
  duplicate_id?: number | null
  operation?: Operation
  subscription?: Subscription
  token?: string
  suspected?: number
  total?: number
  first_seen?: string
  draft?: Record<string, unknown>
  details?: string[]
}

export interface HelpResponse {
  text: string
  commands: Array<{ name: string; description: string }>
}

export interface ReminderResponse {
  time: string
}

export interface BackupItem {
  date: string
  size_bytes: number
  size_label: string
  operations_count: number
  created_at: string
}

export interface BackupListResponse {
  today: string
  items: BackupItem[]
}

export interface ServiceActionResponse {
  status: string
  message?: string
  error?: string
  filename?: string
  operations_count?: number
  period?: string
  format?: string
  label?: string
  caption?: string
  requested_date?: string
  nearest?: boolean
  backup?: BackupItem
}
