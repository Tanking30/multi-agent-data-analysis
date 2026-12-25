import { useState } from 'react'
import { Check, FileSpreadsheet, Plus, Rows3, Columns3, Files, X } from 'lucide-react'
import { type Active, type BatchFile, type Combination, type Join, count, types } from './api'
import { Panel, Select } from './Fields'

const modes = [
  ['separate', '独立导入', Files, '每个文件单独保存。可逐个检查设置，保存后在“数据集”中切换。'],
  [
    'append',
    '上下追加',
    Rows3,
    '按首表列名对齐，列顺序可以不同。保留全部明细，请检查各文件是否存在重叠记录。',
  ],
  ['join', '左右关联', Columns3, '各附表分别与主表匹配。按文本精确匹配，保留前导零。附表键必须唯一且非空。'],
] as const

const fields = (item: BatchFile, restricted = false) =>
  Object.entries(item.preview!.definition.fields)
    .filter(([, f]) => (f.role === 'private') === restricted)
    .map(([name]) => name)

function LinkFields({
  index,
  main,
  other,
  value,
  change,
}: {
  index: number
  main: BatchFile
  other: BatchFile
  value: Join
  change: (next: Join) => void
}) {
  const { keys } = value
  function setKey(i: number, side: number, field: string) {
    const next = keys.slice()
    next[i] = [...keys[i]]
    next[i][side] = field
    change({ ...value, keys: next })
  }
  return (
    <section className="join-rule">
      <div className="row between wrap">
        <b className="wrap-any">
          附表 {index} · {other.file.name}
        </b>
        <Select
          text="关联方式"
          value={value.kind}
          options={{ left: '左连接 · 保留主表全部行', inner: '内连接 · 只保留匹配行' }}
          change={(kind) => change({ ...value, kind: kind as Join['kind'] })}
        />
      </div>
      {keys.map(([left, right], i) => (
        <div className="row filter-row" key={i}>
          <Select
            text="主表字段"
            value={left}
            empty="请选择"
            options={fields(main)}
            change={(field) => setKey(i, 0, field)}
          />
          <span className="equals">=</span>
          <Select
            text="附表字段"
            value={right}
            empty="请选择"
            options={fields(other)}
            change={(field) => setKey(i, 1, field)}
          />
          {keys.length > 1 && (
            <button
              className="icon"
              aria-label={'移除条件 ' + (i + 1)}
              onClick={() => change({ ...value, keys: keys.filter((_, j) => j !== i) })}
            >
              <X size={16} />
            </button>
          )}
        </div>
      ))}
      <button className="link" onClick={() => change({ ...value, keys: [...keys, ['', '']] })}>
        <Plus size={15} />
        添加匹配字段
      </button>
    </section>
  )
}

