// QuantMan dashboard 的 HTTP 与 SSE 封装：只走控制面的同源接口，不持有任何密钥。
// 远程访问时把控制面的访问令牌填在页头（只存浏览器本地）。

const TOKEN_KEY = 'quantman.token'

export function token(): string {
  return localStorage.getItem(TOKEN_KEY) ?? ''
}

export function setToken(t: string): void {
  if (t) localStorage.setItem(TOKEN_KEY, t)
  else localStorage.removeItem(TOKEN_KEY)
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

function authHeaders(): Record<string, string> {
  const t = token()
  return t ? { Authorization: `Bearer ${t}` } : {}
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!r.ok) {
    const text = await r.text().catch(() => r.statusText)
    throw new ApiError(r.status, text.slice(0, 400))
  }
  return (await r.json()) as T
}

export function get<T>(path: string): Promise<T> {
  return request<T>('GET', path)
}

export function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>('POST', path, body)
}

/** 控制面推送的事件类型：平台事件（turn_* / text / tool / thinking…）+ loadn stream-json 方言；未列出的类型不会回调。 */
export const EVENT_TYPES = [
  'turn_queued', 'turn_started', 'turn_done', 'turn_error', 'text', 'tool', 'tool_result', 'thinking',
  'system', 'assistant', 'user', 'result', 'stream_event', 'steer', 'plan', 'todos',
  'subagent_thinking', 'subagent_text', 'resync', 'status', 'error',
] as const

export type EventHandler = (type: string, data: unknown) => void

/** 订阅一个会话的实时事件。返回取消函数。SSE 带不了自定义头，先取一次性票。 */
export function subscribe(sid: string, onEvent: EventHandler, onStatus: (s: string) => void): () => void {
  let es: EventSource | null = null
  let closed = false
  const open = async () => {
    try {
      const t = await get<{ ticket: string }>('/api/sse-ticket')
      if (closed) return
      es = new EventSource(`/api/sessions/${encodeURIComponent(sid)}/events?ticket=${encodeURIComponent(t.ticket)}`)
      for (const type of EVENT_TYPES) {
        es.addEventListener(type, (ev) => {
          const msg = ev as MessageEvent<string>
          try {
            onEvent(type, JSON.parse(msg.data))
          } catch {
            onEvent(type, { raw: msg.data })
          }
        })
      }
      es.onopen = () => onStatus('已连接')
      es.onerror = () => onStatus('连接中断，重连中…')
    } catch (e) {
      onStatus(`无法订阅：${e instanceof Error ? e.message : String(e)}`)
    }
  }
  void open()
  return () => {
    closed = true
    es?.close()
  }
}

// ---------------------------------------------------------------- 类型（控制面返回体的字段子集）
export interface Session {
  id: string
  title: string
  profile: string
  status: string
  created_at?: string
}

export interface Health {
  name: string
  version: string
  loadn: string | null
}

export interface RuntimeConfig {
  data_root: string
  finhack_server: string
  trading: string
}
