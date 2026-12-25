import { useState } from 'react'
import { type ChartData, format } from './api'

const blue = '#345fdd',
  mint = '#149887',
  red = '#d75a43'
const palette = [blue, mint, '#b76f12', '#804bb8', '#ce496d', '#217e9e', '#6a8621', '#8e583e']
const short = (x: number) =>
  Math.abs(x) >= 10000
    ? Number((x / 10000).toFixed(2)) + '万'
    : x.toLocaleString('zh-CN', { maximumFractionDigits: 3 })
export function Chart({
  chart,
  filter,
}: {
  chart: ChartData
  filter?: (field: string, val: string) => void
}) {
  const [hover, setHover] = useState<number | null>(null)
  const { labels, series, type, group, unit } = chart
  if (type === 'heatmap')
    return (
      <div className="heatmap">
        <div className="row between wrap small">
          <span>颜色越深，留存率越高。横线表示观察期未满。</span>
          {group && <span>点击分组继续筛选</span>}
        </div>
        <div className="grid-table" tabIndex={0}>
          <table aria-label={chart.title}>
            <thead>
              <tr>
                <th>{group || '注册日'}</th>
                {series.map((s) => (
                  <th key={s.name}>{s.name}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {labels.map((key, i) => (
                <tr key={key}>
                  <th scope="row">
                    {group && filter && key !== '（空值）' ? (
                      <button className="link" onClick={() => filter(group, key)}>
                        {key}
                      </button>
                    ) : (
                      key
                    )}
                  </th>
                  {series.map((s) => {
                    const v = s.values[i]
                    return (
                      <td
                        key={s.name}
                        title={key + ' · ' + s.name + ' · ' + (v === null ? '未满观察期' : format(v, '%'))}
                        style={
                          v === null
                            ? { color: '#8695ac', background: '#f7f9fc' }
                            : {
                                background: 'hsl(218,72%,' + (97 - Number(v) * 0.61) + '%)',
                                color: Number(v) > 61 ? 'white' : '#102c56',
                              }
                        }
                      >
                        {format(v, '%')}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    )
  const n = labels.length,
    gap = 670 / n,
    stroke = Math.min(78, gap * 0.6)
  const x = (i: number) => 92 + (i + 0.5) * gap
  const values = [0]
  let total = 0
  const bars = series.map((s) =>
    s.values.map((v, i) => {
      if (v === null) return null
      const from = type === 'waterfall' && i > 0 && i < n - 1 ? total : 0
      const to = from + Number(v)
      values.push(from, to)
      total = to
      return { from, to }
    }),
  )
  const max = Math.max(...values),
    min = Math.min(...values)
  const raw = (max - min || 1) / 4
  const scale = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((i) => i * scale >= raw)! * scale
  const hi = Math.ceil(max / step) * step || (min === 0 ? 1 : 0)
  const lo = Math.floor(min / step) * step
  const y = (value: number) => 236 - (198 * (value - lo)) / (hi - lo)
  const ticks = Array.from({ length: Math.round((hi - lo) / step) + 1 }, (_, i) => lo + i * step)
  const canFilter = !!(group && filter)
  const dense = type === 'line' && n > 120 && !canFilter
  const point = hover ?? 0
  function track(e: React.PointerEvent<SVGRectElement>) {
    const box = e.currentTarget.getBoundingClientRect()
    setHover(Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - box.left) * n) / box.width))))
  }
  const select = (i: number) => {
    if (group && filter && labels[i] !== '（空值）') filter(group, labels[i])
    else setHover(i)
  }
  return (
    <div className="plot" onMouseLeave={() => setHover(null)}>
      <div className="row between wrap">
        <div className="row wrap chart-key">
          {type === 'waterfall'
            ? [
                ['总额', blue],
                ['增加', mint],
                ['减少', red],
              ].map(([label, color]) => (
                <span key={label}>
                  <i style={{ background: color }} />
                  {label}
                </span>
              ))
            : series.map((s, j) => (
                <span key={s.name}>
                  <i style={{ background: palette[j % palette.length] }} />
                  {s.name}
                </span>
              ))}
        </div>
        <span className="small">
          {dense && '点击折线图后可用方向键切换日期　'}
          {canFilter ? '点击分组继续筛选' : unit ? '单位 ' + unit : ''}
        </span>
      </div>
      <svg viewBox="0 0 790 278" role="group" aria-label={chart.title} className="plot-svg">
        {ticks.map((v, i) => (
          <g key={i}>
            <line
              x1="90"
              x2="763"
              y1={y(v)}
              y2={y(v)}
              stroke={v === 0 ? '#cad2e1' : '#e2e8f2'}
              strokeDasharray={v === 0 ? '' : '4 5'}
            />
            <text x={77} y={y(v) + 4} textAnchor="end">
              {short(v)}
            </text>
          </g>
        ))}
        {hover !== null && (
          <rect x={x(hover) - gap / 2} width={gap} y={25} height={211} rx="5" fill="#4266c9" opacity=".045" />
        )}
        {dense &&
          bars.map((row, j) => {
            const color = palette[j % palette.length]
            // Keep every value. A missing point breaks the line rather than bridging a gap.
            const path = row
              .map((v, i) =>
                v
                  ? (row[i - 1] ? 'L' : 'M') +
                    x(i).toFixed(2) +
                    ' ' +
                    y(v.to).toFixed(2) +
                    (row[i - 1] || row[i + 1] ? '' : 'h0')
                  : '',
              )
              .join('')
            const active = hover === null ? null : row[hover]
            return (
              <g key={j}>
                <path
                  d={path}
                  stroke={color}
                  strokeWidth="1.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  fill="none"
                />
                {active && <circle cx={x(point)} cy={y(active.to)} r="4" fill={color} />}
              </g>
            )
          })}
        {!dense &&
          bars.map((row, j) =>
            row.map((v, i) => {
              if (!v) return null
              const fill =
                type === 'waterfall' && i !== 0 && i !== n - 1
                  ? v.to >= v.from
                    ? mint
                    : red
                  : palette[j % palette.length]
              const width = stroke / series.length
              const prev = row[i - 1]
              return (
                <g key={j + '-' + i}>
                  {type === 'line' ? (
                    <>
                      {prev && (
                        <line
                          x1={x(i - 1)}
                          x2={x(i)}
                          y1={y(prev.to)}
                          y2={y(v.to)}
                          stroke={fill}
                          strokeWidth="2.7"
                        />
                      )}
                      <circle cx={x(i)} cy={y(v.to)} r={hover === i ? 5 : n > 45 ? 1.4 : 3.2} fill={fill} />
                    </>
                  ) : (
                    <>
                      {type === 'waterfall' && prev && (
                        <line
                          x1={x(i - 1) + stroke / 2}
                          x2={x(i) - stroke / 2}
                          y1={y(prev.to)}
                          y2={y(prev.to)}
                          stroke="#8e9bb4"
                          strokeDasharray="4 3"
                        />
                      )}
                      <rect
                        x={x(i) - stroke / 2 + width * j + width * 0.05}
                        y={Math.min(y(v.from), y(v.to)) - 0.3}
                        width={width * 0.9}
                        height={Math.max(0.7, Math.abs(y(v.from) - y(v.to)))}
                        rx={Math.min(4, width / 8)}
                        fill={fill}
                        opacity={hover === null || hover === i ? 1 : 0.65}
                      />
                    </>
                  )}
                  {n <= 6 && series.length === 1 && (
                    <text
                      className="value-text"
                      x={x(i)}
                      y={Math.min(y(v.from), y(v.to)) - 10}
                      textAnchor="middle"
                    >
                      {short(Number(series[j].values[i]))}
                    </text>
                  )}
                </g>
              )
            }),
          )}
        {labels.map((label, i) =>
          dense && i % Math.ceil(n / 7) !== 0 ? null : (
            <g key={i}>
              {i % Math.ceil(n / 7) === 0 && (
                <text x={x(i)} textAnchor="middle" y={260}>
                  {label.length > 12 ? label.slice(0, 10) + '…' : label}
                </text>
              )}
              {!dense && (
                <rect
                  x={x(i) - gap / 2}
                  width={gap}
                  y={10}
                  height={257}
                  fill="transparent"
                  role={canFilter ? 'button' : 'img'}
                  className={canFilter ? 'interactive' : ''}
                  tabIndex={n < 60 || i % Math.ceil(n / 15) === 0 ? 0 : -1}
                  aria-label={label + ' ' + series.map((s) => format(s.values[i], unit)).join(' ')}
                  onFocus={() => setHover(i)}
                  onBlur={() => setHover(null)}
                  onMouseEnter={() => setHover(i)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') select(i)
                  }}
                  onClick={() => select(i)}
                />
              )}
            </g>
          ),
        )}
        {dense && (
          <rect
            x={92}
            y={10}
            width={670}
            height={257}
            fill="transparent"
            tabIndex={0}
            role="slider"
            aria-label="查看趋势日期"
            aria-valuemin={1}
            aria-valuemax={n}
            aria-valuenow={point + 1}
            aria-valuetext={
              labels[point] + ' ' + series.map((s) => s.name + ' ' + format(s.values[point], unit)).join(' ')
            }
            onPointerMove={track}
            onPointerDown={track}
            onFocus={() => setHover(point)}
            onBlur={() => setHover(null)}
            onKeyDown={(e) => {
              const move: Record<string, number> = {
                Home: 0,
                End: n - 1,
                ArrowLeft: point - 1,
                ArrowRight: point + 1,
                ArrowUp: point + 1,
                ArrowDown: point - 1,
              }
              if (e.key in move) {
                e.preventDefault()
                setHover(Math.max(0, Math.min(n - 1, move[e.key])))
              }
            }}
          />
        )}
      </svg>
      {hover !== null && (
        <div className="tooltip" style={{ left: Math.max(16, Math.min(84, (x(hover) / 790) * 100)) + '%' }}>
          <b>{labels[hover]}</b>
          {series.map((s) => (
            <div key={s.name}>
              {s.name}　{format(s.values[hover], unit)}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
