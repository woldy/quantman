// 产物预览：会话产物（控制面）与研究工作区产物（QuantMan 自己的只读路由）共用一块预览面。
// 内容一律先带令牌取成 blob 再进沙箱 iframe——令牌不进 URL；iframe 不给脚本与同源权限，
// Markdown 渲染出的 HTML 即便夹带脚本也跑不起来、够不着外层页面。
import { useEffect, useState, type ReactNode } from 'react'
import { ApiError, fetchBlob, get, type Artifact, type ResearchFile, type Todo } from './api'

export interface Preview {
  title: string
  /** 下载文件名 */
  name: string
  /** md（渲染成 HTML）| image | text | other（只给下载） */
  kind: 'md' | 'image' | 'text' | 'other'
  url: string
  download?: string
}

type Loaded =
  | { state: 'loading' }
  | { state: 'error'; message: string }
  | { state: 'html'; url: string }
  | { state: 'image'; url: string }
  | { state: 'text'; text: string }
  | { state: 'none' }

export function fmtSize(n: number): string {
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`
}

const TEXT_CAP = 200000

export function PreviewPane({ preview, onClose }: { preview: Preview; onClose: () => void }): ReactNode {
  const [loaded, setLoaded] = useState<Loaded>({ state: 'loading' })
  const [saveError, setSaveError] = useState('')
  useEffect(() => {
    let alive = true
    let objectUrl = ''
    setLoaded({ state: 'loading' })
    setSaveError('')
    if (preview.kind === 'other') {
      setLoaded({ state: 'none' })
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
        {loaded.state === 'none' && <p className="muted">这个格式不支持在线预览，请下载后查看。</p>}
        {loaded.state === 'html' && <iframe sandbox="" title={preview.title} src={loaded.url} />}
        {loaded.state === 'image' && <img alt={preview.title} src={loaded.url} />}
        {loaded.state === 'text' && <pre className="raw">{loaded.text}</pre>}
      </div>
    </div>
  )
}

const KIND_LABEL: Record<string, string> = {
  md: 'Markdown', image: '图片', csv: '表格', json: 'JSON', txt: '文本', pdf: 'PDF', docx: 'Word', html: 'HTML', other: '文件',
}

function previewKind(kind: string): Preview['kind'] {
  if (kind === 'image') return 'image'
  if (kind === 'docx' || kind === 'pdf') return 'other'
  return kind === 'md' ? 'md' : 'text'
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
