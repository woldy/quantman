#!/usr/bin/env python3
"""生成 docs/api.md 里的接口清单：从路由对象（quantman.api:router）反射，不靠手抄。

为什么要有它：QuantMan 自有接口近四十条，新增路由或改了参数说明，手抄的表不会自己跟上。
页头的「约定」与「示例」是手写的；「接口清单」这一段由本脚本生成。

用法：
    .venv/bin/python scripts/gen_api_reference.py           # 把 docs/api.md 的自动生成段更新成当前路由
    .venv/bin/python scripts/gen_api_reference.py --check   # 只核对：与当前路由不一致 → 退出码 1（用例用这个）

自动生成段夹在 <!-- api:auto-start --> 与 <!-- api:auto-end --> 之间；其余内容原样保留。
quantman.api 在 import 期不读数据根、不连数据库（模块头上的约定），所以可以在任何进程里反射。
"""
from __future__ import annotations

import argparse
import inspect
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "api.md"
START = "<!-- api:auto-start -->"
END = "<!-- api:auto-end -->"
BLOCK_RE = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)

TEMPLATE = """# HTTP 接口参考（`/api/qm/*`）

> 读者：要把 QuantMan 接进自己的脚本或面板的人。前置：已按[安装与排错](install.md)装好，并用 `quantman serve` 起了服务。

QuantMan 自有的 HTTP 接口都挂在控制面的 `/api/qm/` 下，给 dashboard 用，也可以直接调。交互式文档在服务的 `/docs`
（要访问令牌）——那是上游控制面自带的 OpenAPI 页，连上游自己的会话、事件流等接口一起列；本页只列 QuantMan 自有的这一组。
「接口清单」一节由 `scripts/gen_api_reference.py` 从路由对象生成（改了路由就重新生成，有用例核对）。

## 约定

- **基地址**：`http://127.0.0.1:8793`（容器部署或改过端口的以你的为准；远程访问见[部署](deploy.md)）。
- **鉴权**：控制面对 `/api/*` 强制访问令牌——请求头 `Authorization: Bearer <访问令牌>`。令牌在 `<数据根>/var/server_token`
  （权限 0600；`quantman serve` 首次启动会打印它的路径，不打印令牌本身）。全新部署起服后的 14 天是宽限期，不带令牌也放行
  （服务端日志里有告警）；在 `config.yaml` 里自己配了 `server.token` 则立即强制。请求的 `Host` 必须在白名单里（回环地址；
  用域名访问要把域名加进 `server.extra_hosts`），否则 403。
- **请求与响应**都是 JSON；文件、研报导出、数据曲线这几类例外，见表里「用途」一列。
- **出错**时响应体是 `{"detail": "<说清楚的原因>"}`，不带堆栈与服务器上的路径：`400` 参数不对 · `404` 没有这个对象 ·
  `409` 现在的状态不允许（还在跑、已存在、没在跑）· `422` 请求体校验不过 · `503` 依赖的 finhack 服务不可达。
- **密钥类字段只返回指纹**：模型密钥是首尾各 4 位，端点池里是首尾各 3 位；地址里嵌的凭证（`https://user:口令@host`）同样只留指纹。
- 时间是带时区的 ISO 8601。

## 示例

列出最近的研究运行（只看前几十行）：

```bash
curl -s -H "Authorization: Bearer <访问令牌>" http://127.0.0.1:8793/api/qm/runs | python3 -m json.tool | head -n 40
```

改模型端点但不换密钥（`api_key` 不传 = 保留原值；传空串才是清空）：

```bash
curl -s -X POST -H "Authorization: Bearer <访问令牌>" -H "Content-Type: application/json" \\
  -d '{"provider":"openai_compat","base_url":"https://api.deepseek.com/v1","model":"deepseek-chat"}' \\
  http://127.0.0.1:8793/api/qm/llm
```

返回里 `api_key_masked` 是密钥指纹、`saved: true` 表示已写入 `config.yaml`（新起的研究立即生效，正在跑的沿用旧值）。

真打一次端点确认能通（列模型 + 一条极短对话，会消耗几个 token）：

```bash
curl -s -X POST -H "Authorization: Bearer <访问令牌>" http://127.0.0.1:8793/api/qm/llm/test
```

## 接口清单

下表由脚本生成。「参数」一列只列路径参数以外的：`名字:类型=缺省值`；`body {…}` 是请求体的字段，带 `?` 的是可选。
「成功」一列是正常返回时的状态码（没写的就是 200）。

""" + START + """

""" + END + "\n"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip() or "—"


