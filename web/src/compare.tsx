// 实验对比：同一个研究问题跑了几次（换参数 / 换窗口），把它们并排看。
//
// 只回答三件事——谁过了门禁、各自结论是什么、曲线差在哪。数字不做二次加工：结论取各自研报的
// 「结论先行」，门禁取各自的 verdict.json，曲线是各工作区里**同名的 CSV** 叠在一张图上。
// 它也是一种详情（从研究记录勾选进来），所以和其他详情共用统一详情头，返回回研究记录。
import { useEffect, useState, type ReactNode } from 'react'
import { get } from './api'
import { OverlayChart, type Series } from './charts'
import type { Gate } from './types'
import { DetailHead, DomainChip, Empty, ErrorNote, VerdictBadge, ago, fmtDur, fmtTokens, useApi } from './ui'

type Run = {
  slug: string
  task_id: string
  title: string
  domain: string
  started_at: string
  finished_at: string
  verdict: string
  verdict_at: string
  invalidated: boolean
  has_report: boolean
  rounds: number
  turns: number
  duration_s: number
  input_tokens: number
  output_tokens: number
  headline: string
  points: string[]
  running: boolean
  workspace: string
  gates: Gate[]
}
type Compare = { slugs: string[]; runs: Run[]; missing: string[]; common_files: { csv: string[]; images: string[]; all_count: number } }

function slugsOf(hash: string): string[] {
  const m = hash.match(/[?&]slugs=([^&]+)/)
  if (!m) return []
  try {
    return decodeURIComponent(m[1]).split(',').map((s) => s.trim()).filter(Boolean)
  } catch {
    return []
  }
}

