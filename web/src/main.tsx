import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  ArrowRight,
  ArrowUp,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Database,
  FileSpreadsheet,
  FlaskConical,
  FolderOpen,
  History as HistoryIcon,
  Laptop,
  LoaderCircle,
  Menu,
  MessageSquareText,
  Network,
  Plus,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Square,
  TicketCheck,
  X,
} from 'lucide-react'
import {
  type Active,
  type Dataset,
  type Status,
  type Dictionary,
  missingFields,
  type Run,
  type Plan,
  type Started,
  type History,
  type Mode,
  type Upload,
  type BatchFile,
  type Combination,
  type Preview,
  type Definition,
  api,
  active,
  count,
  dateText,
  faults,
  isSample,
  message,
  statuses,
  types,
} from './api'
import { Welcome, Brand } from './Welcome'
import { Fields, Panel } from './Fields'
import { BatchImport } from './BatchImport'
import { Conditions } from './Conditions'
import { Library, Model, Records } from './Library'
import { Result, Trace } from './Report'
import './styles.css'

type View = 'sets' | 'tickets' | 'feedback' | 'mode' | 'conditions' | ''
type Task = { title: string; progress: string; run?: Run<unknown>; cancelling?: boolean }
type Sheet = { data: Upload; visits: boolean }

function suggestions(ds: Active, dict: Dictionary) {
  if (ds.kind === 'retail') {
    const year = ds.end?.slice(0, 4) ?? '2011'
    return [
      '11 月销售额比上月怎么样？',
      year + ' 年 11 月正向开票额和发票数环比如何？',
      year + ' 年 11 月按国家统计正向开票额前三名',
    ]
  }
  if (ds.kind === 'taxi')
    return [
      '按上车时间，2024 年 1 月有多少条记录？',
      '2024 年 1 月计价器车费和计收总额分别是多少？',
      '2024 年 1 月按上车区统计记录数前 3 名',
    ]
  if (ds.kind === 'payment')
    return isSample(ds)
      ? ['上周华东支付 GMV 为什么下降？', '上周华东支付 GMV 环比变化多少？', '上周华东渠道转化如何变化？']
      : ['上周支付 GMV 环比如何？', '上周支付 GMV 为什么变化？', '有多少条记录？']
  if (ds.sample === 'growth')
    return [
      '最近 7 天的日活趋势',
      '按渠道查看留存率',
      '转化漏斗各步流失多少人？',
      '复购率是多少？',
      'A/B 实验的转化差异显著吗？',
      '预测用户未来 7 天流失风险',
    ]
  if (ds.sample === 'ads')
    return [
      '按渠道比较广告投放效果',
      '按周看广告点击率趋势',
      '按广告计划统计 ROAS',
      '为什么销售额下降了？',
      '销售额 7 日移动平均',
      '预测未来 14 天销售额',
    ]
  const names = Object.keys(ds.fields),
    num = names.find((k) => ds.fields[k].role === 'number'),
    dim = names.find((k) => ds.fields[k].role === 'dimension')
  const qs = ds.business
    ? ['dau', 'retention', 'funnel', 'ctr', 'repurchase', 'ab', 'forecast']
        .filter((k) => !missingFields(ds, dict, k).length)
        .slice(0, 3)
        .map((k) => dict.metrics[k].name + '怎么样？')
    : []
  qs.push('有多少条记录？')
  if (num) qs.push(num + '的平均值是多少？')
  if (dim) qs.push('按' + dim + '分组，' + (num ? num + '求和' : '统计记录数') + '，排前 5')
  if (ds.mapping.time) qs.push('每天的记录数趋势')
  if (ds.formulae.length) qs.push(ds.formulae[0].name + '是多少？')
  return qs
}

