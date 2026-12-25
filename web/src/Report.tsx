import { useState } from 'react'
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  BookOpenText,
  ChartColumn,
  ChevronRight,
  CircleCheck,
  CircleHelp,
  ClipboardList,
  Download,
  FileText,
  Flag,
  RotateCcw,
  Table2,
  TicketCheck,
  TriangleAlert,
  Undo2,
} from 'lucide-react'
import { Chart } from './Chart'
import { summary } from './Conditions'
import { Panel, Select, Grid } from './Fields'
import {
  type Active,
  type Report,
  type Run,
  type Claim,
  type Plan,
  type Dictionary,
  type TicketResult,
  format,
  statuses,
  dateText,
  count,
  faults,
  api,
  message,
} from './api'

export function Trace({ run }: { run: Run<unknown> }) {
  const usage = (run.result as Report)?.usage
  const queries = run.trace.filter((s) => s.role === 'SQL' && s.ms !== undefined)
  const zero = Math.min(...queries.map((s) => Date.parse(s.started)))
  const length = Math.max(1, ...queries.map((s) => Date.parse(s.started) - zero + s.ms!))
  const label = (task: string, i: number) =>
    run.trace
      .slice(0, i)
      .reverse()
      .find((x) => x.task === task)?.label
  const labels: Record<string, string> = {
    done: '完成',
    failed: '拦截或失败',
    stopped: '已停止',
    running: '执行中',
  }
  return (
    <>
      <div className="small wrap-any">运行编号　{run.id}</div>
      <div className="trace-summary">
        {dateText(run.created)}　
        {run.mode === 'offline'
          ? '离线规则'
          : (run.result as Report)?.model || (usage?.calls === 0 ? '未调用模型' : '在线模式')}
        {usage && (
          <div>
            共 {count(usage.ms)} ms　工具 {usage.tools} / 20　模型 {usage.calls} / 12　Token{' '}
            {count(usage.tokens)} / 40,000
          </div>
        )}
      </div>
      {queries.length > 1 && (
        <section className="timing">
          <b>查询时间线</b>
          <span className="small">　按实际起止时间排列</span>
          {queries.map((step) => (
            <div className="lane" key={step.task + step.attempt}>
              <span>
                {step.task === 'sales'
                  ? '支付复算'
                  : step.task === 'channels'
                    ? '渠道核对'
                    : step.task === 'by_country'
                      ? '国家核对'
                      : '聚合查询'}
                {step.attempt === 2 ? ' · 重试' : ''}
              </span>
              <div>
                <i
                  style={{
                    left: ((Date.parse(step.started) - zero) / length) * 100 + '%',
                    width: (step.ms! / length) * 100 + '%',
                    background:
                      step.status === 'failed' ? '#c34e35' : step.attempt > 1 ? '#108977' : '#3768db',
                  }}
                />
              </div>
              <span>{count(step.ms!)} ms</span>
            </div>
          ))}
        </section>
      )}
      {run.trace.map((step, i) => (
        <div key={i} className={'trace ' + step.status}>
          <div className="row between">
            <b>{step.label}</b>
            <span className="small">
              {step.ms !== undefined ? count(step.ms) + ' ms' : labels[step.status]}
            </span>
          </div>
          <div className="small">
            {step.role} · {step.task} ·{' '}
            {new Date(step.started).toLocaleTimeString('zh-CN', { hour12: false })} · {labels[step.status]}
            {step.attempt > 1 ? ' · 第 ' + step.attempt + ' 次' : ''}
          </div>
          {step.deps.length > 0 && (
            <div className="small">依赖　{step.deps.map((dep) => label(dep, i) ?? dep).join('、')}</div>
          )}
          {step.reason && <div className="issue">{step.reason}</div>}
          {Object.entries(step.meta).map(([key, val]) => (
            <div className="small wrap-any" key={key}>
              {key === 'check' ? '核对结果' : key}　{String(val)}
            </div>
          ))}
        </div>
      ))}
      {!run.trace.length && <p className="muted">{run.progress}</p>}
    </>
  )
}