export function ComparePage({ back }: { back: { label: string; onClick: () => void } }): ReactNode {
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const h = () => setHash(location.hash)
    window.addEventListener('hashchange', h)
    return () => window.removeEventListener('hashchange', h)
  }, [])
  const slugs = slugsOf(hash)
  const q = useApi<Compare>(slugs.length >= 2 ? `/api/qm/runs/compare?slugs=${encodeURIComponent(slugs.join(','))}` : null)
  const [csv, setCsv] = useState('')
  const [series, setSeries] = useState<Record<string, { label: string; series: Series }[] | string>>({})
  const [loadingCsv, setLoadingCsv] = useState(false)

  const runs = q.data?.runs ?? []
  const commonCsv = q.data?.common_files?.csv ?? []
  const active = csv || commonCsv[0] || ''

  useEffect(() => {
    if (!active || series[active] !== undefined) return
    let alive = true
    setLoadingCsv(true)
    Promise.all(
      runs.map(async (r) => {
        try {
          const s = await get<Series>(`/api/qm/research/${encodeURIComponent(r.slug)}/series?path=${encodeURIComponent(active)}`)
          return { label: r.slug.slice(11, 16) || r.slug.slice(-8), series: s }
        } catch {
          return null
        }
      }),
    ).then((list) => {
      if (!alive) return
      setSeries((d) => ({ ...d, [active]: list.filter((x): x is { label: string; series: Series } => !!x) }))
      setLoadingCsv(false)
    })
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, runs.length])

  if (slugs.length < 2) {
    return (
      <div>
        <DetailHead back={back} kind="compare" title="实验对比" />
        <Empty title="还没有选中要对比的研究">
          回「研究记录」勾选几次研究，点「对比选中」。地址也可以直接写：<code>#/compare?slugs=运行1,运行2</code>
        </Empty>
      </div>
    )
  }

  const cur = series[active] as { label: string; series: Series }[] | undefined

  return (
    <div>
      <DetailHead
        back={back}
        kind="compare"
        title="实验对比"
        meta={[
          <>{runs.length} 次研究并排</>,
          <>数字不做二次加工：结论取各自研报，门禁取各自裁决，曲线是各工作区同名 CSV 叠加</>,
        ]}
      />
      <ErrorNote error={q.error} />
      {q.data?.missing?.length ? <p className="notice">有 {q.data.missing.length} 次找不到（可能已被删除）：{q.data.missing.join('、')}</p> : null}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th style={{ width: 120 }}>指标</th>
              {runs.map((r) => (
                <th key={r.slug} className="wrap" style={{ minWidth: 200 }}>
                  <a href={`#/runs/${encodeURIComponent(r.slug)}`}>{r.title}</a>
                  <div className="muted small">{r.slug}</div>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <Row label="领域" cells={runs.map((r) => <DomainChip domain={r.domain} />)} />
            <Row label="门禁" cells={runs.map((r) => <VerdictBadge run={r} />)} />
            <Row label="起止" cells={runs.map((r) => <span className="small">{ago(r.started_at)} → {r.finished_at ? ago(r.finished_at) : '—'}</span>)} />
            <Row label="轮次 / 步数" cells={runs.map((r) => `${r.rounds} / ${r.turns}`)} />
            <Row label="耗时" cells={runs.map((r) => fmtDur(r.duration_s))} />
            <Row label="token" cells={runs.map((r) => `${fmtTokens(r.input_tokens)} / ${fmtTokens(r.output_tokens)}`)} />
            <Row label="研报" cells={runs.map((r) => (r.has_report ? '有' : '无'))} />
          </tbody>
        </table>
      </div>

      <section className="card" style={{ marginTop: 16 }}>
        <h2>结论并排 <span className="muted small" style={{ fontWeight: 400 }}>取自各自研报的「结论先行」</span></h2>
        <div className="grid" style={{ gridTemplateColumns: `repeat(${Math.min(runs.length, 3)}, minmax(0, 1fr))` }}>
          {runs.map((r) => (
            <div key={r.slug}>
              <div className="muted small" style={{ marginBottom: 6 }}>{r.slug}</div>
              {r.points?.length ? (
                <ol className="points" style={{ paddingLeft: 18 }}>
                  {r.points.map((p, i) => <li key={i}>{p}</li>)}
                </ol>
              ) : <p className="muted small">{r.headline || '（没有结论先行）'}</p>}
            </div>
          ))}
        </div>
      </section>

      <section className="card" style={{ marginTop: 16 }}>
        <h2>门禁逐关</h2>
        {runs.every((r) => !r.gates?.length) ? (
          <p className="muted small">这几份都没有门禁记录（可能是不要求门禁的对话式研究）。</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>关卡</th>
                  {runs.map((r) => <th key={r.slug}>{r.slug.slice(-8)}</th>)}
                </tr>
              </thead>
              <tbody>
                {Array.from(new Set(runs.flatMap((r) => (r.gates ?? []).map((g) => g.gate)))).map((g) => (
                  <tr key={g}>
                    <td>{runs.find((r) => r.gates?.some((x) => x.gate === g))?.gates?.find((x) => x.gate === g)?.label ?? g}</td>
                    {runs.map((r) => {
                      const hit = r.gates?.find((x) => x.gate === g)
                      if (!hit) return <td key={r.slug} className="muted">—</td>
                      return (
                        <td key={r.slug} className={hit.passed ? 'status-ok' : 'status-bad'} title={hit.detail}>
                          {hit.passed ? '✓' : '✗'} {hit.detail.slice(0, 40)}
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card" style={{ marginTop: 16 }}>
        <h2>
          曲线叠加{' '}
          <span className="muted small" style={{ fontWeight: 400 }}>
            各工作区里同名的 CSV（{commonCsv.length} 份）
          </span>
        </h2>
        {commonCsv.length === 0 ? (
          <p className="muted small">这几份工作区没有同名的 CSV，没法叠图。要对比曲线，让研究员把中间结果落成同名文件（比如 work/nav.csv）。</p>
        ) : (
          <>
            <div className="row" style={{ gap: 6, flexWrap: 'wrap', marginBottom: 10 }}>
              {commonCsv.map((p) => (
                <button key={p} type="button" className={p === active ? '' : 'secondary'}
                  onClick={() => setCsv(p)} style={{ fontSize: 12, padding: '3px 9px' }}>
                  {p.split('/').pop()}
                </button>
              ))}
            </div>
            {loadingCsv ? <p className="skel">读数中…</p> : cur ? <OverlayChart items={cur} /> : null}
          </>
        )}
      </section>
    </div>
  )
}

function Row({ label, cells }: { label: string; cells: ReactNode[] }): ReactNode {
  return (
    <tr>
      <td className="muted">{label}</td>
      {cells.map((c, i) => <td key={i}>{c}</td>)}
    </tr>
  )
}