function Intro({
  ds,
  ask,
  settings,
  dict,
}: {
  ds: Active
  ask: (q: string) => void
  settings: () => void
  dict: Dictionary
}) {
  return (
    <div className="intro">
      <div className="file-icon indigo">
        <FileSpreadsheet size={25} />
      </div>
      <h1>{ds.name}</h1>
      <p>
        {types[ds.kind]} · {count(ds.rows)} 行 · {Object.keys(ds.fields).length} 列 · {ds.zone}
      </p>
      <div className="row wrap">
        <span className="small">
          {ds.confirmed ? '已确认覆盖 ' + ds.start + ' 至 ' + ds.end : '期间完整性未知，暂不支持环比'}
        </span>
        <button className="link" onClick={settings}>
          查看字段与口径
          <ChevronRight size={14} />
        </button>
      </div>
      {isSample(ds) && (
        <div className="note">合成支付与访客数据，固定参考日为 2026 年 12 月 22 日。下方可选择故障演练。</div>
      )}
      {ds.kind === 'generic' && (
        <div className="note">
          {['ads', 'growth'].includes(ds.sample) && '合成数据，固定参考日为 2026 年 12 月 22 日。'}
          在“分析条件”选择业务指标、分组和观察天数，或在“数据设置”调整字段映射。
        </div>
      )}
      {ds.kind === 'payment' && (
        <p className="small">经核验的支付 GMV 环比降幅超过 10% 时会自动创建本地模拟工单。</p>
      )}
      <h3>试着问</h3>
      <div className="suggestions">
        {suggestions(ds, dict).map((q) => (
          <button key={q} onClick={() => ask(q)}>
            {q}
            <ArrowUpRight size={17} />
          </button>
        ))}
      </div>
    </div>
  )
}

