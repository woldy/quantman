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

export interface DataCatalog {
  status: string
  note?: string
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
  env: { status: string; version?: string; loadn?: string; probes?: Probe[] }
}
