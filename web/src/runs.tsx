// 一次研究的抽屉：结果（头条结论 + 研报）、过程（工具调用时间线）、证据（门禁 / 声明 / 证据文件 / 日志）、文件。
// 数据来自 /api/qm/runs/{slug}（只读）；在跑的研究每 8 秒重取。研报与文件经 preview.tsx 的沙箱预览。
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { ApiError, fetchBlob, get } from './api'
import { Icon, toolIcon } from './icons'
import { PreviewPane, fmtSize, type Preview } from './preview'
import type { RunDetail, RunFile, Step } from './types'
import { DomainChip, Empty, VerdictBadge, ago, fmtDur, fmtTokens, when } from './ui'

const KIND_LABEL: Record<string, string> = {
  md: 'Markdown', image: '图片', csv: '表格', json: 'JSON', txt: '文本', pdf: 'PDF', docx: 'Word', html: 'HTML', other: '文件',
}

export type Tab = 'result' | 'steps' | 'evidence' | 'files'

function useRun(slug: string | null): { run: RunDetail | null; error: string } {
  const [run, setRun] = useState<RunDetail | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!slug) return
    let alive = true
    let timer: number | undefined
    setRun(null)
    setError('')
    const tick = async () => {
      try {
        const d = await get<RunDetail>(`/api/qm/runs/${encodeURIComponent(slug)}`)
        if (!alive) return
        setRun(d)
        setError('')
        if (d.running) timer = window.setTimeout(() => void tick(), 8000)
      } catch (e: unknown) {
        if (alive) setError(e instanceof ApiError ? e.message : String(e))
      }
    }
    void tick()
    return () => {
      alive = false
      if (timer) window.clearTimeout(timer)
    }
  }, [slug])
  return { run, error }
}

/** 研报正文：带令牌取回消毒过的 HTML，放进不给脚本与同源权限的沙箱 iframe；高度随抽屉，内部滚动。 */
function ReportFrame({ slug, path }: { slug: string; path: string }): ReactNode {
  const [state, setState] = useState<{ kind: 'loading' } | { kind: 'error'; msg: string } | { kind: 'ok'; url: string }>({ kind: 'loading' })
  const [full, setFull] = useState(false)
  useEffect(() => {
    let alive = true
    let url = ''
    setState({ kind: 'loading' })
    fetchBlob(`/api/qm/research/${encodeURIComponent(slug)}/file?path=${encodeURIComponent(path)}&render=html`)
      .then(({ blob }) => {
        if (!alive) return
        url = URL.createObjectURL(blob)
        setState({ kind: 'ok', url })
      })
      .catch((e: unknown) => alive && setState({ kind: 'error', msg: e instanceof ApiError ? e.message : String(e) }))
    return () => {
      alive = false
      if (url) URL.revokeObjectURL(url)
    }
  }, [slug, path])
  const name = path.split('/').pop() || path
  return (
    <div className="paper">
      <div className="preview-head">
        <b>研报</b>
        <span className="muted small mono">{name}</span>
        <span className="grow" />
        <button type="button" className="ghost small" onClick={() => setFull(true)}>
          <Icon name="external" size={14} /> 全屏阅读
        </button>
      </div>
      {state.kind === 'loading' && <p className="muted" style={{ padding: 16 }}>研报加载中…</p>}
      {state.kind === 'error' && <p className="error" style={{ padding: 16 }}>研报读取失败：{state.msg}</p>}
      {state.kind === 'ok' && <iframe sandbox="" title={name} src={state.url} style={{ height: 'calc(100vh - 330px)', minHeight: 480 }} />}
      {full && state.kind === 'ok' && (
        <PreviewPane
          preview={{ title: '研报', name, kind: 'md', url: state.url, download: `/api/qm/research/${encodeURIComponent(slug)}/file?path=${encodeURIComponent(path)}` }}
          onClose={() => setFull(false)}
        />
      )}
    </div>
  )
}