function Evidence({ ds, r, initial }: { ds: Active; r: Report; initial: string }) {
  const ids = (r.evidence ?? []).map((e) => e.id)
  const [id, pick] = useState(initial || ids[0] || '定义')
  const item = r.evidence?.find((e) => e.id === id)
  return (
    <>
      <div className="row wrap evidence-nav">
        {[...ids, '定义'].map((i) => (
          <button key={i} aria-pressed={id === i} onClick={() => pick(i)}>
            {i}
          </button>
        ))}
      </div>
      {item ? (
        <article>
          <h3>
            {item.id}　{item.title}
          </h3>
          <p>{item.detail}</p>
          {item.time && <p className="small">查询时间　{new Date(item.time).toLocaleString('zh-CN')}</p>}
          {item.data !== undefined && (
            <>
              <h4>计算依据</h4>
              <pre>{JSON.stringify(item.data, null, 2)}</pre>
            </>
          )}
          {item.sql && (
            <>
              <h4>只读 SQL</h4>
              <pre className="sql">{item.sql}</pre>
              <h4>查询参数</h4>
              <pre>{JSON.stringify(item.params, null, 2)}</pre>
            </>
          )}
        </article>
      ) : (
        <>
          {r.docs?.map((d) => (
            <article className="definition" key={d.title}>
              <b>{d.title}</b>
              <p>{d.text}</p>
              <div className="small">
                {d.source} · v{d.version} · {ds.confirmed ? ds.start + ' 至 ' + ds.end : '覆盖未确认'}
              </div>
            </article>
          ))}
        </>
      )}
      <div className="note wrap-any">
        <b>
          {ds.name} · v{ds.version}
        </b>
        <br />
        {ds.source} {ds.sheet} · {count(ds.rows)} 行<br />
        {ds.zone} ·{' '}
        {ds.confirmed ? ds.confirmed_by + '于 ' + dateText(ds.confirmed_at) + ' 确认覆盖' : '完整性未知'}
        <div className="small">数据版本　{ds.id}</div>
      </div>
    </>
  )
}

function FeedbackForm({ id, claim, close }: { id: string; claim: Claim; close: () => void }) {
  const [category, choose] = useState('数字有误')
  const [note, set] = useState('')
  const [error, fail] = useState('')
  const [sent, finish] = useState(false)
  const [saving, busy] = useState(false)
  async function send() {
    busy(true)
    try {
      await api('feedback', { run: id, claim: claim.id, category, note })
      finish(true)
    } catch (e) {
      fail(message(e))
    } finally {
      busy(false)
    }
  }
  return (
    <Panel title={sent ? '反馈已记录' : '反馈这条结论'} close={close}>
      <div className="scroll">
        <p className="note">
          {claim.id}　{claim.text}
        </p>
        {sent ? (
          <p>已加入本机待复核列表，原报告和指标定义保持不变。</p>
        ) : (
          <>
            <Select
              text="问题类型"
              value={category}
              options={['数字有误', '口径不符', '依据不足', '建议无关']}
              change={choose}
            />
            <label className="field">
              补充说明（可选）
              <textarea
                rows={3}
                value={note}
                onChange={(e) => set(e.target.value)}
                maxLength={500}
                placeholder="例如，应该按支付时间筛选"
              />
            </label>
            {error && <p className="warning">{error}</p>}
          </>
        )}
      </div>
      <footer>
        <button className="button" onClick={close}>
          {sent ? '关闭' : '取消'}
        </button>
        {!sent && (
          <button className="primary" disabled={saving} onClick={send}>
            保存反馈
          </button>
        )}
      </footer>
    </Panel>
  )
}

function Receipt({ item, open }: { item: TicketResult; open: () => void }) {
  const [receipt, set] = useState(item)
  const [issue, fail] = useState('')
  async function recover() {
    try {
      set(await api<TicketResult>('tickets/receipt/' + item.key))
      fail('')
    } catch (e) {
      fail(message(e))
    }
  }
  return (
    <div className={'receipt ' + receipt.status}>
      <TicketCheck size={19} />
      <div className="grow">
        <strong>模拟工单 {receipt.number}</strong>　{receipt.reason}
        {issue && <div className="issue">{issue}</div>}
      </div>
      {receipt.status === 'pending' && (
        <button className="link" onClick={recover}>
          核对回执
        </button>
      )}
      {receipt.number && (
        <button className="link" onClick={open}>
          查看工单 <ChevronRight size={13} />
        </button>
      )}
    </div>
  )
}

