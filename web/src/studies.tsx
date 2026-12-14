// 研究记录：你提过的每一个研究问题，三种看法——全部记录（任务运行 + 对话的列表）/ 案例（只看写出了研报的研究）/ 按问题（同一问题的多次尝试）。
//
// 为什么是一个入口三种看法：此前侧栏并列着「研究记录」「案例」「问题」三个页面，摆的却是同一批研究的三个切面——
// 用户得先搞懂区别才知道该点哪个。案例与问题不是一个独立的「东西」，是看同一份记录的另外两种方式，所以收在这里做切换。
//
// 至于后台是任务书 + 无人值守 + 门禁，还是一问一答的对话，那是执行方式，不该让用户先做选择题。
// 任务多了怎么管：搜索、按类型/领域/状态筛、按时间排、能改名能删（会话归档、运行进回收站）。
import { useMemo, useState, type ReactNode } from 'react'
import { ApiError, del, patch, post, type Session } from './api'
import { CasesView } from './cases'
import { TopicsList } from './topics'
import type { RunSummary } from './types'
import { DomainChip, Empty, ErrorNote, Modal, PageHead, VerdictBadge, ago, isSystemSession, useApi } from './ui'

export type StudyView = 'all' | 'cases' | 'topics'

const VIEW_TABS: { key: StudyView; to: string; label: string; sub: string }[] = [
  {
    key: 'all', to: '/studies', label: '全部记录',
    sub: '任务跑的和对话聊的放在同一份列表，按领域、状态、时间找。',
  },
  {
    key: 'cases', to: '/cases', label: '案例',
    sub: '只看写出了研报的研究：每张卡片是一份真实模型 + 真实数据跑出来的研报，卡片上的是「结论先行」的原文。',
  },
  {
    key: 'topics', to: '/topics', label: '按问题',
    sub: '同一个研究问题的所有尝试放在一处：试过几次、几次过门禁、最新结论是什么、每一轮是谁让谁做的。',
  },
]

type Kind = 'run' | 'session'
type Study = {
  key: string
  kind: Kind
  id: string
  title: string
  domain: string
  status: string            // running | pass | fail | invalidated | active | archived
  updated: string
  sub: string
  href: string
  raw: RunSummary | Session
}

const STATUS_LABEL: Record<string, string> = {
  running: '进行中', pass: '已过门禁', fail: '门禁不通过', invalidated: '已作废',
  active: '活跃', archived: '已归档', none: '无门禁',
}

function toStudy(r: RunSummary): Study {
  const st = r.running ? 'running' : r.invalidated ? 'invalidated' : r.verdict === '通过' ? 'pass' : r.verdict === '不通过' ? 'fail' : 'none'
  return {
    key: `run:${r.slug}`, kind: 'run', id: r.slug, title: r.title || r.task_id || r.slug,
    domain: r.domain, status: st, updated: r.finished_at || r.started_at,
    sub: r.headline ? r.headline.slice(0, 90) : (r.last_step?.summary ?? ''),
    href: `#/runs/${encodeURIComponent(r.slug)}`, raw: r,
  }
}

function toSessionStudy(s: Session): Study {
  return {
    key: `session:${s.id}`, kind: 'session', id: s.id, title: s.title || '（未命名对话）',
    domain: '', status: s.status === 'archived' ? 'archived' : 'active',
    updated: (s as unknown as { updated_at?: string }).updated_at ?? '',
    sub: s.profile ? `角色 ${s.profile}` : '', href: `#/session/${encodeURIComponent(s.id)}`, raw: s,
  }
}

/** 页面外壳：标题 + 三种看法的切换条 + 当前看法的说明；内容交给对应的视图。 */
export function StudiesPage({ view, onOpen }: { view: StudyView; onOpen: (slug: string) => void }): ReactNode {
  return (
    <div>
      <PageHead
        title="研究记录"
        sub="你提过的每一个研究问题都在这里。同一个东西的三种看法：全部记录按时间找，案例只看写出了研报的研究，按问题把同一问题的多次尝试放在一起。"
      />
      <nav className="view-tabs" aria-label="研究记录的看法">
        {VIEW_TABS.map((v) => (
          <a key={v.key} href={`#${v.to}`} className={view === v.key ? 'on' : ''} aria-current={view === v.key ? 'page' : undefined}>
            {v.label}
          </a>
        ))}
      </nav>
      <p className="view-sub">{VIEW_TABS.find((v) => v.key === view)?.sub}</p>
      {view === 'all' && <AllRecords />}
      {view === 'cases' && <CasesView onOpen={onOpen} />}
      {view === 'topics' && <TopicsList />}
    </div>
  )
}

