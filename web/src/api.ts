// QuantMan dashboard 的 HTTP 与 SSE 封装：只走控制面的同源接口，不持有任何密钥。
// 远程访问时把控制面的访问令牌填在页头（只存浏览器本地）。
import { useEffect, useState } from 'react'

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

// 401 的单一出口：任何一个接口回了 401 就置位（页面显示「需要访问令牌」的门），存好令牌后整页刷新即清。
// 2026-12-15 实况：换网络 / 换浏览器打开面板，接口全 401，页面上只有一行
// 「请求失败：{"error":"unauthorized"}」加一堆 0——用户以为「登录上去就 401」，其实从没被提示要填令牌。
let unauthorized = false
const authListeners = new Set<() => void>()

function setUnauthorized(v: boolean): void {
  if (unauthorized === v) return
  unauthorized = v
  authListeners.forEach((f) => f())
}

export function useUnauthorized(): boolean {
  const [v, setV] = useState(unauthorized)
  useEffect(() => {
    const f = () => setV(unauthorized)
    authListeners.add(f)
    return () => {
      authListeners.delete(f)
    }
  }, [])
  return v
}

function authHeaders(): Record<string, string> {
  const t = token()
  return t ? { Authorization: `Bearer ${t}` } : {}
}

async function fail(r: Response): Promise<never> {
  if (r.status === 401) setUnauthorized(true)
  const text = await r.text().catch(() => r.statusText)
  throw new ApiError(r.status, text.slice(0, 400))
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!r.ok) await fail(r)
  return (await r.json()) as T
}

export function get<T>(path: string): Promise<T> {
  return request<T>('GET', path)
}

export function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>('POST', path, body)
}

export function patch<T>(path: string, body: unknown): Promise<T> {
  return request<T>('PATCH', path, body)
}

export function del<T>(path: string): Promise<T> {
  return request<T>('DELETE', path)
}

/** 上传文件：不能走 request()——它会把 body JSON 化，而 multipart 的 boundary 必须由浏览器设。 */
export async function upload<T>(path: string, form: FormData): Promise<T> {
  const r = await fetch(path, { method: 'POST', headers: authHeaders(), body: form })
  if (!r.ok) await fail(r)
  return (await r.json()) as T
}

/** 带访问令牌取二进制内容（产物预览 / 下载）：令牌走请求头，不拼进 URL。 */
export async function fetchBlob(path: string): Promise<{ blob: Blob; type: string }> {
  const r = await fetch(path, { headers: authHeaders() })
  if (!r.ok) await fail(r)
  return { blob: await r.blob(), type: (r.headers.get('content-type') ?? '').split(';')[0].trim() }
}

/** 控制面推送的事件类型：平台事件（turn_* / text / tool_use / approval / plan / todos…）+ 引擎 stream-json 方言（HelmOPC，曾用名 loadn）。
 *  未列出的类型不会回调。事件名以控制面的发布代码为准——工具调用是 tool_use，不是 stream-json 的 tool。 */
export const EVENT_TYPES = [
  'turn_queued', 'turn_started', 'turn_done', 'turn_error', 'turn_stopped', 'turn_deleted',
  'text', 'thinking', 'tool_use', 'tool_result', 'todos', 'files', 'steer', 'steer_retracted',
  'approval', 'plan', 'plan_decided', 'session_rotated', 'resync',
  // 引擎 stream-json 方言（HelmOPC，曾用名 loadn）（命令行研究的事件流等场景仍可能出现）
  'system', 'assistant', 'user', 'result', 'stream_event',
  'subagent_thinking', 'subagent_text', 'status', 'error',
] as const

export type EventHandler = (type: string, data: unknown) => void

// 每个会话已收到的事件 id：重连带 last_event_id，服务端据此补发断线窗口内的事件
const sseCursors: Record<string, number> = {}

/** 订阅一个会话的实时事件，返回取消函数。
 *
 *  票是一次性的：EventSource 内建重连会复用已消费的票而永远连不上，所以断线后关掉旧连接、换新票重建。
 *  ``onReconnect`` 在重连成功时回调（调用方据此重拉历史，把断线窗口内已落库的轮次对齐回来）。 */
