// 文件：跨研究运行、会话、数据区、任务书看所有的文件——找那个 CSV 放哪了、谁把磁盘占满了、删错了能从回收站捞回。
//
// 此前文件只能在一次研究的详情页里看；会话上传的、数据根里的数据、任务书各在各处。这一页是全局入口。
// 能删的只有白名单里的位置（在跑的研究、任务书、系统文件都不删）；删一律进回收站。
import { useMemo, useState, type ReactNode } from 'react'
import { ApiError, fetchBlob, post, upload } from './api'
import { Icon } from './icons'
import { Empty, ErrorNote, PageHead, useApi } from './ui'

type Entry = {
  area: string
  path: string
  name: string
  ws?: string
  group?: string
  ext: string
  size: number
  mtime: string
  deletable: boolean
  why?: string
}

type Listed = { total: number; items: Entry[]; offset: number; limit: number; truncated: string[]; indexed_bytes: number }
type Usage = {
  areas: Record<string, { label: string; files: number; bytes: number; truncated: boolean }>
  biggest_workspaces: { area: string; ws: string; files: number; bytes: number }[]
  biggest_files: { area: string; path: string; size: number; mtime: string }[]
}
type TrashItem = { id: string; area: string; original: string; deleted_at?: string; size?: number; legacy?: boolean }

const AREAS: [string, string][] = [['', '全部区域'], ['research', '研究产物'], ['sessions', '会话文件'], ['data', '数据'], ['tasks', '任务书']]
const PAGE = 100

export function fmtBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—'
  let size = n
  for (const unit of ['B', 'KB', 'MB', 'GB']) {
    if (size < 1024 || unit === 'GB') return unit === 'B' ? `${size} B` : `${size.toFixed(1)} ${unit}`
    size /= 1024
  }
  return `${size} GB`
}

function areaLabel(area: string): string {
  return AREAS.find((a) => a[0] === area)?.[1] ?? area
}

function when(iso: string): string {
  return iso ? iso.slice(0, 16).replace('T', ' ') : '—'
}

