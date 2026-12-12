// 「研究任务」页：任务库、下发与取消、研究运行与门禁结论、研究工作区的产物预览。只调 QuantMan 自己的 /api/qm/* 接口。
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { ApiError, get, post } from './api'
import { ResearchFilesPanel } from './preview'

interface Task {
  id: string
  title: string
  needs: string[]
  gate: string
  writes: string
  body: string
  running: boolean
}

interface Launch {
  token: string
  task_id: string
  pid: number
  started_at: string
  finished_at: string
  cancel_requested: boolean
  log: string
  args: string[] | null
  exit_code: number | null
  running?: boolean
  log_tail?: string
}

interface Gate {
  verdict: string
  failing: string[]
  detail?: string
  recorded?: boolean
}

interface Run {
  name: string
  when: string
  finished_at: string
  result: string
  rounds: number
  turns: number
  input_tokens: number
  output_tokens: number
  duration_s: number
  workspace: string
  slug: string
  gate: Gate
}

function k(n: number): string {
  return n >= 1000 ? `${Math.round(n / 1000)}k` : String(n)
}

function GateBadge({ gate }: { gate: Gate }): ReactNode {
  // verdict：现算的「通过 / 不通过 / —」或 task run 落盘的裁决（可能是「不通过（numbers）」这种带门名的）
  const cls = gate.verdict === '通过' ? 'ok' : gate.verdict.startsWith('不通过') ? 'warn' : ''
  const title = gate.detail ?? (gate.recorded ? 'task run 落盘的门禁裁决；点「重新核对门禁」现算' : gate.failing.join('、'))
  return (
    <span className={`badge ${cls}`} title={title}>
      {gate.verdict}
      {gate.verdict !== '通过' && gate.verdict !== '—' && !gate.recorded && gate.failing.length > 0 ? `（${gate.failing.join('、')}）` : ''}
    </span>
  )
}

