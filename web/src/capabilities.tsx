// 「它能做什么」页：它是什么、怎么工作、会什么（工具矩阵 / 技能 / 数字员工）、数据在哪、环境是否就绪。
// 数据地图与环境体检在后台算，首屏可能是「加载中」——这时每 6 秒重取。
// 页尾另有一块「内置回测引擎的原始记录」（排错用，展开才取数）：它只是工具箱里的一件，不配一级入口。
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { categoryIcon, Icon } from './icons'
import type { BlockFailure, Capabilities } from './types'
import { Empty, ErrorNote, PageHead, Section, fmtRows, useApi, usePolling } from './ui'
import { DataTable } from './views'

export type RawId = 'backtests' | 'factors' | 'data'

// 内置回测引擎的原始记录：研究员调回测工具后，落在引擎自己项目里的东西。
// 此前这三块各占侧栏一个一级入口（「finhack 原始数据」），用户看不懂是干什么的——引擎只是内置的一件工具，
// 它的内部状态不该和研究记录、任务库并列。日常看研究记录与数据地图就够；这里留着给排错：核对引擎到底跑没跑、读了哪些数据。
const RAW: { id: RawId; title: string; what: string; path: string; hint: string }[] = [
  { id: 'backtests', title: '回测记录', what: '引擎里每一次回测运行的原始列表', path: '/api/qm/finhack/backtests',
    hint: '研究员调回测工具后，每一次运行都会在这里多一行。研究详情的「证据」页会点名它用到的那一条。' },
  { id: 'factors', title: '因子', what: '引擎里已算过的因子与覆盖情况', path: '/api/qm/finhack/factors',
    hint: '引擎自己的因子登记表；某次研究算没算过某个因子，在这里核对。' },
  { id: 'data', title: '数据覆盖', what: '引擎自己看到的行情覆盖', path: '/api/qm/finhack/data_coverage',
    hint: '引擎眼里的数据覆盖。QuantMan 的数据地图（本页「数据」一节）才是给研究者看的那一份。' },
]

// 接口在「没配引擎」时回 200 与 unavailable: true（不是 503）——那不是请求失败，是一句说明
type MaybeUnavailable = { unavailable?: boolean; reason?: string; hint?: string }

function RawTable({ path, hint }: { path: string; hint: string }): ReactNode {
  const q = useApi<MaybeUnavailable>(path)
  const missing = q.data !== null && q.data.unavailable === true
  return (
    <div style={{ display: 'grid', gap: 8 }}>
      <p className="muted small" style={{ margin: 0 }}>{hint}</p>
      <ErrorNote error={q.error} />
      {missing && (
        <p className="muted small" style={{ margin: 0 }}>
          没有配置内置回测引擎——这台机器上没有可查的原始记录（pip 安装不带引擎，属预期，不影响研究记录与数据地图）。
          <code>quantman doctor</code> 的 finhack 一项写着怎么装。
        </p>
      )}
      {q.error && (
        <p className="muted small" style={{ margin: 0 }}>
          内置回测引擎的 HTTP 服务不可达——没装引擎，或引擎服务没起。这不影响看研究记录；<code>quantman doctor</code> 会说明具体缺什么。
        </p>
      )}
      {q.data !== null && !missing && <DataTable data={q.data} />}
      {q.data === null && !q.error && <p className="skel" style={{ margin: 0 }}>读取中…</p>}
    </div>
  )
}

/** 三块原始记录都是折叠的，展开才取数。`raw` 给了就把那一块先展开（旧的 #/backtests 等地址现在落到这里）。 */
function RawSection({ raw }: { raw?: RawId }): ReactNode {
  const [open, setOpen] = useState<Record<string, boolean>>(raw ? { [raw]: true } : {})
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = box.current
    if (!raw || !el) return
    // 只在它还落在视口外时才滚：运行环境一节晚一拍才画出来，位置会再变；用户已经自己滚过去就不打扰
    const jump = () => {
      if (el.getBoundingClientRect().top > window.innerHeight - 80) el.scrollIntoView({ block: 'start' })
    }
    const r1 = requestAnimationFrame(jump)
    const t1 = window.setTimeout(jump, 600)
    return () => {
      cancelAnimationFrame(r1)
      window.clearTimeout(t1)
    }
  }, [raw])
  return (
    <div className="raw-records" ref={box}>
      <Section title="内置回测引擎的原始记录" sub="排错用——日常看研究记录与上面的数据地图就够">
        <p className="brief">
          研究员做回测用的是内置的回测引擎（工具箱里的一件，可换）。它自己的运行记录、因子登记与数据覆盖放在这里，
          只在核对「引擎到底跑没跑、读了哪些数据」时用；引擎服务的接口形状随版本变化，表格只做防御性展示。
        </p>
        <div className="grid cols-3">
          {RAW.map((r) => (
            <details key={r.id} className="card" data-raw={r.id} open={Boolean(open[r.id])}
              onToggle={(e) => setOpen((o) => ({ ...o, [r.id]: (e.target as HTMLDetailsElement).open }))}>
              <summary style={{ cursor: 'pointer' }}>
                <b>{r.title}</b> <span className="muted small">{r.what}</span>
              </summary>
              <div style={{ marginTop: 10 }}>{open[r.id] && <RawTable path={r.path} hint={r.hint} />}</div>
            </details>
          ))}
        </div>
      </Section>
    </div>
  )
}

