import { useState } from 'react'
import { ArrowUpRight, Plus, X } from 'lucide-react'
import { Panel, Select } from './Fields'
import { type Plan, type Active, type Dictionary, adMetrics, missingFields } from './api'

const metrics: Record<string, string> = {
  rows: '记录数',
  count: '非空计数',
  distinct: '去重计数',
  sum: '合计',
  avg: '均值',
  min: '最小值',
  max: '最大值',
  gross: '正向开票额',
  signed: '带符号开票额',
  invoices: '正向发票数',
  per_invoice: '单张发票均额',
  paid: '支付 GMV',
  payers: '支付人数',
  arpu: '人均支付金额',
  visitors: '访客数',
  conversion: '支付转化率',
  costs: '车费及计收总额',
  custom: '自定义指标',
}
const payments = ['paid', 'payers', 'arpu', 'visitors', 'conversion']
const grains: Record<string, string> = { day: '按日', week: '按自然周', month: '按自然月' }
const needsField = (m: string) => ['count', 'distinct', 'sum', 'avg', 'min', 'max', 'custom'].includes(m)
const allowedShare = (m: string) => !['distinct', 'avg', 'min', 'max', 'per_invoice', 'custom'].includes(m)
const blank: Plan = {
  metric: 'rows',
  field: '',
  start: null,
  end: null,
  compare: false,
  diagnose: false,
  group: '',
  grain: '',
  order: 'desc',
  limit: 20,
  filters: {},
  share: false,
}

export function summary(p: Plan, dict: Dictionary) {
  const spec = p.metric === 'business' ? dict.metrics[p.field] : undefined
  const rank = !spec || adMetrics.includes(p.field)
  return [
    spec?.name ??
      (p.metric === 'custom' ? p.field : (needsField(p.metric) ? p.field + ' ' : '') + metrics[p.metric]),
    p.active_mean ? '周期均值优先' : '',
    p.horizon ? (p.field === 'retention' ? 'D' + p.horizon : p.horizon + ' 天') : '',
    p.start
      ? p.start + ' 至 ' + p.end
      : spec && ['growth', 'drivers'].includes(p.field)
        ? '最近 7 天'
        : '全部期间',
    p.compare ? (p.diagnose ? '环比诊断' : '环比') : '',
    p.group
      ? '按 ' + p.group + (rank ? ' ' + (p.order === 'desc' ? '降序' : '升序') + '前 ' + p.limit + ' 项' : '')
      : '',
    grains[p.grain],
    p.share ? '占比' : '',
    ...Object.entries(p.filters).map(([f, v]) => f + ' = ' + v),
  ].filter(Boolean)
}

