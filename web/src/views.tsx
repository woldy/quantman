// 把任意 JSON 渲染成表格或原样视图（finhack 各接口的返回形状随版本变化，这里做防御性展示）。
import type { ReactNode } from 'react'

function isRows(v: unknown): v is Record<string, unknown>[] {
  return Array.isArray(v) && v.length > 0 && v.every((x) => typeof x === 'object' && x !== null && !Array.isArray(x))
}

/** 从返回体里找出「行集」：顶层数组，或对象里第一个非空对象数组（如 {sessions: [...]}）。 */
export function pickRows(v: unknown): { rows: Record<string, unknown>[]; key: string } {
  if (isRows(v)) return { rows: v, key: '(顶层)' }
  if (v && typeof v === 'object' && !Array.isArray(v)) {
    for (const [k, val] of Object.entries(v as Record<string, unknown>)) {
      if (isRows(val)) return { rows: val, key: k }
    }
  }
  return { rows: [], key: '' }
}

function fmt(v: unknown): string {
  if (v === null || v === undefined) return ''
  if (typeof v === 'object') return JSON.stringify(v)
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toPrecision(6)
  return String(v)
}

export function DataTable({ data, max = 50 }: { data: unknown; max?: number }): ReactNode {
  const { rows, key } = pickRows(data)
  if (!rows.length) return <JsonView data={data} />
  const cols = Array.from(new Set(rows.slice(0, max).flatMap((r) => Object.keys(r)))).slice(0, 12)
  return (
    <>
      <p className="muted">
        行集「{key}」共 {rows.length} 行{rows.length > max ? `，显示前 ${max} 行` : ''}
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {cols.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, max).map((r, i) => (
              <tr key={i}>
                {cols.map((c) => (
                  <td key={c} title={fmt(r[c])}>
                    {fmt(r[c])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

export function JsonView({ data }: { data: unknown }): ReactNode {
  return <pre className="json">{JSON.stringify(data, null, 2) ?? 'null'}</pre>
}