export function FilesPage(): ReactNode {
  const [area, setArea] = useState('')
  const [q, setQ] = useState('')
  const [typed, setTyped] = useState('')
  const [ext, setExt] = useState('')
  const [sort, setSort] = useState<'mtime' | 'size' | 'name'>('mtime')
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<Record<string, boolean>>({})
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [file, setFile] = useState<File | null>(null)

  const params = useMemo(() => {
    const p = new URLSearchParams({ limit: String(PAGE), offset: String(offset), sort })
    if (area) p.set('area', area)
    if (q) p.set('q', q)
    if (ext) p.set('ext', ext)
    return p.toString()
  }, [area, q, ext, sort, offset])
  const list = useApi<Listed>(`/api/qm/files?${params}`)
  const usage = useApi<Usage>('/api/qm/files/usage')
  const trash = useApi<{ items: TrashItem[] }>('/api/qm/files/trash')

  const items = list.data?.items ?? []
  const chosen = items.filter((e) => selected[`${e.area}/${e.path}`] && e.deletable)

  const open = async (e: Entry, download: boolean) => {
    setError('')
    try {
      const p = new URLSearchParams({ area: e.area, path: e.path, ...(download ? { download: '1' } : {}) })
      const { blob } = await fetchBlob(`/api/qm/file?${p.toString()}`)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      if (download) a.download = e.name
      else a.target = '_blank'
      a.rel = 'noopener'
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), download ? 4000 : 60000)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    }
  }

  const remove = async (entries: Entry[]) => {
    if (entries.length === 0) return
    if (!confirm(`把 ${entries.length} 个文件移进回收站？（能从回收站恢复）`)) return
    setBusy(true)
    setError('')
    try {
      const r = await post<{ moved: { trash: string }[]; refused: { path: string; reason: string }[] }>('/api/qm/files/delete', {
        items: entries.map((e) => ({ area: e.area, path: e.path })),
      })
      setNotice(r.moved.length ? `已移进回收站 ${r.moved.length} 个文件` : '')
      setError(r.refused.map((x) => `${x.path}：${x.reason}`).join('；'))
      setSelected({})
      list.reload()
      usage.reload()
      trash.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const restore = async (id: string) => {
    setBusy(true)
    setError('')
    setNotice('')          // 「已移进回收站」的提示不能再留着：那个文件已经回来了（2026-12-23 录屏时看到）
    try {
      const r = await post<{ restored: string }>('/api/qm/files/restore', { id })
      setNotice(`已从回收站恢复：${r.restored}`)
      trash.reload()
      list.reload()
      usage.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const importFile = async () => {
    if (!file) return
    setBusy(true)
    setError('')
    try {
      const form = new FormData()
      form.append('file', file)
      const r = await upload<{ file: Entry }>('/api/qm/files/upload', form)
      setNotice(`已放进数据区：${r.file.path}`)
      setFile(null)
      list.reload()
      usage.reload()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const areas = usage.data?.areas
  return (
    <div>
      <PageHead
        title="文件"
        sub="研究产物、会话上传、数据区、任务书都在这里找。能删的只有白名单里的位置，删了进回收站、能恢复；在跑的研究不删。"
        right={
          <label className="row" style={{ gap: 6, alignItems: 'center' }}>
            <Icon name="file" size={14} /> 把文件放进数据区
            <input type="file" accept=".csv,.tsv,.parquet,.json,.xlsx,.txt,.md" style={{ display: 'none' }}
              onChange={(e) => setFile(e.target.files?.[0] ?? null)} data-testid="files-import" />
          </label>
        }
      />
      <ErrorNote error={error || list.error || usage.error} />
      {notice && (
        <p className="notice ok" onClick={() => setNotice('')} style={{ cursor: 'pointer', marginBottom: 12 }}>{notice}（点一下关掉）</p>
      )}
      {file && (
        <p className="notice" style={{ marginBottom: 12 }}>
          把 <b>{file.name}</b>（{fmtBytes(file.size)}）放进 data/uploads/？
          <button type="button" className="small" disabled={busy} onClick={() => void importFile()} style={{ marginLeft: 8 }}>放进去</button>
          <button type="button" className="ghost small" onClick={() => setFile(null)} style={{ marginLeft: 6 }}>算了</button>
        </p>
      )}

      {areas && (
        <div className="grid cols-4" style={{ marginTop: 4 }}>
          {Object.entries(areas).map(([key, a]) => (
            <button type="button" key={key} className="card"
              style={{ textAlign: 'left', cursor: 'pointer', outline: area === key ? '2px solid var(--accent)' : 'none' }}
              onClick={() => { setArea(area === key ? '' : key); setOffset(0) }} data-testid={`files-area-${key}`}>
              <div className="muted small">{a.label}{a.truncated ? '（没列全）' : ''}</div>
              <div style={{ fontSize: 20, marginTop: 4 }}>{fmtBytes(a.bytes)}</div>
              <div className="muted small">{a.files} 个可索引的文件</div>
            </button>
          ))}
        </div>
      )}

      <div className="row" style={{ gap: 8, margin: '14px 0 10px', flexWrap: 'wrap' }}>
        <input type="search" placeholder="路径里的关键字…" value={typed} data-testid="files-q"
          onChange={(e) => { setTyped(e.target.value); setOffset(0) }}
          onKeyDown={(e) => { if (e.key === 'Enter') setQ(typed.trim()) }} style={{ minWidth: 220 }} />
        <button type="button" className="ghost small" onClick={() => setQ(typed.trim())}>搜索</button>
        <select value={area} onChange={(e) => { setArea(e.target.value); setOffset(0) }} data-testid="files-area-select">
          {AREAS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
        <select value={ext} onChange={(e) => { setExt(e.target.value); setOffset(0) }}>
          <option value="">全部类型</option>
          {['csv', 'parquet', 'json', 'md', 'html', 'png', 'pdf', 'txt'].map((x) => <option key={x} value={x}>.{x}</option>)}
        </select>
        <select value={sort} onChange={(e) => setSort(e.target.value as 'mtime' | 'size' | 'name')}>
          <option value="mtime">按修改时间</option>
          <option value="size">按大小</option>
          <option value="name">按文件名</option>
        </select>
        <button type="button" className="ghost small" disabled={chosen.length === 0 || busy} onClick={() => void remove(chosen)}
          title={chosen.length ? '' : '先勾选要删的文件'} data-testid="files-delete">
          <Icon name="alert" size={13} /> 删选中（{chosen.length}）
        </button>
      </div>

      {!list.data ? (
        <Empty title={list.error ? '没读出来' : '加载中…'} />
      ) : items.length === 0 ? (
        <Empty title="没有匹配的文件">{q ? `关键字「${q}」` : ''}在{area ? areaLabel(area) : '任何区域'}都没有命中。</Empty>
      ) : (
        <div className="table-wrap">
          <table data-testid="files-table">
            <thead>
              <tr>
                <th style={{ width: 28 }}></th>
                <th>文件</th>
                <th>区域</th>
                <th style={{ textAlign: 'right' }}>大小</th>
                <th>修改时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {items.map((e) => {
                const key = `${e.area}/${e.path}`
                return (
                  <tr key={key} data-testid="files-row">
                    <td>
                      <input type="checkbox" checked={Boolean(selected[key])} disabled={!e.deletable} title={e.deletable ? '' : e.why}
                        onChange={(ev) => setSelected((s) => ({ ...s, [key]: ev.target.checked }))} />
                    </td>
                    <td className="wrap" style={{ maxWidth: 520 }}>
                      <b>{e.name}</b>
                      <div className="muted small" title={e.path}>{e.path}</div>
                    </td>
                    <td className="small"><span className="badge neutral">{areaLabel(e.area)}</span></td>
                    <td className="small" style={{ textAlign: 'right' }}>{fmtBytes(e.size)}</td>
                    <td className="small muted">{when(e.mtime)}</td>
                    <td>
                      <div className="row" style={{ gap: 6 }}>
                        <button type="button" className="ghost small" onClick={() => void open(e, false)} title="在新标签页里打开">
                          <Icon name="eye" size={13} /> 打开
                        </button>
                        <button type="button" className="ghost small" onClick={() => void open(e, true)}>
                          <Icon name="external" size={13} /> 下载
                        </button>
                        {e.deletable ? (
                          <button type="button" className="ghost small" disabled={busy} onClick={() => void remove([e])}
                            data-testid="files-row-delete">删除</button>
                        ) : (
                          <span className="muted small" title={e.why}>不可删</span>
                        )}
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {list.data && list.data.total > 0 && (
        <div className="row" style={{ gap: 10, alignItems: 'center', marginTop: 10 }}>
          <span className="muted small">
            共 {list.data.total} 条，显示第 {offset + 1}–{Math.min(offset + PAGE, list.data.total)} 条
            {list.data.truncated.length ? `；${list.data.truncated.map(areaLabel).join('、')}文件太多没列全` : ''}
          </span>
          <button type="button" className="ghost small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>上一页</button>
          <button type="button" className="ghost small" disabled={offset + PAGE >= list.data.total}
            onClick={() => setOffset(offset + PAGE)}>下一页</button>
        </div>
      )}

      {usage.data && usage.data.biggest_workspaces.length > 0 && (
        <details style={{ marginTop: 18 }}>
          <summary>最大的工作区 / 会话与最大的文件</summary>
          <p className="muted small" style={{ marginTop: 8 }}>
            工作区：{usage.data.biggest_workspaces.slice(0, 8).map((w) => `${w.ws}（${fmtBytes(w.bytes)}）`).join('、')}
          </p>
          <p className="muted small">
            文件：{usage.data.biggest_files.slice(0, 8).map((f) => `${f.path}（${fmtBytes(f.size)}）`).join('、')}
          </p>
        </details>
      )}

      <details style={{ marginTop: 18 }} data-testid="files-trash">
        <summary>回收站{trash.data ? `（${trash.data.items.length} 条）` : ''}</summary>
        <ErrorNote error={trash.error} />
        {!trash.data || trash.data.items.length === 0 ? (
          <p className="muted small" style={{ marginTop: 8 }}>回收站是空的。</p>
        ) : (
          <div className="table-wrap" style={{ marginTop: 8 }}>
            <table>
              <thead>
                <tr><th>原路径</th><th>区域</th><th style={{ textAlign: 'right' }}>大小</th><th>删除时间</th><th>操作</th></tr>
              </thead>
              <tbody>
                {trash.data.items.map((t) => (
                  <tr key={t.id} data-testid="files-trash-row">
                    <td className="wrap" style={{ maxWidth: 480 }}>{t.original}</td>
                    <td className="small"><span className="badge neutral">{areaLabel(t.area)}</span></td>
                    <td className="small" style={{ textAlign: 'right' }}>{fmtBytes(t.size)}</td>
                    <td className="small muted">{when(t.deleted_at ?? '')}</td>
                    <td>
                      {t.legacy ? (
                        <span className="muted small" title="旧式回收站里的整次研究：要捞回就把它挪回 research/ 下">旧式 · 手工挪回</span>
                      ) : (
                        <button type="button" className="ghost small" disabled={busy} onClick={() => void restore(t.id)}
                          data-testid="files-trash-restore">恢复</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </details>
    </div>
  )
}
