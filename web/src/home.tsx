// 概览：这是什么、此刻在做什么、已经做出来了什么、怎么开始。
import { type ReactNode } from 'react'
import { Icon } from './icons'
import { RunningCard } from './tasks'
import type { Capabilities, Launch, RunSummary, TaskItem } from './types'
import { DOMAIN_LABELS, DOMAIN_ORDER, DomainChip, Empty, ErrorNote, Section, VerdictBadge, ago, isPass, useApi, usePolling } from './ui'

export function HomePage({ onNavigate, onOpen }: { onNavigate: (p: string) => void; onOpen: (slug: string) => void }): ReactNode {
  const runs = usePolling<{ runs: RunSummary[]; total: number }>('/api/qm/runs?limit=80', 10000)
  const launches = usePolling<{ runs: Launch[] }>('/api/qm/task-runs', 10000)
  const tasks = useApi<{ tasks: TaskItem[] }>('/api/qm/tasks')
  const cap = useApi<Capabilities>('/api/qm/capabilities')
  const error = runs.error || launches.error || tasks.error
  const list = runs.data?.runs ?? []
  const live = (launches.data?.runs ?? []).filter((x) => x.running)
  const passed = list.filter((r) => isPass(r))
  const recent = passed.slice(0, 6)
  const latestByTask = new Map<string, RunSummary>()
  for (const r of list) if (!latestByTask.has(r.task_id)) latestByTask.set(r.task_id, r)
  const domains = new Set(passed.map((r) => r.domain))
  const tools = cap.data?.tools.length ?? 13
  const skills = cap.data?.skills.length ?? 9

  return (
    <div>
      <ErrorNote error={error} />
      {/* hero 两栏（宽屏，见 styles.css 的 .hero）：左边定位与三个入口，右边是覆盖的研究领域——过去这张卡在宽屏上只有左半边有字 */}
      <section className="card hero">
        <div>
        <div className="eyebrow">QuantMan · 量化研究智能体</div>
        <h1 style={{ fontSize: 28, fontWeight: 750, letterSpacing: '-0.02em', margin: '8px 0 8px', lineHeight: 1.25, maxWidth: 720 }}>
          给它一个投研任务，
          <br />
          它交回一份可核查的研报。
        </h1>
        <p className="brief" style={{ fontSize: 15, maxWidth: 720, color: 'var(--fg-2)' }}>
          从股票到期权、期货、可转债、组合与波动率——研究员自己查数据、写脚本、回测、出图，独立复核之后由确定性门禁裁决。
          每个数字都能回溯到脚本与结果文件。
        </p>
        <div className="chips" style={{ marginTop: 18 }}>
          <button type="button" className="primary" onClick={() => onNavigate('/tasks')}>
            <Icon name="play" size={15} /> 下发一个任务
          </button>
          <button type="button" className="secondary" onClick={() => onNavigate('/cases')}>
            <Icon name="cases" size={15} /> 看已完成的案例
          </button>
          <button type="button" className="ghost" onClick={() => onNavigate('/capabilities')}>
            它能做什么 <Icon name="arrow" size={14} />
          </button>
        </div>
        </div>
        <div className="hero-side">
          <div className="eyebrow">覆盖的研究领域</div>
          <div className="hero-domains">
            {DOMAIN_ORDER.map((d) => (
              <span key={d} className={`chip ${d}`}>{DOMAIN_LABELS[d]}</span>
            ))}
          </div>
          <p className="muted small">内置任务书按领域分组，也可以自己写；任务库之外的问题，直接对话。</p>
        </div>
      </section>

      <div className="stats section">
        <div className="stat">
          <div className="n">{passed.length}</div>
          <div className="l">份研报过了门禁</div>
          <div className="h">覆盖 {domains.size} 个领域 · 数字全部可溯源</div>
        </div>
        <div className="stat">
          <div className="n" style={{ color: live.length ? 'var(--run)' : undefined }}>{live.length}</div>
          <div className="l">个研究正在进行</div>
          <div className="h">{live.length ? live.map((x) => x.task_id).join('、') : '此刻没有在跑的任务'}</div>
        </div>
        <div className="stat">
          <div className="n">{tasks.data?.tasks.length ?? '—'}</div>
          <div className="l">个内置任务书</div>
          <div className="h">期权 / 期货 / 因子 / 组合 / 波动率 / 转债与基金 / 宏观 / 跨资产</div>
        </div>
        <div className="stat">
          <div className="n">{tools}</div>
          <div className="l">个研究工具 · {skills} 个技能</div>
          <div className="h">内置回测引擎 · QuantLib 定价 · qlib 因子 · 开源数据（akshare）或本机数据中枢</div>
        </div>
      </div>

      {live.length > 0 && (
        <Section title="正在进行" sub="点「看过程」能实时看到研究员每一步在调什么工具">
          <div className="card-grid wide">
            {live.map((l) => (
              <RunningCard key={l.token} launch={l} run={latestByTask.get(l.task_id) ?? null} onOpen={onOpen} onCancel={() => onNavigate('/tasks')} />
            ))}
          </div>
        </Section>
      )}

      <Section title="它是怎么工作的" sub="引擎说做完了不算做完" right={<button type="button" className="ghost small" onClick={() => onNavigate('/capabilities')}>工具、技能与门禁的细节 <Icon name="arrow" size={13} /></button>}>
        <div className="flow">
          {(cap.data?.workflow ?? [
            { title: '任务书', desc: '内置任务书写清研究问题、数据口径、评价方法与要交什么。' },
            { title: '研究员自主研究', desc: 'HelmOPC 引擎驱动的研究员调 17 个工具：查数据、写脚本、算因子、定价、回测、出图；每一步留痕。' },
            { title: '独立复核', desc: '审稿人与风控官两个数字员工各复核一遍，问题要么修、要么如实写分歧。' },
            { title: '确定性门禁', desc: '五道门由代码裁决——研报里的每个数字都要能回溯。' },
          ]).map((w) => (
            <div key={w.title}>
              <b>{w.title}</b>
              <p>{w.desc}</p>
            </div>
          ))}
        </div>
      </Section>

      <Section title="最近过门禁的研究" sub="结论取自研报的「结论先行」" right={<button type="button" className="ghost small" onClick={() => onNavigate('/cases')}>全部案例 <Icon name="arrow" size={13} /></button>}>
        {recent.length === 0 ? (
          <Empty title="还没有过门禁的研究">到「任务库」挑一个任务书下发；第一个结果通常 20–40 分钟后出现。跑过的都在「研究记录」里。</Empty>
        ) : (
          <div className="table-wrap">
            <table>
              <tbody>
                {recent.map((r) => (
                  <tr key={r.slug} className="clickable" onClick={() => onOpen(r.slug)}>
                    <td style={{ width: 110 }}>
                      <DomainChip domain={r.domain} />
                    </td>
                    <td>
                      <b>{r.title}</b>
                      <div className="muted small clamp clamp-2" style={{ whiteSpace: 'normal', maxWidth: 640 }}>
                        {r.headline || '（研报没有结论先行一节）'}
                      </div>
                    </td>
                    <td>
                      <VerdictBadge run={r} />
                    </td>
                    <td className="muted small" style={{ textAlign: 'right' }}>
                      {ago(r.finished_at || r.started_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <Section title="想让它研究什么？" sub="任务库之外的问题，直接用一句话下发">
        <div className="card" style={{ display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap' }}>
          <div style={{ flex: '1 1 380px' }}>
            <p className="brief" style={{ margin: 0, maxWidth: '80ch' }}>
              「直接对话」里写清研究想法就行，比如「检验低波动因子在 A 股 2023 年的表现」或「沪金期权的隐含波动率微笑长什么样」。
              研究员会先出计划（可选），再调工具去做。
            </p>
          </div>
          <button type="button" className="secondary" onClick={() => onNavigate('/sessions')}>
            <Icon name="chat" size={15} /> 直接对话
          </button>
        </div>
      </Section>
    </div>
  )
}
