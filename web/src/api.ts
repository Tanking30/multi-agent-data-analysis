export type Kind = 'retail' | 'taxi' | 'payment' | 'generic'
export type Mode = 'offline' | 'live'
export type Business = {
  columns: Record<string, string>
  active_events: string[]
  funnel_steps: string[]
  purchase_event: string
  control: string
  treatment: string
}
export type BusinessMetric = {
  name: string
  description: string
  required: string[]
  group: boolean
  trend: boolean
  covered: boolean
}
export type Dictionary = {
  labels: Record<string, string>
  defaults: Business
  metrics: Record<string, BusinessMetric>
}
export type Status = {
  ready: boolean
  model: string
  host: string
  templates: Record<string, Record<string, string>>
  samples: Record<string, string>
  business: Dictionary
}
export type Dataset = {
  id: string
  name: string
  family: string
  version: number
  kind: Kind
  rows: number
  sample: string
  created: string
}
export type Field = { role: string; unit: string; alias: string }
export type Formula = { name: string; left: string; right: string; op: string; unit: string; scope: string }
export type Definition = {
  table: string
  visits: string
  name: string
  kind: Kind
  mapping: Record<string, string>
  visit_mapping: Record<string, string>
  fields: Record<string, Field>
  formulae: Formula[]
  zone: string
  currency: string
  start: string | null
  end: string | null
  confirmed: boolean
  revision_of?: string
  success_value: string
  business?: Business | null
}
export type Active = Dataset &
  Definition & { source: string; sheet: string; confirmed_at: string; confirmed_by: string; reused?: boolean }
export type Join = { kind: 'left' | 'inner'; keys: [string, string][] }
export type Combination = {
  mode: 'append' | 'join'
  tables: string[]
  joins: Join[]
  restricted: Record<string, string[]>
}
export type Profile = {
  id: string
  name: string
  rows: number
  sheet: string
  reused?: boolean
  combination?: {
    mode: Combination['mode']
    sources: { id: string; name: string; sheet: string; rows: number }[]
    joins: (Join & { matched: number; renamed: Record<string, string> })[]
  }
  fields: Array<
    Field & {
      name: string
      dtype: string
      distinct: number
      empty: number
      invalid: number
      min?: string
      max?: string
    }
  >
  preview: (string | null)[][]
}
export type Preview = { profile: Profile; definition: Definition; visits?: Profile }
export type Upload = { name: string; file: string; sheets: string[] }
export type BatchFile = {
  file: File
  source?: Upload
  sheet?: string
  preview?: Preview
  error?: string
  saved?: Active
}
export type Plan = {
  metric: string
  field: string
  group: string
  filters: Record<string, string>
  grain: string
  limit: number
  order: string
  start: string | null
  end: string | null
  compare: boolean
  diagnose: boolean
  share: boolean
  horizon?: number
  active_mean?: boolean
}
export type Datum = string | number | null
export type ChartData = {
  title: string
  unit: string
  type: 'line' | 'bar' | 'waterfall' | 'heatmap'
  group: string
  labels: string[]
  series: { name: string; values: Datum[] }[]
}
export type Step = {
  task: string
  role: string
  label: string
  started: string
  status: string
  attempt: number
  ms?: number
  deps: string[]
  meta: Record<string, string | number>
  reason?: string
}
export type TicketResult = { number?: string; status: string; reason: string; key?: string }
export type Ticket = {
  number: string
  state: string
  title: string
  dataset: string
  mode: Mode
  drop: string
  currency: string
  before: number
  after: number
  next: string
  periods: string[][]
  updated: string
  run: string
  events: { run: string; version: number; at: string; drop: string }[]
}
export type Feedback = { run: string; category: string; claim: string; created: string; note: string }
export type Evidence = {
  id: string
  title: string
  detail: string
  sql?: string
  data?: unknown
  params?: unknown
  time?: string
}
export type Claim = { id: string; kind: string; text: string; refs: string[] }
export type Report = {
  definition?: boolean
  periods?: string[][]
  title: string
  status: string
  message: string
  choices?: string[]
  plan: Plan
  ticket: TicketResult
  fault: string
  model?: string
  usage: { tools: number; calls: number; tokens: number; ms: number }
  claims: Claim[]
  evidence: Evidence[]
  kpis: {
    label: string
    value: Datum
    before: Datum
    unit: string
    change: Datum
    rate: Datum
    ref: string
  }[]
  charts: ChartData[]
  tables: { title: string; columns: string[]; rows: Datum[][] }[]
  docs: { title: string; text: string; source: string; version: number }[]
}
export type History = {
  id: string
  question: string
  created: string
  updated: string
  dataset: string
  status: string
  parent: string
  mode: Mode
}
export type Run<T = Report> = History & { kind: string; progress: string; result?: T; trace: Step[] }
export type Started = { id: string }
export const active = (s: string) => ['queued', 'running', 'reviewing'].includes(s)
export const dateText = (s: string) =>
  new Date(s).toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
