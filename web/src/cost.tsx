// 成本面板：token 与钱花在哪。研究型 agent 的成本结构和普通聊天不同——一次研究动辄几十轮工具调用，
// 一个「看起来没干啥」的任务可能烧掉几十万 token。不把这个摆出来，用户不敢放开用。
//
// 数据是控制面现成的 /api/stats/cost（三口径：CLI 假价 / API 真价 / Coding Plan 积分）。
import { useMemo, useState, type ReactNode } from 'react'

import { LineChart, type Series } from './charts'
import { Empty, ErrorNote, PageHead, fmtTokens, useApi } from './ui'

type Cost = {
  totals: {
    tokens: number | { input?: number; output?: number; cache_read?: number; cache_write?: number }
    cost_cli_usd: number; cost_api_usd: number; plan_credits: number; turns: number; sessions: number
  }
  by_model: { model: string; turns: number; input: number; output: number; cache_read: number; cost_api_usd: number; plan_credits: number }[]
  daily: { day: string; turns: number; tokens: number | Record<string, number>; cost_cli_usd: number; cost_api_usd: number }[]
  by_profile: { profile: string; turns: number; tokens: number | Record<string, number>; cost_api_usd: number }[]
  top_sessions: { sid: string; title: string; profile: string; turns: number; cost_api_usd: number; tokens: number | Record<string, number> }[]
  tools: { name: string; calls: number; errors: number }[]
  pricing?: { usd_cny?: number }
}

export function CostPage(): ReactNode {
  const [days, setDays] = useState(14)
  const q = useApi<Cost>(`/api/stats/cost?days=${days}`, [days])
  const d = q.data

  // 成本与 token 量纲差六个数量级，画在同一根 y 轴上会让成本线贴底——拆成两张图
  const costSeries = useMemo<Series | null>(() => {
    if (!d?.daily?.length) return null
    return {
      path: 'daily-cost', columns: ['日期', 'API 成本(USD)'], numeric: [false, true],
      rows: d.daily.map((x) => [x.day, x.cost_api_usd]),
      truncated: false,
    }
  }, [d])
  const tokenSeries = useMemo<Series | null>(() => {
    if (!d?.daily?.length) return null
    return {
      path: 'daily-token', columns: ['日期', 'token'], numeric: [false, true],
      rows: d.daily.map((x) => [x.day, tokensOf(x.tokens as never)]),
      truncated: false,
    }
  }, [d])

  return (
    <div>
      <PageHead
        title="成本"
        sub="token 与钱花在哪。三口径：API 真价（按官方价目）、Coding Plan 积分、CLI 假价（仅作参照）。"
        right={
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[7, 14, 30, 90].map((n) => <option key={n} value={n}>最近 {n} 天</option>)}
          </select>
        }
      />
      <ErrorNote error={q.error} />
      {!d && !q.error && <p className="skel">加载中…</p>}
      {d && (
        <>
          <div className="grid cols-2" style={{ gridTemplateColumns: 'repeat(4, minmax(0, 1fr))' }}>
            <Stat label="API 成本" value={`$${d.totals.cost_api_usd.toFixed(2)}`} sub={d.pricing?.usd_cny ? `≈ ¥${(d.totals.cost_api_usd * d.pricing.usd_cny).toFixed(0)}` : '按官方价目'} />
            <Stat label="Coding Plan 积分" value={String(d.totals.plan_credits)} sub="订阅制口径" />
            <Stat label="token" value={fmtTokens(tokensOf(d.totals.tokens))} sub="入 + 出 + 缓存" />
            <Stat label="轮次 / 会话" value={`${d.totals.turns} / ${d.totals.sessions}`} sub="平均每轮的 token 决定成本" />
          </div>

          <div className="grid cols-2" style={{ marginTop: 16 }}>
            <section className="card">
              <h2>每日 API 成本 <span className="muted small" style={{ fontWeight: 400 }}>美元</span></h2>
              {costSeries ? <LineChart series={costSeries} height={220} /> : <p className="muted small">这段时间没有用量。</p>}
            </section>
            <section className="card">
              <h2>每日 token <span className="muted small" style={{ fontWeight: 400 }}>入 + 出 + 缓存</span></h2>
              {tokenSeries ? <LineChart series={tokenSeries} height={220} /> : <p className="muted small">这段时间没有用量。</p>}
            </section>
          </div>

          <div className="grid cols-2" style={{ marginTop: 16 }}>
            <section className="card">
              <h2>按模型</h2>
              {d.by_model.length === 0 ? <p className="muted small">没有记录。</p> : (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>模型</th><th>轮次</th><th>token</th><th>API 成本</th></tr></thead>
                    <tbody>
                      {d.by_model.map((m) => (
                        <tr key={m.model}>
                          <td className="mono small">{m.model}</td>
                          <td>{m.turns}</td>
                          <td>{fmtTokens(m.input + m.output + m.cache_read)}</td>
                          <td>${m.cost_api_usd.toFixed(2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section className="card">
              <h2>按角色</h2>
              {d.by_profile.length === 0 ? <p className="muted small">没有记录。</p> : (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>角色</th><th>轮次</th><th>token</th><th>API 成本</th></tr></thead>
                    <tbody>
                      {d.by_profile.map((p) => (
                        <tr key={p.profile}>
                          <td>{p.profile}</td><td>{p.turns}</td>
                          <td>{fmtTokens(tokensOf(p.tokens as never))}</td><td>${p.cost_api_usd.toFixed(2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>

          <section className="card" style={{ marginTop: 16 }}>
            <h2>最费钱的会话 <span className="muted small" style={{ fontWeight: 400 }}>前 10</span></h2>
            {d.top_sessions.length === 0 ? <p className="muted small">没有记录。</p> : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>会话</th><th>角色</th><th>轮次</th><th>token</th><th>API 成本</th></tr></thead>
                  <tbody>
                    {d.top_sessions.map((s) => (
                      <tr key={s.sid}>
                        <td className="wrap" style={{ maxWidth: 420 }}>
                          <a href={`#/session/${encodeURIComponent(s.sid)}`}>{s.title || s.sid}</a>
                        </td>
                        <td>{s.profile}</td><td>{s.turns}</td>
                        <td>{fmtTokens(tokensOf(s.tokens as never))}</td><td>${s.cost_api_usd.toFixed(2)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {d.tools?.length > 0 && (
            <section className="card" style={{ marginTop: 16 }}>
              <h2>工具调用</h2>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>工具</th><th>调用</th><th>报错</th></tr></thead>
                  <tbody>
                    {d.tools.map((t) => (
                      <tr key={t.name}><td className="mono small">{t.name}</td><td>{t.calls}</td>
                        <td className={t.errors ? 'status-bad' : ''}>{t.errors}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {!d.totals.turns && <Empty title="这段时间没有用量">跑一次研究之后这里才有东西。</Empty>}
        </>
      )}
    </div>
  )
}

/** 用量字段可能是数字，也可能是 {input, output, cache_read, cache_write} 的分项——统一求和。 */
function tokensOf(t: number | { input?: number; output?: number; cache_read?: number; cache_write?: number }): number {
  if (typeof t === 'number') return t
  return (t.input ?? 0) + (t.output ?? 0) + (t.cache_read ?? 0) + (t.cache_write ?? 0)
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }): ReactNode {
  return (
    <div className="card" style={{ padding: 14 }}>
      <div className="muted small">{label}</div>
      <div style={{ fontSize: 24, fontWeight: 700, letterSpacing: '-0.02em', margin: '2px 0' }}>{value}</div>
      <div className="muted small">{sub}</div>
    </div>
  )
}