/** 「全部记录」：任务运行 + 对话的列表（搜索 / 筛选 / 排序 / 分页 / 改名 / 删除 / 存为任务 / 勾选对比）。 */
function AllRecords(): ReactNode {
  const runs = useApi<{ runs: RunSummary[] }>('/api/qm/runs?limit=200')
  const sess = useApi<{ sessions: Session[] }>('/api/sessions')
  const [q, setQ] = useState('')
  const [kind, setKind] = useState<'' | Kind>('')
  const [domain, setDomain] = useState('')
  const [status, setStatus] = useState('')
  const [sort, setSort] = useState<'time' | 'status' | 'title'>('time')
  const [busy, setBusy] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [renaming, setRenaming] = useState<Study | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const [showSystem, setShowSystem] = useState(false)
  const [page, setPage] = useState(0)
  const [newTitle, setNewTitle] = useState('')

  const all = useMemo<Study[]>(() => {
    const out: Study[] = []
    for (const r of runs.data?.runs ?? []) out.push(toStudy(r))
    for (const s of sess.data?.sessions ?? []) {
      if (!showSystem && isSystemSession(s)) continue
      out.push(toSessionStudy(s))
    }
    return out
  }, [runs.data, sess.data, showSystem])

  const domains = useMemo(() => Array.from(new Set(all.map((s) => s.domain).filter(Boolean))).sort(), [all])
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase()
    let list = all.filter((s) => {
      if (kind && s.kind !== kind) return false
      if (domain && s.domain !== domain) return false
      if (status && s.status !== status) return false
      if (needle && !`${s.title} ${s.sub}`.toLowerCase().includes(needle)) return false
      return true
    })
    const rank: Record<string, number> = { running: 0, pass: 1, fail: 2, invalidated: 3, active: 4, archived: 5, none: 6 }
    list = list.sort((a, b) => {
      if (sort === 'title') return a.title.localeCompare(b.title)
      if (sort === 'status') return (rank[a.status] ?? 9) - (rank[b.status] ?? 9)
      return (b.updated || '').localeCompare(a.updated || '')
    })
    return list
  }, [all, q, kind, domain, status, sort])
  const PAGE = 20
  const pageRows = rows.slice(page * PAGE, page * PAGE + PAGE)
  const systemCount = (sess.data?.sessions ?? []).filter(isSystemSession).length

  const counts = useMemo(() => ({
    all: all.length,
    run: all.filter((s) => s.kind === 'run').length,
    session: all.filter((s) => s.kind === 'session').length,
    running: all.filter((s) => s.status === 'running').length,
  }), [all])

  const remove = async (s: Study) => {
    if (!confirm(`删除「${s.title}」？${s.kind === 'run' ? '会移进回收站，可恢复。' : '会话会归档，消息不再出现在列表里。'}`)) return
    setBusy(s.key)
    setError('')
    try {
      if (s.kind === 'session') await del(`/api/sessions/${encodeURIComponent(s.id)}`)
      else await del(`/api/qm/runs/${encodeURIComponent(s.id)}`)
      // 本地先摘掉，等下一次轮询自然对齐
      runs.reload?.()
      sess.reload?.()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy('')
    }
  }

  const saveAsTask = async (s: Study) => {
    const id = prompt('存成任务书：给一个 id（小写字母/数字/连字符）', s.id.toLowerCase().replace(/[^a-z0-9-]/g, '-').slice(0, 40))
    if (!id) return
    setBusy(s.key)
    setError('')
    try {
      const r = await post<{ ok: boolean; path: string; note: string }>(
        `/api/qm/runs/${encodeURIComponent(s.id)}/save-task`, { id })
      setNotice(`已存为任务书：${r.path}`)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy('')
    }
  }

  const rename = async () => {
    if (!renaming || !newTitle.trim()) return
    setBusy(renaming.key)
    setError('')
    try {
      await patch(`/api/sessions/${encodeURIComponent(renaming.id)}`, { title: newTitle.trim() })
      sess.reload?.()
      runs.reload?.()
      setRenaming(null)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy('')
    }
  }

  return (
    <div>
      <ErrorNote error={error || runs.error || sess.error} />
      {notice && (
        <p className="notice ok" onClick={() => setNotice('')} style={{ cursor: 'pointer', marginBottom: 12 }}>
          {notice}（点一下关掉）
        </p>
      )}

      <div className="card" style={{ padding: 12, display: 'grid', gap: 10, marginBottom: 16 }}>
        <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="搜标题、结论、任务 id…"
            style={{ flex: '1 1 240px' }}
            autoComplete="off"
          />
          <select value={kind} onChange={(e) => setKind(e.target.value as '' | Kind)}>
            <option value="">全部类型（{counts.all}）</option>
            <option value="run">任务运行（{counts.run}）</option>
            <option value="session">对话（{counts.session}）</option>
          </select>
          <select value={domain} onChange={(e) => setDomain(e.target.value)}>
            <option value="">全部领域</option>
            {domains.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">全部状态</option>
            {Object.entries(STATUS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <select value={sort} onChange={(e) => setSort(e.target.value as typeof sort)}>
            <option value="time">最近更新</option>
            <option value="status">按状态</option>
            <option value="title">按标题</option>
          </select>
        </div>
        <div className="muted small row" style={{ gap: 12 }}>
          <span>
            {counts.running > 0 && <><b style={{ color: 'var(--run)' }}>{counts.running}</b> 个在跑 · </>}
            筛出 {rows.length} 条 / 共 {counts.all} 条
            {systemCount > 0 && (
              <>
                {' · '}
                <button type="button" className="ghost small" onClick={() => { setShowSystem((v) => !v); setPage(0) }}>
                  {showSystem ? '隐藏' : '显示'}系统会话（{systemCount}）
                </button>
              </>
            )}
          </span>
          {picked.length > 0 && (
            <button type="button" className="ghost small" onClick={() => setPicked([])}>清空勾选（{picked.length}）</button>
          )}
          <span className="grow" />
          <button type="button" className="secondary small" disabled={picked.length < 2}
            onClick={() => { location.hash = `/compare?slugs=${encodeURIComponent(picked.join(','))}` }}
            title={picked.length < 2 ? '先勾选 2 次以上的研究' : '把选中的研究并排对比'}>
            对比选中{picked.length >= 2 ? `（${picked.length}）` : ''}
          </button>
        </div>
      </div>

      {rows.length === 0 ? (
        <Empty title={all.length ? '没有匹配的记录' : '还没有任何研究'}>
          {all.length ? '换个关键词或放宽筛选。' : '从「任务库」挑一个开始，或者到「直接对话」跟研究员说你的问题。'}
        </Empty>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th style={{ width: 36 }}>对比</th>
                <th style={{ width: 74 }}>类型</th>
                <th>标题</th>
                <th style={{ width: 120 }}>领域</th>
                <th style={{ width: 110 }}>状态</th>
                <th style={{ width: 150 }}>更新</th>
                <th style={{ width: 190 }}>操作</th>
              </tr>
            </thead>
            <tbody>
              {pageRows.map((s) => (
                <tr key={s.key}>
                  <td>
                    <input type="checkbox" checked={picked.includes(s.id)} disabled={s.kind !== 'run'}
                      onChange={(e) => setPicked((p) => (e.target.checked ? [...p, s.id] : p.filter((x) => x !== s.id)))}
                      title={s.kind === 'run' ? '勾选后可与其他研究并排对比' : '对话暂不支持对比（没有门禁与工作区产物）'} />
                  </td>
                  <td>
                    <span className="badge neutral" title={s.kind === 'run' ? '由任务书驱动，无人值守，可带门禁' : '一问一答的对话'}>
                      {s.kind === 'run' ? '任务' : '对话'}
                    </span>
                  </td>
                  <td className="wrap" style={{ maxWidth: 520 }}>
                    <a href={s.href} style={{ fontWeight: 600 }}>{s.title}</a>
                    {s.sub && <div className="muted small" style={{ marginTop: 2 }}>{s.sub}</div>}
                  </td>
                  <td>{s.domain ? <DomainChip domain={s.domain} /> : <span className="muted">—</span>}</td>
                  <td>
                    {s.kind === 'run' ? <VerdictBadge run={s.raw as RunSummary} /> : (
                      <span className={`badge ${s.status === 'archived' ? 'neutral' : 'ok'}`}>{STATUS_LABEL[s.status]}</span>
                    )}
                  </td>
                  <td className="muted small">{s.updated ? ago(s.updated) : '—'}</td>
                  <td>
                    <div className="row" style={{ gap: 6 }}>
                      <button type="button" className="ghost small" disabled={s.kind !== 'run' || busy === s.key}
                        onClick={() => void saveAsTask(s)}
                        title={s.kind === 'run' ? '把这次研究沉淀成可复用的任务书（写进数据根 tasks/）' : '对话没有任务书可沉淀'}>
                        存为任务
                      </button>
                      <button type="button" className="ghost small" disabled={s.kind !== 'session'}
                        onClick={() => { setRenaming(s); setNewTitle(s.title) }} title={s.kind === 'session' ? '改名' : '任务运行没有独立标题（跟任务书走）'}>
                        改名
                      </button>
                      <button type="button" className="ghost small" onClick={() => void remove(s)} disabled={busy === s.key} title="删除">
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {rows.length > PAGE && (
        <div className="row" style={{ gap: 8, justifyContent: 'center', marginTop: 14 }}>
          <button type="button" className="secondary" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>上一页</button>
          <span className="muted small">第 {page + 1} / {Math.ceil(rows.length / PAGE)} 页</span>
          <button type="button" className="secondary" disabled={(page + 1) * PAGE >= rows.length}
            onClick={() => setPage((p) => p + 1)}>下一页</button>
        </div>
      )}

      {renaming && (
        <Modal title="改名" onClose={() => setRenaming(null)}>
          <input value={newTitle} onChange={(e) => setNewTitle(e.target.value)} autoFocus autoComplete="off"
            onKeyDown={(e) => e.key === 'Enter' && void rename()} />
          <div className="row" style={{ marginTop: 12, gap: 8 }}>
            <button type="button" onClick={() => void rename()} disabled={!!busy}>保存</button>
            <button type="button" className="secondary" onClick={() => setRenaming(null)}>取消</button>
          </div>
        </Modal>
      )}
    </div>
  )
}
