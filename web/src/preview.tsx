// 产物预览：会话产物（控制面）与研究工作区产物（QuantMan 自己的只读路由）共用一块预览面。
// 内容一律先带令牌取成 blob 再进沙箱 iframe——令牌不进 URL；iframe 不给脚本与同源权限，
// Markdown 渲染出的 HTML 即便夹带脚本也跑不起来、够不着外层页面。
import { useEffect, useState, type ReactNode } from 'react'
import { ApiError, fetchBlob, get, type Artifact, type ResearchFile, type Todo } from './api'
import { LineChart, type Series } from './charts'

export interface Preview {
  title: string
  /** 下载文件名 */
  name: string
  /** md（渲染成 HTML）| image | csv | json | text | other（只给下载） */
  kind: 'md' | 'image' | 'csv' | 'json' | 'text' | 'other'
  url: string
  download?: string
  /** 预览不了时给一句人话（比如「PDF 请下载后用阅读器打开」） */
  hint?: string
}

type Loaded =
  | { state: 'loading' }
  | { state: 'error'; message: string }
  | { state: 'html'; url: string }
  | { state: 'image'; url: string }
  | { state: 'text'; text: string }
  | { state: 'csv'; series: Series }
  | { state: 'json'; text: string; obj: unknown }
  | { state: 'none'; hint: string }