function App() {
  const [status, statusSet] = useState<Status>()
  const [sets, setsSet] = useState<Dataset[]>([])
  const [history, historySet] = useState<History[]>([])
  const [ds, focus] = useState<Active>()
  const [run, result] = useState<Run>()
  const [parent, previous] = useState<Run>()
  const [mode, changeMode] = useState<Mode>('offline')
  const [task, working] = useState<Task>()
  const [view, show] = useState<View>('')
  const [menu, toggle] = useState(false)
  const [sheet, selectSheet] = useState<Sheet>()
  const [preview, edit] = useState<Preview>()
  const [batch, setBatch] = useState<BatchFile[]>([])
  const [editing, setEditing] = useState<number>()
  const [text, compose] = useState('')
  const [fault, inject] = useState('')
  const [issue, fail] = useState('')
  const [notice, tell] = useState('')
  const file = useRef<HTMLInputElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const area = useRef<HTMLElement>(null)
  const stopping = useRef(false)
  const abort = useRef<AbortController | null>(null)
  const lock = useRef(false)
  const close = () => {
    show('')
    toggle(false)
    fail('')
  }
  const panel = (v: View) => {
    if (!lock.current) {
      close()
      show(v)
    }
  }
  const pickFile = () => {
    if (!lock.current) {
      close()
      file.current?.click()
    }
  }
  const top = () => area.current?.scrollTo(0, 0)
  function clear() {
    close()
    result(undefined)
    previous(undefined)
    compose('')
    inject('')
    tell('')
    top()
  }
  function select(data?: Active) {
    clear()
    focus(data)
    edit(undefined)
    setBatch([])
    setEditing(undefined)
    selectSheet(undefined)
    if (data?.reused) tell('已复用同一份数据与口径。')
  }
  async function refresh() {
    const [items, logs] = await Promise.all([api<Dataset[]>('datasets'), api<History[]>('history')])
    setsSet(items)
    historySet(logs)
  }
  useEffect(() => {
    api<Status>('status')
      .then(statusSet)
      .then(refresh)
      .catch((e) => fail(message(e)))
  }, [])
  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => tell(''), 4000)
    return () => clearTimeout(timer)
  }, [notice])

  async function action(title: string, fn: () => Promise<void>, progress = '准备中…') {
    if (lock.current) return
    lock.current = true
    stopping.current = false
    close()
    tell('')
    working({ title, progress })
    top()
    try {
      await fn()
    } catch (e) {
      if (stopping.current || (e instanceof DOMException && e.name === 'AbortError')) tell('已取消。')
      else fail(message(e))
    } finally {
      lock.current = false
      abort.current = null
      working(undefined)
      refresh().catch((e) => fail(message(e)))
    }
  }
  async function watch<T>(id: string, title: string): Promise<Run<T>> {
    let sent = false
    for (;;) {
      const cancel = stopping.current && !sent
      const record = await api<Run<T>>('runs/' + id + (cancel ? '/cancel' : ''), cancel ? {} : undefined)
      if (cancel) sent = true
      if (!active(record.status)) return record
      working({ title, progress: record.progress, run: record, cancelling: sent })
      await new Promise((resolve) => setTimeout(resolve, 230))
    }
  }
  function stop() {
    stopping.current = true
    abort.current?.abort()
    working((t) => (t ? { ...t, cancelling: true } : t))
  }
  async function inspect(path: 'scan' | 'combine', body: unknown, title: string) {
    const { id } = await api<Started>(path, body)
    const res = await watch<Preview>(id, title)
    if (!res.result || res.status !== 'done') throw Error(res.progress)
    return res.result
  }
  const readTable = (source: Upload, name: string, title: string) =>
    inspect('scan', { file: source.file, name: source.name, sheet: name }, title)
  async function scan(source: Upload, name: string, visits: boolean) {
    const item = await readTable(source, name, '检查 ' + source.name)
    const { profile } = item
    if (visits && preview && status) {
      const mapping = Object.fromEntries(
        Object.entries(status.templates.visits).map(([k, v]) => [
          k,
          profile.fields.some((f) => f.name === v) ? v : '',
        ]),
      )
      edit({
        ...preview,
        visits: profile,
        definition: { ...preview.definition, visits: profile.id, visit_mapping: mapping },
      })
    } else edit(item)
    if (profile.reused) tell('已复用此前完成的全量扫描。')
  }
  async function stage(item: File, title: string) {
    if (item.size > 1000 * 1024 * 1024) throw Error('文件超过 1000 MiB，请拆分后再导入。')
    if (!item.size) throw Error('文件为空，请选择包含数据的文件。')
    if (!/\.(csv|xlsx|parquet)$/i.test(item.name)) throw Error('请选择 CSV、.xlsx 或 Parquet 文件。')
    abort.current = new AbortController()
    working({ title, progress: '正在保存本机快照，检查文件格式…' })
    return api<Upload>('files?name=' + encodeURIComponent(item.name), item, abort.current.signal)
  }
  async function upload(item: File, visits = false) {
    await action(
      '导入 ' + item.name,
      async () => {
        const source = await stage(item, '导入 ' + item.name)
        if (stopping.current) return
        if (source.sheets.length) selectSheet({ data: source, visits })
        else await scan(source, '', visits)
      },
      '正在保存本机快照，检查文件格式…',
    )
  }
  function updateBatch(items: BatchFile[]) {
    fail('')
    setBatch(items)
  }
  function prepare(items: BatchFile[], from = 0, until = items.length) {
    action('检查导入文件', async () => {
      const next = [...items]
      for (let i = from; i < until && !stopping.current; i++) {
        const row: BatchFile = { ...items[i], preview: undefined, error: undefined }
        const title = i + 1 + ' / ' + items.length + ' · ' + row.file.name
        try {
          row.source ??= await stage(row.file, title)
          if (!stopping.current && (!row.source.sheets.length || row.sheet)) {
            row.preview = await readTable(row.source, row.sheet ?? '', title)
          }
        } catch (e) {
          if (!stopping.current) row.error = message(e)
        }
        next[i] = row
      }
      if (stopping.current) tell('已停止。已检查的文件仍可使用。')
      updateBatch(next)
    })
  }
  function uploadFiles(files: File[]) {
    if (files.length === 1) upload(files[0])
    else if (files.length) prepare(files.map((file) => ({ file })))
  }
  const combine = (spec: Combination) =>
    action('核对多表数据', async () => edit(await inspect('combine', spec, '核对多表数据')))
  const saveBatch = () =>
    action('保存独立数据集', async () => {
      const next = [...batch]
      for (const [i, row] of batch.entries()) {
        if (!row.preview || row.saved) continue
        working({ title: '保存独立数据集', progress: i + 1 + ' / ' + batch.length + ' · ' + row.file.name })
        try {
          next[i] = { ...row, saved: await api<Active>('datasets', row.preview.definition), error: undefined }
        } catch (e) {
          next[i] = { ...row, error: message(e) }
        }
      }
      updateBatch(next)
    })
  function closePreview() {
    edit(undefined)
    setEditing(undefined)
    fail('')
  }
  function save(d: Definition) {
    if (editing !== undefined && preview) {
      const next = [...batch]
      next[editing] = { ...next[editing], preview, error: undefined }
      updateBatch(next)
      closePreview()
      return
    }
    action('保存数据与指标', async () => select(await api<Active>('datasets', d)))
  }
  const sample = (name: string) =>
    action('载入示例', async () => {
      const { id } = await api<Started>('samples/' + name, {})
      const item = await watch<{ dataset: Active }>(id, '载入 ' + status?.samples[name])
      if (item.status !== 'done' || !item.result) throw Error(item.progress)
      select(item.result.dataset)
    })
  const settings = () =>
    action('读取字段', async () => {
      const item = await api<Preview>('datasets/' + ds!.id + '/settings')
      item.definition.revision_of = ds!.id
      edit(item)
    })
  const openSet = (id: string) =>
    action('切换数据集', async () => select(await api<Active>('datasets/' + id)))
  const openRun = (id: string) =>
    action('打开历史记录', async () => {
      const item = await watch<unknown>(id, '读取分析')
      const [data, old] = await Promise.all([
        api<Active>('datasets/' + item.dataset),
        item.parent ? api<Run>('runs/' + item.parent) : undefined,
      ])
      select(data)
      result(item as Run)
      previous(old)
    })
  function ask(question: string, plan?: Plan) {
    if (!ds || !question.trim() || lock.current) return
    action(
      question,
      async () => {
        const started = await api<Started>('ask', {
          dataset: ds.id,
          question: question.trim(),
          mode,
          consent: mode === 'live',
          parent: run?.id ?? '',
          fault,
          plan,
        })
        compose('')
        inject('')
        const item = await watch<NonNullable<Run['result']>>(started.id, question)
        previous(run)
        result(item)
      },
      '正在核对问题和数据版本…',
    )
  }
  const blocked = !!task
  const canStop = !!(task?.run || abort.current || task?.progress.includes('本机快照'))
  const canAsk = !!ds && !blocked
  return (
    <div className="app">
      <input
        type="file"
        multiple
        ref={file}
        accept=".csv,.xlsx,.parquet"
        className="hidden-file"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? [])
          e.target.value = ''
          uploadFiles(files)
        }}
      />
      {menu && <button aria-label="关闭侧栏" className="shade" onClick={() => toggle(false)} />}
      <aside className={menu ? 'open' : ''}>
        <button className="brand" onClick={() => select()} disabled={blocked}>
          <Brand />
          数据分析工作台
        </button>
        <button className="primary new" disabled={blocked} onClick={() => select()}>
          <Plus size={18} />
          新建分析
        </button>
        <nav className="library">
          <button disabled={blocked} onClick={() => panel('sets')}>
            <Database />
            数据集{sets.length > 0 && <span>{sets.length}</span>}
          </button>
          <button disabled={blocked} onClick={() => panel('tickets')}>
            <TicketCheck />
            模拟工单
          </button>
          <button disabled={blocked} onClick={() => panel('feedback')}>
            <MessageSquareText />
            待复核反馈
          </button>
        </nav>
        <div className="history-head">
          <HistoryIcon size={15} />
          最近分析
        </div>
        <div className="history">
          {!history.length && <div className="history-empty">提问后，历史记录会出现在这里。</div>}
          {history.map((item) => (
            <button
              key={item.id}
              title={item.question + ' · ' + statuses[item.status]}
              aria-current={run?.id === item.id ? 'page' : undefined}
              onClick={() => openRun(item.id)}
              disabled={blocked}
            >
              <div>{item.question}</div>
              <span>
                {dateText(item.created)}　{statuses[item.status]}
                {item.mode === 'live' ? ' · 在线' : ''}
              </span>
            </button>
          ))}
        </div>
        <div className="sidebar-footer">
          <ShieldCheck size={16} />
          本地单用户工作区
        </div>
      </aside>
      <div className="workspace">
        <header className="row between topbar">
          <div className="row crumb">
            <button className="icon menu" aria-label="打开导航" onClick={() => toggle(true)}>
              <Menu size={19} />
            </button>
            <button className="home" onClick={() => select()} disabled={blocked}>
              工作台
            </button>
            <ChevronRight size={14} />
            {ds ? (
              <button className="dataset" onClick={() => panel('sets')} disabled={blocked}>
                <span>{ds.name}</span>
                <small>v{ds.version}</small>
                <ChevronDown size={14} />
              </button>
            ) : (
              <b>新建分析</b>
            )}
          </div>
          <div className="row tools">
            {ds && (
              <button className="plain" disabled={blocked} onClick={settings} aria-label="数据设置">
                <FolderOpen size={16} />
                <span>数据设置</span>
              </button>
            )}
            <button className={'mode ' + mode} disabled={blocked || !status} onClick={() => panel('mode')}>
              {mode === 'offline' ? <Laptop size={16} /> : <Network size={16} />}
              {mode === 'offline' ? '离线模式' : '真实模型'}
              <ChevronDown size={13} />
            </button>
          </div>
        </header>
        <main ref={area}>
          <div className="content">
            {issue && !preview && !batch.length && (
              <div className="warning row" role="alert">
                <CircleAlert size={18} />
                <span className="grow">{issue}</span>
                <button aria-label="关闭提示" className="icon" onClick={() => fail('')}>
                  <X size={15} />
                </button>
              </div>
            )}
            {blocked ? (
              <div className="working" role="status">
                <div className="row">
                  <LoaderCircle className="spin" size={22} />
                  <h2>{task.title}</h2>
                </div>
                <p>{task.cancelling ? '正在取消…' : task.progress}</p>
                {canStop && (
                  <button className="button" disabled={task.cancelling} onClick={stop}>
                    <Square size={13} />
                    取消任务
                  </button>
                )}
                {task.run && (
                  <details>
                    <summary>查看执行过程</summary>
                    <Trace run={task.run} />
                  </details>
                )}
              </div>
            ) : !status ? (
              <p className="zero">
                <Server />
                {issue ? '连接失败，请检查本地服务并刷新页面。' : '正在连接本地工作台…'}
              </p>
            ) : !ds ? (
              <Welcome choose={pickFile} upload={uploadFiles} sample={sample} />
            ) : !run ? (
              <Intro ds={ds} ask={ask} settings={settings} dict={status.business} />
            ) : (
              <Result
                key={run.id}
                dict={status.business}
                ds={ds}
                run={run}
                parent={parent}
                ask={ask}
                openRun={openRun}
                openTickets={() => panel('tickets')}
                conditions={() => panel('conditions')}
              />
            )}
          </div>
        </main>
        {canAsk && (
          <div className="compose-wrap">
            <div className="composer">
              <textarea
                rows={1}
                maxLength={600}
                aria-label="分析问题"
                placeholder={
                  run?.status === 'clarify'
                    ? '补充年份、口径或条件…'
                    : run
                      ? '继续追问，例如只看某个地区…'
                      : '输入你的分析问题…'
                }
                ref={input}
                value={text}
                onChange={(e) => compose(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    ask(text)
                  }
                }}
              />
              <div className="row">
                <button className="plain" onClick={() => panel('conditions')}>
                  <SlidersHorizontal size={15} />
                  分析条件
                </button>
                {isSample(ds) && mode === 'offline' && (
                  <label className={'fault ' + (fault ? 'injected' : '')}>
                    <FlaskConical size={15} />
                    <span>{fault ? faults[fault] : '故障演练'}</span>
                    <ChevronDown size={12} />
                    <select aria-label="故障演练" value={fault} onChange={(e) => inject(e.target.value)}>
                      {Object.entries(faults).map(([k, v]) => (
                        <option value={k} key={k}>
                          {v}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {run && (
                  <button
                    className="plain reset"
                    onClick={() => {
                      clear()
                      input.current?.focus()
                    }}
                  >
                    <Plus size={15} />
                    另起问题
                  </button>
                )}
                <button
                  className="send"
                  disabled={!text.trim()}
                  aria-label="发送问题"
                  onClick={() => ask(text)}
                >
                  <ArrowUp size={20} />
                </button>
              </div>
            </div>
            <div className="hint">
              {fault
                ? '故障仅用于下一次查询，保留原始样例数据。'
                : mode === 'live'
                  ? '真实模型 · ' + status?.model + '　将发送脱敏问题和必要的聚合信息。'
                  : run
                    ? '追问沿用当前数据版本和已确认条件。按 Shift + Enter 换行。'
                    : '本地计算 · 按 Enter 发送，Shift + Enter 换行'}
            </div>
          </div>
        )}
      </div>
      {view === 'sets' && <Library items={sets} choose={pickFile} open={openSet} close={close} />}
      {view === 'mode' && status && (
        <Model
          status={status}
          mode={mode}
          change={(value) => {
            changeMode(value)
            inject('')
            close()
          }}
          close={close}
        />
      )}
      {view === 'conditions' && ds && status && (
        <Conditions ds={ds} dict={status.business} prior={run?.result?.plan} close={close} submit={ask} />
      )}
      {(view === 'feedback' || view === 'tickets') && <Records kind={view} go={openRun} close={close} />}
      {batch.length > 0 && (
        <BatchImport
          items={batch}
          hidden={blocked || !!preview || !!sheet}
          problem={issue}
          update={updateBatch}
          prepare={prepare}
          settings={(i) => {
            fail('')
            setEditing(i)
            edit(batch[i].preview)
          }}
          combine={combine}
          save={saveBatch}
          open={select}
        />
      )}
      {sheet && !blocked && (
        <Panel title="选择工作表" close={() => selectSheet(undefined)}>
          <div className="scroll">
            <p className="note">每次只分析一张工作表。重叠日期的明细不会自动合并。</p>
            {sheet.data.sheets.map((name) => (
              <button
                key={name}
                className="record row between"
                onClick={() => {
                  selectSheet(undefined)
                  action('检查工作表', () => scan(sheet.data, name, sheet.visits))
                }}
              >
                <FileSpreadsheet size={17} />
                {name}
                <ArrowRight size={16} />
              </button>
            ))}
          </div>
        </Panel>
      )}
      {preview && status && !blocked && !sheet && (
        <Fields
          item={preview}
          sets={sets}
          status={status}
          problem={issue}
          update={edit}
          close={closePreview}
          inBatch={!!batch.length}
          editingFile={editing !== undefined}
          save={save}
          addVisits={(f) => upload(f, true)}
        />
      )}
      {notice && (
        <div role="status" className="toast">
          <Check size={16} />
          {notice}
        </div>
      )}
    </div>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
