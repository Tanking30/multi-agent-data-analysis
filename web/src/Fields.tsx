import { useState, useRef, useEffect, type ReactNode } from 'react'
import { Check, ChevronDown, Plus, X, Upload, FileSpreadsheet, AlertCircle } from 'lucide-react'
import {
  type Definition,
  type Preview,
  type Profile,
  type Dataset,
  type Kind,
  type Formula,
  type Status,
  type Field,
  type Business,
  type Dictionary,
  missingFields,
  types,
  count,
} from './api'

export function Panel({
  title,
  close,
  children,
  size = '',
}: {
  title: string
  close: () => void
  children: ReactNode
  size?: string
}) {
  const element = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = element.current!
    node.showModal()
    return () => node.close()
  }, [])
  return (
    <dialog
      ref={element}
      className={size}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
      onClick={(e) => {
        if (e.target === element.current) close()
      }}
    >
      <div className="panel-body">
        <header className="row between">
          <h2>{title}</h2>
          <button className="icon" aria-label="关闭" onClick={close}>
            <X size={20} />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  )
}

export function Select({
  text,
  value,
  change,
  options,
  empty,
  disabled,
}: {
  text: string
  value: string
  change: (s: string) => void
  options: string[] | Record<string, string>
  empty?: string
  disabled?: boolean
}) {
  const entries = Array.isArray(options) ? options.map((s) => [s, s]) : Object.entries(options)
  return (
    <label className="field">
      {text}
      <span className="select-control">
        <select value={value} onChange={(e) => change(e.target.value)} disabled={disabled} aria-label={text}>
          {empty !== undefined && <option value="">{empty}</option>}
          {entries.map(([id, label]) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </select>
        <ChevronDown size={14} />
      </span>
    </label>
  )
}

export function Grid({ headers, rows }: { headers: string[]; rows: (string | number | null)[][] }) {
  return (
    <div className="grid-table" tabIndex={0}>
      <table>
        <thead>
          <tr>
            {headers.map((v, i) => (
              <th key={i}>{v}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((v, j) => (
                <td key={j} title={String(v ?? '空值')}>
                  {v ?? <span className="muted">—</span>}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const roles = { number: '数值', time: '时间', id: '标识符', dimension: '类别', private: '受限' }
const labels: Record<string, string> = {
  time: '时间字段',
  invoice: '发票号',
  qty: '数量',
  price: '单价',
  product: '商品',
  country: '客户所在国',
  payment: '支付流水',
  user: '用户标识',
  region: '地区',
  currency: '币种字段',
  status: '支付状态',
  amount: '实付金额',
  channel: '渠道',
  fare: '计价器车费',
  total: '计收总额',
  location: '上车区',
}
const emptyFormula: Formula = { name: '', left: '', right: '', op: '/', unit: '', scope: 'totals' }
const pages = ['口径与映射', '数据预览', '字段检查', '自定义指标']

function BusinessEditor({
  d,
  allowed,
  dict,
  set,
}: {
  d: Definition
  allowed: string[]
  dict: Dictionary
  set: (patch: Partial<Definition>) => void
}) {
  const b = d.business ?? dict.defaults
  const update = (patch: Partial<Business>) => set({ business: { ...b, ...patch } })
  function mapping(keys: string[]) {
    return keys.map((k) => (
      <Select
        key={k}
        text={dict.labels[k]}
        value={b.columns[k] ?? ''}
        options={allowed}
        empty="未映射"
        change={(val) => {
          const columns = { ...b.columns }
          if (val) columns[k] = val
          else delete columns[k]
          update({ columns })
        }}
      />
    ))
  }
  return (
    <>
      <p className="note">
        按列名建议映射，可逐项修改或清空。请在“口径与映射”检查时间字段和完整覆盖范围。业务指标只读取当前数据版本。
      </p>
      <h3>用户与事件</h3>
      <div className="form-grid triple">{mapping(['user', 'registered', 'event'])}</div>
      <div className="form-grid">
        <label className="field">
          活跃事件（逗号分隔）
          <input
            placeholder="留空即全部事件"
            value={b.active_events.join('，')}
            onChange={(e) => update({ active_events: e.target.value ? e.target.value.split(/[,，]/) : [] })}
          />
        </label>
        <label className="field">
          漏斗步骤（按顺序，逗号分隔）
          <input
            value={b.funnel_steps.join('，')}
            onChange={(e) => update({ funnel_steps: e.target.value.split(/[,，]/) })}
          />
        </label>
      </div>
      <p className="small">
        留存看注册后第 1、3、7、30 天当天是否活跃。漏斗按所选期间同一用户的事件时间严格递增匹配，支持 2 至 12
        步。
      </p>
      <h3>成交与销售</h3>
      <div className="form-grid triple">
        {mapping(['order', 'amount', 'status'])}
        <label className="field">
          成交事件值
          <input value={b.purchase_event} onChange={(e) => update({ purchase_event: e.target.value })} />
        </label>
        <label className="field">
          成功支付的状态值
          <input value={d.success_value} onChange={(e) => set({ success_value: e.target.value })} />
        </label>
        <label className="field">
          金额币种
          <input
            value={d.currency}
            maxLength={3}
            onChange={(e) => set({ currency: e.target.value.toUpperCase() })}
          />
        </label>
      </div>
      <p className="small">
        映射事件或状态时仅取符合上方取值的成交记录。订单号对应整笔订单，商品明细请先按订单汇总。未映射订单号时，销售额按行累加。
      </p>
      <h3>拆解维度与广告投放</h3>
      <div className="form-grid triple">
        {mapping([
          'channel',
          'campaign',
          'region',
          'product',
          'impressions',
          'clicks',
          'cost',
          'conversions',
          'revenue',
        ])}
      </div>
      <p className="small">
        投放指标用总量相除。请分别确认广告归因收入和全渠道销售额，确保币种和广告归因窗口一致。
      </p>
      <h3>A/B 转化实验</h3>
      <div className="form-grid">
        {mapping(['variant', 'outcome'])}
        <label className="field">
          对照组取值
          <input value={b.control} onChange={(e) => update({ control: e.target.value })} />
        </label>
        <label className="field">
          实验组取值
          <input value={b.treatment} onChange={(e) => update({ treatment: e.target.value })} />
        </label>
      </div>
      <h3>检查指标口径</h3>
      <p className="small">此处只检查字段与覆盖设置，数据质量及样本量在分析时核对。</p>
      {Object.entries(dict.metrics).map(([key, spec]) => {
        const missing = missingFields(d, dict, key)
        return (
          <div className="metric-check" key={key}>
            <b>{spec.name}</b>
            <span>{spec.description}</span>
            <small className={missing.length ? 'muted' : 'positive'}>
              {missing.length ? '需补充 ' + missing.join('、') : '已映射'}
            </small>
          </div>
        )
      })}
    </>
  )
}

function Sources({ profile }: { profile: Profile }) {
  const info = profile.combination!
  const main = info.sources[0].rows
  const join = info.mode === 'join'
  return (
    <div className="note sources">
      <b>
        {join
          ? '主表 ' + count(main) + ' 行 → 关联后 ' + count(profile.rows) + ' 行'
          : info.sources.length + ' 张表按列名追加，共 ' + count(profile.rows) + ' 行，未去重'}
      </b>
      {info.sources.map((source, i) => {
        const rule = info.joins[i - 1]
        return (
          <div key={source.id}>
            {join && (i ? '附表 ' + i + ' · ' : '主表 · ')}
            {source.name} {source.sheet} · {count(source.rows)} 行
            {rule && (
              <>
                <div>
                  {rule.kind === 'left' ? '左连接' : '内连接'} ·{' '}
                  {rule.keys.map(([a, b]) => a + ' = ' + b).join(' 且 ')}
                </div>
                匹配原主表 {count(rule.matched)} / {count(main)} 行（
                {((100 * rule.matched) / main).toFixed(2)}%）
                <span className={rule.matched !== main ? 'batch-error' : ''}>
                  {' '}
                  · 未匹配 {count(main - rule.matched)} 行
                </span>
                {Object.entries(rule.renamed).map(([a, b]) => (
                  <div key={a}>
                    同名列 {a} 已改为 {b}
                  </div>
                ))}
              </>
            )}
          </div>
        )
      })}
    </div>
  )
}

export function Fields({
  item,
  sets,
  status,
  close,
  save,
  addVisits,
  update,
  problem,
  inBatch,
  editingFile,
}: {
  item: Preview
  sets: Dataset[]
  status: Status
  close: () => void
  save: (d: Definition) => void
  addVisits: (file: File) => void
  update: (v: Preview) => void
  problem: string
  inBatch: boolean
  editingFile: boolean
}) {
  const { definition: d, profile: p, visits } = item
  const [tab, go] = useState(p.combination ? 1 : 0)
  const fields = p.fields.map((f) => f.name)
  const numbers = fields.filter((n) => d.fields[n].role === 'number')
  const allowed = fields.filter((n) => d.fields[n].role !== 'private')
  const visitFields = visits?.fields.filter((f) => f.role !== 'private').map((f) => f.name) ?? []
  const set = (patch: Partial<Definition>) => update({ ...item, definition: { ...d, ...patch } })
  const setField = (name: string, patch: Partial<Field>) => {
    const fields = { ...d.fields, [name]: { ...d.fields[name], ...patch } }
    if (patch.role === 'private' && d.business) {
      const columns = Object.fromEntries(Object.entries(d.business.columns).filter(([, v]) => v !== name))
      set({
        fields,
        business: { ...d.business, columns },
        mapping: d.mapping.time === name ? { ...d.mapping, time: '' } : d.mapping,
      })
    } else set({ fields })
  }
  const formula = (i: number, patch: Partial<Formula>) =>
    set({ formulae: d.formulae.map((f, j) => (i === j ? { ...f, ...patch } : f)) })
  const available = sets.filter((s) => s.kind === d.kind)
  function changeKind(kind: Kind) {
    const mapping: Record<string, string> = {}
    for (const [key, val] of Object.entries(status.templates[kind]))
      mapping[key] = fields.includes(val) ? val : ''
    if (!mapping.time) mapping.time = d.mapping.time ?? ''
    set({
      kind,
      mapping,
      business: kind === 'generic' ? (d.business ?? status.business.defaults) : undefined,
      visits: kind === 'payment' ? (visits?.id ?? '') : '',
      revision_of: '',
      visit_mapping: kind === 'payment' ? d.visit_mapping : {},
    })
  }
  const errors = p.fields.filter((f) => f.invalid > 0)
  return (
    <Panel title="数据与指标设置" close={close} size="wide">
      <div className="file-summary">
        <FileSpreadsheet size={22} />
        <b>{p.name}</b>
        {p.sheet && <span>{p.sheet}</span>}{' '}
        <span>
          {count(p.rows)} 行 · {fields.length} 列
        </span>
      </div>
      <nav className="tabs">
        {(d.kind === 'generic' ? [...pages, '业务指标'] : pages).map((x, i) => (
          <button key={x} aria-pressed={tab === i} onClick={() => go(i)}>
            {x}
          </button>
        ))}
      </nav>
      <div className="scroll">
        {tab === 4 && <BusinessEditor d={d} allowed={allowed} dict={status.business} set={set} />}
        {tab === 0 && (
          <>
            <div className="form-grid">
              <label className="field">
                数据集名称
                <input value={d.name} maxLength={90} onChange={(e) => set({ name: e.target.value })} />
              </label>
              <Select text="分析模板" value={d.kind} options={types} change={(v) => changeKind(v as Kind)} />
              <Select
                text="数据更新方式"
                value={d.revision_of ?? ''}
                empty="新建或复用相同内容"
                options={Object.fromEntries(
                  available.map((x) => [x.id, '修订 · ' + x.name + ' v' + x.version]),
                )}
                change={(v) => set({ revision_of: v })}
              />
              <label className="field">
                数据时区
                <input value={d.zone} onChange={(e) => set({ zone: e.target.value })} />
              </label>
            </div>
            <h3>字段映射</h3>
            <div className="form-grid triple">
              {Object.keys(d.kind === 'generic' ? { time: '' } : status.templates[d.kind]).map((k) => (
                <Select
                  key={k}
                  text={labels[k]}
                  value={d.mapping[k] ?? ''}
                  change={(v) => set({ mapping: { ...d.mapping, [k]: v } })}
                  options={allowed}
                  empty={d.kind === 'generic' || ['country', 'product'].includes(k) ? '不使用' : '请选择'}
                />
              ))}
              {d.kind !== 'generic' && (
                <label className="field">
                  金额币种
                  <input
                    value={d.currency}
                    maxLength={3}
                    onChange={(e) => set({ currency: e.target.value.toUpperCase() })}
                  />
                </label>
              )}
              {d.kind === 'payment' && (
                <label className="field">
                  成功支付的状态值
                  <input value={d.success_value} onChange={(e) => set({ success_value: e.target.value })} />
                </label>
              )}
            </div>
            {d.kind === 'payment' && (
              <>
                <h3>
                  渠道访客表 <small>可选</small>
                </h3>
                <p className="muted">
                  每期每位访客只归属一个渠道。系统按访客与支付用户核对渠道，不直接拼接两张明细表。
                </p>
                <div className="row wrap">
                  <label className="button">
                    <Upload size={15} />
                    {visits ? '更换访客表' : '添加访客表'}
                    <input
                      type="file"
                      className="hidden-file"
                      accept=".csv,.xlsx,.parquet"
                      onChange={(e) => {
                        if (e.target.files?.[0]) addVisits(e.target.files[0])
                      }}
                    />
                  </label>
                  {visits && (
                    <>
                      <span>
                        {visits.name} · {count(visits.rows)} 行
                      </span>
                      <button
                        className="link"
                        onClick={() =>
                          update({ profile: p, definition: { ...d, visits: '', visit_mapping: {} } })
                        }
                      >
                        解除关联
                      </button>
                    </>
                  )}
                </div>
                {visits && (
                  <div className="form-grid">
                    {Object.keys(status.templates.visits).map((k) => (
                      <Select
                        key={k}
                        text={'访问表 · ' + labels[k]}
                        value={d.visit_mapping[k] ?? ''}
                        options={visitFields}
                        empty="请选择"
                        change={(v) => set({ visit_mapping: { ...d.visit_mapping, [k]: v } })}
                      />
                    ))}
                  </div>
                )}
              </>
            )}
            <h3>数据覆盖</h3>
            {d.kind === 'generic' && (
              <p className="note">
                要分析留存、转化、广告或预测，请先
                <button className="link" onClick={() => go(4)}>
                  检查业务指标映射
                </button>
                。
              </p>
            )}
            <label className="check">
              <input
                type="checkbox"
                checked={d.confirmed}
                onChange={(e) => set({ confirmed: e.target.checked })}
              />
              确认以下范围内的数据已经到齐
            </label>
            {d.confirmed ? (
              <div className="form-grid">
                <label className="field">
                  覆盖开始
                  <input
                    type="date"
                    value={d.start ?? ''}
                    onChange={(e) => set({ start: e.target.value || null })}
                  />
                </label>
                <label className="field">
                  覆盖结束（含当天）
                  <input
                    type="date"
                    value={d.end ?? ''}
                    onChange={(e) => set({ end: e.target.value || null })}
                  />
                </label>
              </div>
            ) : (
              <p className="note">完整性未知时可以查数，不计算环比或触发工单。</p>
            )}
            {errors.length > 0 && (
              <p className="warning">
                检测到 {errors.length} 个字段存在格式不一致的值。请在“字段检查”中核对。
              </p>
            )}
            {d.kind === 'retail' && (
              <p className="note">
                正向开票额只统计非冲销且数量、单价为正的行。多张表不会自动合并。开票金额不代表实收。
              </p>
            )}
            {d.kind === 'payment' && (
              <p className="note">
                支付时间决定归属。成功流水去重，后续退款不回冲。已核实的支付 GMV 环比降幅超过 10%
                将自动创建本地模拟工单。
              </p>
            )}
          </>
        )}
        {tab === 1 && (
          <>
            {p.combination && <Sources profile={p} />}
            <p>预览前 {p.preview.length} 行 · 计算使用完整数据集</p>
            <Grid
              headers={fields}
              rows={p.preview.map((r) =>
                r.map((v, i) => (d.fields[fields[i]].role === 'private' ? '••••' : v)),
              )}
            />
          </>
        )}
        {tab === 2 && (
          <>
            <p className="muted">编号保留前导零。唯一值为近似值，可用于判断重复风险。受限列不能参与分析。</p>
            {p.fields.map((f) => (
              <div className="field-row" key={f.name}>
                <div>
                  <b>{f.name}</b>
                  <div className="small">
                    {f.dtype} · 空值 {count(f.empty)} · 唯一值约 {count(f.distinct)}
                    {f.invalid > 0 ? ' · 格式异常 ' + f.invalid : ''}
                  </div>
                  {f.min && (
                    <div className="small">
                      {f.min} 至 {f.max}
                    </div>
                  )}
                </div>
                <Select
                  text="角色"
                  value={d.fields[f.name].role}
                  options={roles}
                  disabled={f.role === 'private'}
                  change={(v) => setField(f.name, { role: v })}
                />
                <label className="field">
                  别名
                  <input
                    value={d.fields[f.name].alias}
                    placeholder="中文含义"
                    onChange={(e) => setField(f.name, { alias: e.target.value })}
                  />
                </label>
                <label className="field">
                  单位
                  <input
                    value={d.fields[f.name].unit}
                    placeholder="可选"
                    onChange={(e) => setField(f.name, { unit: e.target.value })}
                  />
                </label>
              </div>
            ))}
          </>
        )}
        {tab === 3 && (
          <>
            <p className="muted">
              用两个数值字段登记指标。除法的单位填 % 时自动乘以 100，分母为零时结果无定义。
            </p>
            {d.formulae.map((f, i) => (
              <section className="formula" key={i}>
                <div className="form-grid triple">
                  <label className="field">
                    指标名
                    <input value={f.name} onChange={(e) => formula(i, { name: e.target.value })} />
                  </label>
                  <Select
                    text="计算顺序"
                    value={f.scope}
                    change={(v) => formula(i, { scope: v })}
                    options={{ totals: '先合计再运算', row_sum: '先逐行运算再合计' }}
                  />
                  <label className="field">
                    单位
                    <input value={f.unit} onChange={(e) => formula(i, { unit: e.target.value })} />
                  </label>
                  <Select
                    text="字段一"
                    value={f.left}
                    change={(v) => formula(i, { left: v })}
                    options={numbers}
                    empty="请选择"
                  />
                  <Select
                    text="运算"
                    value={f.op}
                    change={(v) => formula(i, { op: v })}
                    options={['+', '-', '*', '/']}
                  />
                  <Select
                    text="字段二"
                    value={f.right}
                    change={(v) => formula(i, { right: v })}
                    options={numbers}
                    empty="请选择"
                  />
                </div>
                <div className="row between">
                  <b>
                    {f.scope === 'totals'
                      ? '合计(' + f.left + ') ' + f.op + ' 合计(' + f.right + ')'
                      : '合计(' + f.left + ' ' + f.op + ' ' + f.right + ')'}
                    {f.op === '/' && ['%', '％'].includes(f.unit) ? ' × 100（百分比）' : ''}
                  </b>
                  <button
                    className="link"
                    onClick={() => set({ formulae: d.formulae.filter((_, j) => i !== j) })}
                  >
                    移除公式
                  </button>
                </div>
              </section>
            ))}
            <button
              className="button"
              disabled={!numbers.length}
              onClick={() => set({ formulae: [...d.formulae, { ...emptyFormula }] })}
            >
              <Plus size={17} />
              添加指标
            </button>
          </>
        )}
      </div>
      {problem && (
        <div className="warning row">
          <AlertCircle size={16} />
          {problem}
        </div>
      )}
      <footer>
        <button className="button" onClick={close}>
          {inBatch ? '返回文件列表' : '取消'}
        </button>
        <button className="primary" onClick={() => save(d)}>
          <Check size={16} />
          {editingFile ? '保留设置' : '确认并分析'}
        </button>
      </footer>
    </Panel>
  )
}
