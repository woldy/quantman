// 一次研究的「上下文构成」：每一轮、每个引擎轮里工具结果 / 助手输出 / 思考各占多少字节，以及每轮的 token 用量。
// 数据来自 /api/qm/runs/{slug}/context（只统计长度与次数，不含任何内容）。长研究为什么越跑越慢、
// 哪一步把上下文撑爆，以前只能翻十几 MB 的事件流靠眼睛看。
import { useMemo, type ReactNode } from 'react'
import { fmtTokens, useApi } from './ui'
import type { ContextStats } from './types'

export function fmtBytes(n: number): string {
  if (n >= 1 << 20) return `${(n / (1 << 20)).toFixed(1)} MiB`
  if (n >= 1 << 10) return `${(n / (1 << 10)).toFixed(1)} KiB`
  return `${n} B`
}

/** 每个引擎轮的工具结果字节（柱）；在跑的那一轮用另一种颜色。 */
function TurnBars({ stats }: { stats: ContextStats }): ReactNode {
  const turns = stats.turns
  const w = 720
  const h = 120
  const max = Math.max(1, ...turns.map((t) => t.tool_result_bytes))
  const bw = Math.max(1, w / Math.max(1, turns.length) - 1)
  const lastRound = stats.totals.rounds
  const bars = useMemo(
    () =>
      turns.map((t, i) => {
        const bh = Math.max(t.tool_result_bytes > 0 ? 2 : 0, (t.tool_result_bytes / max) * (h - 18))
        return { x: i * (w / turns.length), y: h - 14 - bh, w: bw, h: bh, t, i }
      }),
    [turns, max, bw, h, w],
  )
  if (turns.length === 0) return <p className="muted small">还没有可画的轮次。</p>
  return (
    <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label="每个引擎轮的工具结果字节数" style={{ width: '100%', height: 120 }}>
      {bars.map(({ x, y, w: bwid, h: bh, t }) => (
        <rect
          key={`${t.round}-${t.i}`}
          x={x}
          y={y}
          width={bwid}
          height={bh}
          fill={t.round === lastRound ? 'var(--accent)' : 'var(--line-strong)'}
          opacity={t.round === lastRound ? 0.95 : 0.55}
        >
          <title>
            {`第 ${t.round} 轮 · 引擎轮 ${t.i}：工具结果 ${fmtBytes(t.tool_result_bytes)}${t.biggest_tool ? `（最大：${t.biggest_tool.name} ${fmtBytes(t.biggest_tool.bytes)}）` : ''}；工具调用 ${t.tool_calls}`}
          </title>
        </rect>
      ))}
      <text x={0} y={h - 2} fontSize={10} fill="currentColor" opacity={0.6}>
        横轴：引擎轮（共 {turns.length}）　纵轴：工具结果字节，最高 {fmtBytes(max)}
      </text>
    </svg>
  )
}

export function ContextTab({ slug }: { slug: string }): ReactNode {
  const { data, error } = useApi<ContextStats>(`/api/qm/runs/${encodeURIComponent(slug)}/context`, [slug])
  if (error) return <p className="error">读取失败：{error}</p>
  if (!data) return <p className="skel">统计中…</p>
  const t = data.totals
  if (!t.rounds && !t.tool_calls) return <p className="muted">这次研究还没有可统计的事件流。</p>
  return (
    <div className="grid">
      <div className="stats">
        <div className="stat"><div className="n">{t.rounds}</div><div className="l">轮次</div></div>
        <div className="stat"><div className="n">{t.tool_calls}</div><div className="l">工具调用</div></div>
        <div className="stat"><div className="n">{fmtBytes(t.tool_result_bytes)}</div><div className="l">工具结果</div></div>
        <div className="stat"><div className="n">{fmtBytes(t.thinking_bytes)}</div><div className="l">思考</div></div>
        <div className="stat"><div className="n">{fmtBytes(t.assistant_bytes)}</div><div className="l">助手输出</div></div>
        <div className="stat" title="缓存读占大头，意思是大部分上下文是复用的前文：越到后面每一轮都带着前面所有内容">
          <div className="n">{fmtTokens(t.input_tokens)}</div><div className="l">输入 token</div><div className="h">其中缓存读 {fmtTokens(t.cache_read)}</div>
        </div>
      </div>
      <section className="card">
        <div className="section-head">
          <h2>每一轮吃了多少上下文</h2>
          <span className="muted small">只有长度与次数，不保存任何内容</span>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr><th>轮次</th><th>引擎轮</th><th>工具调用</th><th>工具结果</th><th>思考</th><th>助手输出</th><th>输入 token</th><th>缓存读</th><th>输出 token</th><th>耗时</th></tr>
            </thead>
            <tbody>
              {Array.from({ length: Math.max(t.rounds, ...(data.by_round.map((r) => r.round))) }, (_, k) => k + 1).map((n) => {
                const r = data.rounds[n - 1] ?? { round: n, input_tokens: 0, cache_read: 0, output_tokens: 0, num_turns: 0, duration_ms: 0 }
                const b = data.by_round.find((x) => x.round === n)
                return (
                  <tr key={n}>
                    <td>{n}</td>
                    <td>{r.num_turns || b?.tool_calls !== undefined ? (r.num_turns || data.turns.filter((x) => x.round === n).length) : '—'}</td>
                    <td>{b?.tool_calls ?? 0}</td>
                    <td>{fmtBytes(b?.tool_result_bytes ?? 0)}</td>
                    <td>{fmtBytes(b?.thinking_bytes ?? 0)}</td>
                    <td>{fmtBytes(b?.assistant_bytes ?? 0)}</td>
                    <td>{fmtTokens(r.input_tokens)}</td>
                    <td>{fmtTokens(r.cache_read)}</td>
                    <td>{fmtTokens(r.output_tokens)}</td>
                    <td>{r.duration_ms ? `${(r.duration_ms / 1000).toFixed(0)} s` : '—'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>
      <section className="card">
        <div className="section-head">
          <h2>哪个引擎轮最吃上下文</h2>
          <span className="muted small">柱子是每个引擎轮的工具结果字节数；鼠标放上去看是哪个工具</span>
        </div>
        <TurnBars stats={data} />
      </section>
      {data.top_tools.length > 0 && (
        <section className="card">
          <h2>吃上下文最多的工具</h2>
          <div className="table-wrap"><table className="table">
            <thead><tr><th>工具</th><th>调用</th><th>结果字节</th><th>平均每次</th></tr></thead>
            <tbody>
              {data.top_tools.map((x) => (
                <tr key={x.name}>
                  <td className="mono">{x.name}</td>
                  <td>{x.calls}</td>
                  <td>{fmtBytes(x.bytes)}</td>
                  <td>{fmtBytes(Math.round(x.bytes / Math.max(1, x.calls)))}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
          <p className="muted small" style={{ marginBottom: 0 }}>
            某个工具单次结果特别大时，让它分页或先落盘再只回摘要（任务书里写明），比事后压缩上下文划算。
          </p>
        </section>
      )}
    </div>
  )
}
