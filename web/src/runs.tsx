// 一次研究的详情：统一详情头（返回 / 类型 / 领域 / 门禁 / 标题 / 元信息 / 导出）+ 结果（头条结论 + 研报）、过程（工具调用时间线）、
// 证据（门禁 / 声明 / 证据文件 / 日志）、文件、上下文（构成遥测）。
// 数据来自 /api/qm/runs/{slug}（只读）；在跑的研究每 8 秒重取。研报与文件经 preview.tsx 的沙箱预览。
// 「案例」卡片、「问题」页里的每一次尝试、任务库的「看结果」、基准的「看它怎么做的」点进来都是这一个页面。
import { Fragment, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ApiError, fetchBlob, get, post } from './api'
import { Icon, toolIcon } from './icons'
import { SeriesCharts } from './charts'
import { ContextTab } from './context'
import { PreviewPane, fmtSize, type Preview } from './preview'
import type { Gate, RunDetail, RunFile, Step, TaskItem } from './types'
import { DetailHead, DomainChip, Empty, VerdictBadge, ago, fmtDur, fmtTokens, useApi, when } from './ui'

const KIND_LABEL: Record<string, string> = {
  md: 'Markdown', image: '图片', csv: '表格', json: 'JSON', txt: '文本', pdf: 'PDF', docx: 'Word', html: 'HTML', other: '文件',
}

export type Tab = 'result' | 'steps' | 'evidence' | 'files' | 'ctx'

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
      {state.kind === 'ok' && <iframe sandbox="" title={name} src={state.url} style={{ height: 'calc(100vh - 300px)', minHeight: 520 }} />}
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

type VerifyOut = { ok: boolean; unsealed: boolean; detail: string; checked: number; sealed_at: string
  changed: { file: string }[]; missing: string[]; data_changed: { path: string }[] }

/** 证据校验与一键复现：对照裁决那一刻封存的哈希复核证据（改了 / 缺了 / 数据变过逐个点名）；
 *  同一任务书、同一口径再跑一次，结果进「对比」。 */