export function fmtSize(n: number): string {
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`
}

const TEXT_CAP = 200000
const CSV_CAP = 20000

/** 最小 CSV 解析：支持引号字段与转义引号，不引第三方库。 */
export function parseCsv(text: string): { columns: string[]; rows: string[][] } {
  const rows: string[][] = []
  let field = ''
  let row: string[] = []
  let quoted = false
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i]
    if (quoted) {
      if (c === '"') {
        if (text[i + 1] === '"') { field += '"'; i += 1 } else quoted = false
      } else field += c
      continue
    }
    if (c === '"') { quoted = true; continue }
    if (c === ',') { row.push(field); field = ''; continue }
    if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i += 1
      row.push(field); field = ''
      if (row.some((x) => x !== '')) rows.push(row)
      row = []
      continue
    }
    field += c
  }
  row.push(field)
  if (row.some((x) => x !== '')) rows.push(row)
  const columns = rows.shift()?.map((h) => h.trim()) ?? []
  return { columns, rows }
}

function csvToSeries(name: string, text: string): Series {
  const { columns, rows } = parseCsv(text)
  const numeric = columns.map((_c: string, i: number) =>
    rows.slice(0, 50).every((r: string[]) => r[i] === undefined || r[i] === '' || Number.isFinite(Number(r[i]))))
  return {
    path: name, columns, numeric,
    rows: rows.slice(0, CSV_CAP).map((r) => r.map((v, i) => (numeric[i] && v !== '' ? Number(v) : v))),
    truncated: rows.length > CSV_CAP,
  }
}

export function PreviewPane({ preview, onClose }: { preview: Preview; onClose: () => void }): ReactNode {
  const [loaded, setLoaded] = useState<Loaded>({ state: 'loading' })
  const [saveError, setSaveError] = useState('')
  useEffect(() => {
    let alive = true
    let objectUrl = ''
    setLoaded({ state: 'loading' })
    setSaveError('')
    if (preview.kind === 'other') {
      setLoaded({ state: 'none', hint: preview.hint ?? '' })
      return
    }
    fetchBlob(preview.url)
      .then(({ blob, type }) => {
        if (!alive) return
        if (type === 'text/html' || preview.kind === 'md') {
          objectUrl = URL.createObjectURL(blob)
          setLoaded({ state: 'html', url: objectUrl })
        } else if (type.startsWith('image/') || preview.kind === 'image') {
          objectUrl = URL.createObjectURL(blob)
          setLoaded({ state: 'image', url: objectUrl })
        } else if (type === 'text/csv' || preview.kind === 'csv') {
          void blob.text().then((t) => {
            if (!alive) return
            try {
              setLoaded({ state: 'csv', series: csvToSeries(preview.name, t) })
            } catch {
              setLoaded({ state: 'text', text: t.slice(0, TEXT_CAP) })
            }
          })
        } else if (type === 'application/json' || preview.kind === 'json') {
          void blob.text().then((t) => {
            if (!alive) return
            try {
              const obj = JSON.parse(t)
              setLoaded({ state: 'json', text: JSON.stringify(obj, null, 2), obj })
            } catch {
              setLoaded({ state: 'text', text: t.slice(0, TEXT_CAP) })
            }
          })
        } else {
          void blob.text().then((t) => {
            if (alive) setLoaded({ state: 'text', text: t.length > TEXT_CAP ? `${t.slice(0, TEXT_CAP)}\n…（已截断）` : t })
          })
        }
      })
      .catch((e: unknown) => alive && setLoaded({ state: 'error', message: e instanceof ApiError ? e.message : String(e) }))
    return () => {
      alive = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [preview.url, preview.kind])

  const save = async () => {
    try {
      const { blob } = await fetchBlob(preview.download ?? preview.url)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = preview.name
      a.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 5000)
    } catch (e) {
      setSaveError(e instanceof ApiError ? e.message : String(e))
    }
  }

  return (
    <div className="overlay" onClick={onClose}>
      <div className="preview" onClick={(e) => e.stopPropagation()}>
        <div className="preview-head">
          <b>{preview.title}</b>
          <span className="muted small"> {preview.name}</span>
          <span className="grow" />
          <button type="button" onClick={() => void save()}>
            下载
          </button>{' '}
          <button type="button" className="ghost" onClick={onClose}>
            关闭
          </button>
        </div>
        {saveError && <p className="error">下载失败：{saveError}</p>}
        {loaded.state === 'loading' && <p className="muted">加载中…</p>}
        {loaded.state === 'error' && <p className="error">预览失败：{loaded.message}</p>}
        {loaded.state === 'none' && (
          <p className="muted">
            这个格式不支持在线预览，请下载后查看。
            {loaded.hint && <span className="small"> {loaded.hint}</span>}
          </p>
        )}
        {loaded.state === 'html' && <iframe sandbox="" title={preview.title} src={loaded.url} />}
        {loaded.state === 'image' && <img alt={preview.title} src={loaded.url} />}
        {loaded.state === 'text' && <pre className="raw">{loaded.text}</pre>}
        {loaded.state === 'csv' && <CsvView series={loaded.series} />}
        {loaded.state === 'json' && <JsonView text={loaded.text} obj={loaded.obj} />}
      </div>
    </div>
  )
}

function CsvView({ series }: { series: Series }): ReactNode {
  const [asChart, setAsChart] = useState(false)
  const numericCols = series.columns.filter((_, i) => series.numeric[i]).length
  return (
    <>
      <div className="row" style={{ gap: 8, marginBottom: 8 }}>
        <button type="button" className={asChart ? 'secondary' : ''} onClick={() => setAsChart(false)}>
          表格（{series.columns.length} 列 × {series.rows.length} 行）
        </button>
        <button type="button" className={asChart ? '' : 'secondary'} onClick={() => setAsChart(true)}
          disabled={numericCols < 2} title={numericCols < 2 ? '至少两个数值列才能画图' : ''}>
          图表
        </button>
        {series.truncated && <span className="muted small">只预览前 {CSV_CAP} 行</span>}
      </div>
      {asChart && numericCols >= 2 ? (
        <LineChart series={series} height={300} />
      ) : (
        <div className="table-wrap" style={{ maxHeight: 480 }}>
          <table>
            <thead>
              <tr>{series.columns.map((c: string) => <th key={c}>{c}</th>)}</tr>
            </thead>
            <tbody>
              {series.rows.slice(0, 500).map((r: (number | string)[], i: number) => (
                <tr key={i}>{r.map((v: number | string, j: number) => <td key={j}>{String(v)}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}

function JsonView({ text, obj }: { text: string; obj: unknown }): ReactNode {
  const [tree, setTree] = useState(true)
  const isObj = obj !== null && typeof obj === 'object'
  return (
    <>
      <div className="row" style={{ gap: 8, marginBottom: 8 }}>
        <button type="button" className={tree ? '' : 'secondary'} onClick={() => setTree(true)}>树形</button>
        <button type="button" className={tree ? 'secondary' : ''} onClick={() => setTree(false)}>原文</button>
      </div>
      {tree && isObj ? (
        <div className="raw" style={{ maxHeight: 520, overflow: 'auto' }}>
          {Object.entries(obj as Record<string, unknown>).map(([k, v]) => (
            <details key={k} open={Object.keys(obj as object).length <= 6}>
              <summary><b>{k}</b> <span className="muted small">{Array.isArray(v) ? `数组 ${v.length} 项` : typeof v}</span></summary>
              <pre className="raw" style={{ margin: '6px 0 0' }}>{JSON.stringify(v, null, 2).slice(0, 4000)}</pre>
            </details>
          ))}
        </div>
      ) : (
        <pre className="raw">{text.slice(0, TEXT_CAP)}</pre>
      )}
    </>
  )
}

const KIND_LABEL: Record<string, string> = {
  md: 'Markdown', image: '图片', csv: '表格', json: 'JSON', txt: '文本', pdf: 'PDF', docx: 'Word', html: 'HTML', other: '文件',
}

function previewKind(kind: string): Preview['kind'] {
  if (kind === 'image') return 'image'
  if (kind === 'csv') return 'csv'
  if (kind === 'json') return 'json'
  if (kind === 'docx' || kind === 'pdf' || kind === 'xlsx') return 'other'
  return kind === 'md' ? 'md' : 'text'
}

const NO_PREVIEW_HINT: Record<string, string> = {
  pdf: 'PDF 用浏览器自带的阅读器打开更稳：先下载。',
  docx: 'Word 文档需要办公软件打开：先下载。',
  xlsx: 'Excel 需要表格软件打开：先下载。',
}

/** 会话产物清单（控制面 /api/sessions/{sid}/artifacts 的行）。 */
export function ArtifactList({ artifacts, onPreview }: { artifacts: Artifact[]; onPreview: (p: Preview) => void }): ReactNode {
  return (
    <div className="card">
      <h2>
        产物{artifacts.length > 0 && <span className="muted">（{artifacts.length}）</span>}
      </h2>
      {artifacts.length === 0 && (
        <p className="muted small">还没有产物。研究员把交付物写进工作区的 artifacts/ 后会出现在这里。</p>
      )}
      <ul className="artifacts">
        {artifacts.map((a) => (
          <li key={a.id}>
            <button
              type="button"
              className="link"
              title={a.path}
              onClick={() =>
                onPreview({
                  title: a.title || a.path,
                  name: a.path.split('/').pop() || a.path,
                  kind: previewKind(a.kind),
                  hint: NO_PREVIEW_HINT[a.kind],
                  url: `/api/artifacts/${a.id}/preview`,
                  download: `/api/artifacts/${a.id}/download`,
                })
              }
            >
              {a.title || a.path}
            </button>
            <span className="muted small">
              {' '}
              {KIND_LABEL[a.kind] ?? a.kind} · {fmtSize(a.size)}
            </span>
            {a.summary && <div className="muted small">{a.summary}</div>}
          </li>
        ))}
      </ul>
    </div>
  )
}

export function TodoList({ todos }: { todos: Todo[] | null }): ReactNode {
  if (!todos || todos.length === 0) return null
  return (
    <div className="card">
      <h2>任务清单</h2>
      <ul className="todos">
        {todos.map((t, i) => (
          <li key={i} className={t.status}>
            <span className="mark">{t.status === 'completed' ? '✓' : t.status === 'in_progress' ? '▶' : '○'}</span>
            {t.subject}
          </li>
        ))}
      </ul>
    </div>
  )
}

/** 研究工作区（quantman task run 的落点）的产物：研报、图表、复核意见。只读 artifacts/、notes/ 与 attestations.json。 */
export function ResearchFilesPanel({ slug, name, onClose }: { slug: string; name: string; onClose: () => void }): ReactNode {
  const [files, setFiles] = useState<ResearchFile[] | null>(null)
  const [truncated, setTruncated] = useState(false)
  const [error, setError] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  const base = `/api/qm/research/${encodeURIComponent(slug)}`
  useEffect(() => {
    let alive = true
    get<{ files: ResearchFile[]; truncated: boolean }>(`${base}/files`)
      .then((d) => {
        if (!alive) return
        setFiles(d.files)
        setTruncated(Boolean(d.truncated))
      })
      .catch((e: unknown) => alive && setError(e instanceof ApiError ? e.message : String(e)))
    return () => {
      alive = false
    }
  }, [base])

  const open = (f: ResearchFile) => {
    const md = f.kind === 'md'
    setPreview({
      title: f.path,
      name: f.path.split('/').pop() || f.path,
      kind: f.kind === 'image' ? 'image' : md ? 'md' : f.kind === 'pdf' || f.kind === 'docx' ? 'other' : 'text',
      url: `${base}/file?path=${encodeURIComponent(f.path)}${md ? '&render=html' : ''}`,
      download: `${base}/file?path=${encodeURIComponent(f.path)}`,
    })
  }
  return (
    <div className="card">
      <h2>
        研究产物 · <span className="mono">{name}</span>{' '}
        <button type="button" className="ghost small" onClick={onClose}>
          收起
        </button>
      </h2>
      <p className="muted small">
        只读工作区的 artifacts/、notes/ 与 attestations.json；脚本、回测结果与事件流不在这里。
      </p>
      {error && <p className="error">读取失败：{error}</p>}
      {files && files.length === 0 && <p className="muted">这个工作区还没有产物。</p>}
      {truncated && <p className="muted">文件太多，只列出前 200 个。</p>}
      <ul className="artifacts">
        {(files ?? []).map((f) => (
          <li key={f.path}>
            <button type="button" className="link mono" onClick={() => open(f)}>
              {f.path}
            </button>
            <span className="muted small">
              {' '}
              {KIND_LABEL[f.kind] ?? f.kind} · {fmtSize(f.size)}
            </span>
          </li>
        ))}
      </ul>
      {preview && <PreviewPane preview={preview} onClose={() => setPreview(null)} />}
    </div>
  )
}
