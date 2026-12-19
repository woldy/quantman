// 设置：模型端点。开源产品的第一道门槛就是「填上我的 API key」——这一页让它不必翻文档、不必手改 YAML。
// 密钥只写不读：后端永远只回指纹，页面上的密码框留空就表示保留原值。
import { useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, post } from './api'
import { Icon } from './icons'
import { ErrorNote, PageHead, Section, useApi } from './ui'
import { PoolSection } from './pool'

type Preset = { name: string; label: string; provider: string; base_url: string; model: string; note: string }
type LLM = {
  provider: string
  base_url: string
  model: string
  api_key_set: boolean
  api_key_masked: string
  sources: Record<string, string>
  fallback: boolean
  configured: boolean
  usable: boolean
  config_path: string
  presets?: Preset[]
}
type TestOut = { ok: boolean; detail: string; latency_ms: number; models: string[]; hint: string }

export function SettingsPage(): ReactNode {
  const q = useApi<LLM>('/api/qm/llm')
  const cfg = q.data
  const presets = cfg?.presets ?? []
  const [provider, setProvider] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [testing, setTesting] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  const [test, setTest] = useState<TestOut | null>(null)

  // 首次拿到配置时把表单填上（用户改过就别覆盖）
  const seeded = useState(false)
  if (cfg && !seeded[0]) {
    seeded[1](true)
    setProvider(cfg.provider)
    setBaseUrl(cfg.base_url)
    setModel(cfg.model)
  }

  const applyPreset = (name: string) => {
    const p = presets.find((x) => x.name === name)
    if (!p) return
    setProvider(p.provider)
    setBaseUrl(p.base_url)
    setModel(p.model)
    setError('')
    setTest(null)
  }

  const save = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    setSaved('')
    setTest(null)
    try {
      const body: Record<string, string | undefined> = { provider, base_url: baseUrl, model }
      if (apiKey.trim()) body.api_key = apiKey.trim()       // 留空 = 保留原值
      const res = await post<LLM>('/api/qm/llm', body)
      setSaved('已保存。新起的研究会立即用这套端点；正在跑的会话沿用旧值。')
      setApiKey('')
      setProvider(res.provider)
      setBaseUrl(res.base_url)
      setModel(res.model)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const runTest = async () => {
    setTesting(true)
    setError('')
    setTest(null)
    try {
      setTest(await post<TestOut>('/api/qm/llm/test', {}))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setTesting(false)
    }
  }

  // 只填了 provider / 只填了地址都算没配好：研究一样跑不起来
  const status = !cfg ? null : cfg.usable ? 'ok' : 'bad'

  return (
    <div>
      <PageHead
        title="设置 · 模型端点"
        sub="QuantMan 靠大模型做研究：这里填的是你自己的模型网关（兼容 OpenAI 或 Anthropic 协议都行）。密钥只写不读，落在本机 config.yaml（0600）。"
        right={
          <button type="button" className="secondary" onClick={() => void runTest()} disabled={testing}>
            <Icon name="spark" size={14} /> {testing ? '测试中…' : '测试连接'}
          </button>
        }
      />
      <ErrorNote error={error || q.error} />

      {status === 'bad' && (
        <div className="card" style={{ borderColor: 'var(--bad)', marginBottom: 16 }}>
          <b>{cfg?.configured ? '模型端点还差字段。' : '还没有配置模型端点。'}</b>{' '}
          {cfg?.configured
            ? '地址与模型名都要有，研究才跑得起来。'
            : '没有它，任何研究任务都跑不起来。'}
          {cfg?.fallback && ' 现在引擎会回落到 ~/.claude/settings.json——那是别的工具的设置，换机器就失效。'}
          <div className="muted" style={{ marginTop: 6 }}>
            命令行等价操作：<code>quantman model set --preset deepseek --api-key-stdin</code>
          </div>
        </div>
      )}

      <div className="grid cols-2 settings-grid">
        <form className="card form" onSubmit={(e) => void save(e)}>
          <Section title="端点" sub="provider 决定协议：openai_compat 打 /chat/completions，anthropic 打 /v1/messages">
            <label>
              预设（点一下自动填下面三项）
              <select value="" onChange={(e) => applyPreset(e.target.value)}>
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
                  <option value="openai_compat">openai_compat（GLM / DeepSeek / Qwen / OpenAI / Ollama / vLLM）</option>
                  <option value="anthropic">anthropic（Anthropic 形态）</option>
                </select>
              </label>
              <label>
                模型 model
                <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="glm-4.6 / deepseek-chat" autoComplete="off" />
              </label>
            </div>
            <label>
              地址 base_url
              <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.deepseek.com/v1" autoComplete="off" />
            </label>
            <label>
              密钥 api_key {cfg?.api_key_set ? `（已设：${cfg.api_key_masked}，留空不改）` : ''}
              <input value={apiKey} onChange={(e) => setApiKey(e.target.value)} type="password" placeholder="sk-…" autoComplete="new-password" />
            </label>
            <div className="row" style={{ gap: 8 }}>
              <button type="submit" disabled={busy}>{busy ? '保存中…' : '保存'}</button>
              <button type="button" className="secondary" onClick={() => void runTest()} disabled={testing || busy}>
                保存前先测一次
              </button>
            </div>
            {saved && <div className="notice ok">{saved}</div>}
          </Section>
        </form>

        <div>
          <Section title="当前生效" sub="命令行 quantman model show 与这里读的是同一份配置">
            {cfg && (
              <table className="llm-kv">
                <tbody>
                  <tr><th>provider</th><td>{cfg.provider || '—'} <SourceTag s={cfg.sources.provider} /></td></tr>
                  <tr><th>base_url</th><td>{cfg.base_url || '—'} <SourceTag s={cfg.sources.base_url} /></td></tr>
                  <tr><th>model</th><td>{cfg.model || '—'} <SourceTag s={cfg.sources.model} /></td></tr>
                  <tr><th>api_key</th><td>{cfg.api_key_masked || '—'} <SourceTag s={cfg.sources.api_key} /></td></tr>
                  <tr><th>配置文件</th><td className="mono">{cfg.config_path}</td></tr>
                </tbody>
              </table>
            )}
            {cfg?.fallback && (
              <div className="notice" style={{ marginTop: 10 }}>
                这份端点来自 ~/.claude/settings.json，不是 QuantMan 的配置。建议在上面显式填一次。
              </div>
            )}
          </Section>

          {test && (
            <Section title="连接测试">
              <div className={test.ok ? 'status-ok' : 'status-bad'}>
                {test.ok ? '✓ ' : '✗ '}
                {test.detail}
                {test.latency_ms ? `（${test.latency_ms} ms）` : ''}
              </div>
              {test.hint && <div className="muted" style={{ marginTop: 6 }}>提示：{test.hint}</div>}
              {test.models?.length > 0 && (
                <div className="muted" style={{ marginTop: 6 }}>
                  可用模型（{test.models.length}）：{test.models.slice(0, 12).join('、')}
                  {test.models.length > 12 ? ' …' : ''}
                </div>
              )}
            </Section>
          )}

          <Section title="怎么选" sub="模型只影响「研究员怎么想」，不影响研究结论的可核查性">
            <ul className="muted" style={{ margin: 0, paddingLeft: 18, lineHeight: 1.9 }}>
              <li>国内直连：智谱 GLM、DeepSeek、通义千问、Moonshot、硅基流动。</li>
              <li>本地/内网：Ollama（11434）、vLLM（8000），密钥随便填。</li>
              <li>长任务建议上下文 ≥ 128k 的模型——研究任务动辄几十轮工具调用。</li>
              <li>容器部署用环境变量 HELMOPC_PROVIDER / HELMOPC_BASE_URL / HELMOPC_API_KEY / HELMOPC_MODEL 更方便。</li>
            </ul>
          </Section>
        </div>
      </div>

      <PoolSection presets={presets} />
    </div>
  )
}

function SourceTag({ s }: { s?: string }): ReactNode {
  if (!s) return null
  const label = s === 'config.yaml' ? 'config.yaml' : s.includes('.claude') ? 'claude settings' : s
  return <span className="tag" title={s} style={{ marginLeft: 6 }}>{label}</span>
}
