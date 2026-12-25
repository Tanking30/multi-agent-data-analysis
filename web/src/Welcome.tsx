import { useState } from 'react'
import {
  ArrowUpRight,
  CarFront,
  ChartNoAxesCombined,
  CloudUpload,
  FileSpreadsheet,
  ShoppingBag,
  Users,
  Megaphone,
} from 'lucide-react'

export function Brand() {
  return (
    <svg width="32" height="32" viewBox="0 0 36 36" aria-hidden="true">
      <rect width="36" height="36" rx="10" fill="#2459d6" />
      <path
        d="M7 24L15 16L20 21L29 10"
        fill="none"
        stroke="#fff"
        strokeWidth="3.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M7 16L15 8L20 13M20 28L29 18"
        fill="none"
        stroke="#8de5fa"
        strokeWidth="2.7"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

function DataSheets() {
  return (
    <svg className="sheets" viewBox="0 0 300 186" aria-hidden="true">
      <defs>
        <pattern id="points" x="0" y="0" width="14" height="14" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r="1.1" fill="#cddaf8" />
        </pattern>
        <linearGradient id="blue" x1="0" x2=".4" y1="0" y2="1">
          <stop stopColor="#648ffa" />
          <stop offset="1" stopColor="#2258d8" />
        </linearGradient>
        <linearGradient id="fade" x1="0" x2="0" y1="0" y2="1">
          <stop stopColor="#fff" stopOpacity=".45" />
          <stop offset="1" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
      </defs>
      <path fill="url(#points)" d="M0 0H300V186H0z" />
      <g transform="rotate(11 175 85)">
        <rect x="125" y="12" width="114" height="142" rx="9" fill="#c9dafc" />
        <rect x="120" y="9" width="114" height="142" rx="9" fill="#fff" stroke="#b9cdf4" />
        {[28, 44, 60, 76, 92, 108, 124].map((y, i) => (
          <g key={i}>
            <rect x="134" y={y} width="26" height="7" rx="2" fill="#d6e4fc" />
            <rect x="165" y={y} width="22" height="7" rx="2" fill="#c0d4f9" />
            <rect x="192" y={y} width={i % 2 ? 20 : 27} height="7" rx="2" fill="#e3ecff" />
          </g>
        ))}
      </g>
      <g transform="rotate(-9 130 110)">
        <rect x="45" y="53" width="151" height="105" rx="10" fill="#a9bef5" />
        <rect x="45" y="48" width="151" height="105" rx="10" fill="url(#blue)" />
        <g stroke="#acc8fc" strokeOpacity=".45">
          {[83, 105, 127].map((y) => (
            <path d={'M59 ' + y + 'H182'} key={y} />
          ))}
        </g>
        <path d="M60 121L83 108L104 114L129 90L153 98L180 73V140H60Z" fill="url(#fade)" />
        <path
          d="M60 121L83 108L104 114L129 90L153 98L180 73"
          fill="none"
          stroke="white"
          strokeWidth="3.2"
          strokeLinejoin="round"
        />
        <circle cx="180" cy="73" r="5" stroke="#cee3ff" strokeWidth="2" fill="#3668db" />
        <rect x="60" y="63" rx="2" width="40" height="4" fill="#f6fcff" />
        <rect x="60" y="72" rx="2" width="27" height="3" fill="#a4c2ff" />
      </g>
      <g transform="translate(187,107) rotate(6)">
        <rect x="0" y="3" width="67" height="55" rx="9" fill="#b6d3fa" />
        <rect width="67" height="55" rx="9" fill="#faffff" stroke="#c5d5ef" />
        {[13, 26, 20, 34].map((h, i) => (
          <rect
            key={i}
            x={12 + i * 12}
            y={43 - h}
            width="7"
            height={h}
            rx="2.2"
            fill={i === 3 ? '#0c9d92' : '#72cfc2'}
          />
        ))}
      </g>
    </svg>
  )
}

const scenarios = [
  ['mix', '渠道结构', '两条渠道的转化率都没变，整体为什么下降？'],
  ['within', '渠道转化', '流量占比不变，为什么少了 2,000 名支付用户？'],
  ['both', '混合变化', '渠道结构和转化同时变化，分别贡献多少？'],
]
export function Welcome({
  choose,
  upload,
  sample,
}: {
  choose: () => void
  upload: (files: File[]) => void
  sample: (name: string) => void
}) {
  const [over, drag] = useState(false)
  const [selection, select] = useState(0)
  const current = scenarios[selection]
  return (
    <div className="welcome">
      <h1>从你的数据开始</h1>
      <p className="lede">导入文件，用中文提问，查看每项结果的计算依据。</p>
      <div
        className={'dropzone ' + (over ? 'over' : '')}
        onDragOver={(e) => {
          e.preventDefault()
          drag(true)
        }}
        onDragLeave={() => drag(false)}
        onDrop={(e) => {
          e.preventDefault()
          drag(false)
          upload(Array.from(e.dataTransfer.files))
        }}
      >
        <div>
          <h2>{over ? '松开鼠标导入文件' : '拖放一个或多个文件到这里'}</h2>
          <p>
            CSV、Excel (.xlsx) 或 Parquet<span className="file-limit">，单文件最大 1000 MiB</span>
          </p>
          <button className="primary" onClick={choose}>
            <CloudUpload size={18} />
            选择文件（可多选）
          </button>
        </div>
        <DataSheets />
      </div>
      <div className="row between sample-heading">
        <h2>试用示例</h2>
        <span className="muted">使用本地数据，随时切换</span>
      </div>
      <div className="examples">
        {[
          {
            id: 'growth',
            name: '用户行为与交易',
            desc: '日活、留存、漏斗、复购、A/B 实验与流失预测',
            Icon: Users,
          },
          {
            id: 'ads',
            name: '广告投放日报',
            desc: '广告点击率、转化成本、销售额拆解与预测',
            Icon: Megaphone,
          },
        ].map(({ id, name, desc, Icon }) => (
          <div className="example" key={id}>
            <div className={'file-icon ' + (id === 'growth' ? 'green' : 'amber')}>
              <Icon />
            </div>
            <div className="example-copy">
              <div className="row wrap">
                <h3>{name}</h3>
                <span className="tag">合成数据</span>
              </div>
              <p>{desc}</p>
            </div>
            <button className="link" aria-label={'载入' + name} onClick={() => sample(id)}>
              载入 <ArrowUpRight size={16} />
            </button>
          </div>
        ))}
        <div className="example">
          <div className="file-icon indigo">
            <ChartNoAxesCombined />
          </div>
          <div className="example-copy">
            <div className="row wrap">
              <h3>支付 GMV 异动诊断</h3>
              <span className="tag">合成数据</span>
            </div>
            <p>{current[2]}</p>
            <div className="scenarios">
              {scenarios.map((s, i) => (
                <button key={s[0]} aria-pressed={i === selection} onClick={() => select(i)}>
                  {s[1]}
                </button>
              ))}
            </div>
          </div>
          <button
            className="link"
            aria-label={'载入' + current[1] + '示例'}
            onClick={() => sample(current[0])}
          >
            载入 <ArrowUpRight size={16} />
          </button>
        </div>
        <div className="example">
          <div className="file-icon green">
            <ShoppingBag />
          </div>
          <div className="example-copy">
            <div className="row wrap">
              <h3>英国零售发票</h3>
              <span className="tag">UCI · Excel</span>
            </div>
            <p>比较开票额、发票数和各国贡献</p>
            <div className="small">541,910 行 · 2010–2011 工作表</div>
          </div>
          <button className="link" aria-label="载入英国零售发票" onClick={() => sample('retail')}>
            载入 <ArrowUpRight size={16} />
          </button>
        </div>
        <div className="example">
          <div className="file-icon amber">
            <CarFront />
          </div>
          <div className="example-copy">
            <div className="row wrap">
              <h3>纽约出租车行程</h3>
              <span className="tag">TLC · Parquet</span>
            </div>
            <p>按上车时间查行程数，比较各区与费用</p>
            <div className="small">2,964,624 行 · 2024 年 1 月文件</div>
          </div>
          <button className="link" aria-label="载入纽约出租车行程" onClick={() => sample('taxi')}>
            载入 <ArrowUpRight size={16} />
          </button>
        </div>
      </div>
      <div className="small row welcome-note">
        <FileSpreadsheet size={15} />
        原始文件保存在本机，导入时不会调用模型。
      </div>
    </div>
  )
}