function EvidenceActions({ run }: { run: RunDetail }): ReactNode {
  const [busy, setBusy] = useState('')
  const [res, setRes] = useState<VerifyOut | null>(null)
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const base = `/api/qm/runs/${encodeURIComponent(run.slug)}`
  const verify = async () => {
    setBusy('verify')
    setError('')
    setNote('')
    try {
      setRes(await post<VerifyOut>(`${base}/verify`, {}))
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }
  const reproduce = async () => {
    if (!window.confirm('复现一次？同一任务书、同一口径独立再做一遍（一次真实研究，用的是你配的模型端点），结果会出现在研究记录里，可在「对比」里并排看。')) return
    setBusy('reproduce')
    setError('')
    setRes(null)
    try {
      const r = await post<{ note?: string }>(`${base}/reproduce`, {})
      setNote(r.note || '已下发')
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }
  return (
    <section className="card" data-testid="evidence-actions" style={{ display: 'grid', gap: 8 }}>
      <div className="section-head" style={{ marginBottom: 0 }}>
        <h2>证据校验与复现</h2>
        <span className="muted small">封存的是裁决那一刻的哈希——证明「裁决之后证据没被动过」，不证明裁决本身不可伪造</span>
      </div>
      <div className="chips">
        <button type="button" disabled={busy !== ''} onClick={() => void verify()}>
          <Icon name="shield" size={14} /> {busy === 'verify' ? '校验中…' : '校验证据'}
        </button>
        <button type="button" className="secondary" disabled={busy !== ''} onClick={() => void reproduce()}>
          <Icon name="refresh" size={14} /> {busy === 'reproduce' ? '下发中…' : '复现一次'}
        </button>
      </div>
      {error && <p className="error">{error}</p>}
      {res && (
        <div className={`notice ${res.ok ? 'ok' : ''}`} data-testid="verify-result" style={{ display: 'grid', gap: 4 }}>
          <b>{res.unsealed ? '—' : res.ok ? '✓' : '✗'} {res.detail}</b>
          {!res.unsealed && <span className="muted small">封存于 {when(res.sealed_at)}；对照 {res.checked} 个文件</span>}
          {res.missing.map((x) => (<span key={x} className="status-bad small">缺失：{x}</span>))}
          {res.changed.map((x) => (<span key={x.file} className="status-bad small">改过：{x.file}</span>))}
          {res.data_changed.map((x) => (<span key={x.path} className="small">数据变过：{x.path}</span>))}
        </div>
      )}
      {note && <p className="notice">{note}</p>}
    </section>
  )
}

// 门禁条目的记号与配色：✓ 通过 / ✗ 不通过 / ! 提醒 / ‼ 风险（关系不满足，标红）——后两种不参与裁决
function gateTone(g: Gate): string {
  if (!g.passed) return 'fail'
  if (g.severity === 'risk') return 'risk'
  if (g.severity === 'warn') return 'warn'
  return 'pass'
}

function gateMark(g: Gate): string {
  if (!g.passed) return '✗'
  if (g.severity === 'risk') return '‼'
  if (g.severity === 'warn') return '!'
  return '✓'
}

const DECLARATION_FIELDS: [string, string][] = [
  ['attempt', '本次尝试'], ['cumulative_backtests', '累计回测'], ['model', '所用模型'],
  ['knowledge_cutoff', '模型知识截止日'], ['backtest_start', '回测 / 样本起点'],
]

function Evidence({ run }: { run: RunDetail }): ReactNode {
  const att = run.attestations || {}
  const evidence = Array.isArray(att.evidence) ? (att.evidence as { script?: string; result?: string; note?: string }[]) : []
  // 研究声明（attestations.json 的五个可选键）：有没有声明过的，决定下面显示清单还是提醒
  const declared = DECLARATION_FIELDS.filter(([k]) => k in att)
  const [open, setOpen] = useState<Record<string, boolean>>({ lookahead: true })
  // 五块原来竖着損成一根长条；宽屏下两栏并排（见 styles.css 的 .evidence-grid），窄屏仍是单列
  return (
    <div className="evidence-grid">
      <EvidenceActions run={run} />
      <div>
        <h2 style={{ fontSize: 15, margin: '0 0 8px' }}>
          门禁裁决 <span className="muted small">{run.verdict_at ? `记录于 ${when(run.verdict_at)}` : ''}</span>
        </h2>
        {run.gates.length === 0 ? (
          <Empty title="还没有落盘的门禁记录">任务跑完时由 quantman gate check 写入；旧的工作区可以在命令行运行 <code>quantman gate check &lt;工作区&gt;</code> 现算。</Empty>
        ) : (
          <div className="gates">
            {run.gates.map((g) => (
              <div key={g.gate} className={`gate ${gateTone(g)}`}>
                <span className="mk">{gateMark(g)}</span>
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
            {declared.length > 0 ? (
              <dl className="decl">
                {DECLARATION_FIELDS.filter(([k]) => k in att).map(([k, name]) => (
                  <Fragment key={k}>
                    <dt>{name}</dt>
                    <dd>{att[k] === null || att[k] === '' ? '（未写）' : String(att[k])}</dd>
                  </Fragment>
                ))}
              </dl>
            ) : (
              <p className="muted small">没有研究声明（尝试次数 / 累计回测 / 模型 / 知识截止日 / 回测起点）——跑一次 <code>quantman gate check . --diagnostics</code> 会逐条提醒。</p>
            )}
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
        <div className="span-all">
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
      kind: f.kind === 'image' ? 'image' : md ? 'md' : f.kind === 'csv' ? 'csv' : f.kind === 'json' ? 'json'
        : f.kind === 'pdf' || f.kind === 'docx' ? 'other' : 'text',
      hint: f.kind === 'pdf' ? 'PDF 用浏览器自带的阅读器打开更稳：先下载。' : '',
      url: `${base}/file?path=${encodeURIComponent(f.path)}${md ? '&render=html' : ''}`,
      download: `${base}/file?path=${encodeURIComponent(f.path)}`,
    })
  }
  if (!files.length) return <Empty title="工作区里还没有可预览的文件">研报、图表、复核意见写进 artifacts/ 与 notes/ 后出现在这里。</Empty>
  const dataFiles = run.data_files ?? []
  const groups: [string, string[]][] = [
    ['数据文件（可看表、可画图）', dataFiles.map((f) => f.path)],
    ['研报与图表', files.filter((f) => f.kind === 'md' && f.path.startsWith('artifacts/')).map((f) => f.path)],
    ['其他产物', files.filter((f) => !(f.kind === 'md' && f.path.startsWith('artifacts/')) && f.path.startsWith('artifacts/')).map((f) => f.path)],
    ['过程笔记', files.filter((f) => f.path.startsWith('notes/')).map((f) => f.path)],
    ['声明', files.filter((f) => f.path === 'attestations.json').map((f) => f.path)],
  ]
  return (
    <div className="files-grid">
      {groups
        .filter(([, paths]) => paths.length)
        .map(([label, paths]) => (
          <div key={label}>
            <h2 style={{ fontSize: 15, margin: '0 0 6px' }}>{label}</h2>
            <ul className="artifacts">
              {paths.map((p) => {
                const f = files.find((x) => x.path === p) ?? dataFiles.find((x) => x.path === p)
                return (
                  <li key={p}>
                    <button type="button" className="link mono" onClick={() => f && open(f as RunFile)}>
                      {f?.kind === 'image' ? '🖼 ' : f?.kind === 'md' ? '📄 ' : f?.kind === 'csv' ? '📊 ' : f?.kind === 'json' ? '{} ' : ''}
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
      <p className="muted small span-all">
        只读工作区的 artifacts/、notes/、work/ 下的 csv/json 与 attestations.json；
        脚本、回测结果与事件流不在这里。
      </p>
      {preview && <PreviewPane preview={preview} onClose={() => setPreview(null)} />}
    </div>
  )
}

/** 导出研报：走 fetch 是因为接口要令牌——`<a href>` 带不上 Authorization 头。 */
async function exportReport(slug: string): Promise<void> {
  const { blob } = await fetchBlob(`/api/qm/research/${encodeURIComponent(slug)}/export?format=html`)
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${slug}.html`
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 5000)
}

/** 干预面板：
 *  - 研究员停下来问人（work/ASK.md）：横幅 + 回答框——回答就是下一轮的指令（续跑同一个工作区）；
 *  - 在跑：可以插话（引擎在下一轮调用模型前消费）、可以取消；
 *  - 已结束：带着补充要求续跑一轮、新开一轮、把这次的教训记进教训库（待采纳）。
 *  这一步对研究员是透明的：回答与补充要求都会原样进入它的任务。 */
function Intervene({ run, onLaunched }: { run: RunDetail; onLaunched: (msg: string) => void }): ReactNode {
  const tasks = useApi<{ tasks: TaskItem[] }>('/api/qm/tasks')
  const [note, setNote] = useState('')
  const [steerText, setSteerText] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [confirmCancel, setConfirmCancel] = useState(false)
  const [lessonOpen, setLessonOpen] = useState(false)
  const [lessonText, setLessonText] = useState('')
  const task = (tasks.data?.tasks ?? []).find((t) => t.id === run.task_id)
  const base = `/api/qm/tasks/${encodeURIComponent(run.task_id)}/run`
  const launch = async (resume: boolean) => {
    setBusy(resume ? 'resume' : 'fresh')
    setError('')
    try {
      await post(base, { yolo: true, resume, timeout_s: 3600, max_turns: 100, note: note.trim() || null })
      onLaunched(resume ? '已续跑：研究员接着这个工作区做，几十秒后这里会刷新成新一轮。' : '已下发新一轮：它会出现在研究记录里，任务库顶部的「进行中」也有它的卡片。')
      setNote('')
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }
  const cancel = async () => {
    if (!run.launch) return
    setBusy('cancel')
    try {
      await post(`/api/qm/task-runs/${encodeURIComponent(run.launch.token)}/cancel`, {})
      onLaunched('已请求取消：已写出的产物留在工作区，可以带着要求续跑。')
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }
  const steer = async () => {
    setBusy('steer')
    setError('')
    try {
      const res = await post<{ n: number; pending: number }>(`/api/qm/runs/${encodeURIComponent(run.slug)}/steer`, {
        text: steerText.trim(),
      })
      onLaunched(`已插话（第 ${res.n} 条${res.pending > 1 ? `，前面还有 ${res.pending - 1} 条没读` : ''}）：引擎下一轮调用模型前会读到，页面每 8 秒刷新「待消费」数。`)
      setSteerText('')
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }
  const saveLesson = async () => {
    setBusy('lesson')
    setError('')
    try {
      await post('/api/qm/lessons', { lesson: lessonText.trim(), domain: run.domain, source_run: run.slug })
      onLaunched('已记为教训（待采纳）：到「教训」页看过再采纳，采纳后才会附进同领域的任务书。')
      setLessonOpen(false)
      setLessonText('')
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }
  if (!task) return null  // 不是任务库里的研究（命令行自由研究）：没有可续跑的任务
  return (
    <section className="card" style={{ display: 'grid', gap: 10 }}>
      {run.budget?.exceeded && (
        <p className="notice">
          任务书的预算到了上限（{run.budget.exceeded === 'max_tokens' ? `累计 ${fmtTokens(run.budget.used?.total ?? 0)} token，上限 ${fmtTokens(run.budget.limit ?? 0)}` : run.budget.exceeded}），自动续跑已停在这里。确认要继续，就带着要求续跑一轮。
        </p>
      )}
      <div className="section-head" style={{ marginBottom: 0 }}>
        <h2>干预</h2>
        <span className="muted small">
          {run.running
            ? '在跑的研究可以插话：引擎在下一轮调用模型前读到'
            : run.waiting
              ? '回答之后它接着做'
              : '带着要求续跑一轮，或新开一轮'}
        </span>
      </div>
      {error && <p className="error">{error}</p>}
      {run.running ? (
        <>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <input
              style={{ flex: '1 1 280px' }}
              value={steerText}
              onChange={(e) => setSteerText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && steerText.trim() && busy === '') {
                  e.preventDefault()
                  void steer()
                }
              }}
              placeholder="插一句话，例如：注意用复权价；口径拿不准就停下来问我"
              aria-label="插话"
            />
            <button type="button" disabled={busy !== '' || !steerText.trim()} onClick={() => void steer()}>
              <Icon name="chat" size={14} /> {busy === 'steer' ? '发送中…' : '插话'}
            </button>
          </div>
          <p className="brief" style={{ margin: 0 }}>
            正在跑（第 {run.live_turns ?? run.turns} 步）。
            {run.steer_pending > 0
              ? `有 ${run.steer_pending} 条插话待消费——引擎读到后这里会归零；那一轮结束时还没读到的，续跑时会带回任务。`
              : '没有待消费的插话。'}
            取消会终止整个进程组，已写出的产物留在工作区。
          </p>
          <div className="chips">
            {!confirmCancel ? (
              <button type="button" className="danger small" onClick={() => setConfirmCancel(true)}>
                <Icon name="stop" size={13} /> 取消这次研究
              </button>
            ) : (
              <>
                <button type="button" className="danger small" disabled={busy === 'cancel'} onClick={() => void cancel()}>
                  确认取消
                </button>
                <button type="button" className="ghost small" onClick={() => setConfirmCancel(false)}>
                  不取消
                </button>
              </>
            )}
          </div>
        </>
      ) : !run.waiting ? (
        <>
          <textarea
            rows={3}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="给研究员的补充要求（可选），例如：把费用敏感性补上；只看 2021 年以后；用复权价重算……"
          />
          <div className="chips">
            <button type="button" disabled={busy !== ''} onClick={() => void launch(true)}>
              <Icon name="refresh" size={14} /> {busy === 'resume' ? '续跑中…' : '带着要求续跑一轮'}
            </button>
            <button type="button" className="secondary" disabled={busy !== ''} onClick={() => void launch(false)}>
              <Icon name="play" size={14} /> {busy === 'fresh' ? '下发中…' : '新开一轮（新工作区）'}
            </button>
            <span className="muted small">墙钟 1 小时 · 每轮最多 100 步 · 用的是你平台密钥的额度</span>
          </div>
          <details open={lessonOpen} onToggle={(e) => setLessonOpen((e.target as HTMLDetailsElement).open)}>
            <summary className="muted" style={{ cursor: 'pointer' }}>把这次的教训记下来（下次还会踩的坑）</summary>
            <div style={{ display: 'grid', gap: 8, marginTop: 8 }}>
              <textarea
                rows={2}
                value={lessonText}
                onChange={(e) => setLessonText(e.target.value)}
                placeholder="一句话，例如：econo_us_trycr 是 TIPS 实际利率曲线，不是名义收益率；开工先核对三个日期的 10 年期历史值"
              />
              <div className="chips">
                <button type="button" className="secondary" disabled={busy !== '' || !lessonText.trim()} onClick={() => void saveLesson()}>
                  <Icon name="book" size={14} /> {busy === 'lesson' ? '记着…' : '记为教训（待采纳）'}
                </button>
                <span className="muted small">领域按这次研究记（{run.domain}）；采纳后才会附进同领域的任务书</span>
              </div>
            </div>
          </details>
        </>
      ) : null}
    </section>
  )
}

/** 「它在等你回答」：研究员停下来问人（work/ASK.md）。放在页面级——不管这次研究是不是任务库里的，
 *  问题本身都要让人一眼看见；能回答的（任务库里的研究）在下面的干预面板里回答。 */
function AskBanner({ run }: { run: RunDetail }): ReactNode {
  if (!run.waiting) return null
  return (
    <div className="notice" data-testid="ask-banner" style={{ display: 'grid', gap: 6 }}>
      <b>它在等你回答。</b> 第 {run.waiting.round ?? '—'} 轮停下来，有一个只有你能定的问题：
      {run.ask?.text ? <pre className="raw" style={{ maxHeight: 260, margin: 0 }}>{run.ask.text}</pre> : <p className="brief">{run.waiting.excerpt}</p>}
      <span className="muted small">全文在 {run.waiting.file}；它没有自己猜着往下做——猜错口径的研报过了门禁也会作废。</span>
    </div>
  )
}

export function RunPage({ slug, back, initialTab }: { slug: string; back: { label: string; onClick: () => void }; initialTab?: Tab }): ReactNode {
  const { run, error } = useRun(slug)
  const [tab, setTab] = useState<Tab>(initialTab ?? 'result')
  const [notice, setNotice] = useState('')
  useEffect(() => {
    if (run) document.title = `${run.title} · QuantMan`
    return () => void (document.title = 'QuantMan')
  }, [run])
  const steps = run?.steps ?? []
  const texts = steps.filter((s) => s.kind === 'text').slice(-3)
  // 工作区里的 CSV 优先取 work/（研究员落中间结果的地方），再取 artifacts/ 的
  const csvPaths = (run?.files ?? [])
    .filter((f) => f.kind === 'csv')
    .sort((a, b) => (a.path.startsWith('work/') ? -1 : 1) - (b.path.startsWith('work/') ? -1 : 1))
    .map((f) => f.path)
  return (
    <div className="run-page">
      <div className="run-head">
        <DetailHead
          back={back}
          kind="run"
          badges={run && (
            <>
              <DomainChip domain={run.domain} />
              <VerdictBadge run={run} />
              {run.invalidated && <span className="badge fail">口径有错，结论作废</span>}
              {run.degenerate && (
                <span className="badge fail" data-testid="degenerate-badge" title={run.degenerate.why}>
                  输出退化
                </span>
              )}
              {run.waiting && (
                <span className="badge warn" data-testid="waiting-badge">
                  等你回答 · 第 {run.waiting.round ?? '—'} 轮
                </span>
              )}
            </>
          )}
          title={run?.title ?? (error ? '读取失败' : '加载中…')}
          meta={run ? [
            <>开始 {when(run.started_at)}</>,
            <>耗时 {fmtDur(run.duration_s)}</>,
            <>{run.rounds} 轮 · {run.running ? `${run.live_turns ?? run.turns} 步` : `${run.turns} 步`}</>,
            <>tokens {fmtTokens(run.input_tokens)} / {fmtTokens(run.output_tokens)}</>,
            run.finished_at ? <>结束 {ago(run.finished_at)}</> : null,
            run.running ? <>每 8 秒刷新</> : null,
            run.launch ? <span className="mono">{run.launch.token}</span> : null,
          ].filter(Boolean) : undefined}
          actions={run?.report ? (
            <button type="button" className="secondary small" onClick={() => void exportReport(run.slug)}
              title="自包含 HTML：图片内联、样式内嵌，发给同事双击就能看。公开分享链接需要另起 share server + 反向代理，见 docs/deploy.md">
              <Icon name="external" size={14} /> 导出研报（HTML）
            </button>
          ) : undefined}
        />
        {error && <p className="error">读取失败：{error}</p>}
      </div>
      {/* 提醒与干预：窄屏在页签上方；宽屏（见 styles.css 的 .run-page）挪到右栏 sticky——读研报、翻过程时插话不用滚回页顶 */}
      <div className="run-aside">
        {run?.degenerate && (
          <div className="notice" data-testid="degenerate-notice">
            <b>这一轮没有做出研究。</b>{' '}{run.degenerate.why}。
            它已被当作异常中断处理（续跑 / 换端点）；如果反复出现，是当前模型或网关的问题，换一个端点再试。
          </div>
        )}
        {run?.endpoint_error && (
          <div className="notice" data-testid="endpoint-error" style={{ borderColor: 'var(--bad-line)', background: 'var(--bad-soft)', color: 'var(--bad)' }}>
            <b>模型端点拒绝了请求，这次研究没有开始。</b>{' '}
            {run.endpoint_error.status ? `${run.endpoint_error.status}：` : ''}{run.endpoint_error.hint}。
            <span className="small" style={{ display: 'block', marginTop: 4, fontFamily: 'var(--mono)', opacity: 0.85 }}>{run.endpoint_error.detail}</span>
          </div>
        )}
        {run && <AskBanner run={run} />}
        {run && <Intervene run={run} onLaunched={(m) => setNotice(m)} />}
        {notice && (
          <p className="notice ok" onClick={() => setNotice('')} style={{ cursor: 'pointer' }}>
            {notice}（点一下关掉）
          </p>
        )}
      </div>
      <div className="run-main">
        <nav className="tabs" style={{ marginTop: 16, borderBottom: '1px solid var(--line)' }}>
          {(
            [
              ['result', '结果'],
              ['steps', '过程'],
              ['evidence', '证据'],
              ['files', '文件'],
              ['ctx', '上下文'],
            ] as [Tab, string][]
          ).map(([k, label]) => (
            <button key={k} type="button" className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>
              {label}
              {k === 'steps' && run && <span className="n">{steps.length}</span>}
              {k === 'files' && run && <span className="n">{run.files.length + (run.data_files?.length ?? 0)}</span>}
            </button>
          ))}
        </nav>
        <div className="drawer-body" style={{ padding: '20px 0 32px' }}>
          {!run && !error && <p className="skel">加载中…</p>}
          {run && tab === 'result' && (
            <div className="grid">
              {run.invalidated && (
                <div className="notice">这份研报的数据口径有错，结论不成立，已作废；任务书更正后会重跑。保留在这里是为了可追溯。</div>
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
              {run.brief && (
                <details>
                  <summary className="muted" style={{ cursor: 'pointer' }}>看任务书（研究员拿到的研究问题）</summary>
                  <pre className="raw" style={{ maxHeight: 320 }}>{run.brief}</pre>
                </details>
              )}
              {csvPaths.length > 0 && <SeriesCharts slug={run.slug} paths={csvPaths} />}
              {run.report ? (
                <ReportFrame slug={run.slug} path={run.report} />
              ) : run.running ? (
                <Empty title="研报还没写出来">
                  {texts.length ? texts.map((t, i) => <p key={i} className="brief" style={{ textAlign: 'left' }}>{t.summary}</p>) : '研究员正在查数据、写脚本。过程页能看到每一步。'}
                </Empty>
              ) : (
                <Empty title="这次研究没有产出研报">
                  {run.endpoint_error
                    ? '研究员一步没走：模型端点拒绝了请求，原因见上面的提示。改好之后带着要求续跑一轮。'
                    : '看「过程」页的最后几步与「证据」页的日志，能知道它停在哪。'}
                </Empty>
              )}
            </div>
          )}
          {run && tab === 'steps' && <Timeline steps={steps} />}
          {run && tab === 'evidence' && <Evidence run={run} />}
          {run && tab === 'files' && <Files slug={run.slug} run={run} />}
          {run && tab === 'ctx' && <ContextTab slug={run.slug} />}
        </div>
      </div>
    </div>
  )
}
