// 「能力」页：它是什么、怎么工作、会什么（工具矩阵 / 技能 / 数字员工）、数据在哪、环境是否就绪。
// 数据地图与环境体检在后台算，首屏可能是「加载中」——这时每 6 秒重取。
import { type ReactNode } from 'react'
import { categoryIcon, Icon } from './icons'
import type { Capabilities } from './types'
import { Empty, ErrorNote, PageHead, Section, fmtRows, usePolling } from './ui'

const OPEN_LABEL: Record<string, string> = {
  cn_stock: 'A 股个股：新浪优先、东财备用；缺省前复权', cn_index: '境内指数：新浪优先、东财备用；不复权',
  cn_fund: 'ETF / 场内基金：新浪（不复权）优先、东财（前复权）备用', cn_future: '国内期货主力连续（新浪）；换月规则未公开',
  hk_stock: '港股：东财（前复权），短时间请求多了会被限流', us_stock: '美股：东财优先、新浪备用；本机两条路都可能不通',
}
const OPEN_ARG: Record<string, string> = {
  cn_stock: '600036.SH', cn_index: '000300.SH', cn_fund: '510300.SH', cn_future: 'RB.SHF', hk_stock: '00700.HK', us_stock: 'AAPL.OQ',
}

function DataMap({ data }: { data: Capabilities['data'] }): ReactNode {
  if (data.status === 'loading') return <p className="skel">数据地图在后台统计各市场的行数，稍等几秒…</p>
  if (data.status !== 'ready') return <Empty title="数据地图不可用">{data.note || '数值栈没装，或数据中枢不在本机。'}</Empty>
  const rows = data.markets ?? []
  const open = data.open?.markets ?? []
  const sources = data.open_sources ?? []
  return (
    <div className="grid">
      <div className="card">
        <h2>开源数据 <span className="muted small" style={{ fontWeight: 400 }}>akshare 的公开数据接口，不需要任何私有数据</span></h2>
        {sources.length === 0 ? (
          <p className="muted small">数值栈里没有开源数据模块。</p>
        ) : (
          <>
            <p className="brief" style={{ marginTop: 0 }}>
              QuantMan 是开源项目，缺省的数据来源是公开数据：一条命令把日线拉到 QuantMan 自己的数据根，之后同一套工具与任务书照常跑。
              复权与换月口径由数据源决定，研报里要写明。
            </p>
            <pre className="raw" style={{ maxHeight: 'none' }}>
              {sources.filter((m) => m === 'cn_index').map((m) => `quantman data fetch-open --market ${m} --codes ${OPEN_ARG[m]} --start 2015-01-01`).join('\n') ||
                `quantman data fetch-open --market ${sources[0]} --codes ${OPEN_ARG[sources[0]]} --start 2015-01-01`}
            </pre>
            <div className="table-wrap" style={{ marginTop: 10 }}>
              <table>
                <thead>
                  <tr>
                    <th>市场</th>
                    <th>口径</th>
                    <th>代码写法</th>
                    {open.length > 0 && <th>已拉到</th>}
                  </tr>
                </thead>
                <tbody>
                  {sources.map((m) => {
                    const got = open.find((x) => x.name === m)
                    return (
                      <tr key={m}>
                        <td className="mono">{m}</td>
                        <td className="wrap">{OPEN_LABEL[m] ?? ''}</td>
                        <td className="mono">{OPEN_ARG[m] ?? ''}</td>
                        {open.length > 0 && <td className="mono">{got ? `${got.codes} 个代码 · ${got.rows} 行 · ${got.years[0]}–${got.years[1]}` : '—'}</td>}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            {open.length > 0 && <p className="muted small" style={{ marginTop: 6 }}>存放在数据根 data/open/（相对数据根；同一种年度分片格式，`QuantMarketData` 自动读取）。</p>}
          </>
        )}
      </div>
      {rows.length > 0 && (
        <div className="card">
          <h2>本机数据中枢 <span className="muted small" style={{ fontWeight: 400 }}>私有数据，只读挂接——不属于 QuantMan 的开源发布</span></h2>
          <div className="chips" style={{ marginBottom: 10 }}>
            <span className="badge neutral">{rows.length} 个市场</span>
            <span className="badge neutral">{data.tables ?? '—'} 张基础表</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>市场</th>
                  <th>内容</th>
                  <th>日线行数</th>
                  <th>年份</th>
                  <th>分钟线</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((m) => (
                  <tr key={m.name}>
                    <td className="mono">{m.name}</td>
                    <td className="wrap">{m.desc}</td>
                    <td>{fmtRows(m.rows)}</td>
                    <td className="mono">{m.years ? `${m.years[0]}–${m.years[1]}` : '—'}</td>
                    <td>{m.minute ? '有' : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!!data.tables_with_desc?.length && (
            <details>
              <summary className="muted" style={{ cursor: 'pointer' }}>看常用基础表（{data.tables_with_desc.length} 张有说明）</summary>
              <div className="table-wrap" style={{ marginTop: 8 }}>
                <table>
                  <thead>
                    <tr>
                      <th>表</th>
                      <th>行数</th>
                      <th>内容</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.tables_with_desc.map((t) => (
                      <tr key={t.name}>
                        <td className="mono">{t.name}</td>
                        <td>{fmtRows(t.rows)}</td>
                        <td className="wrap">{t.desc}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </div>
      )}
    </div>
  )
}

export function CapabilitiesPage(): ReactNode {
  const { data: c, error } = usePolling<Capabilities>('/api/qm/capabilities', 6000)
  const cats = c ? Object.keys(c.categories) : []
  return (
    <div>
      <ErrorNote error={error} />
      <PageHead
        title="它能做什么"
        sub="QuantMan 是一个量化研究智能体：研究员（loadn 引擎驱动）调 14 个工具做从股票到期权、期货、可转债、组合与波动率的研究，每个结论都要过门禁。"
        right={c && <><span className="badge neutral">{c.tools.length} 个工具</span><span className="badge neutral">{c.skills.length} 个技能</span><span className="badge neutral">{c.agents.length} 个数字员工</span></>}
      />
      {!c && !error && <p className="skel">加载中…</p>}
      {c && (
        <>
          <Section title="一次研究是怎么走完的" sub="引擎说做完了不算做完——最后一步由代码裁决">
            <div className="flow">
              {c.workflow.map((w) => (
                <div key={w.title}>
                  <b>{w.title}</b>
                  <p>{w.desc}</p>
                </div>
              ))}
            </div>
            <div className="chips" style={{ marginTop: 12 }}>
              <span className="muted small">五道门：</span>
              {c.gates.map((g) => (
                <span key={g.gate} className="badge neutral" title={g.desc} style={{ cursor: 'help' }}>
                  <Icon name="shield" size={12} /> {g.label}
                </span>
              ))}
            </div>
          </Section>
          <Section title="工具矩阵" sub="研究员能调的全部工具；数字员工与脚本走同名的 quantman lab 命令行">
            {cats.map((k) => {
              const tools = c.tools.filter((t) => t.category === k)
              return (
                <div key={k} style={{ marginBottom: 18 }}>
                  <div className="section-head" style={{ marginBottom: 8 }}>
                    <h2 style={{ fontSize: 14.5 }}>{c.categories[k]}</h2>
                    <span className="muted small">{tools.length} 个</span>
                  </div>
                  <div className="tools">
                    {tools.map((t) => (
                      <div key={t.name} className="card toolcard">
                        <span className="ic">
                          <Icon name={categoryIcon(t.category)} size={17} />
                        </span>
                        <div className="nm">
                          {t.name}
                          {t.read_only && <span className="badge neutral">只读</span>}
                        </div>
                        <p className="ds">{t.desc}</p>
                        <div className="ex">{t.example}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )
            })}
          </Section>
          <div className="grid cols-2 section">
            <div className="card">
              <h2>技能 <span className="muted small" style={{ fontWeight: 400 }}>研究员做某一类研究时遵守的手册</span></h2>
              <ul className="list">
                {c.skills.map((s) => (
                  <li key={s.id}>
                    <b className="mono">{s.name}</b>
                    <p>{s.description}</p>
                  </li>
                ))}
              </ul>
            </div>
            <div className="card">
              <h2>数字员工 <span className="muted small" style={{ fontWeight: 400 }}>研究员可以派出去的子代理</span></h2>
              <ul className="list">
                {c.agents.map((a) => (
                  <li key={a.id}>
                    <b className="mono">{a.id}</b>
                    <p>{a.description}</p>
                    {a.tools && <p className="mono">工具：{a.tools}</p>}
                  </li>
                ))}
              </ul>
            </div>
          </div>
          <Section title="数据" sub="缺省用开源数据；本机有数据中枢时也可以只读挂接">
            <DataMap data={c.data} />
          </Section>
          <Section title="运行环境" sub="体检每 5 分钟刷新一次">
            {c.env.status !== 'ready' ? (
              <p className="skel">环境体检在后台跑（起几个子进程），稍等几秒…</p>
            ) : (
              <div className="card">
                <div className="chips" style={{ marginBottom: 10 }}>
                  <span className="badge neutral">QuantMan {c.env.version}</span>
                  <span className="badge neutral">loadn {c.env.loadn}</span>
                  <span className="badge neutral">交易一期只读</span>
                </div>
                {(c.env.probes ?? []).map((p) => (
                  <div key={p.name + p.detail} className="probe">
                    <span className={`st ${p.status}`} />
                    <span>
                      {p.name}
                      {p.required && <span className="muted small"> 必需</span>}
                    </span>
                    <span className="dt">{p.detail}</span>
                  </div>
                ))}
              </div>
            )}
          </Section>
        </>
      )}
    </div>
  )
}
