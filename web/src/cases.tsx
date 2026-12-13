// 「案例」页：已经跑出来的研究——每个案例是一份真实模型 + 真实数据产出的研报，头条结论直接摆在卡片上。
import { useMemo, useState, type ReactNode } from 'react'
import { Icon } from './icons'
import type { RunSummary } from './types'
import { DOMAIN_LABELS, DOMAIN_ORDER, DomainChip, Empty, ErrorNote, PageHead, VerdictBadge, fmtDur, usePolling, when } from './ui'

type VFilter = 'all' | 'pass' | 'other' | 'invalid'

function CaseCard({ run, onOpen }: { run: RunSummary; onOpen: (slug: string) => void }): ReactNode {
  return (
    <div className={`card case ${run.invalidated ? 'invalid' : ''}`} onClick={() => onOpen(run.slug)} role="button" tabIndex={0}
      onKeyDown={(e) => e.key === 'Enter' && onOpen(run.slug)}>
      <div className="chips">
        <DomainChip domain={run.domain} />
        <VerdictBadge run={run} />
      </div>
      <h3>{run.title}</h3>
      {run.headline ? <p className="head clamp">{run.points.length > 1 ? run.points.join(' ') : run.headline}</p> : <p className="head muted">研报已写出，但没抓到「结论先行」一节——点开看全文。</p>}
      <div className="foot">
        <span>{when(run.finished_at || run.started_at)}</span>
        <span>{run.turns} 步 · {fmtDur(run.duration_s)}</span>
        <span className="open">读研报 <Icon name="arrow" size={13} /></span>
      </div>
    </div>
  )
}

export function CasesPage({ onOpen }: { onOpen: (slug: string) => void }): ReactNode {
  const { data, error } = usePolling<{ runs: RunSummary[]; total: number }>('/api/qm/runs?limit=80', 15000)
  const [domain, setDomain] = useState('all')
  const [v, setV] = useState<VFilter>('all')
  const [q, setQ] = useState('')
  const runs = data?.runs ?? []
  const cases = useMemo(() => {
    const list = runs.filter((r) => r.has_report || r.running)
    return list.filter((r) => (domain === 'all' || r.domain === domain)
      && (v === 'all' || (v === 'pass' ? r.verdict.startsWith('通过') && !r.invalidated : v === 'invalid' ? r.invalidated : !r.verdict.startsWith('通过') && !r.invalidated))
      && (!q || `${r.title} ${r.headline} ${r.task_id}`.toLowerCase().includes(q.toLowerCase())))
  }, [runs, domain, v, q])
  const passed = runs.filter((r) => r.verdict.startsWith('通过') && !r.invalidated)
  const domains = new Set(passed.map((r) => r.domain))
  const count = (d: string) => runs.filter((r) => r.has_report && (d === 'all' || r.domain === d)).length
  const vcount = (k: VFilter) => runs.filter((r) => r.has_report && (k === 'all' || (k === 'pass' ? r.verdict.startsWith('通过') && !r.invalidated : k === 'invalid' ? r.invalidated : !r.verdict.startsWith('通过') && !r.invalidated))).length
  return (
    <div>
      <ErrorNote error={error} />
      <PageHead
        title="案例"
        sub="每个案例都是真实模型 + 真实数据跑出来的：研究员自己查数据、写脚本、出研报，独立复核后由门禁裁决。卡片上的是研报「结论先行」的原文。"
        right={
          <>
            <span className="badge pass">{passed.length} 份过门禁</span>
            <span className="badge neutral">{domains.size} 个领域</span>
          </>
        }
      />
      <div className="filters">
        <Icon name="layers" size={15} />
        {['all', ...DOMAIN_ORDER].map((d) => (
          <button key={d} type="button" className={`fchip ${domain === d ? 'on' : ''}`} onClick={() => setDomain(d)}>
            {d === 'all' ? '全部领域' : DOMAIN_LABELS[d]} <span className="muted">{count(d)}</span>
          </button>
        ))}
        <span className="spacer" />
        {(
          [
            ['all', '全部'],
            ['pass', '过门禁'],
            ['other', '未过门禁'],
            ['invalid', '已作废'],
          ] as [VFilter, string][]
        ).map(([k, label]) => (
          <button key={k} type="button" className={`fchip ${v === k ? 'on' : ''}`} onClick={() => setV(k)}>
            {label} <span className="muted">{vcount(k)}</span>
          </button>
        ))}
        <input type="search" placeholder="搜结论或任务…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {!data && !error && <p className="skel">加载中…</p>}
      {data && cases.length === 0 && <Empty title="这个筛选下还没有案例">换一个领域，或到「研究任务」下发一个。</Empty>}
      <div className="grid cols-3" style={{ alignItems: 'start' }}>
        {cases.map((r) => (
          <CaseCard key={r.slug} run={r} onOpen={onOpen} />
        ))}
      </div>
      {data && cases.length > 0 && (
        <p className="muted small" style={{ marginTop: 16 }}>
          想看它是怎么得出这些结论的？点开任意案例：「过程」是每一次工具调用，「证据」是门禁逐关的结果与登记的证据文件。
          列表每 15 秒刷新一次。
        </p>
      )}
    </div>
  )
}