function Timeline({ steps }: { steps: Step[] }): ReactNode {
  const counts = useMemo(() => {
    const c = { tool: 0, text: 0, error: 0 }
    for (const s of steps) if (s.kind in c) c[s.kind as keyof typeof c] += 1
    return c
  }, [steps])
  const jump = () => {
    const el = document.querySelector('[data-end-of-timeline]')
    el?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }
  if (!steps.length) return <Empty title="还没有过程记录">研究员开工后，每一次工具调用与说明都会按时间顺序出现在这里。</Empty>
  return (
    <>
      <div className="chips" style={{ marginBottom: 12 }}>
        <span className="badge neutral">{counts.tool} 次工具调用</span>
        <span className="badge neutral">{counts.text} 段说明</span>
        {counts.error > 0 && <span className="badge fail">{counts.error} 次报错</span>}
        <span className="grow" />
        <button type="button" className="ghost small" onClick={jump}>
          跳到最新 <Icon name="arrow" size={13} />
        </button>
      </div>
      <div className="timeline">
        {steps.map((s, i) => (
          <div key={i} className={`step ${s.kind}`}>
            {s.kind !== 'marker' && (
              <span className="ic">
                <Icon name={s.kind === 'tool' ? toolIcon(s.name) : s.kind === 'error' ? 'alert' : s.kind === 'text' ? 'chat' : 'tasks'} size={13} />
              </span>
            )}
            <div className="hd">
              <b>{s.name}</b>
              {s.ts && <span className="ts">{s.ts}</span>}
            </div>
            {s.summary && <div className={`sum ${s.kind === 'tool' && /^(\/|\$|cd |python|PYTHONDONTWRITE|quantman )/.test(s.summary) ? 'mono' : ''}`}>{s.summary}</div>}
          </div>
        ))}
        <div data-end-of-timeline />
      </div>
    </>
  )
}

function Evidence({ run }: { run: RunDetail }): ReactNode {
  const att = run.attestations || {}
  const evidence = Array.isArray(att.evidence) ? (att.evidence as { script?: string; result?: string; note?: string }[]) : []
  const [open, setOpen] = useState<Record<string, boolean>>({ lookahead: true })
  return (
    <div className="grid">
      <div>
        <h2 style={{ fontSize: 15, margin: '0 0 8px' }}>
          门禁裁决 <span className="muted small">{run.verdict_at ? `记录于 ${when(run.verdict_at)}` : ''}</span>
        </h2>
        {run.gates.length === 0 ? (
          <Empty title="还没有落盘的门禁记录">任务跑完时由 quantman gate check 写入；旧的工作区可以在「研究任务」页点「重新核对门禁」现算。</Empty>
        ) : (
          <div className="gates">
            {run.gates.map((g) => (
              <div key={g.gate} className={`gate ${g.passed ? 'pass' : 'fail'}`}>
                <span className="mk">{g.passed ? '✓' : '✗'}</span>
                <b>{g.label}</b>
                <span className="det">{g.detail}</span>
              </div>
            ))}
          </div>
        )}
      </div>
      <div>
        <h2 style={{ fontSize: 15, margin: '0 0 8px' }}>研究员的三项声明</h2>
        {Object.keys(att).length === 0 ? (
          <Empty title="没有 attestations.json">研究员没写声明——门禁的第一道就不会过。</Empty>
        ) : (
          <div className="kv">
            {(['lookahead', 'survivorship', 'rule_mode'] as const).map((k) => (
              <details key={k} open={Boolean(open[k])} onToggle={(e) => setOpen((o) => ({ ...o, [k]: (e.target as HTMLDetailsElement).open }))}>
                <summary>
                  {k === 'lookahead' ? '前视偏差' : k === 'survivorship' ? '幸存者偏差' : '规则模式'}
                  {typeof att[k] === 'string' && String(att[k]).includes('未回测') && k === 'rule_mode' ? <span className="badge neutral" style={{ marginLeft: 8 }}>未回测</span> : null}
                </summary>
                <p>{typeof att[k] === 'string' ? String(att[k]) : JSON.stringify(att[k])}</p>
              </details>
            ))}
          </div>
        )}
      </div>
      <div>
        <h2 style={{ fontSize: 15, margin: '0 0 8px' }}>登记的证据 <span className="muted small">脚本 → 结果文件（研报数字的出处）</span></h2>
        {evidence.length === 0 ? (
          <p className="muted small">没有登记证据文件。</p>
        ) : (
          <ul className="evidence">
            {evidence.map((e, i) => (
              <li key={i}>
                <span className="mono">{e.script}</span>
                <span className="arrow">→</span>
                <span className="mono">{e.result}</span>
                {e.note && <span className="muted">{e.note}</span>}
              </li>
            ))}
          </ul>
        )}
      </div>
      {run.log_tail && (
        <div>
          <h2 style={{ fontSize: 15, margin: '0 0 8px' }}>运行日志（末尾）</h2>
          <pre className="log">{run.log_tail}</pre>
        </div>
      )}
    </div>
  )
}

