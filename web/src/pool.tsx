// 端点池：多个模型端点按优先级排队；被网关限流的进冷却，换下一个接着同一个会话续跑。
// 此前只有一个端点——网关的「5 小时上限」一打断，长研究就只能等人。密钥只写不读（后端只回指纹）。
import { useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, del, post } from './api'
import { Icon } from './icons'
import { ErrorNote, Section, useApi, when } from './ui'
import type { PoolView } from './types'

type Preset = { name: string; label: string; provider: string; base_url: string; model: string; note?: string }
type TestOut = { ok: boolean; detail: string; latency_ms: number; models: string[]; hint: string }

const SRC: Record<string, string> = { pool: '端点池', default: '缺省端点', env: '环境变量' }
const REASON: Record<string, string> = { cap: '用量上限', rate: '速率限制' }

export function PoolSection({ presets }: { presets: Preset[] }): ReactNode {
  const q = useApi<PoolView>('/api/qm/llm/pool')
  const [name, setName] = useState('spare')
  const [provider, setProvider] = useState('openai_compat')
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [priority, setPriority] = useState('20')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [test, setTest] = useState<Record<string, TestOut>>({})
  const view = q.data

  const run = async (key: string, fn: () => Promise<unknown>, done: string) => {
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
  const add = (e: FormEvent) => {
    e.preventDefault()
    void run('add', () =>
      post('/api/qm/llm/endpoints', {
        name: name.trim(),
        provider,
        base_url: baseUrl.trim(),
        model: model.trim(),
        api_key: apiKey.trim() || null,
        priority: Number(priority) || 100,
      }), `已保存端点「${name.trim()}」；quantman model endpoint-test --name ${name.trim()} 可以单独测它`)
  }
  const remove = (n: string) => {
    if (!window.confirm(`从端点池删掉「${n}」？config.yaml 里它的那一行会被移除。`)) return
    void run(`rm-${n}`, () => del(`/api/qm/llm/endpoints/${encodeURIComponent(n)}`), `已删除端点「${n}」`)
  }
  const testOne = (n: string) =>
    void run(`test-${n}`, async () => {
      const r = await post<TestOut>(`/api/qm/llm/endpoints/${encodeURIComponent(n)}/test`, {})
      setTest((t) => ({ ...t, [n]: r }))
    }, `已测「${n}」`)
  const applyPreset = (pname: string) => {
    const p = presets.find((x) => x.name === pname)
    if (!p) return
    setProvider(p.provider)
    setBaseUrl(p.base_url)
    setModel(p.model)
  }

  return (
    <Section
      title="端点池"
      sub="多个端点按优先级排队；被限流的进冷却，换下一个接着同一个会话续跑"
      right={view && <span className="muted small">下一次下发用：{view.active ?? '无（都在冷却）'}</span>}
    >
      <ErrorNote error={error} />
      {msg && (
        <p className="notice ok" onClick={() => setMsg('')} style={{ cursor: 'pointer' }}>
          {msg}（点一下关掉）
        </p>
      )}
      {!view ? (
        <p className="skel">读取中…</p>
      ) : (
        <div style={{ display: 'grid', gap: 12 }}>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th></th><th>端点</th><th>来源</th><th>优先级</th><th>状态</th><th>协议 · 模型</th><th>地址</th><th>密钥</th><th></th>
                </tr>
              </thead>
              <tbody>
                {view.endpoints.map((x) => (
                  <tr key={x.name}>
                    <td>{view.active === x.name ? '▶' : ''}</td>
                    <td className="mono">{x.name}</td>
                    <td>{SRC[x.source] ?? x.source}</td>
                    <td>{x.priority}</td>
                    <td>
                      {x.cooling ? (
                        <span className="badge warn" title={`还有 ${x.cooldown_left_s} 秒恢复`}>冷却 {Math.max(1, Math.ceil(x.cooldown_left_s / 60))} 分</span>
                      ) : (
                        <span className="badge ok">可用</span>
                      )}
                    </td>
                    <td>
                      {x.provider} · {x.model}
                    </td>
                    <td className="mono small">{x.base_url}</td>
                    <td className="mono small">{x.api_key || '—'}</td>
                    <td>
                      <div className="chips">
                        <button type="button" className="ghost small" disabled={busy !== ''} onClick={() => testOne(x.name)}>
                          <Icon name="spark" size={12} /> {busy === `test-${x.name}` ? '测中…' : '测'}
                        </button>
                        {x.source === 'pool' && (
                          <button type="button" className="danger small" disabled={busy !== ''} onClick={() => remove(x.name)}>
                            删
                          </button>
                        )}
                      </div>
                      {test[x.name] && (
                        <div className={`small ${test[x.name].ok ? 'status-ok' : 'status-bad'}`} style={{ marginTop: 4 }}>
                          {test[x.name].ok ? '✓ ' : '✗ '}
                          {test[x.name].detail}
                          {test[x.name].latency_ms ? `（${test[x.name].latency_ms} ms）` : ''}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {view.endpoints.length <= 1 && (
            <div className="notice">
              <b>只有一个端点</b>：被网关限流时只能等它冷却（速率限制 10 分钟、用量上限到重置时刻）。加一个别的网关做备用，长研究才敢放手跑。
            </div>
          )}
          {view.events.length > 0 && (
            <p className="muted small" style={{ margin: 0 }}>
              最近的限流记录：
              {view.events
                .slice(-5)
                .reverse()
                .map((e, i) => (
                  <span key={i}>
                    {i > 0 ? '；' : ''}
                    {e.endpoint}（{REASON[e.reason] ?? e.reason}，冷却 {Math.max(1, Math.round(e.seconds / 60))} 分钟，{when(e.at)}）
                  </span>
                ))}
            </p>
          )}
          <form className="form" onSubmit={add} style={{ maxWidth: 760 }}>
            <div className="grid cols-2">
              <label>
                端点名 name
                <input value={name} onChange={(e) => setName(e.target.value)} placeholder="spare" autoComplete="off" />
              </label>
              <label>
                优先级（数字小的先用）
                <input value={priority} onChange={(e) => setPriority(e.target.value)} inputMode="numeric" placeholder="20" />
              </label>
            </div>
            <label>
              预设（点一下自动填下面三项）
              <select
                value=""
                onChange={(e) => {
                  applyPreset(e.target.value)
                  e.target.value = ''
                }}
              >
                <option value="">— 选一个常用网关 —</option>
                {presets.map((p) => (
                  <option key={p.name} value={p.name}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>
            <div className="grid cols-2">
              <label>
                协议 provider
                <select value={provider} onChange={(e) => setProvider(e.target.value)}>
                  <option value="openai_compat">openai_compat</option>
                  <option value="anthropic">anthropic</option>
                </select>
              </label>
              <label>
                模型 model
                <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="deepseek-chat" autoComplete="off" />
              </label>
            </div>
            <label>
              地址 base_url
              <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.deepseek.com/v1" autoComplete="off" />
            </label>
            <label>
              密钥 api_key
              <input
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                type="password"
                placeholder="同名端点已存在时留空 = 保留原密钥"
                autoComplete="new-password"
              />
            </label>
            <div className="row" style={{ gap: 8 }}>
              <button type="submit" disabled={busy !== '' || !name.trim() || !model.trim()}>
                <Icon name="check" size={14} /> {busy === 'add' ? '保存中…' : '新增 / 更新这个端点'}
              </button>
              <span className="muted small">命令行等价：quantman model endpoint-add --name … --model … --api-key-stdin</span>
            </div>
          </form>
        </div>
      )}
    </Section>
  )
}

