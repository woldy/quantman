// 轻量 SVG 折线图：不引第三方图表库（dashboard 目前零运行时图表依赖，保持包体小）。
// 量化研究的结果Nearly总是「一条随时间变化的曲线」——净值、回撤、IC、拟合期限结构。
// 没有图，研报里的数字就只能靠读；有图，一眼能看出趋势与异常。
import { useState, type ReactNode } from 'react'
import { get } from './api'

export type Series = { path: string; columns: string[]; numeric: boolean[]; rows: (number | string)[][]; truncated: boolean }

const PALETTE = ['#2563eb', '#dc2626', '#059669', '#d97706', '#7c3aed', '#0891b2', '#be185d', '#4d7c0f']

function fmt(v: number): string {
  if (!Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  if (a >= 1e6) return `${(v / 1e6).toFixed(2)}M`
  if (a >= 1e3) return `${(v / 1e3).toFixed(1)}k`
  if (a >= 1) return v.toFixed(2)
  if (a === 0) return '0'
  return v.toPrecision(3)
}

/** 多序列折线图。x 取第一列（数值列按数值等距、文本列按序号），其余数值列各画一条。 */
const MAX_SERIES = 8

export function LineChart({ series, height = 260 }: { series: Series; height?: number }): ReactNode {
  const cols = series.columns
  const yIdx: number[] = []
  cols.forEach((_, i) => {
    if (series.numeric[i] && i > 0) yIdx.push(i)
    else if (series.numeric[i] && i === 0 && series.numeric.filter(Boolean).length === 1) yIdx.push(i)
  })
  // 列数一多图就糊：只画前 MAX_SERIES 条，其余明确说「没画」——不假装画全了
  const hidden = yIdx.length - MAX_SERIES
  const shown = yIdx.slice(0, MAX_SERIES)
  const xIdx = series.numeric[0] ? 0 : -1
  const rows = series.rows
  const W = 860
  const H = height
  const padL = 54
  const padR = 14
  const padT = 12
  const padB = 26
  const iw = W - padL - padR
  const ih = H - padT - padB
  const xs = rows.map((r, i) => (xIdx >= 0 && typeof r[xIdx] === 'number' ? (r[xIdx] as number) : i))
  let xMin = Math.min(...xs)
  let xMax = Math.max(...xs)
  if (!Number.isFinite(xMin) || xMin === xMax) {
    xMin = 0
    xMax = Math.max(1, rows.length - 1)
  }
  const ys: number[] = []
  rows.forEach((r) => yIdx.forEach((i) => typeof r[i] === 'number' && ys.push(r[i] as number)))
  let yMin = Math.min(...ys)
  let yMax = Math.max(...ys)
  if (!Number.isFinite(yMin) || yMin === yMax) {
    yMin = 0
    yMax = 1
  }
  const pad = (yMax - yMin) * 0.06 || 1
  yMin -= pad
  yMax += pad
  const X = (v: number) => padL + ((v - xMin) / (xMax - xMin)) * iw
  const Y = (v: number) => padT + (1 - (v - yMin) / (yMax - yMin)) * ih
  const xLabel = (v: number) => {
    // 首列不是数值时（日期 / 代码），用它当类目标签——否则横轴只剩 0/1/2，读不出时间
    const raw = xIdx >= 0
      ? (rows[Math.round(v)]?.[xIdx] as number | string | undefined)
      : (rows[Math.round(v)]?.[0] as number | string | undefined)
    if (typeof raw === 'number') {
      // 年份样式的数值（如 2015.0）直接显示成整数；其它按 fmt
      return Number.isInteger(raw) && raw > 1900 && raw < 2200 ? String(raw) : fmt(raw)
    }
    if (raw == null || raw === '') return String(v)
    return String(raw).slice(0, 10)
  }
  return (
    <>
    <svg viewBox={`0 0 ${W} ${H}`} role="img" style={{ width: '100%', height: 'auto', display: 'block' }}>
      {[0, 0.25, 0.5, 0.75, 1].map((t) => (
        <g key={t}>
          <line x1={padL} x2={W - padR} y1={Y(yMin + t * (yMax - yMin))} y2={Y(yMin + t * (yMax - yMin))}
            stroke="var(--line)" strokeDasharray="2 4" />
          <text x={padL - 8} y={Y(yMin + t * (yMax - yMin)) + 4} textAnchor="end" fontSize={11} fill="var(--muted)">
            {fmt(yMin + t * (yMax - yMin))}
          </text>
        </g>
      ))}
      {[0, 0.25, 0.5, 0.75, 1].map((t) => {
        const xv = xMin + t * (xMax - xMin)
        return (
          <text key={t} x={X(xv)} y={H - 8} textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'} fontSize={11} fill="var(--muted)">
            {xLabel(xv)}
          </text>
        )
      })}
      {shown.map((i, k) => {
        const color = PALETTE[k % PALETTE.length]
        const pts: string[] = []
        rows.forEach((r, ri) => {
          const v = r[i]
          if (typeof v !== 'number' || !Number.isFinite(v)) return
          pts.push(`${X(xs[ri]).toFixed(1)},${Y(v).toFixed(1)}`)
        })
        if (!pts.length) return null
        return <polyline key={i} points={pts.join(' ')} fill="none" stroke={color} strokeWidth={1.6} />
      })}
      {shown.map((i, k) => (
        <g key={`l${i}`}>
          <rect x={padL + 6 + k * 132} y={padT + 2} width={10} height={10} fill={PALETTE[k % PALETTE.length]} rx={2} />
          <text x={padL + 20 + k * 132} y={padT + 11} fontSize={11} fill="var(--fg-2)">{cols[i]}</text>
        </g>
      ))}
    </svg>
    {(hidden > 0 || xIdx < 0) && (
      <p className="muted small" style={{ marginTop: 4 }}>
        {hidden > 0 && `只画了前 ${MAX_SERIES} 条，还有 ${hidden} 列没画。`}
        {xIdx < 0 && ' 首列不是数值，x 轴按类目（首列）等距排列。'}
      </p>
    )}
    </>
  )
}

/** 研究工作区里的 CSV → 图。研究员把中间结果落在 work/ 与 artifacts/ 里，这里让它们变成能看的曲线。 */
export function SeriesCharts({ slug, paths }: { slug: string; paths: string[] }): ReactNode {
  const [active, setActive] = useState(paths[0] ?? '')
  const [data, setData] = useState<Record<string, Series | string>>({})
  const load = async (p: string): Promise<void> => {
    setActive(p)
    if (data[p] !== undefined) return
    try {
      const s = await get<Series>(`/api/qm/research/${encodeURIComponent(slug)}/series?path=${encodeURIComponent(p)}`)
      setData((d) => ({ ...d, [p]: s }))
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      setData((d) => ({ ...d, [p]: msg }))
    }
  }
  if (!paths.length) return null
  const cur = data[active]
  return (
    <section className="card" style={{ marginTop: 16 }}>
      <h2 style={{ display: 'flex', gap: 10, alignItems: 'baseline' }}>
        数据图表
        <span className="muted small" style={{ fontWeight: 400 }}>工作区里的 CSV 直接画成曲线</span>
      </h2>
      <div className="row" style={{ gap: 6, flexWrap: 'wrap', marginBottom: 10 }}>
        {paths.slice(0, 12).map((p) => (
          <button key={p} type="button" className={p === active ? '' : 'secondary'} onClick={() => void load(p)}
            title={p} style={{ fontSize: 12, padding: '3px 9px' }}>
            {p.split('/').pop()}
          </button>
        ))}
      </div>
      {cur === undefined ? (
        <p className="muted small">点上面的文件名看图。</p>
      ) : typeof cur === 'string' ? (
        <p className="error">{cur}</p>
      ) : (
        <>
          <LineChart series={cur} />
          <p className="muted small" style={{ marginTop: 6 }}>
            {cur.columns.length} 列 × {cur.rows.length} 行
            {cur.truncated ? '（只画前 5000 行）' : ''}
          </p>
        </>
      )}
    </section>
  )
}

/** 多次研究叠加：同一个指标在几次实验里的曲线画在同一张图上——「换参数到底改变了什么」一眼可见。 */
export function OverlayChart({ items, height = 280 }: { items: { label: string; series: Series }[]; height?: number }): ReactNode {
  const W = 880
  const H = height
  const padL = 56
  const padR = 14
  const padT = 30
  const padB = 26
  const iw = W - padL - padR
  const ih = H - padT - padB
  // 每条曲线取「第一列当 x、第二个数值列当 y」；x 不一致时按各自序号对齐（诚实标注为「按序号」）
  const pts: { label: string; color: string; xy: [number, number][] }[] = []
  let alignedByIndex = false
  items.forEach((it, k) => {
    const s = it.series
    const yIdx = s.columns.findIndex((_, i) => i > 0 && s.numeric[i])
    if (yIdx < 0) return
    const xIdx = s.numeric[0] ? 0 : -1
    if (xIdx < 0) alignedByIndex = true
    const xy: [number, number][] = []
    s.rows.forEach((r, i) => {
      const y = r[yIdx]
      if (typeof y !== 'number' || !Number.isFinite(y)) return
      const x = xIdx >= 0 && typeof r[xIdx] === 'number' ? (r[xIdx] as number) : i
      xy.push([x, y])
    })
    if (xy.length) pts.push({ label: it.label, color: PALETTE[k % PALETTE.length], xy })
  })
  if (!pts.length) return <p className="muted small">这份 CSV 里没有可画的数值列。</p>
  const xs = pts.flatMap((p) => p.xy.map((q) => q[0]))
  const ys = pts.flatMap((p) => p.xy.map((q) => q[1]))
  let xMin = Math.min(...xs)
  let xMax = Math.max(...xs)
  if (!Number.isFinite(xMin) || xMin === xMax) { xMin = 0; xMax = 1 }
  let yMin = Math.min(...ys)
  let yMax = Math.max(...ys)
  if (!Number.isFinite(yMin) || yMin === yMax) { yMin = 0; yMax = 1 }
  const pad = (yMax - yMin) * 0.06 || 1
  yMin -= pad; yMax += pad
  const X = (v: number) => padL + ((v - xMin) / (xMax - xMin)) * iw
  const Y = (v: number) => padT + (1 - (v - yMin) / (yMax - yMin)) * ih
  return (
    <>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" style={{ width: '100%', height: 'auto', display: 'block' }}>
        {[0, 0.25, 0.5, 0.75, 1].map((t) => (
          <g key={t}>
            <line x1={padL} x2={W - padR} y1={Y(yMin + t * (yMax - yMin))} y2={Y(yMin + t * (yMax - yMin))}
              stroke="var(--line)" strokeDasharray="2 4" />
            <text x={padL - 8} y={Y(yMin + t * (yMax - yMin)) + 4} textAnchor="end" fontSize={11} fill="var(--muted)">
              {fmt(yMin + t * (yMax - yMin))}
            </text>
          </g>
        ))}
        {pts.map((p) => (
          <polyline key={p.label} points={p.xy.map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join(' ')}
            fill="none" stroke={p.color} strokeWidth={1.8} />
        ))}
        {pts.map((p, k) => (
          <g key={`l${p.label}`}>
            <rect x={padL + 6 + (k % 3) * 200} y={padT - 20} width={10} height={10} fill={p.color} rx={2} />
            <text x={padL + 20 + (k % 3) * 200} y={padT - 11} fontSize={11} fill="var(--fg-2)">{p.label}</text>
          </g>
        ))}
      </svg>
      {alignedByIndex && <p className="muted small">x 轴不是同一组数值（各文件首列不同），按行序号对齐——只用于看形状，别拿来比绝对水平。</p>}
    </>
  )
}