export function BatchImport({
  items,
  hidden,
  problem,
  update,
  prepare,
  settings,
  combine,
  save,
  open,
}: {
  items: BatchFile[]
  hidden: boolean
  problem: string
  update: (items: BatchFile[]) => void
  prepare: (items: BatchFile[], from: number, until?: number) => void
  settings: (index: number) => void
  combine: (spec: Combination) => void
  save: () => void
  open: (data: Active) => void
}) {
  const [mode, choose] = useState<'separate' | Combination['mode']>('separate')
  const [primary, select] = useState(0)
  const [links, configure] = useState<Record<number, Join>>({})
  if (hidden) return null
  const separate = mode === 'separate'
  const ready = items.every((x) => x.preview)
  const saved = items.filter((x) => x.saved).length
  const done = saved === items.length
  const ids = items.map((x) => x.preview?.profile.id)
  const repeated = items.some((_, i) => ids[i] && ids.indexOf(ids[i]) !== i)
  const others = items.map((_, i) => i).filter((i) => i !== primary)
  const joins: Join[] = others.map((i) => links[i] ?? { kind: 'left', keys: [['', '']] })
  const canCombine = ready && !repeated && items.length >= 2
  const complete =
    mode !== 'join' ||
    (canCombine &&
      joins.every((link, i) =>
        link.keys.every(
          ([a, b]) => fields(items[primary]).includes(a) && fields(items[others[i]]).includes(b),
        ),
      ))
  const close = () => update([])
  function retry(i: number, sheet = items[i].sheet) {
    const next = [...items]
    next[i] = { ...items[i], sheet }
    configure({})
    prepare(next, i, i + 1)
  }
  function submit() {
    if (mode === 'separate') return save()
    const order = mode === 'join' ? [primary, ...others] : items.map((_, i) => i)
    const restricted = Object.fromEntries(order.map((i) => [ids[i]!, fields(items[i], true)]))
    combine({ mode, tables: order.map((i) => ids[i]!), joins: mode === 'join' ? joins : [], restricted })
  }
  return (
    <Panel title={done ? '导入完成' : '多文件导入'} size="wide batch" close={close}>
      {!saved && (
        <nav className="tabs">
          {modes.map(([id, label, Icon]) => (
            <button
              key={id}
              aria-pressed={mode === id}
              onClick={() => {
                choose(id)
                update(items)
              }}
            >
              <Icon size={16} />
              {label}
            </button>
          ))}
        </nav>
      )}
      <div className="scroll">
        <p className="batch-tip">
          {done
            ? '选择一个数据集开始分析，也可以稍后从左侧“数据集”打开。'
            : modes.find(([id]) => mode === id)![3]}
        </p>
        <div className="row between">
          <b>
            {items.length} 个文件 ·{' '}
            {saved
              ? '已保存或复用 ' + saved + ' 个'
              : '已检查 ' + items.filter((x) => x.preview).length + ' 个'}
          </b>
          {!saved && (
            <label className="button">
              <Plus size={15} />
              添加文件
              <input
                className="hidden-file"
                type="file"
                multiple
                accept=".csv,.xlsx,.parquet"
                onChange={(e) => {
                  const added = Array.from(e.target.files ?? [], (file) => ({ file }))
                  e.target.value = ''
                  if (added.length) prepare([...items, ...added], items.length)
                }}
              />
            </label>
          )}
        </div>
        <div className="batch-files">
          {items.map(({ file, preview, source, sheet, error, saved: dataset }, i) => {
            const profile = preview?.profile
            const duplicate = !!ids[i] && ids.indexOf(ids[i]) !== i
            return (
              <div className="batch-file row wrap" key={i}>
                <FileSpreadsheet size={19} />
                <div className="grow wrap-any">
                  <b>{file.name}</b>
                  {profile && (
                    <div className="small">
                      {count(profile.rows)} 行 · {profile.fields.length} 列
                      {separate && ' · ' + types[preview!.definition.kind]}
                      {dataset && (dataset.reused ? ' · 已复用 ' : ' · 已保存 ') + dataset.name}
                      {!dataset && duplicate && ' · 与第 ' + (ids.indexOf(ids[i]) + 1) + ' 份内容相同'}
                    </div>
                  )}
                  {error && (
                    <div className="batch-error" role="alert">
                      {error}
                    </div>
                  )}
                </div>
                {source && source.sheets.length > 0 && !dataset && (
                  <Select
                    text={file.name + ' 工作表'}
                    value={sheet ?? ''}
                    options={source.sheets}
                    empty="请选择工作表"
                    change={(name) => retry(i, name)}
                  />
                )}
                {dataset ? (
                  <button className="link" onClick={() => open(dataset)}>
                    开始分析
                  </button>
                ) : (
                  <>
                    {preview && separate && (
                      <button className="link" onClick={() => settings(i)}>
                        检查设置
                      </button>
                    )}
                    {!preview && (!source?.sheets.length || sheet) && (
                      <button className="link" onClick={() => retry(i)}>
                        重新检查
                      </button>
                    )}
                    <button
                      className="icon"
                      aria-label={'移除 ' + file.name}
                      onClick={() => {
                        select(0)
                        configure({})
                        update(items.filter((_, j) => i !== j))
                      }}
                    >
                      <X size={16} />
                    </button>
                  </>
                )}
              </div>
            )
          })}
        </div>
        {!ready && <p className="note">请为每个工作簿选择一张表，并重新检查或移除有问题的文件。</p>}
        {!separate && items.length < 2 && <p className="note">请再添加一个文件，或切换到独立导入。</p>}
        {!separate && repeated && (
          <p className="warning">存在内容与工作表相同的文件。请移除重复项，避免重复计算。</p>
        )}
        {mode === 'append' && canCombine && (
          <div className="note">
            预计追加后共 {count(items.reduce((sum, x) => sum + x.preview!.profile.rows, 0))}{' '}
            行。系统会核对全部列名。
          </div>
        )}
        {mode === 'join' && canCombine && (
          <>
            <Select
              text="主表"
              value={String(primary)}
              options={Object.fromEntries(
                items.map((x, i) => [i, i + 1 + ' · ' + x.file.name + (x.sheet ? ' / ' + x.sheet : '')]),
              )}
              change={(id) => {
                select(Number(id))
                configure({})
                update(items)
              }}
            />
            {others.map((i, j) => (
              <LinkFields
                key={i}
                index={j + 1}
                main={items[primary]}
                other={items[i]}
                value={joins[j]}
                change={(link) => {
                  configure({ ...links, [i]: link })
                  update(items)
                }}
              />
            ))}
          </>
        )}
      </div>
      {problem && (
        <div className="warning" role="alert">
          {problem}
        </div>
      )}
      <footer>
        <button className="button" onClick={close}>
          {saved ? '完成' : '取消'}
        </button>
        {!done && (
          <button
            className="primary"
            disabled={separate ? !ready : !canCombine || !complete}
            onClick={submit}
          >
            <Check size={16} />
            {separate ? '确认独立导入' : mode === 'join' ? '预览关联结果' : '预览追加结果'}
          </button>
        )}
      </footer>
    </Panel>
  )
}