export function Conditions({
  ds,
  dict,
  prior,
  close,
  submit,
}: {
  ds: Active
  dict: Dictionary
  prior?: Plan
  close: () => void
  submit: (question: string, p: Plan) => void
}) {
  const [plan, set] = useState<Plan>(prior ?? blank)
  const [filters, edit] = useState(Object.entries(plan.filters))
  const update = (patch: Partial<Plan>) => set({ ...plan, ...patch })
  const paid = payments.includes(plan.metric)
  const spec = plan.metric === 'business' ? dict.metrics[plan.field] : undefined
  const missing = spec ? missingFields(ds, dict, plan.field) : []
  const allowed = ['rows', 'count', 'distinct', 'sum', 'avg', 'min', 'max']
  if (ds.kind === 'retail') allowed.unshift('gross', 'invoices', 'per_invoice', 'signed')
  if (ds.kind === 'payment') allowed.unshift(...payments)
  if (ds.kind === 'taxi') allowed.unshift('costs')
  if (ds.formulae.length) allowed.push('custom')
  const options = Object.fromEntries(allowed.map((k) => [k, metrics[k]]))
  if (ds.kind === 'generic')
    for (const [code, metric] of Object.entries(dict.metrics)) {
      const ready = ds.business && !missingFields(ds, dict, code).length
      options['business:' + code] = metric.name + (ready ? '' : ' · 待设置')
    }
  const fields = Object.keys(ds.fields).filter((n) => ds.fields[n].role !== 'private')
  const target =
    plan.metric === 'custom'
      ? ds.formulae.map((f) => f.name)
      : ['count', 'distinct'].includes(plan.metric)
        ? fields
        : fields.filter((n) => ds.fields[n].role === 'number')
  const selectable = fields.filter(
    (n) =>
      ![ds.business?.columns.user, ds.business?.columns.order, ds.mapping.user, ds.mapping.payment].includes(
        n,
      ) && !/user.?id|customer.?id|用户编号|支付流水|会员号|顾客编号|客户编号|银行卡/i.test(n),
  )
  const dimensions = selectable.filter((n) => ds.fields[n].role !== 'time' && n !== ds.mapping.time)
  const available = paid ? [ds.mapping.region] : selectable
  const time = !!ds.mapping.time
  const full = { ...plan, filters: Object.fromEntries(filters) }
  let error = ''
  if (needsField(plan.metric) && !plan.field) error = '请选择指标字段。'
  else if (spec && !ds.business) error = '请先在数据设置核对并保存业务指标映射。'
  else if (spec && missing.length) error = '请到数据设置补充 ' + missing.join('、') + '。'
  else if (
    spec &&
    ['rolling', 'ltv', 'forecast'].includes(plan.field) &&
    (!Number.isInteger(plan.horizon) || !plan.horizon || plan.horizon < 1 || plan.horizon > 90)
  )
    error = '天数应是 1 至 90 的整数。'
  else if (!!plan.start !== !!plan.end || (plan.start && plan.end && plan.start > plan.end))
    error = '请补全并检查起止日期。'
  else if ((paid || plan.compare) && !plan.start) error = '请指定本期的起止日期。'
  else if (filters.some(([k, v]) => !k || !v.trim()) || filters.length !== Object.keys(full.filters).length)
    error = '请补全筛选项，每列仅支持一个等值条件。'
  else if (plan.limit < 1 || plan.limit > 200 || !Number.isInteger(plan.limit))
    error = '显示条数应是 1 至 200 的整数。'
  return (
    <Panel title="分析条件" close={close}>
      <div className="scroll">
        <p className="note">本次按下列条件直接计算，历史结果保持不变。</p>
        <div className="form-grid">
          <Select
            text="统计指标"
            value={spec ? 'business:' + plan.field : plan.metric}
            options={options}
            change={(metric) => {
              if (metric.startsWith('business:')) {
                const field = metric.slice(9)
                update({
                  metric: 'business',
                  field,
                  group: '',
                  grain: '',
                  share: false,
                  compare: false,
                  diagnose: false,
                  active_mean: false,
                  horizon: ['ltv', 'forecast'].includes(field)
                    ? 30
                    : ['rolling', 'churn'].includes(field)
                      ? 7
                      : 0,
                })
                return
              }
              if (payments.includes(metric)) edit(filters.filter(([k]) => k === ds.mapping.region))
              update({
                metric,
                field: '',
                horizon: 0,
                active_mean: false,
                ...(spec ? { compare: false, group: '', grain: '' } : {}),
                share: false,
                diagnose: false,
                ...(payments.includes(metric) ? { group: '', grain: '' } : {}),
              })
            }}
          />
          {needsField(plan.metric) && (
            <Select
              text="指标字段"
              value={plan.field}
              change={(field) => update({ field })}
              options={target}
              empty="请选择"
            />
          )}
          {spec && ['dau', 'wau', 'mau'].includes(plan.field) && (
            <Select
              text="首张指标卡"
              value={plan.active_mean ? 'mean' : 'last'}
              options={{ last: '最后一个周期', mean: '各周期的平均人数' }}
              change={(value) => update({ active_mean: value === 'mean' })}
            />
          )}
          {spec && plan.field === 'retention' && (
            <Select
              text="留存观察日"
              value={String(plan.horizon ?? 0)}
              options={{
                '0': '全部 · D1、3、7、30',
                '1': '次日 D1',
                '3': '第 3 天',
                '7': '第 7 天',
                '30': '第 30 天',
              }}
              change={(val) => update({ horizon: Number(val) })}
            />
          )}
          {spec && ['rolling', 'ltv', 'forecast'].includes(plan.field) && (
            <label className="field">
              {plan.field === 'forecast' ? '预测天数' : '窗口天数'}
              <input
                type="number"
                min={1}
                max={90}
                value={plan.horizon || ''}
                onChange={(e) => update({ horizon: Number(e.target.value) })}
              />
            </label>
          )}
        </div>
        {spec && (
          <p className="note">
            {spec.description}
            {plan.field === 'funnel' && (
              <>
                <br />
                {ds.business?.funnel_steps.join(' → ')}
              </>
            )}
            {plan.field === 'drivers' && ' 默认比较最近 7 天与前 7 天。'}
            {plan.field === 'churn' && ' 至少需要 63 个完整自然日。'}
            {['retention', 'ltv'].includes(plan.field) && ' 日期限定注册人群，后续观察可跨出所选期间。'}
          </p>
        )}
        {time && (
          <>
            <h3>统计期间</h3>
            <div className="small">
              {ds.zone} ·{' '}
              {ds.confirmed
                ? '已确认 ' + ds.start + ' 至 ' + ds.end
                : '覆盖完整性未知，请先到数据设置确认覆盖范围再做环比。'}
            </div>
            <div className="form-grid">
              <label className="field">
                开始日期
                <input
                  type="date"
                  value={plan.start ?? ''}
                  onChange={(e) => update({ start: e.target.value || null })}
                />
              </label>
              <label className="field">
                结束日期（含当天）
                <input
                  type="date"
                  value={plan.end ?? ''}
                  onChange={(e) => update({ end: e.target.value || null })}
                />
              </label>
            </div>
            {!spec && (
              <label className="check">
                <input
                  type="checkbox"
                  checked={plan.compare}
                  disabled={!ds.confirmed}
                  onChange={(e) => update({ compare: e.target.checked, grain: '', diagnose: false })}
                />
                环比上一个完整月或相邻等长期间
              </label>
            )}
            {plan.metric === 'paid' && !plan.compare && (
              <Select
                text="时间趋势"
                value={plan.grain}
                options={grains}
                empty="不展示趋势"
                change={(grain) => update({ grain })}
              />
            )}
            {plan.metric === 'paid' && plan.compare && (
              <>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={plan.diagnose}
                    onChange={(e) => update({ diagnose: e.target.checked })}
                  />
                  诊断支付变化
                </label>
                <p className="note">经核实的支付 GMV 降幅严格超过 10% 时，自动创建本地模拟工单。</p>
              </>
            )}
          </>
        )}
        {!paid && (!spec || spec.group || spec.trend) && (
          <>
            <h3>{spec && !adMetrics.includes(plan.field) ? '分组设置' : '分组与排序'}</h3>
            <div className="form-grid">
              {(!spec || spec.group) && (
                <Select
                  text="分组字段"
                  value={plan.group}
                  options={dimensions}
                  empty={spec && plan.field === 'drivers' ? '自动拆解已映射维度' : '不分组'}
                  change={(group) => update({ group, grain: '', share: false })}
                />
              )}
              {time && (!spec || spec.trend) && (
                <Select
                  text="时间趋势"
                  value={plan.grain}
                  options={grains}
                  empty="不展示趋势"
                  change={(grain) =>
                    update({ grain, group: '', compare: false, diagnose: false, share: false })
                  }
                />
              )}
              {plan.group && (!spec || adMetrics.includes(plan.field)) && (
                <>
                  <Select
                    text="排序"
                    value={plan.order}
                    options={{ desc: '由高到低', asc: '由低到高' }}
                    change={(order) => update({ order })}
                  />
                  <label className="field">
                    显示前几项
                    <input
                      type="number"
                      min={1}
                      max={200}
                      value={plan.limit || ''}
                      onChange={(e) => update({ limit: Number(e.target.value) })}
                    />
                  </label>
                </>
              )}
            </div>
            {plan.group && !spec && allowedShare(plan.metric) && (
              <label className="check">
                <input
                  type="checkbox"
                  checked={plan.share}
                  onChange={(e) => update({ share: e.target.checked })}
                />
                计算各组在筛选后总量中的占比
              </label>
            )}
          </>
        )}
        <h3>筛选条件</h3>
        {filters.map(([field, val], i) => (
          <div className="row filter-row" key={i}>
            <Select
              text="字段"
              value={field}
              options={available}
              empty="请选择"
              change={(v) => edit(filters.map((pair, j) => (i === j ? [v, val] : pair)))}
            />
            <label className="field">
              等于
              <input
                value={val}
                maxLength={150}
                onChange={(e) => edit(filters.map((pair, j) => (i === j ? [field, e.target.value] : pair)))}
              />
            </label>
            <button
              className="icon"
              aria-label="移除筛选"
              onClick={() => edit(filters.filter((_, j) => i !== j))}
            >
              <X size={16} />
            </button>
          </div>
        ))}
        {filters.length < Math.min(available.length, 10) && (
          <button className="button" onClick={() => edit([...filters, [paid ? ds.mapping.region : '', '']])}>
            <Plus size={15} />
            添加筛选
          </button>
        )}
        {error && <p className="note">{error}</p>}
      </div>
      <footer>
        <button
          className="link push"
          onClick={() => {
            set(blank)
            edit([])
          }}
        >
          重置
        </button>
        <button className="button" onClick={close}>
          取消
        </button>
        <button
          className="primary"
          disabled={!!error}
          onClick={() => submit(summary(full, dict).join('，').slice(0, 590), full)}
        >
          开始分析
          <ArrowUpRight size={16} />
        </button>
      </footer>
    </Panel>
  )
}