function Files({ slug, run }: { slug: string; run: RunDetail }): ReactNode {
  const [preview, setPreview] = useState<Preview | null>(null)
  const base = `/api/qm/research/${encodeURIComponent(slug)}`
  const files = run.files
  const open = (f: RunFile) => {
    const md = f.kind === 'md'
    setPreview({
      title: f.path,
      name: f.path.split('/').pop() || f.path,
      kind: f.kind === 'image' ? 'image' : md ? 'md' : f.kind === 'pdf' || f.kind === 'docx' ? 'other' : 'text',
      url: `${base}/file?path=${encodeURIComponent(f.path)}${md ? '&render=html' : ''}`,
      download: `${base}/file?path=${encodeURIComponent(f.path)}`,
    })
  }
  if (!files.length) return <Empty title="工作区里还没有可预览的文件">研报、图表、复核意见写进 artifacts/ 与 notes/ 后出现在这里。</Empty>
  const groups: [string, string[]][] = [
    ['研报与图表', files.filter((f) => f.kind === 'md' && f.path.startsWith('artifacts/')).map((f) => f.path)],
    ['其他产物', files.filter((f) => !(f.kind === 'md' && f.path.startsWith('artifacts/')) && f.path.startsWith('artifacts/')).map((f) => f.path)],
    ['过程笔记', files.filter((f) => f.path.startsWith('notes/')).map((f) => f.path)],
    ['声明', files.filter((f) => f.path === 'attestations.json').map((f) => f.path)],
  ]
  return (
    <div className="grid">
      {groups
        .filter(([, paths]) => paths.length)
        .map(([label, paths]) => (
          <div key={label}>
            <h2 style={{ fontSize: 15, margin: '0 0 6px' }}>{label}</h2>
            <ul className="artifacts">
              {paths.map((p) => {
                const f = files.find((x) => x.path === p)
                return (
                  <li key={p}>
                    <button type="button" className="link mono" onClick={() => f && open(f)}>
                      {f?.kind === 'image' ? '🖼 ' : f?.kind === 'md' ? '📄 ' : ''}
                      {p}
                    </button>
                    {f && (
                      <span className="muted small" style={{ marginLeft: 10 }}>
                        {KIND_LABEL[f.kind] ?? f.kind} · {fmtSize(f.size)}
                      </span>
                    )}
                  </li>
                )
              })}
            </ul>
          </div>
        ))}
      <p className="muted small">只读工作区的 artifacts/、notes/ 与 attestations.json；脚本、回测结果与事件流不在这里。</p>
      {preview && <PreviewPane preview={preview} onClose={() => setPreview(null)} />}
    </div>
  )
}