export const count = (n: number) => n.toLocaleString('zh-CN')
export const statuses: Record<string, string> = {
  queued: '排队中',
  running: '分析中',
  reviewing: '复核中',
  clarify: '待澄清',
  done: '已核验',
  partial: '部分完成',
  failed: '运行失败',
  cancelled: '已取消',
  blocked: '无法核实',
}
export const faults: Record<string, string> = {
  '': '正常执行',
  recheck: '渠道差异 · 复查恢复',
  conflict: '渠道差异 · 持续冲突',
  timeout: '渠道查询超时',
  sales_timeout: '支付查询超时',
  format: '计划格式错误',
  wrong_region: '查询地区偏差',
  hallucination: '无依据的归因',
  review_timeout: '审核服务超时',
  receipt_lost: '工单回执丢失',
  unconfirmed: '工单回执待核对',
  before_write: '工单写入前中断',
}
export const types: Record<string, string> = {
  generic: '通用分析',
  retail: '零售发票',
  payment: '支付诊断',
  taxi: '出行分析',
}
export const isSample = (ds: Dataset) => ['mix', 'within', 'both'].includes(ds.sample)
export const adMetrics = ['ctr', 'cvr', 'cpc', 'cpm', 'cpa', 'roas', 'ads']
export function missingFields(d: Definition, dict: Dictionary, code: string) {
  const spec = dict.metrics[code]
  const missing = spec.required.filter((k) => !d.business?.columns[k]).map((k) => dict.labels[k])
  if (!d.mapping.time && !adMetrics.includes(code) && code !== 'ab') missing.push('时间字段')
  if (
    d.mapping.time &&
    d.mapping.time === d.business?.columns.registered &&
    !adMetrics.includes(code) &&
    !['new_users', 'ab'].includes(code)
  )
    missing.push('独立的事件或成交时间')
  if (
    d.business?.active_events.length &&
    !d.business.columns.event &&
    ['dau', 'wau', 'mau', 'stickiness', 'growth', 'retention', 'arpu', 'churn'].includes(code)
  )
    missing.push('活跃事件列')
  if (spec.covered && !d.confirmed) missing.push('确认数据覆盖')
  return missing
}
export function format(value: Datum, unit = '') {
  if (value === null || value === undefined) return '—'
  const symbol: Record<string, string> = { GBP: '£', CNY: '¥', USD: '$', EUR: '€' }
  const fixed = unit in symbol || ['元', '%', '％', '人民币', '美元', '英镑'].includes(unit)
  const n = Number(value)
  if (!Number.isFinite(n)) return String(value)
  return (
    (n < 0 ? '−' : '') +
    (symbol[unit] ?? '') +
    Math.abs(n).toLocaleString('zh-CN', {
      minimumFractionDigits: fixed ? 2 : 0,
      maximumFractionDigits: fixed ? 2 : 4,
    }) +
    (symbol[unit] || !unit ? '' : (unit === '%' ? '' : ' ') + unit.trim())
  )
}
export async function api<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const file = body instanceof File
  const opts: RequestInit =
    body === undefined
      ? {}
      : {
          method: 'POST',
          headers: {
            'Content-Type': file ? 'application/octet-stream' : 'application/json',
            'x-workbench': '1',
          },
          body: file ? body : JSON.stringify(body),
        }
  const res = await fetch('/api/' + path, { ...opts, signal })
  if (!res.ok) {
    const error = await res.json().catch(() => ({}))
    throw new Error(error.error || '服务暂时不可用，请稍后重试。')
  }
  return res.json()
}
export const message = (err: unknown) => (err instanceof Error ? err.message : '操作未完成，请重试。')