export function subscribe(
  sid: string,
  onEvent: EventHandler,
  onStatus: (s: string) => void,
  onReconnect?: () => void,
): () => void {
  let es: EventSource | null = null
  let closed = false
  let backoff = 1000
  let opened = 0
  let timer: number | undefined
  sseCursors[sid] = 0 // 每次进入会话从头来：历史走详情接口，实时流只补活跃轮的尾窗
  const retry = () => {
    if (closed) return
    timer = window.setTimeout(() => void open(), backoff)
    backoff = Math.min(backoff * 2, 30000)
  }
  const open = async () => {
    try {
      const t = await get<{ ticket: string }>('/api/sse-ticket')
      if (closed) return
      let url = `/api/sessions/${encodeURIComponent(sid)}/events?ticket=${encodeURIComponent(t.ticket)}`
      if (sseCursors[sid] > 0) url += `&last_event_id=${sseCursors[sid]}`
      const sock = new EventSource(url)
      es = sock
      sock.onopen = () => {
        backoff = 1000
        onStatus('已连接')
        if (opened++ > 0) onReconnect?.()
      }
      sock.onerror = () => {
        onStatus('连接中断，重连中…')
        sock.close()
        retry()
      }
      const handler = (ev: Event) => {
        const msg = ev as MessageEvent<string>
        const eid = Number(msg.lastEventId || 0)
        if (eid && eid <= sseCursors[sid]) return // 续传窗内的重复帧丢弃
        if (eid > sseCursors[sid]) sseCursors[sid] = eid
        onEvent(msg.type, safeParse(msg.data))
      }
      for (const type of EVENT_TYPES) sock.addEventListener(type, handler)
    } catch (e) {
      onStatus(`无法订阅：${e instanceof Error ? e.message : String(e)}`)
      retry()
    }
  }
  void open()
  return () => {
    closed = true
    window.clearTimeout(timer)
    es?.close()
  }
}

function safeParse(s: string): unknown {
  try {
    return JSON.parse(s)
  } catch {
    return { raw: s }
  }
}

// ---------------------------------------------------------------- 类型（控制面返回体的字段子集）
export interface Session {
  id: string
  title: string
  profile: string
  status: string
  created_at?: string
  active_turn?: { id: number; status: string } | null
}

export interface Health {
  name: string
  version: string
  /** 引擎包名（helmopc；loadn 那一代是 loadn） */
  engine?: string
  /** 已安装引擎的版本 */
  engine_version?: string | null
  /** v0.1.0 的字段名，给旧界面留的（值同 engine_version） */
  loadn: string | null
}

export interface RuntimeConfig {
  data_root: string
  finhack_server: string
  trading: string
}

export interface Msg {
  id: number
  turn_id: number | null
  role: string
  content: string
  blocks_json?: string | null
  created_at?: string
}

export interface TurnInfo {
  id: number
  status: string
  duration_s?: number | null
  num_turns?: number | null
  usage_json?: string | null
  error?: string | null
}

export interface Artifact {
  id: number
  path: string
  kind: string
  title: string
  summary?: string | null
  size: number
  mtime?: number
  pinned?: number
}

export interface SessionDetail {
  id: string
  title: string
  profile: string
  messages: Msg[]
  messages_earlier: number
  messages_folded: number
  turns: TurnInfo[]
  artifacts: Artifact[]
}

export interface Approval {
  id: number
  action_type: string
  summary: string
  agent_note?: string
  status: string
  created_at?: string
  params?: Record<string, unknown>
  justification?: string
}

export interface PlanQuestion {
  q: string
  options: string[]
  default: number | null
}

export interface Plan {
  goal: string
  steps: string[]
  files: string[]
  risks: string[]
  questions: PlanQuestion[]
  task?: string
  revision?: number
  raw?: string
}

export interface Todo {
  subject: string
  status: string
}

export interface ResearchFile {
  path: string
  size: number
  mtime: number
  kind: string
}