def _type_name(ann: object) -> str:
    name = getattr(ann, "__name__", None)
    return name if isinstance(name, str) else str(ann).replace("typing.", "").replace("quantman.api.", "")


def _fields(model: type) -> str:
    parts: list[str] = []
    for fname, f in getattr(model, "model_fields", {}).items():
        tname = _type_name(f.annotation) if f.annotation is not None else "any"
        if f.is_required():
            parts.append(f"{fname}:{tname}")
        elif f.default in ("", None):
            parts.append(f"{fname}:{tname}?")
        else:
            parts.append(f"{fname}:{tname}={f.default!r}")
    return "{" + ", ".join(parts) + "}"


def _params(route, hints: dict) -> str:
    path_params = set(re.findall(r"{(\w+)(?::[^}]+)?}", route.path))
    out: list[str] = []
    for name, p in inspect.signature(route.endpoint).parameters.items():
        if name in path_params or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        # api.py 用了 from __future__ import annotations：签名里的注解是字符串，要解析回真正的类型
        ann = hints.get(name, p.annotation)
        if inspect.isclass(ann) and hasattr(ann, "model_fields"):
            out.append("body " + _fields(ann))
            continue
        tname = _type_name(ann) if ann is not inspect.Parameter.empty else ""
        if p.default is inspect.Parameter.empty:
            out.append(f"{name}:{tname}" if tname else name)
        else:
            out.append(f"{name}:{tname}={p.default!r}" if tname else f"{name}={p.default!r}")
    return "`" + _cell("；".join(out)) + "`"   # 包进代码段：站点把「正文 {…}」当属性表解析


def routes() -> list[dict]:
    from typing import get_type_hints

    from quantman.api import router

    rows: list[dict] = []
    for r in router.routes:
        methods = sorted((getattr(r, "methods", None) or set()) - {"HEAD", "OPTIONS"})
        if not methods:
            continue
        try:
            hints = get_type_hints(r.endpoint)
        except Exception:  # noqa: BLE001 — 解析不了就退回签名里的原样注解
            hints = {}
        doc = ((r.endpoint.__doc__ or "").strip().splitlines() or [""])[0]
        rows.append({"methods": methods, "path": r.path, "summary": doc, "params": _params(r, hints),
                     "status": getattr(r, "status_code", None) or 200})
    rows.sort(key=lambda x: (x["path"], x["methods"]))
    return rows


def render(rows: list[dict]) -> str:
    lines = ["| 方法 | 路径 | 用途 | 参数 | 成功 |", "|---|---|---|---|---|"]
    for x in rows:
        status = "" if x["status"] == 200 else str(x["status"])
        lines.append(f"| {', '.join(x['methods'])} | `{x['path']}` | {_cell(x['summary'])} | {x['params']} | {status or '200'} |")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="只核对，不写文件")
    ap.add_argument("--json", action="store_true", help="以 JSON 打印路由清单")
    args = ap.parse_args(argv)
    rows = routes()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    block = START + "\n\n" + render(rows) + "\n\n" + END
    text = DOC.read_text(encoding="utf-8") if DOC.is_file() else TEMPLATE
    if START not in text or END not in text:
        text = TEMPLATE
    new = BLOCK_RE.sub(lambda _m: block, text, count=1)
    if new == text:
        print("已是最新：" + str(DOC.relative_to(REPO)) + f"（{len(rows)} 条路由）")
        return 0
    if args.check:
        print("docs/api.md 的接口清单与当前路由不一致：运行 .venv/bin/python scripts/gen_api_reference.py")
        return 1
    DOC.write_text(new, encoding="utf-8")
    print("已更新 " + str(DOC.relative_to(REPO)) + f"（{len(rows)} 条路由）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
