// 定时任务：让 QuantMan 在指定时间自己醒来干活（盘后跑一次数据体检、每周一出一份复盘）。
//
// 接口是控制面现成的（/api/schedules），此前一直没接前端——「定时唤醒」因此只能靠 API 调。
// 这一页把它变成表单：建任务（到点新建会话 / 投递到现有会话）、暂停、恢复、删除。
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, del, get, patch, post } from './api'
import { Icon } from './icons'
import { Empty, ErrorNote, PageHead, useApi } from './ui'

type Job = {
  id: number
  kind: 'message' | 'new_session'
  session_id: string | null
  session_title?: string | null
  title?: string | null
  profile?: string | null
  label?: string | null
  prompt: string
  goal?: string | null
  cron?: string | null
  cron_desc?: string | null
  every_s?: number | null
  due_at?: string | null
  status: string
  is_system?: number | boolean
  max_fires?: number | null
  fires?: number
  last_error?: string | null
}

const PROFILES: [string, string][] = [
  ['quant-researcher', '量化研究员（缺省：带 QuantMan 的研究工作流与工具）'],
  ['researcher', '通用研究员'],
  ['assistant', '助理'],
]

export function SchedulesPage(): ReactNode {
  const q = useApi<{ schedules: Job[]; done_retain_days: number }>('/api/schedules')
  const [creating, setCreating] = useState(false)
  const [busy, setBusy] = useState(0)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const rows = q.data?.schedules ?? []
  const active = rows.filter((r) => r.status === 'active').length

  const toggle = async (j: Job) => {
    setBusy(j.id)
    setError('')
    try {
      await patch(`/api/schedules/${j.id}`, { status: j.status === 'active' ? 'paused' : 'active' })
      q.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(0)
    }
  }

  const remove = async (j: Job) => {
    if (!confirm(`删除定时任务「${j.label || j.title || j.id}」？已投递的历史会话不受影响。`)) return
    setBusy(j.id)
    setError('')
    try {
      await del(`/api/schedules/${j.id}`)
      q.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(0)
    }
  }

  return (
    <div>
      <PageHead
        title="定时任务"
        sub="到点自己醒来干活：盘后跑一次数据体检、每周一出一份复盘、每天盯一眼持仓。到点新建会话，或把任务投递到已有会话里。"
        right={
          <button type="button" onClick={() => setCreating((v) => !v)}>
            <Icon name="clock" size={14} /> 新建定时任务
          </button>
        }
      />
      <ErrorNote error={error || q.error} />
      {notice && (
        <p className="notice ok" onClick={() => setNotice('')} style={{ cursor: 'pointer', marginBottom: 12 }}>
          {notice}（点一下关掉）
        </p>
      )}
      {creating && (
        <ScheduleForm
          onDone={(msg) => { setCreating(false); setNotice(msg); q.reload() }}
          onError={setError}
        />
      )}

      {rows.length === 0 ? (
        <Empty title={q.data ? '还没有定时任务' : '加载中…'}>
          {q.data && '点右上角「新建定时任务」。最常用的是 cron 表达式，比如 `0 18 * * 1-5` 表示工作日 18:00。'}
        </Empty>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>任务</th>
                <th>触发</th>
                <th>下一次</th>
                <th>状态</th>
                <th>已触发</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((j) => {
                const system = Boolean(j.is_system)
                return (
                  <tr key={j.id}>
                    <td className="wrap" style={{ maxWidth: 420 }}>
                      <b>{j.label || j.title || `任务 ${j.id}`}</b>
                      {system && <span className="badge neutral" style={{ marginLeft: 6 }}>系统</span>}
                      <div className="muted small" style={{ marginTop: 2 }}>
                        {j.kind === 'new_session' ? '到点新建会话' : `投递到「${j.session_title || j.session_id}」`}
                        {j.profile ? ` · ${j.profile}` : ''}
                      </div>
                      <div className="muted small clamp" style={{ marginTop: 2 }}>{j.prompt}</div>
                    </td>
                    <td className="small">{j.cron_desc || (j.every_s ? `每 ${j.every_s}s` : '—')}</td>
                    <td className="small muted">{j.due_at ? new Date(j.due_at).toLocaleString('zh-CN', { hour12: false }) : '—'}</td>
                    <td>
                      <span className={`badge ${j.status === 'active' ? 'ok' : 'neutral'}`}>{j.status === 'active' ? '在跑' : '已暂停'}</span>
                      {j.last_error && (
                        <div className="muted small" style={{ maxWidth: 200, color: 'var(--bad)' }} title={j.last_error}>
                          {j.last_error.slice(0, 60)}
                        </div>
                      )}
                    </td>
                    <td className="small muted">{j.fires ?? 0}{j.max_fires ? ` / ${j.max_fires}` : ''}</td>
                    <td>
                      <div className="row" style={{ gap: 6 }}>
                        <button type="button" className="ghost small" disabled={busy === j.id} onClick={() => void toggle(j)}>
                          {j.status === 'active' ? '暂停' : '恢复'}
                        </button>
                        <button type="button" className="ghost small" disabled={system || busy === j.id}
                          title={system ? '系统内置任务（心跳）不可删除' : ''} onClick={() => void remove(j)}>
                          删除
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {q.data && (
        <p className="muted small" style={{ marginTop: 12 }}>
          {active} 个在跑 · 已完成任务保留 {q.data.done_retain_days || '不自动清理'} 天。
          定时任务用的是平台额度——建之前先想清楚它多久跑一次。
        </p>
      )}
    </div>
  )
}

function ScheduleForm({ onDone, onError }: { onDone: (msg: string) => void; onError: (e: string) => void }): ReactNode {
  const [kind, setKind] = useState<'new_session' | 'message'>('new_session')
  const [label, setLabel] = useState('')
  const [title, setTitle] = useState('')
  const [profile, setProfile] = useState('quant-researcher')
  const [cron, setCron] = useState('0 18 * * 1-5')
  const [prompt, setPrompt] = useState('')
  const [goal, setGoal] = useState('')
  const [maxFires, setMaxFires] = useState(20)
  const [sessions, setSessions] = useState<{ id: string; title: string }[]>([])
  const [sid, setSid] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let alive = true
    get<{ sessions: { id: string; title: string }[] }>('/api/sessions')
      .then((d) => alive && setSessions(d.sessions ?? []))
      .catch(() => alive && setSessions([]))
    return () => { alive = false }
  }, [])

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    try {
      const body: Record<string, unknown> = {
        kind, label: label || undefined, prompt, cron, max_fires: Number(maxFires) || undefined,
      }
      if (goal.trim()) body.goal = goal.trim()
      if (kind === 'new_session') {
        body.title = title
        body.profile = profile
      } else {
        if (!sid) throw new Error('投递到现有会话时必须选一个会话')
        body.session_id = sid
      }
      await post('/api/schedules', body)
      onDone(`已建「${label || title || '定时任务'}」，下一次 ${cron}`)
    } catch (err) {
      onError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="card form schedules-form" onSubmit={(e) => void submit(e)} style={{ marginBottom: 16 }}>
      <div className="grid cols-2">
        <label>
          怎么触发
          <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
            <option value="new_session">到点新建一个研究会话</option>
            <option value="message">把任务投递到已有会话</option>
          </select>
        </label>
        <label>
          cron 表达式
          <input value={cron} onChange={(e) => setCron(e.target.value)} placeholder="0 18 * * 1-5" autoComplete="off" />
        </label>
      </div>
      <div className="grid cols-2">
        <label>
          名字（便于在列表里认出来）
          <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="盘后数据体检" autoComplete="off" />
        </label>
        <label>
          最多触发次数
          <input type="number" min={1} max={1000} value={maxFires} onChange={(e) => setMaxFires(Number(e.target.value))} />
        </label>
      </div>
      {kind === 'new_session' ? (
        <div className="grid cols-2">
          <label>
            会话标题
            <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="每日数据体检" autoComplete="off" />
          </label>
          <label>
            角色
            <select value={profile} onChange={(e) => setProfile(e.target.value)}>
              {PROFILES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
            </select>
          </label>
        </div>
      ) : (
        <label>
          投递到哪个会话
          <select value={sid} onChange={(e) => setSid(e.target.value)}>
            <option value="">— 选一个 —</option>
            {sessions.map((s) => <option key={s.id} value={s.id}>{s.title || s.id}</option>)}
          </select>
        </label>
      )}
      <label>
        到点要做什么（这就是给研究员的任务）
        <textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} rows={3}
          placeholder="检查 A 股日线有没有重复入库与缺口，有的话写一份 artifacts/data-health.md" />
      </label>
      <label>
        目标与成功判据（可选，但对账时很有用）
        <input value={goal} onChange={(e) => setGoal(e.target.value)}
          placeholder="产出一份体检报告，列出所有重复日期与缺口区间" autoComplete="off" />
      </label>
      <div className="row" style={{ gap: 8 }}>
        <button type="submit" disabled={busy || !prompt.trim()}>{busy ? '保存中…' : '建任务'}</button>
        <button type="button" className="secondary" onClick={() => onDone('已取消')}>取消</button>
      </div>
    </form>
  )
}
