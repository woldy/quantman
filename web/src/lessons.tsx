// 教训库（跨任务）：研究结题后把「下次还会踩的坑」记下来。影子模式——新教训只是待采纳，人看过点「采纳」之后，
// 才会附进同领域的任务书。自动采纳是 ARTEX 明确不走的路（RSI 契约：采纳是所有者的一次显式动作），这里也一样。
import { useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, post } from './api'
import { Icon } from './icons'
import { DOMAIN_LABELS, DOMAIN_ORDER, DomainChip, Empty, ErrorNote, PageHead, ago, domainLabel, useApi } from './ui'
import type { Lesson } from './types'

type Data = { lessons: Lesson[]; counts: Record<string, number> }
type Filter = 'all' | 'proposed' | 'adopted' | 'rejected'

export function LessonsPage({ onOpen }: { onOpen?: (slug: string) => void }): ReactNode {
  const q = useApi<Data>('/api/qm/lessons')
  const [filter, setFilter] = useState<Filter>('all')
  const [adding, setAdding] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [lesson, setLesson] = useState('')
  const [domain, setDomain] = useState('')
  const [trigger, setTrigger] = useState('')

  const items = (q.data?.lessons ?? []).filter((x) => filter === 'all' || x.status === filter)
  const counts = q.data?.counts ?? { proposed: 0, adopted: 0, rejected: 0 }

  const act = async (key: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(key)
    setError('')
    setMsg('')
    try {
      await fn()
      setMsg(done)
      q.reload()
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }
  const setStatus = (x: Lesson, status: 'adopted' | 'rejected') =>
    void act(`${status}-${x.id}`, () => post(`/api/qm/lessons/${encodeURIComponent(x.id)}/status`, { status }),
      status === 'adopted' ? `已采纳：今后「${domainLabel(x.domain)}」领域的任务书会附上它。` : '已驳回。')
  const add = (e: FormEvent) => {
    e.preventDefault()
    void act('add', () => post('/api/qm/lessons', { lesson: lesson.trim(), domain, trigger: trigger.trim() }),
      '已记下（待采纳）。看过觉得对，就点「采纳」——采纳后才会附进任务书。')
    setLesson('')
    setTrigger('')
    setAdding(false)
  }

  return (
    <div>
      <PageHead
        title="教训"
        sub="研究结题后留下的「下次还会踩的坑」。新教训先是待采纳，只展示、不生效；你点过采纳，它才会附进同领域的任务书——来源与证据都跟着走。"
        right={
          <button type="button" onClick={() => setAdding((v) => !v)}>
            <Icon name="check" size={14} /> {adding ? '收起' : '记一条教训'}
          </button>
        }
      />
      <ErrorNote error={error || q.error} />
      {msg && (
        <p className="notice ok" onClick={() => setMsg('')} style={{ cursor: 'pointer' }}>
          {msg}（点一下关掉）
        </p>
      )}
      {adding && (
        <form className="card form" onSubmit={add} style={{ marginBottom: 16, maxWidth: 820 }}>
          <label>
            一句话教训
            <textarea
              rows={2}
              value={lesson}
              onChange={(e) => setLesson(e.target.value)}
              placeholder="例如：econo_us_trycr 是 TIPS 实际利率曲线，不是名义收益率；开工先核对三个日期的 10 年期历史值"
            />
          </label>
          <div className="grid cols-2">
            <label>
              领域（任务书的 domain）
              <select value={domain} onChange={(e) => setDomain(e.target.value)}>
                <option value="">— 选领域 —</option>
                {DOMAIN_ORDER.map((k) => (
                  <option key={k} value={k}>
                    {DOMAIN_LABELS[k]}
                  </option>
                ))}
              </select>
            </label>
            <label>
              什么时候该想起它（触发条件，可选）
              <input value={trigger} onChange={(e) => setTrigger(e.target.value)} placeholder="任务书要用美国国债收益率曲线、且表名写着「名义」时" />
            </label>
          </div>
          <div className="row" style={{ gap: 8 }}>
            <button type="submit" disabled={busy !== '' || !lesson.trim() || !domain}>
              {busy === 'add' ? '记着…' : '记下（待采纳）'}
            </button>
            <span className="muted small">从某次研究详情页的「记为教训」进来会自动带上领域、来源工作区与证据文件</span>
          </div>
        </form>
      )}
      <div className="filters" style={{ marginBottom: 14 }}>
        {(
          [
            ['all', `全部 ${items.length && filter === 'all' ? items.length : q.data?.lessons.length ?? 0}`],
            ['proposed', `待采纳 ${counts.proposed ?? 0}`],
            ['adopted', `已采纳 ${counts.adopted ?? 0}`],
            ['rejected', `已驳回 ${counts.rejected ?? 0}`],
          ] as [Filter, string][]
        ).map(([k, label]) => (
          <button key={k} type="button" className={filter === k ? 'on' : ''} onClick={() => setFilter(k)}>
            {label}
          </button>
        ))}
      </div>
      {!q.data && !q.error ? (
        <p className="skel">读取中…</p>
      ) : items.length === 0 ? (
        <Empty title={filter === 'all' ? '教训库是空的' : '这个筛选下没有教训'}>
          <p className="brief">
            研究结题后，把下次还会踩的坑记下来：详情页的「把这次的教训记下来」，或上面的「记一条教训」。
            一条好的教训是一句话 + 一个触发条件，而不是一篇总结。
          </p>
        </Empty>
      ) : (
        <div className="cards">
          {items.map((x) => (
            <article key={x.id} className={`card case ${x.status === 'rejected' ? 'muted' : ''}`} style={{ display: 'grid', gap: 8 }}>
              <div className="chips" style={{ justifyContent: 'space-between' }}>
                <div className="chips">
                  <DomainChip domain={x.domain} />
                  {x.status === 'proposed' && <span className="badge warn">待采纳</span>}
                  {x.status === 'adopted' && <span className="badge pass">已采纳 · 会附进任务书</span>}
                  {x.status === 'rejected' && <span className="badge neutral">已驳回</span>}
                </div>
                <span className="muted small">{ago(x.created)}</span>
              </div>
              <p className="brief" style={{ margin: 0, fontSize: 14.5 }}>
                {x.lesson}
              </p>
              {x.trigger && (
                <p className="muted small" style={{ margin: 0 }}>
                  触发：{x.trigger}
                </p>
              )}
              {x.body && <pre className="raw" style={{ maxHeight: 200 }}>{x.body}</pre>}
              <div className="muted small" style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
                {x.source_run ? (
                  onOpen ? (
                    <a className="link" href={`#/runs/${x.source_run}`} onClick={(e) => {
                      e.preventDefault()
                      onOpen(x.source_run)
                    }}>
                      来源：{x.source_run}
                    </a>
                  ) : (
                    <span>来源：{x.source_run}</span>
                  )
                ) : (
                  <span>手工记录</span>
                )}
                {x.evidence.length > 0 && <span title={x.evidence.join('\n')}>证据 {x.evidence.length} 个文件</span>}
              </div>
              {x.status !== 'rejected' && (
                <div className="chips">
                  {x.status === 'proposed' && (
                    <button type="button" disabled={busy !== ''} onClick={() => setStatus(x, 'adopted')}>
                      <Icon name="check" size={13} /> 采纳
                    </button>
                  )}
                  <button type="button" className="ghost small" disabled={busy !== ''} onClick={() => setStatus(x, 'rejected')}>
                    {x.status === 'adopted' ? '撤销采纳并驳回' : '驳回'}
                  </button>
                </div>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  )
}