export function RunDrawer({ slug, onClose, tab: initialTab }: { slug: string | null; onClose: () => void; tab?: Tab }): ReactNode {
  const { run, error } = useRun(slug)
  const [tab, setTab] = useState<Tab>(initialTab ?? 'result')
  useEffect(() => {
    if (run) document.title = `${run.title} · QuantMan`
    return () => void (document.title = 'QuantMan')
  }, [run])
  useEffect(() => {
    if (!slug) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [slug, onClose])
  if (!slug) return null
  const steps = run?.steps ?? []
  const texts = steps.filter((s) => s.kind === 'text').slice(-3)
  return (
    <>
      <div className="overlay" onClick={onClose} />
      <aside className="drawer" aria-label="研究详情">
        <header className="drawer-head">
          <div className="top">
            {run && <DomainChip domain={run.domain} />}
            {run && <VerdictBadge run={run} />}
            {run?.invalidated && <span className="badge fail">口径有错，结论作废</span>}
            <button type="button" className="ghost close" onClick={onClose} aria-label="关闭">
              <Icon name="x" size={16} />
            </button>
          </div>
          <h2>{run?.title ?? (error ? '读取失败' : '加载中…')}</h2>
          <div className="meta">
            {run && (
              <>
                <span>开始 {when(run.started_at)}</span>
                <span>耗时 {fmtDur(run.duration_s)}</span>
                <span>{run.rounds} 轮 · {run.running ? `${run.live_turns ?? run.turns} 步` : `${run.turns} 步`} </span>
                <span>tokens {fmtTokens(run.input_tokens)} / {fmtTokens(run.output_tokens)}</span>
                {run.finished_at && <span>结束 {ago(run.finished_at)}</span>}
              </>
            )}
            {run?.launch && <span className="mono">{run.launch.token}</span>}
          </div>
          <nav className="tabs">
            {(
              [
                ['result', '结果'],
                ['steps', '过程'],
                ['evidence', '证据'],
                ['files', '文件'],
              ] as [Tab, string][]
            ).map(([k, label]) => (
              <button key={k} type="button" className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>
                {label}
                {k === 'steps' && run && <span className="n">{steps.length}</span>}
                {k === 'files' && run && <span className="n">{run.files.length}</span>}
              </button>
            ))}
          </nav>
        </header>
        <div className="drawer-body">
          {error && <p className="error">读取失败：{error}</p>}
          {!run && !error && <p className="skel">加载中…</p>}
          {run && tab === 'result' && (
            <div className="grid">
              {run.invalidated && (
                <div className="notice">
                  这份研报的数据口径有错，结论不成立，已作废；任务书更正后会重跑。保留在这里是为了可追溯。
                </div>
              )}
              {run.points.length > 0 && (
                <section className="card">
                  <h2>结论先行 <span className="muted small" style={{ fontWeight: 400 }}>取自研报</span></h2>
                  <ol className="points">
                    {run.points.map((p, i) => (
                      <li key={i}>{p}</li>
                    ))}
                  </ol>
                </section>
              )}
              {run.report ? (
                <ReportFrame slug={run.slug} path={run.report} />
              ) : run.running ? (
                <Empty title="研报还没写出来">
                  {texts.length ? texts.map((t, i) => <p key={i} className="brief" style={{ textAlign: 'left' }}>{t.summary}</p>) : '研究员正在查数据、写脚本。过程页能看到每一步。'}
                </Empty>
              ) : (
                <Empty title="这次研究没有产出研报">看「过程」页的最后几步与「证据」页的日志，能知道它停在哪。</Empty>
              )}
              {!run.running && !run.has_attestations && run.has_report && (
                <p className="muted small">这次研究没有写 attestations.json，门禁不会过。</p>
              )}
            </div>
          )}
          {run && tab === 'steps' && <Timeline steps={steps} />}
          {run && tab === 'evidence' && <Evidence run={run} />}
          {run && tab === 'files' && <Files slug={run.slug} run={run} />}
        </div>
      </aside>
    </>
  )
}