const OPEN_LABEL: Record<string, string> = {
  cn_stock: 'A 股个股：新浪优先、东财备用；缺省前复权', cn_index: '境内指数：新浪优先、东财备用；不复权',
  cn_fund: 'ETF / 场内基金：新浪（不复权）优先、东财（前复权）备用', cn_future: '国内期货主力连续（新浪）；换月规则未公开',
  hk_stock: '港股：东财（前复权），短时间请求多了会被限流', us_stock: '美股：东财优先、新浪备用；本机两条路都可能不通',
}
const OPEN_ARG: Record<string, string> = {
  cn_stock: '600036.SH', cn_index: '000300.SH', cn_fund: '510300.SH', cn_future: 'RB.SHF', hk_stock: '00700.HK', us_stock: 'AAPL.OQ',
}

/** 算不出来的一块的原因：同一句在 note（给界面）/ reason / error（给旧界面）三处，哪个有读哪个。 */
function whyOf(block: BlockFailure, fallback: string): string {
  return block.note || block.reason || block.error || fallback
}

/** 后台算的一块没算出来（status: error）：把接口说的原因原样写出来，不再说「稍等几秒」。
 *  本页每 6 秒重取一次——后台真算完了，下一次请求就换成结果，所以这里只说「会自动重试」，不放刷新按钮。 */
function BlockError({ title, block, fallback }: { title: string; block: BlockFailure; fallback: string }): ReactNode {
  return (
    <Empty title={title}>
      <p style={{ margin: '4px 0 0' }}>{whyOf(block, fallback)}</p>
      <p className="muted small" style={{ margin: '6px 0 0' }}>页面每 6 秒重取一次；后台算完了会自动换成结果。</p>
    </Empty>
  )
}

function DataMap({ data }: { data: Capabilities['data'] }): ReactNode {
  if (data.status === 'loading') return <p className="skel">数据地图在后台统计各市场的行数，稍等几秒…</p>
  if (data.status === 'error') return <BlockError title="数据地图没算出来" block={data} fallback="后台没算出结果，稍后再试。" />
  if (data.status !== 'ready') return <Empty title="数据地图不可用">{whyOf(data, '数值栈没装，或数据中枢不在本机。')}</Empty>
  const rows = data.markets ?? []
  const open = data.open?.markets ?? []
  const sources = data.open_sources ?? []
  return (
    // 两张卡（开源数据 / 本机数据中枢）：宽得下就并排（见 styles.css 的 .data-map-grid）
    <div className="data-map-grid">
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

export function CapabilitiesPage({ raw }: { raw?: RawId }): ReactNode {
  const { data: c, error } = usePolling<Capabilities>('/api/qm/capabilities', 6000)
  const cats = c ? Object.keys(c.categories) : []
  return (
    <div>
      <ErrorNote error={error} />
      <PageHead
        title="它能做什么"
        sub="QuantMan 是一个量化研究智能体：研究员（HelmOPC 引擎驱动）调 17 个工具做从股票到期权、期货、可转债、组合、波动率与因子的研究，每个结论都要过门禁。"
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
            {/* 每类一块。窄屏一块占一整行（块内多列）；宽屏（见 styles.css 的 .tool-matrix）类别为列、块内纵向——
                否则每类只有两三个工具，在宽屏上全挤在左边、右边空着大半 */}
            <div className="tool-matrix">
              {cats.map((k) => {
                const tools = c.tools.filter((t) => t.category === k)
                return (
                  <section key={k} className="tool-cat">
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
                  </section>
                )
              })}
            </div>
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
            {/* 三个状态分开说：error 写接口给的原因（60 秒算不完 / 中途出错）；只有 loading 才是「稍等几秒」 */}
            {c.env.status === 'error' ? (
              <BlockError title="环境体检没出结果" block={c.env} fallback="后台没算出结果，稍后再试。" />
            ) : c.env.status !== 'ready' ? (
              <p className="skel">环境体检在后台跑（起几个子进程），稍等几秒…</p>
            ) : (
              <div className="card">
                <div className="chips" style={{ marginBottom: 10 }}>
                  <span className="badge neutral">QuantMan {c.env.version}</span>
                  <span className="badge neutral">HelmOPC {c.env.engine_version ?? c.env.loadn}</span>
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
      {/* 排错用的原始记录放在最后：它不属于「它能做什么」的主线，只是引擎的内部状态。
          等上面几节画完再挂——旧的 #/backtests 等地址进来时要滚到这一块，早挂了会被后画的内容推走 */}
      {(c || error) && <RawSection raw={raw} />}
    </div>
  )
}
