import { useEffect, useState } from 'react'
import { ChevronRight, Database, FilePlus2, MessageSquareText, TicketCheck } from 'lucide-react'
import { Panel } from './Fields'
import {
  type Status,
  type Dataset,
  type Mode,
  type Ticket,
  type Feedback,
  types,
  api,
  message,
  format,
  count,
  dateText,
} from './api'

export function Model({
  status,
  mode,
  change,
  close,
}: {
  status: Status
  mode: Mode
  change: (m: Mode) => void
  close: () => void
}) {
  const [agree, allow] = useState(false)
  return (
    <Panel title="分析模式" close={close}>
      <div className="scroll">
        <h3>离线模式</h3>
        <p>
          使用本地规则解析中文问题，运行实际查询、计算、复核及模拟工单。遇到没有识别的表达，可改用分析条件。
        </p>
        <h3>真实模型</h3>
        <p>
          使用 OpenAI 兼容服务完成规划、解释和语义复核。SQL 与 Python 计算仍在本机执行，模型不能直接写工单。
        </p>
        {status.ready ? (
          <div className="note wrap-any">
            已配置 {status.model} · {status.host}
          </div>
        ) : (
          <>
            <p className="note">
              本机尚未配置模型。复制项目根目录的 .env.example 为
              .env，填入服务地址、模型名和密钥后重启工作台。
            </p>
            <pre>
              ANALYSIS_BASE_URL{'\n'}ANALYSIS_MODEL{'\n'}ANALYSIS_API_KEY
            </pre>
          </>
        )}
        <p className="small">
          在线分析可能产生费用。将向配置的服务发送脱敏问题、允许的字段和指标、筛选条件以及聚合后的证据摘要。请勿在问题、字段名或筛选中填写敏感信息。不会上传原始文件。在线与离线工单独立。
        </p>
        {status.ready && (
          <label className="check">
            <input type="checkbox" checked={agree} onChange={(e) => allow(e.target.checked)} />
            我同意本次使用工作台时发送上述内容
          </label>
        )}
      </div>
      <footer>
        <button className="button" onClick={() => change('offline')}>
          {mode === 'offline' ? '保持离线' : '切换离线'}
        </button>
        <button disabled={!status.ready || !agree} className="primary" onClick={() => change('live')}>
          启用真实模型
        </button>
      </footer>
    </Panel>
  )
}

export function Library({
  items,
  choose,
  open,
  close,
}: {
  items: Dataset[]
  choose: () => void
  open: (id: string) => void
  close: () => void
}) {
  return (
    <Panel title="数据集" close={close} size="drawer">
      <div className="scroll">
        <button className="button" onClick={choose}>
          <FilePlus2 size={16} />
          导入文件（可多选）
        </button>
        {!items.length && (
          <div className="zero">
            <Database />
            还没有导入数据集
          </div>
        )}
        {items.map((s) => (
          <button className="record row between" key={s.id} onClick={() => open(s.id)}>
            <div>
              <b>
                {s.name} <span className="tag">v{s.version}</span>
              </b>
              <p className="small">
                {types[s.kind]} · {count(s.rows)} 行 · {dateText(s.created)}
              </p>
            </div>
            <ChevronRight size={17} />
          </button>
        ))}
      </div>
    </Panel>
  )
}

function Incident({ item, go }: { item: Ticket; go: (id: string) => void }) {
  return (
    <article className="record incident">
      <div className="row between">
        <b>
          {item.number} · {item.title}
        </b>
        <span className="tag">{item.state === 'revised' ? '已修订，待复核' : '待处理'}</span>
      </div>
      <div className="small">
        {item.mode === 'live' ? '真实模型' : '离线'} · {item.dataset} · {dateText(item.updated)}
      </div>
      <p>
        {item.periods.map((dates, i) => (
          <span key={i} className="row between">
            {dates.join(' 至 ')}
            <b>{format((i ? item.after : item.before) / 100, item.currency)}</b>
          </span>
        ))}
      </p>
      <p>
        降幅 {item.drop}%　{item.next}
      </p>
      <details>
        <summary>查看精确判定与 {item.events.length} 次关联记录</summary>
        <p className="note">
          按分判定（{item.before} − {item.after}）× 100 {item.before * 90 > item.after * 100 ? '＞' : '≤'}{' '}
          {item.before} × 10
        </p>
        {item.events.map((e) => (
          <button className="plain wrap-any" key={e.run} onClick={() => go(e.run)}>
            {dateText(e.at)} · v{e.version} · 降幅 {format(e.drop, '%')} <ChevronRight size={14} />
          </button>
        ))}
      </details>
      <button className="link" onClick={() => go(item.run)}>
        查看来源报告 <ChevronRight size={14} />
      </button>
    </article>
  )
}
export function Records({
  kind,
  go,
  close,
}: {
  kind: 'tickets' | 'feedback'
  go: (id: string) => void
  close: () => void
}) {
  const tickets = kind === 'tickets'
  const [items, set] = useState<(Ticket | Feedback)[]>()
  const [error, fail] = useState('')
  useEffect(() => {
    api<(Ticket | Feedback)[]>(kind)
      .then(set)
      .catch((e) => fail(message(e)))
  }, [kind])
  return (
    <Panel title={tickets ? '模拟工单' : '待复核反馈'} size="drawer" close={close}>
      <div className="scroll">
        <p className="note">
          {tickets
            ? '仅保存在本机。已核验的支付 GMV 环比降幅严格超过 10% 时自动创建，同一异常复用原编号。'
            : '反馈与分析版本及结论编号绑定，保留原结论和依据。'}
        </p>
        {error ? (
          <p className="warning">{error}</p>
        ) : !items ? (
          <p>读取中…</p>
        ) : (
          !items.length && (
            <div className="zero">
              {tickets ? <TicketCheck /> : <MessageSquareText />}
              {tickets ? '暂无模拟工单' : '暂无反馈'}
            </div>
          )
        )}
        {items?.map((x, i) =>
          'number' in x ? (
            <Incident key={x.number} item={x} go={go} />
          ) : (
            <article key={i} className="record">
              <div className="row between">
                <b>
                  {x.category} · {x.claim}
                </b>
                <span className="small">{dateText(x.created)}</span>
              </div>
              <p>{x.note || '未填写补充说明'}</p>
              <button className="link" onClick={() => go(x.run)}>
                查看原始结论 <ChevronRight size={14} />
              </button>
            </article>
          ),
        )}
      </div>
    </Panel>
  )
}
