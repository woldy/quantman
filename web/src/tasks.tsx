// 「研究任务」页：进行中的研究（进度与最新一步）、按领域分组的任务库（每张卡带最新结果）、下发对话框、全部运行记录。
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ApiError, get, post } from './api'
import { Icon } from './icons'
import type { Launch, RunSummary, TaskItem } from './types'
import {
  DOMAIN_LABELS, DOMAIN_ORDER, Empty, ErrorNote, NEED_LABELS, Modal, PageHead, Section, WRITE_LABELS,
  DomainChip, VerdictBadge, ago, briefOf, fmtDur, fmtTokens, when,
} from './ui'

// ---------------------------------------------------------------- 小渲染
function bold(s: string): ReactNode {
  const parts = s.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
  return (
    <>
      {parts.map((p, i) =>
        p.startsWith('**') ? <b key={i}>{p.slice(2, -2)}</b> : p.startsWith('`') ? <code key={i}>{p.slice(1, -1)}</code> : <span key={i}>{p}</span>,
      )}
    </>
  )
}

/** 任务书是 markdown：只认标题、列表、段落与粗体 / 行内代码（够读就行，不求全）。 */
function Brief({ body }: { body: string }): ReactNode {
  const blocks: ReactNode[] = []
  let list: string[] = []
  const flush = () => {
    if (list.length) {
      blocks.push(
        <ul key={blocks.length}>
          {list.map((l, i) => (
            <li key={i}>{bold(l)}</li>
          ))}
        </ul>,
      )
      list = []
    }
  }
  for (const raw of body.split('\n')) {
    const ln = raw.trimEnd()
    if (!ln.trim()) {
      flush()
      continue
    }
    const h = ln.match(/^(#{1,4})\s+(.*)$/)
    if (h) {
      flush()
      blocks.push(<h3 key={blocks.length}>{bold(h[2])}</h3>)
      continue
    }
    const li = ln.match(/^\s*(?:[-*•]|\d+[.、)])\s+(.*)$/)
    if (li) {
      list.push(li[1])
      continue
    }
    flush()
    blocks.push(<p key={blocks.length}>{bold(ln)}</p>)
  }
  flush()
  return <div className="brief">{blocks}</div>
}

function lastLine(log: string): string {
  const lines = log.split('\n').map((x) => x.trim()).filter(Boolean)
  const last = lines[lines.length - 1] ?? ''
  return last.length > 150 ? `${last.slice(0, 149)}…` : last
}

// ---------------------------------------------------------------- 进行中
export function RunningCard({ launch, run, onOpen, onCancel }: { launch: Launch; run: RunSummary | null; onOpen: (slug: string, tab?: 'steps' | 'result') => void; onCancel: (t: Launch) => void }): ReactNode {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])
  const elapsed = Math.max(0, (now - Date.parse(launch.started_at)) / 1000)
  const turns = run?.live_turns ?? run?.turns ?? 0
  const args = launch.args ?? []
  const maxTurns = Number(args[args.indexOf('--max-turns') + 1] ?? 100)
  const pct = Math.min(100, Math.round((turns / maxTurns) * 100))
  return (
    <div className="card" style={{ display: 'grid', gap: 8 }}>
      <div className="chips">
        <span className="badge run">
          <span className="dot pulse" /> 进行中
        </span>
        {run && <DomainChip domain={run.domain} />}
        <b style={{ fontSize: 14.5 }}>{run?.title ?? launch.task_id}</b>
        <span className="grow" />
        <span className="muted small">
          {ago(launch.started_at, now)}开始 · 已跑 {fmtDur(elapsed)}
        </span>
      </div>
      {run && (
        <>
          <div className="bar" title={`第 ${turns} / ${maxTurns} 步`}>
            <i style={{ width: `${pct}%` }} />
          </div>
          <div className="muted small">
            第 {turns} / {maxTurns} 步
            {run.has_report && <span> · 已写出研报，正在收尾复核</span>}
          </div>
        </>
      )}
      {run?.last_step ? (
        <p className="brief" style={{ margin: 0 }}>
          最新一步 <span className="muted small mono">{run.last_step.ts}</span>：
          {run.last_step.name.startsWith('Quant') || run.last_step.name === 'Bash' || run.last_step.name === 'Task' ? (
            <span className="badge neutral" style={{ marginRight: 6 }}>{run.last_step.name === 'Task' ? '派复核' : run.last_step.name === 'Bash' ? '命令' : run.last_step.name}</span>
          ) : null}
          <span className="mono">{run.last_step.summary}</span>
        </p>
      ) : (
        launch.log_tail && <p className="brief" style={{ margin: 0 }}>最新一步：{lastLine(launch.log_tail)}</p>
      )}
      <div className="chips">
        <button type="button" className="secondary small" onClick={() => run && onOpen(run.slug, 'steps')}>
          <Icon name="activity" size={14} /> 看过程
        </button>
        {run?.has_report && (
          <button type="button" className="secondary small" onClick={() => onOpen(run.slug, 'result')}>
            <Icon name="file" size={14} /> 看研报
          </button>
        )}
        <span className="grow" />
        <button type="button" className="danger small" onClick={() => onCancel(launch)}>
          <Icon name="stop" size={13} /> 取消
        </button>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- 任务卡
function TaskCard({ task, run, onBrief, onLaunch, onOpen }: { task: TaskItem; run: RunSummary | null; onBrief: () => void; onLaunch: () => void; onOpen: (slug: string) => void }): ReactNode {
  return (
    <div className="card task">
      <div className="chips">
        <span className={`badge ${task.gate === 'required' ? 'warn' : 'neutral'}`}>{task.gate === 'required' ? '必须过门禁' : '不需要门禁'}</span>
        <span className="badge neutral">{WRITE_LABELS[task.writes] ?? task.writes}</span>
        {task.running && <span className="badge run"><span className="dot pulse" /> 进行中</span>}
      </div>
      <h3>{task.title}</h3>
      <p className="brief clamp clamp-2">{briefOf(task.body)}</p>
      <div className="chips">
        {task.needs.map((n) => (
          <span key={n} className="badge neutral" title={`需要：${n}`}>
            {NEED_LABELS[n] ?? n}
          </span>
        ))}
      </div>
      <div className="foot">
        <div className="verdict">
          {run ? (
            <>
              <VerdictBadge run={run} />
              <span className="when" title={run.started_at}>
                {run.running ? '正在跑' : `最近 ${ago(run.started_at)}`} · {fmtDur(run.duration_s)}
              </span>
            </>
          ) : (
            <span className="badge neutral">还没跑过</span>
          )}
        </div>
        <span className="grow" />
        <button type="button" className="ghost small" onClick={onBrief}>
          任务书
        </button>
        {run?.slug && (
          <button type="button" className="secondary small" onClick={() => onOpen(run.slug)}>
            {run.has_report ? '看结果' : '看详情'}
          </button>
        )}
        {!task.running && (
          <button type="button" className="small primary" onClick={onLaunch}>
            <Icon name="play" size={13} /> 下发
          </button>
        )}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- 页面
export function TasksPage({ onOpen }: { onOpen: (slug: string, tab?: 'result' | 'steps' | 'evidence' | 'files') => void }): ReactNode {
  const [tasks, setTasks] = useState<TaskItem[]>([])
  const [launches, setLaunches] = useState<Launch[]>([])
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [domain, setDomain] = useState('all')
  const [q, setQ] = useState('')
  const [briefTask, setBriefTask] = useState<TaskItem | null>(null)
  const [launchTask, setLaunchTask] = useState<TaskItem | null>(null)
  const [logOf, setLogOf] = useState<Launch | null>(null)
  const [yolo, setYolo] = useState(true)
  const [hours, setHours] = useState('1')
  const [turns, setTurns] = useState('100')
  const [busy, setBusy] = useState(false)
  const [tick, setTick] = useState(0)

  const refresh = useCallback(async () => {
    try {
      const [t, l, r] = await Promise.all([
        get<{ tasks: TaskItem[] }>('/api/qm/tasks'),
        get<{ runs: Launch[] }>('/api/qm/task-runs'),
        get<{ runs: RunSummary[] }>('/api/qm/runs?limit=80'),
      ])
      setTasks(t.tasks)
      setLaunches(l.runs)
      setRuns(r.runs)
      setError('')
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    void refresh()
    const id = window.setInterval(() => void refresh(), 10000)
    return () => window.clearInterval(id)
  }, [refresh, tick])

  const latestByTask = useMemo(() => {
    const m = new Map<string, RunSummary>()
    for (const r of runs) if (!m.has(r.task_id)) m.set(r.task_id, r)
    return m
  }, [runs])
  const running = launches.filter((x) => x.running)

  const doLaunch = async () => {
    if (!launchTask) return
    setBusy(true)
    try {
      await post(`/api/qm/tasks/${encodeURIComponent(launchTask.id)}/run`, {
        yolo,
        timeout_s: Math.max(0.1, Number(hours) || 1) * 3600,
        ...(turns ? { max_turns: Number(turns) } : {}),
      })
      setNotice(`已下发「${launchTask.title}」：研究员在独立进程里开工，进度与结果马上出现在这里。`)
      setLaunchTask(null)
      setTick((x) => x + 1)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  const doCancel = async (l: Launch | null) => {
    if (!l) return
    if (!window.confirm(`取消「${l.task_id}」这次研究？已写出的产物会留在工作区。`)) return
    try {
      await post(`/api/qm/task-runs/${encodeURIComponent(l.token)}/cancel`, {})
      setNotice(`已请求取消「${l.task_id}」。`)
      setTick((x) => x + 1)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    }
  }

  const shown = tasks.filter((t) => (domain === 'all' || t.domain === domain) && (!q || `${t.title} ${t.id} ${t.body}`.toLowerCase().includes(q.toLowerCase())))
  const counts = useMemo(() => {
    const m: Record<string, number> = { all: tasks.length }
    for (const t of tasks) m[t.domain] = (m[t.domain] ?? 0) + 1
    return m
  }, [tasks])
  const passed = runs.filter((r) => r.verdict.startsWith('通过') && !r.invalidated).length
  const [allRuns, setAllRuns] = useState(false)
  const tableRuns = useMemo(() => {
    if (allRuns) return runs
    const seen = new Set<string>()
    return runs.filter((r) => (seen.has(r.task_id) ? false : (seen.add(r.task_id), true)))
  }, [runs, allRuns])

  return (
    <div>
      {notice && (
        <p className="notice ok" onClick={() => setNotice('')} style={{ cursor: 'pointer', marginBottom: 12 }}>
          {notice}（点一下关掉）
        </p>
      )}
      <ErrorNote error={error} />
      <PageHead
        title="研究任务"
        sub="给 QuantMan 一个具体的投研任务，它调工具去做、留下可核查的产物，最后由确定性门禁裁决。引擎说做完了不算做完。"
        right={
          <>
            <span className="badge pass">{passed} 份研报过门禁</span>
            <span className="badge neutral">{tasks.length} 个任务书</span>
          </>
        }
      />
      {running.length > 0 && (
        <Section title="进行中" sub={running.map((x) => latestByTask.get(x.task_id)?.title ?? x.task_id).join('、')}>
          <div className="grid">
            {running.map((l) => (
              <RunningCard key={l.token} launch={l} run={latestByTask.get(l.task_id) ?? null} onOpen={onOpen} onCancel={(x) => void doCancel(x)} />
            ))}
          </div>
        </Section>
      )}
      <div className="filters">
        <Icon name="layers" size={15} />
        {['all', ...DOMAIN_ORDER].map((d) => (
          <button key={d} type="button" className={`fchip ${domain === d ? 'on' : ''}`} onClick={() => setDomain(d)}>
            {d === 'all' ? '全部领域' : DOMAIN_LABELS[d]} <span className="muted">{counts[d] ?? 0}</span>
          </button>
        ))}
        <span className="spacer" />
        <input type="search" placeholder="搜索任务书…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {DOMAIN_ORDER.filter((d) => d === domain || (domain === 'all' && shown.some((t) => t.domain === d))).map((d) => {
        const list = shown.filter((t) => t.domain === d)
        if (!list.length) return null
        const passedHere = list.filter((t) => (latestByTask.get(t.id)?.verdict ?? '').startsWith('通过')).length
        return (
          <Section key={d} title={DOMAIN_LABELS[d]} sub={`${list.length} 个任务 · ${passedHere} 个有过门禁的结果`} right={<DomainChip domain={d} />}>
            <div className="task-grid">
              {list.map((t) => (
                <TaskCard key={t.id} task={t} run={latestByTask.get(t.id) ?? null} onBrief={() => setBriefTask(t)} onLaunch={() => setLaunchTask(t)} onOpen={(s) => onOpen(s)} />
              ))}
            </div>
          </Section>
        )
      })}
      {tasks.length > 0 && shown.length === 0 && <Empty title="没有匹配的任务书">换个领域或清空搜索词。</Empty>}
      {tasks.length === 0 && !error && <p className="skel">任务库加载中…</p>}

      <Section
        title="运行记录"
        sub={allRuns ? `全部 ${runs.length} 次（含被限流打断的）` : `每个任务最新一次，共 ${tableRuns.length} 个任务`}
        right={
          <label className="check small">
            <input type="checkbox" checked={allRuns} onChange={(e) => setAllRuns(e.target.checked)} />
            显示全部运行
          </label>
        }
      >
        {runs.length === 0 ? (
          <Empty title="还没有跑过">从上面挑一个任务书点「下发」。</Empty>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>开始</th>
                  <th>任务</th>
                  <th>门禁</th>
                  <th>步数 · 耗时</th>
                  <th>结论</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {tableRuns.map((r) => {
                  const live = running.find((l) => l.task_id === r.task_id && l.log_tail)
                  return (
                    <tr key={r.slug} className="clickable" onClick={() => onOpen(r.slug)}>
                      <td className="mono">{when(r.started_at)}</td>
                      <td>
                        <div className="chips" style={{ flexWrap: 'nowrap' }}>
                          <DomainChip domain={r.domain} />
                          <b>{r.title}</b>
                        </div>
                      </td>
                      <td>
                        <VerdictBadge run={r} />
                      </td>
                      <td className="mono small">
                        {r.turns} · {fmtDur(r.duration_s)}
                        <div className="muted">{fmtTokens(r.input_tokens)} / {fmtTokens(r.output_tokens)} tokens</div>
                      </td>
                      <td className="wrap head clamp clamp-2">{r.headline || (r.has_report ? '' : <span className="muted">没有研报</span>)}</td>
                      <td style={{ whiteSpace: 'nowrap' }}>
                        <button type="button" className="ghost small" onClick={(e) => (e.stopPropagation(), onOpen(r.slug))}>
                          查看 <Icon name="arrow" size={13} />
                        </button>
                        {live && (
                          <button type="button" className="ghost small" onClick={(e) => (e.stopPropagation(), setLogOf(live))}>
                            日志
                          </button>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      {briefTask && (
        <Modal title={briefTask.title} onClose={() => setBriefTask(null)} wide>
          <div className="chips" style={{ marginBottom: 12 }}>
            <DomainChip domain={briefTask.domain} />
            <span className="badge neutral mono">{briefTask.id}</span>
            <span className="badge neutral">{WRITE_LABELS[briefTask.writes] ?? briefTask.writes}</span>
            {briefTask.needs.map((n) => (
              <span key={n} className="badge neutral">{NEED_LABELS[n] ?? n}</span>
            ))}
          </div>
          <Brief body={briefTask.body} />
          <div className="acts">
            <button type="button" className="secondary" onClick={() => setBriefTask(null)}>关闭</button>
            <button
              type="button"
              onClick={() => {
                setLaunchTask(briefTask)
                setBriefTask(null)
              }}
            >
              <Icon name="play" size={14} /> 下发这个任务
            </button>
          </div>
        </Modal>
      )}
      {launchTask && (
        <Modal title={`下发「${launchTask.title}」`} onClose={() => setLaunchTask(null)}>
          <p className="brief">
            研究员会在一个独立进程里开工：查数据、写脚本、出研报，跑完自动过门禁；撞到步数上限会带着门禁结果自己续跑。
            要提前停，在这页点「取消」。
          </p>
          <div className="form" style={{ marginTop: 14 }}>
            <label className="check">
              <input type="checkbox" checked={yolo} onChange={(e) => setYolo(e.target.checked)} />
              跳过引擎权限确认（会写文件的任务必须勾；没有平台策略层兜底）
            </label>
            <div className="grid cols-2">
              <label>
                墙钟上限（小时）
                <input type="number" min={0.1} step={0.5} value={hours} onChange={(e) => setHours(e.target.value)} />
              </label>
              <label>
                每轮最多步数
                <input type="number" min={5} max={400} step={5} value={turns} onChange={(e) => setTurns(e.target.value)} />
              </label>
            </div>
            <p className="muted small">用的是你平台密钥的额度：一个任务通常 20–40 分钟、几十万 token。</p>
          </div>
          <div className="acts">
            <button type="button" className="secondary" onClick={() => setLaunchTask(null)}>取消</button>
            <button type="button" disabled={busy} onClick={() => void doLaunch()}>
              <Icon name="play" size={14} /> {busy ? '下发中…' : '下发'}
            </button>
          </div>
        </Modal>
      )}
      {logOf && (
        <Modal title={`日志 · ${logOf.task_id}`} onClose={() => setLogOf(null)} wide>
          <pre className="log" style={{ maxHeight: '60vh' }}>{logOf.log_tail || '（还没有输出）'}</pre>
          <div className="acts">
            <button type="button" className="secondary" onClick={() => setLogOf(null)}>关闭</button>
            <button type="button" className="danger" onClick={() => (void doCancel(logOf), setLogOf(null))}>
              <Icon name="stop" size={14} /> 取消这次研究
            </button>
          </div>
        </Modal>
      )}
    </div>
  )
}