const kinds: Record<string, string> = {
  fact: '已核实',
  estimate: '预测',
  reason: '拆解',
  limit: '限制',
  advice: '建议',
  interpretation: '模型解读',
}
export function Result({
  run,
  ds,
  dict,
  parent,
  ask,
  openRun,
  openTickets,
  conditions,
}: {
  run: Run
  ds: Active
  dict: Dictionary
  parent?: Run
  ask: (q: string, p?: Plan) => void
  openRun: (id: string) => void
  openTickets: () => void
  conditions: () => void
}) {
  const [side, show] = useState('')
  const [selected, feedback] = useState<Claim | null>(null)
  const [index, view] = useState(0)
  const r = run.result
  const p = r?.plan
  const complete = ['partial', 'done'].includes(run.status) && r && !r.definition && p
  const isTable = complete && index === r.charts.length
  const old = parent?.result?.plan
  const current = p ? summary(p, dict) : []
  const prior = old ? summary(old, dict) : []
  const removed = prior.filter((i) => !current.includes(i))
  function filter(field: string, val: string) {
    if (p)
      ask('只看 ' + field + ' = ' + val, {
        ...p,
        filters: { ...p.filters, [field]: val },
        group: '',
        share: false,
      })
  }
  function refs(c: Claim) {
    return (
      <span className="refs">
        {c.refs.map((id) => (
          <button key={id} title={'查看证据 ' + id} onClick={() => show(id)}>
            {id}
          </button>
        ))}
        <button aria-label={'反馈 ' + c.id} title="反馈这条结论" className="flag" onClick={() => feedback(c)}>
          <Flag size={13} />
        </button>
      </span>
    )
  }
  return (
    <div className="result">
      <div className="row between wrap question-meta">
        <span className="row wrap">
          <span className={'status ' + run.status}>{statuses[run.status]}</span>
          {dateText(run.created)} · {run.mode === 'offline' ? '离线规则' : r?.model || '在线模式'}
          {r?.fault && ' · 演练 ' + faults[r.fault]}
        </span>
        <div className="row">
          {run.parent && (
            <button className="plain" onClick={() => openRun(run.parent)}>
              <Undo2 size={15} />
              上一轮
            </button>
          )}
          <button className="plain" onClick={() => show('trace')}>
            <Activity size={15} />
            执行过程
          </button>
        </div>
      </div>
      <h1>{run.question}</h1>
      {complete ? (
        <>
          {p && (
            <div className="row wrap criteria">
              {current.map((s, i) => (
                <span key={i} className={old && !prior.includes(s) ? 'added' : ''}>
                  {old && !prior.includes(s) ? '+ ' : ''}
                  {s}
                </span>
              ))}
              {p.compare && r.periods?.length === 2 && <span>基期 {r.periods[0].join(' 至 ')}</span>}
              {removed.map((s, i) => (
                <del key={'old' + i}>{s}</del>
              ))}
              <button className="link" onClick={conditions}>
                调整条件
              </button>
            </div>
          )}
          <div className="row between wrap report-head">
            <h2>{r.title}</h2>
            <div className="row wrap actions">
              <button className="plain" onClick={() => show('定义')}>
                <BookOpenText size={16} />
                口径与证据
              </button>
              <a className="plain" href={'/api/runs/' + run.id + '/export/html'} download>
                <FileText size={16} />
                报告
              </a>
              <a className="plain" href={'/api/runs/' + run.id + '/export/csv'} download>
                <Download size={15} />
                CSV
              </a>
            </div>
          </div>
          {run.status === 'partial' && (
            <div className="warning row">
              <TriangleAlert size={17} />
              部分完成，以下只列出已核实的数据。请查看“限制”说明。
            </div>
          )}
          {p.metric === 'business' && ['forecast', 'churn'].includes(p.field) && (
            <div className="note">预测结果 · 已核验计算过程，实际表现仍需等待未来数据验证。</div>
          )}
          <div className="kpis">
            {r.kpis.map((k) => {
              const pc = k.unit === '%'
              const change = pc ? k.change : k.rate
              const up = Number(change) > 0
              const delta = change === null ? null : pc ? Number(change) : Number(change) * 100
              return (
                <button
                  className="metric"
                  key={k.label}
                  onClick={() => show(k.ref)}
                  title={'查看 ' + k.ref + ' 依据'}
                >
                  <span>
                    {k.label}
                    <ChevronRight size={13} />
                  </span>
                  <strong>{format(k.value, k.unit)}</strong>
                  {(p?.compare || k.before !== null) && (
                    <span className="baseline">
                      {delta === null ? (
                        <span>变化率无定义</span>
                      ) : (
                        <b className={delta === 0 ? '' : up ? 'positive' : 'negative'}>
                          {delta !== 0 && (up ? <ArrowUpRight size={14} /> : <ArrowDownRight size={14} />)}
                          {format(Math.abs(delta), pc ? ' 个百分点' : '%')}
                        </b>
                      )}{' '}
                      基期 {format(k.before, k.unit)}
                    </span>
                  )}
                </button>
              )
            })}
          </div>
          <div className="findings">
            {r.claims.map((c) => (
              <div className={'claim ' + c.kind} key={c.id}>
                <span>{kinds[c.kind]}</span>
                <div>
                  {c.text} {refs(c)}
                </div>
              </div>
            ))}
          </div>
          {r.ticket.status !== 'na' && <Receipt item={r.ticket} open={openTickets} />}
          <section className="visual">
            <nav className="tabs">
              {r.charts.map((c, i) => (
                <button key={i} aria-pressed={i === index} onClick={() => view(i)}>
                  <ChartColumn size={15} />
                  {c.title}
                </button>
              ))}
              <button aria-pressed={isTable} onClick={() => view(r.charts.length)}>
                <Table2 size={15} />
                数据表
              </button>
            </nav>
            {isTable ? (
              r.tables.map((t) => (
                <div key={t.title} className="result-table">
                  <h3>{t.title}</h3>
                  <Grid rows={t.rows} headers={t.columns} />
                </div>
              ))
            ) : (
              <Chart key={index} chart={r.charts[index]} filter={filter} />
            )}
          </section>
          <div className="row between wrap end-tools">
            <button className="plain" onClick={() => show('E1')}>
              <ClipboardList size={16} />
              查看计算依据
            </button>
            <button className="plain" onClick={() => ask(run.question, p)}>
              <RotateCcw size={15} />
              以相同条件重跑
            </button>
          </div>
        </>
      ) : (
        <div className="empty-result">
          {r?.definition ? (
            <BookOpenText size={25} />
          ) : run.status === 'clarify' ? (
            <CircleHelp size={26} />
          ) : run.status === 'cancelled' ? (
            <CircleCheck size={24} />
          ) : (
            <TriangleAlert size={24} />
          )}
          <h2>{r?.message || run.progress}</h2>
          {r?.definition &&
            r.docs.map((d) => (
              <article className="definition" key={d.title}>
                <b>{d.title}</b>
                <p>{d.text}</p>
                <div className="small">
                  {d.source} · v{d.version}
                </div>
              </article>
            ))}
          <div className="row wrap">
            {r?.choices?.map((choice) => (
              <button key={choice} className="button" onClick={() => ask(choice)}>
                {choice}
              </button>
            ))}
            {['failed', 'cancelled'].includes(run.status) && (
              <button className="button" onClick={() => ask(run.question)}>
                <RotateCcw size={16} />
                重试
              </button>
            )}
            <button className="link" onClick={conditions}>
              选择分析条件
            </button>
            {!!r?.docs?.length && (
              <button className="link" onClick={() => show('定义')}>
                查看口径
              </button>
            )}
          </div>
        </div>
      )}
      {side && (
        <Panel title={side === 'trace' ? '执行过程' : '口径与证据'} size="drawer" close={() => show('')}>
          <div className="scroll">
            {side === 'trace' ? <Trace run={run} /> : r && <Evidence r={r} ds={ds} initial={side} />}
          </div>
        </Panel>
      )}
      {selected && <FeedbackForm id={run.id} claim={selected} close={() => feedback(null)} />}
    </div>
  )
}