export function TasksPage(): ReactNode {
  const [tasks, setTasks] = useState<Task[]>([])
  const [launches, setLaunches] = useState<Launch[]>([])
  const [runs, setRuns] = useState<Run[]>([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [yolo, setYolo] = useState(false)
  const [hours, setHours] = useState('4')
  const [busy, setBusy] = useState('')
  const [openTask, setOpenTask] = useState('')
  const [openLog, setOpenLog] = useState('')
  const [openFiles, setOpenFiles] = useState<{ slug: string; name: string } | null>(null)

  // 轻量轮询：任务库 / 下发记录 / 研究运行（不带门禁核对——那要读回测结果，慢）
  const refresh = useCallback(async () => {
    try {
      const [t, l, r] = await Promise.all([
        get<{ tasks: Task[] }>('/api/qm/tasks'),
        get<{ runs: Launch[] }>('/api/qm/task-runs'),
        get<{ runs: Run[] }>('/api/qm/research?limit=12'),
      ])
      setTasks(t.tasks)
      setLaunches(l.runs)
      // 门禁结论按工作区保留（带核对的那次请求给出来的），轮询不覆盖
      setRuns((prev) => {
        const known = new Map(prev.filter((x) => x.gate.verdict !== '?').map((x) => [x.workspace, x.gate]))
        return r.runs.map((x) => (known.get(x.workspace) ? { ...x, gate: known.get(x.workspace) as Gate } : x))
      })
      setError('')
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    }
  }, [])

  const refreshGates = useCallback(async () => {
    try {
      const r = await get<{ runs: Run[] }>('/api/qm/research?limit=12&gate=1')
      setRuns(r.runs)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    void refresh()
    void refreshGates()
    const id = setInterval(() => void refresh(), 8000)
    return () => clearInterval(id)
  }, [refresh, refreshGates])

  const anyRunning = launches.some((x) => x.running)
  useEffect(() => {
    if (!anyRunning) return
    // 有下发在跑：结束时刷新一次门禁结论
    const id = setInterval(() => void refresh(), 3000)
    return () => clearInterval(id)
  }, [anyRunning, refresh, refreshGates])

  const launchTask = async (id: string) => {
    setBusy(id)
    setNotice('')
    setError('')
    try {
      const h = Math.max(0.05, Number(hours) || 4)
      const rec = await post<Launch>(`/api/qm/tasks/${encodeURIComponent(id)}/run`, { yolo, timeout_s: Math.round(h * 3600) })
      setNotice(`已下发 ${id}（进程 ${rec.pid}）。日志：${rec.log}`)
      await refresh()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }

  const cancelRun = async (token: string) => {
    setBusy(token)
    try {
      await post(`/api/qm/task-runs/${encodeURIComponent(token)}/cancel`, {})
      await refresh()
      await refreshGates()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }

  return (
    <section>
      <h1>研究任务</h1>
      <p className="muted">
        给 QuantMan 一项具体的投研任务：它调工具去做，把可核查的产物留在工作区，最后由确定性门禁裁决——引擎说做完了不算做完。
      </p>
      {error && <p className="error">请求失败：{error}</p>}
      {notice && <p className="muted">{notice}</p>}

      <div className="card form">
        <label className="check">
          <input type="checkbox" checked={yolo} onChange={(e) => setYolo(e.target.checked)} /> 允许自主执行（跳过引擎权限确认）
        </label>
        <p className="muted small">
          不勾选时引擎无权写文件，除只读任务外都会卡在权限上；勾选后没有平台策略层兜底，约束来自引擎守则与拒绝规则（只写工作区与自建
          finhack 项目、行情只读、不读别人的研究目录、交易只读）。
        </p>
        <label className="check">
          每轮墙钟上限（小时）
          <input type="number" min="0.1" step="0.5" value={hours} onChange={(e) => setHours(e.target.value)} style={{ width: '6rem' }} />
          <span className="muted small">超时终止引擎进程组；未过门禁或被截停时自动续跑一轮（可再点「下发」或命令行 --resume 接着跑）。</span>
        </label>
      </div>

      <h2>任务库</h2>
      <div className="cards">
        {tasks.map((t) => (
          <div className="card" key={t.id}>
            <h3 className="mono">{t.id}</h3>
            <p>{t.title}</p>
            <p>
              <span className={`badge ${t.gate === 'required' ? 'warn' : ''}`}>门禁：{t.gate}</span>{' '}
              <span className="badge">写入：{t.writes}</span>{' '}
              <span className="badge">需要：{t.needs.length ? t.needs.join('、') : '—'}</span>{' '}
              {t.running && <span className="badge ok">进行中</span>}
            </p>
            <button type="button" onClick={() => setOpenTask(openTask === t.id ? '' : t.id)}>
              {openTask === t.id ? '收起任务书' : '看任务书'}
            </button>{' '}
            <button type="button" disabled={t.running || busy !== ''} onClick={() => void launchTask(t.id)}>
              {busy === t.id ? '下发中…' : t.running ? '已在跑' : '下发'}
            </button>
            {openTask === t.id && <pre className="task-body">{t.body}</pre>}
          </div>
        ))}
        {tasks.length === 0 && !error && <p className="muted">任务库为空或仍在加载。</p>}
      </div>

      <h2>下发记录</h2>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>任务</th>
              <th>开始</th>
              <th>状态</th>
              <th>参数</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {launches.map((x) => (
              <tr key={x.token}>
                <td className="mono">{x.task_id}</td>
                <td>{x.started_at}</td>
                <td>
                  {x.running ? (
                    <span className="badge ok">进行中 · pid {x.pid}</span>
                  ) : x.cancel_requested ? (
                    <span className="badge warn">已取消</span>
                  ) : (
                    <span className="badge">已结束</span>
                  )}
                  {x.finished_at && <span className="muted"> {x.finished_at}</span>}
                </td>
                <td className="mono">{(x.args ?? []).join(' ') || '（缺省）'}</td>
                <td>
                  <button type="button" onClick={() => setOpenLog(openLog === x.token ? '' : x.token)}>
                    {openLog === x.token ? '收起日志' : '日志'}
                  </button>{' '}
                  {x.running && (
                    <button type="button" disabled={busy !== ''} onClick={() => void cancelRun(x.token)}>
                      取消
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {openLog && (
        <pre className="log">{launches.find((x) => x.token === openLog)?.log_tail ?? '（没有日志）'}</pre>
      )}

      <h2>研究运行</h2>
      <p className="muted">
        命令行与网页下发的都在内。门禁结论来自 <code>quantman gate check</code>；「—」表示这项研究没有写声明（不是门禁类任务）。
        <button type="button" onClick={() => void refreshGates()}>
          重新核对门禁
        </button>
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>任务</th>
              <th>开始</th>
              <th>结果</th>
              <th>轮次 / 轮数</th>
              <th>tokens（入 / 出）</th>
              <th>耗时</th>
              <th>门禁</th>
              <th>产物</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.workspace} title={r.workspace}>
                <td className="mono">{r.name}</td>
                <td>{r.when}</td>
                <td>{r.result}</td>
                <td>
                  {r.turns} / {r.rounds}
                </td>
                <td>
                  {k(r.input_tokens)} / {k(r.output_tokens)}
                </td>
                <td>{Math.round(r.duration_s)}s</td>
                <td>
                  <GateBadge gate={r.gate} />
                </td>
                <td>
                  <button
                    type="button"
                    disabled={!r.slug}
                    title="研报、图表与复核意见（只读）"
                    onClick={() => setOpenFiles(openFiles?.slug === r.slug ? null : { slug: r.slug, name: r.name })}
                  >
                    {openFiles?.slug === r.slug ? '收起' : '看产物'}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {openFiles && (
        <ResearchFilesPanel
          key={openFiles.slug}
          slug={openFiles.slug}
          name={openFiles.name}
          onClose={() => setOpenFiles(null)}
        />
      )}
    </section>
  )
}
