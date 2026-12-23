// dashboard 新视图（研究任务 / 案例 / 能力）用的数据形状：与 quantman/api.py 的 /api/qm/runs、/runs/{slug}、/capabilities 对齐。

export interface RunSummary {
  slug: string
  task_id: string
  title: string
  domain: string
  started_at: string
  finished_at: string
  result: string
  rounds: number
  turns: number
  duration_s: number
  input_tokens: number
  output_tokens: number
  headline: string
  points: string[]
  invalidated: boolean
  has_report: boolean
  verdict: string
  verdict_at: string
  running: boolean
  live_turns: number | null
  last_step: { name: string; summary: string; ts: string } | null
  launch: { token: string; started_at: string; args: string[] } | null
  has_attestations: boolean
  workspace: string
  /** 研究员停下来等人回答（work/ask.json 未被回答）；不在等待时为 null */
  waiting: AskState | null
  /** 写了但还没被引擎消费的插话条数（只在跑时有意义） */
  steer_pending: number
  /** 这一轮引擎报了成功、其实是乱码或空转收工（session.json 的 degenerate） */
  degenerate: { why: string; garbled: boolean; empty_run: boolean } | null
  /** 模型端点拒绝了请求（密钥无效 / 无权限 / 欠费 / 地址不对 / 连不上 / 被限流），研究员一步没走就结束 */
  endpoint_error: EndpointError | null
}

export interface EndpointError {
  /** auth | forbidden | quota | not_found | rate_limited | unreachable | server | other */
  kind: string
  status: string
  detail: string
  hint: string
}

export interface AskState {
  excerpt: string
  at: string
  round: number | null
  file: string
}

/** 跨任务教训（影子模式：只有 adopted 才会附进任务书） */
export interface Lesson {
  id: string
  domain: string
  status: 'proposed' | 'adopted' | 'rejected'
  created: string
  updated: string
  source_run: string
  trigger: string
  lesson: string
  evidence: string[]
  body: string
  path: string
}

/** 端点池现状（/api/qm/llm/pool） */
export interface PoolEndpoint {
  name: string
  provider: string
  base_url: string
  api_key: string
  model: string
  priority: number
  source: string
  cooling: boolean
  cooldown_left_s: number
}

export interface PoolView {
  endpoints: PoolEndpoint[]
  active: string | null
  empty: boolean
  cooling: string[]
  wait_s: number
  events: { at: string; endpoint: string; reason: string; seconds: number; until: string }[]
}

/** 上下文构成（/api/qm/runs/{slug}/context）：只有长度与次数，没有内容 */
export interface ContextStats {
  workspace: string
  rounds: { round: number; input_tokens: number; cache_read: number; cache_creation: number; output_tokens: number;
    num_turns: number; duration_ms: number; exit_code: number | null; finished_at: string }[]
  turns: { round: number; i: number; tool_calls: number; tool_result_bytes: number; assistant_bytes: number;
    user_bytes: number; thinking_bytes: number; biggest_tool: { name: string; bytes: number } | null }[]
  by_round: { round: number; tool_calls: number; tool_result_bytes: number; assistant_bytes: number; thinking_bytes: number }[]
  totals: { rounds: number; tool_calls: number; tool_result_bytes: number; assistant_bytes: number; user_bytes: number;
    thinking_bytes: number; input_tokens: number; cache_read: number; cache_creation: number; output_tokens: number }
  top_tools: { name: string; calls: number; bytes: number }[]
}

export interface Step {
  kind: 'tool' | 'text' | 'error' | 'plan' | 'marker'
  name: string
  summary: string
  ts: string
}

export interface Gate {
  gate: string
  label: string
  passed: boolean
  detail: string
  /** 警告级诊断的分级：warn 提醒 / risk 关系不满足（标红）；裁决类为空串 */
  severity?: string
  /** true = 不参与裁决的诊断项（非因果写法 / 起点敏感性 / 研究声明） */
  diagnostic?: boolean
}

export interface RunFile {
  path: string
  size: number
  mtime: number
  kind: string
}

export interface DataFile {
  path: string
  size: number
  mtime: number
  kind: string
}

export interface RunDetail extends RunSummary {
  data_files?: DataFile[]
  brief: string
  steps: Step[]
  attestations: Record<string, unknown>
  gates: Gate[]
  files: RunFile[]
  report: string | null
  figures: string[]
  log_tail?: string
  /** 研究员写下的问题全文（work/ASK.md）；没有则 null */
  ask: { state: AskState | null; text: string } | null
  /** 任务书预算到了上限的记录（work/budget.json） */
  budget: { exceeded?: string; used?: Record<string, number>; limit?: number; at?: string; note?: string } | null
}

export interface TaskItem {
  id: string
  title: string
  needs: string[]
  gate: string
  writes: string
  body: string
  domain: string
  running: boolean
  /** 只要有开源行情（quantman data fetch-open）就能跑：不需要面板 / 期权库 / 账户网关 / finhack */
  open_data_ready?: boolean
}

export interface Launch {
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

export interface ToolInfo {
  name: string
  category: string
  category_label: string
  desc: string
  read_only: boolean
  example: string
}

export interface Probe {
  name: string
  status: 'ok' | 'warn' | 'fail' | string
  required: boolean
  detail: string
}

/** 后台算的一块（数据地图 / 运行环境）算不出来时，接口回 ``status: error``，同一句原因放三处：
 *  note 给现有界面、reason 是接口说的名字、error 给旧界面——读哪个都行。 */
export interface BlockFailure {
  note?: string
  reason?: string
  error?: string
}

export interface DataCatalog extends BlockFailure {
  status: 'loading' | 'ready' | 'unavailable' | 'error' | string
  markets?: { name: string; desc: string; rows: number | null; years: string[] | null; minute: boolean }[]
  tables?: number
  tables_with_desc?: { name: string; rows: number | null; desc: string }[]
  options?: Record<string, unknown>
  hub_note?: string
  open_sources?: string[]
  open?: { root?: string; source?: string; markets?: { name: string; desc: string; rows: number; years: string[]; codes: number; first: string; last: string }[] }
}

export interface Capabilities {
  version: string
  tools: ToolInfo[]
  categories: Record<string, string>
  workflow: { title: string; desc: string }[]
  gates: { gate: string; label: string; desc: string }[]
  skills: { id: string; name: string; description: string }[]
  agents: { id: string; description: string; tools: string }[]
  data: DataCatalog
  env: BlockFailure & {
    status: 'loading' | 'ready' | 'unavailable' | 'error' | string
    version?: string
    engine?: string
    engine_version?: string
    loadn?: string
    probes?: Probe[]
  }
}
