"""``python -m quantman.lab <recipe> --params p.json --out o.json``：数值解释器里的配方入口。

正常退出码 0 且 ``--out`` 文件里是结果 JSON；配方抛错退出码 1，``--out`` 里是 ``{"error": …, "type": …}``
（把原因回给模型，不留下半截输出）。任何未预期的异常也收敛成 JSON——调用方只认 JSON。

入口统一做两件事（所有配方、所有调用方一视同仁）：

- **参数名核对**：给了这个 action 不读取的键就报错、退出码 1，并把认的参数名列出来——此前拼错的参数被静默忽略，
  按缺省值算出一个「看着像样」的结果（Heston 的 ``xi``、绩效的 ``engine``、技术指标的 ``names``）。参数面覆盖所有配方：
  配方模块用 ``KNOWN_PARAMS`` 登记过的以它为准，其余按配方源码静态读出「这个 action 实际读取的键」
  （见 :func:`unknown_params`），拿不准的 action 不查。
- **严格 JSON**：结果里不是有限数的浮点（NaN / Infinity）写成 ``null``，位置记在顶层 ``non_finite`` 里。
  RFC 8259 没有这两个字面量，JS 的 ``JSON.parse`` 与严格解析器会整段拒绝；Python 的 ``json.loads`` 恰好宽松，
  所以此前在 Python 这边看不出来（隐含波动率越界时 stdout 是 ``{"implied_vol": NaN}``）。
"""
from __future__ import annotations

import argparse
import ast
import builtins
import importlib
import inspect
import json
import math
import re
import sys
import textwrap
import traceback
from functools import lru_cache
from pathlib import Path
from typing import Any

RECIPES = {
    "market-data": "quantman.lab.marketdata",
    "pricing": "quantman.lab.pricing",
    "asset-pricing": "quantman.lab.assetpricing",
    "portfolio": "quantman.lab.portfolio",
    "volatility": "quantman.lab.volatility",
    "options": "quantman.lab.options",
    "open-data": "quantman.lab.opendata",
    "datasets": "quantman.lab.datasets",
    "attribution": "quantman.lab.attribution",
    "factor": "quantman.lab.factor",
    "performance": "quantman.lab.performance",
    "signals": "quantman.lab.signals",
}


class UnknownParams(ValueError):
    """参数里有这个 action 不认识的键。"""

    def __init__(self, message: str, names: list[str]):
        super().__init__(message)
        self.names = names


def _blame_params(params: dict, exc: BaseException) -> list[str]:
    """TypeError / ValueError 的消息里带着出问题的那个值的类型名或字面量：在参数里找同样的值，点名是哪一个。

    例：``S`` 给成列表 → ``float() argument must be … not 'list'`` → ``S``；``K`` 给成 'abc' →
    ``could not convert string to float: 'abc'`` → ``K``。找不到（内部错误，或同样的值在好几处）回空表，照原样报。
    """
    msg = str(exc)
    m_type = re.search(r"not '([A-Za-z_]+)'", msg)
    m_lit = re.search(r": '(.*)'\s*$", msg)
    hits: list[str] = []

    def walk(x: object, path: str) -> None:
        if path and ((m_type and type(x).__name__ == m_type.group(1))
                     or (m_lit and isinstance(x, str) and x == m_lit.group(1))):
            hits.append(path)
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, f"{path}.{k}" if path else str(k))
        elif isinstance(x, list):
            for i, v in enumerate(x[:50]):
                walk(v, f"{path}[{i}]")

    walk(params, "")
    return hits[:5]


def unknown_params(mod, params: dict) -> list[str]:
    """配方不认识的参数名（排序后）。

    参数面从哪来：配方模块用 ``KNOWN_PARAMS``（action → 参数名）登记过的以它为准；没登记的按配方源码**静态读出**
    「这个 action 实际读取的键」（:func:`action_params`）——所有配方、所有 action 通用，不用再各维护一份名单。
    拿不准（分发写法认不出、键不是字面量、拿不到源码）或 action 本身不在分发里的都不查，不替配方猜它的参数面
    （后者交给配方报「action 须是 …」）。
    """
    action = str(params.get("action") or "")
    known = action_params(mod, action)
    if known is None:
        return []
    return sorted(k for k in params if k != "action" and k not in known)


def action_params(mod, action: str) -> frozenset[str] | None:
    """这个 action 认哪些参数名：登记过的以 ``KNOWN_PARAMS`` 为准，否则见 :func:`_static_params`；拿不准返回 None。"""
    table = getattr(mod, "KNOWN_PARAMS", None)
    if isinstance(table, dict) and action in table:
        return frozenset(table[action])
    return _static_params(mod).get(action)


def dispatch_actions(mod) -> frozenset[str]:
    """配方认哪些 action：登记过的以 ``KNOWN_PARAMS`` 为准，否则是 ``run`` 里分发比较出来的名字。"""
    table = getattr(mod, "KNOWN_PARAMS", None)
    return frozenset(table) if table else frozenset(_static_params(mod))


# ------------------------------------------------------------------ 参数面：按配方源码静态读出每个 action 实际读取的键
# 以前只有 pricing / performance / volatility / market-data / open-data 手工登记了参数面，其余配方给了不认识的键照单全收
# （signals 的 names、factors_build 的 zzz_unknown——2026-12-22 净室复查 D2b-11）。手工名单还有另一头的问题：代码里多读一个键、
# 名单忘了补，合法参数就被当成拼错。这里不维护第二份名单：从 run 的分发出发，顺着 params 的别名、{**params, …} 的改写、
# 传给同模块或导入的函数（按被调函数的参数名接着读）把键收集出来。键不是字面量、调用目标认不出时放弃（不查），不猜。
_GETTERS = ("get", "pop", "setdefault")
_UNSET = object()


class _NotLiteral(ValueError):
    """键不是字面量、循环变量也还原不出来，或调用目标认不出：这个 action 的参数面不能静态确定——不查。"""


def _positions(node) -> dict[str, int | None]:
    a = node.args
    pos: dict[str, int | None] = {x.arg: i for i, x in enumerate(a.posonlyargs + a.args)}
    pos.update({x.arg: None for x in a.kwonlyargs})  # 只能按关键字传
    return pos


@lru_cache(maxsize=256)
def _own_function(fn) -> tuple | None:
    """函数自己（不是它包着的函数）的 AST 与「参数名 → 位置」；拿不到源码（内建 / 只有 pyc）返回 None。"""
    try:
        node = ast.parse(textwrap.dedent(inspect.getsource(inspect.unwrap(fn)))).body[0]
    except (OSError, TypeError, ValueError, SyntaxError, IndentationError):
        return None
    if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    return node, _positions(node)


def _imported_names(st: ast.ImportFrom, base_module: str) -> dict[str, object]:
    """函数体里 ``from .x import y`` 的别名 → 被导入的对象（相对导入按配方所在包解析；解析不了就留空）。"""
    pkg = base_module.split(".")[:-1]
    if st.level:
        pkg = pkg[:len(pkg) - (st.level - 1)]
    try:
        m = importlib.import_module(".".join(pkg + ([st.module] if st.module else [])))
    except ImportError:
        return {}
    return {(a.asname or a.name): getattr(m, a.name, None) for a in st.names}


def _read_keys(node, name: str, globs: dict, base_module: str, seen: set, include=lambda _n: True) -> frozenset[str]:
    """``node`` 这个函数里经参数 ``name`` 读到的顶层键。拿不准抛 :class:`_NotLiteral`。"""
    if (id(node), name) in seen:
        return frozenset()
    seen.add((id(node), name))
    nodes = [st for st in ast.walk(node) if include(st)]
    local = {st.name: st for st in nodes if isinstance(st, ast.FunctionDef | ast.AsyncFunctionDef) and st is not node}
    imported: dict[str, object] = {}
    for st in nodes:
        if isinstance(st, ast.ImportFrom):
            imported.update(_imported_names(st, base_module))
    aliases = {name}

    def carries(x) -> bool:  # 这个表达式就是那份参数，或含它的全部键
        if isinstance(x, ast.Name):
            return x.id in aliases
        if isinstance(x, ast.Dict):
            return any(k is None and carries(v) for k, v in zip(x.keys, x.values, strict=True))
        if isinstance(x, ast.DictComp) and x.generators:
            it = x.generators[0].iter
            return (isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) and it.func.attr == "items"
                    and carries(it.func.value))
        if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr == "copy":
            return carries(x.func.value)
        return (isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id == "dict" and bool(x.args)
                and carries(x.args[0]))

    def target_value(st):  # 赋值 / 海象 / with … as：目标与右值
        if isinstance(st, ast.Assign):
            return st.targets, st.value
        if isinstance(st, ast.AnnAssign | ast.NamedExpr):
            return [st.target], st.value
        if isinstance(st, ast.withitem) and st.optional_vars is not None:
            return [st.optional_vars], st.context_expr
        return [], None

    changed = True  # 别名（p = params、kw = {**params, …}、q = kw）：迭代到不动点
    while changed:
        changed = False
        for st in nodes:
            targets, value = target_value(st)
            if value is None or not carries(value):
                continue
            for t in targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name) and n.id not in aliases:
                        aliases.add(n.id)
                        changed = True

    parents = {id(c): p for p in ast.walk(node) for c in ast.iter_child_nodes(p)}

    def literal(it) -> frozenset[str] | None:
        if not isinstance(it, ast.Tuple | ast.List | ast.Set) or not it.elts:
            return None
        consts = [e for e in it.elts if isinstance(e, ast.Constant)]
        if len(consts) == len(it.elts) and all(isinstance(e.value, str) for e in consts):
            return frozenset(str(e.value) for e in consts)
        heads = [e.elts[0] for e in it.elts if isinstance(e, ast.Tuple) and e.elts]  # (("v0", 缺省), …)：首元素是键
        firsts = [h for h in heads if isinstance(h, ast.Constant)]
        if len(heads) == len(it.elts) and len(firsts) == len(heads) and all(isinstance(h.value, str) for h in firsts):
            return frozenset(str(h.value) for h in firsts)
        return None

    def bound(target, it, name: str) -> frozenset[str] | None:
        names = [t for t in ast.walk(target) if isinstance(t, ast.Name)]
        return literal(it) if names and names[0].id == name else None  # 多个循环变量时只有第一个（键）拿到字面量

    def binds(target, name: str) -> bool:
        return any(isinstance(t, ast.Name) and t.id == name for t in ast.walk(target))

    def keys_of(x) -> frozenset[str]:
        """取键的表达式 → 键：字面量，或「离这次使用最近的一层循环」在字面量元组上循环的循环变量（取全部取值）。

        按 AST 祖先链找那层循环，不按函数里的变量名查表：同一个名字在函数里前后两个循环里绑的东西不相干
        （portfolio.backtest 的 k 先在 ("lb", "ub", …) 上循环、后来又在 metrics(...).items() 上循环）。
        """
        if isinstance(x, ast.Constant) and isinstance(x.value, str):
            return frozenset([x.value])
        if isinstance(x, ast.Name):
            child: ast.AST = x  # 往上走的那个孩子节点（先是 x 自己）
            n: ast.AST = x
            while id(n) in parents:
                p = parents[id(n)]
                if isinstance(p, ast.For) and child is not p.iter and child is not p.target and binds(p.target, x.id):
                    vals = bound(p.target, p.iter, x.id)
                    if not vals:
                        raise _NotLiteral  # 最近的一层绑了它、遍历的却不是字面量：再往外找会找错绑定
                    return vals
                if isinstance(p, ast.comprehension):
                    if child in p.ifs and binds(p.target, x.id):  # 过滤条件里用到：这一层已经绑上了
                        vals = bound(p.target, p.iter, x.id)
                        if not vals:
                            raise _NotLiteral
                        return vals
                elif isinstance(p, ast.DictComp | ast.ListComp | ast.SetComp | ast.GeneratorExp):
                    # 从生成器里升上来（用在它的 iter / target 里）：只看它前面的生成器；用在值里：看全部
                    upto = next((i for i, g in enumerate(p.generators) if g is child), len(p.generators))
                    for g in reversed(p.generators[:upto]):
                        if binds(g.target, x.id):
                            vals = bound(g.target, g.iter, x.id)
                            if not vals:
                                raise _NotLiteral
                            return vals
                child, n = p, p
        raise _NotLiteral

    keys: set[str] = set()
    for st in nodes:
        if (isinstance(st, ast.Call) and isinstance(st.func, ast.Attribute) and st.func.attr in _GETTERS
                and isinstance(st.func.value, ast.Name) and st.func.value.id in aliases and st.args):
            keys |= keys_of(st.args[0])
        elif isinstance(st, ast.Subscript) and isinstance(st.value, ast.Name) and st.value.id in aliases:
            keys |= keys_of(st.slice)
        elif (isinstance(st, ast.Compare) and len(st.ops) == 1 and isinstance(st.ops[0], ast.In | ast.NotIn)
              and len(st.comparators) == 1 and isinstance(st.comparators[0], ast.Name)
              and st.comparators[0].id in aliases):
            keys |= keys_of(st.left)

    def callee(func):  # 调用目标 → (函数 AST, 参数位置表, 它所在模块的全局名, 模块名)；内建等返回 False；认不出返回 None
        if not isinstance(func, ast.Name):
            return False
        if func.id in local:
            return local[func.id], _positions(local[func.id]), globs, base_module
        if func.id in vars(builtins):
            return False
        obj = imported.get(func.id, _UNSET)
        if obj is _UNSET:
            obj = globs.get(func.id)
        if obj is None:
            return None
        got = _own_function(obj) if inspect.isfunction(obj) or inspect.ismethod(obj) else None
        return got and (got[0], got[1], obj.__globals__, obj.__module__)  # 跨模块的函数带它自己模块的全局名

    for st in nodes:  # 把这份参数（或含它全部键的字典）传给别的函数：按被调函数的参数名接着读
        if not isinstance(st, ast.Call):
            continue
        if not any(carries(a) for a in st.args) and not any(carries(kw.value) for kw in st.keywords):
            continue  # 没把这份参数传出去的调用（LabError(…)、内建、别的对象上的方法）不用跟
        found = callee(st.func)
        if found is None:
            raise _NotLiteral
        if not found:
            continue
        fn_node, pos, fn_globs, fn_base = found
        positional = [n for n, p in pos.items() if p is not None]
        for i, arg in enumerate(st.args):
            if carries(arg):
                if i >= len(positional):
                    raise _NotLiteral
                keys |= _read_keys(fn_node, positional[i], fn_globs, fn_base, seen)
        for kw in st.keywords:
            if not carries(kw.value):
                continue
            if kw.arg is None or kw.arg not in pos:  # f(**params)：被调函数按哪个参数名收它，这里看不出来
                raise _NotLiteral
            keys |= _read_keys(fn_node, kw.arg, fn_globs, fn_base, seen)
    return frozenset(keys)


@lru_cache(maxsize=32)
def _static_params(mod) -> dict[str, frozenset[str] | None]:
    """按配方源码读出的「action → 这个 action 实际读取的键」。

    分发只认 ``run`` 顶层的 if / elif 链里与字面量比较的 action 名；分发之前（不在任何分支里）的公共装载对所有 action 生效。
    拿不准的 action 记 None（不查）。
    """
    got = _own_function(getattr(mod, "run", None))
    if got is None:
        return {}
    run_node, pos = got
    entry = next((n for n, p in pos.items() if p == 0), None)
    if entry is None:
        return {}
    parents = {}
    for p in ast.walk(run_node):
        for c in ast.iter_child_nodes(p):
            parents[id(c)] = p

    def labels(n) -> tuple[str, ...]:
        """从 n 往上经过的每个 if：在它的分支体里就带上它比较的字面量；在 else / elif 链里（条件不成立）不带。"""
        out, child = [], n
        while id(child) in parents:
            p = parents[id(child)]
            if isinstance(p, ast.If) and child is not p.test and not any(child is s for s in p.orelse):
                out += [c.value for c in ast.walk(p.test) if isinstance(c, ast.Constant) and isinstance(c.value, str)]
            child = p
        return tuple(out)

    chain = {id(n): labels(n) for n in ast.walk(run_node)}

    def top_ifs(stmts):  # run 顶层的 if / elif 链
        for s in stmts:
            if isinstance(s, ast.If):
                yield s
                yield from top_ifs(s.orelse)

    actions = sorted({c.value for s in top_ifs(run_node.body) for c in ast.walk(s.test)
                      if isinstance(c, ast.Constant) and isinstance(c.value, str)})
    globs, base = mod.run.__globals__, mod.run.__module__
    out: dict[str, frozenset[str] | None] = {}
    for action in actions:
        include = lambda n, a=action: not chain[id(n)] or a in chain[id(n)]  # noqa: E731
        try:
            out[action] = _read_keys(run_node, entry, globs, base, set(), include)
        except _NotLiteral:
            out[action] = None
    return out


def _finite_only(data: Any, lost: list[str], path: str = "") -> Any:
    """把不是有限数的浮点（NaN / ±Infinity）换成 None，并记下位置（``a.b[2]`` 这种路径与它原来的写法）。"""
    if isinstance(data, dict):
        return {str(k): _finite_only(v, lost, f"{path}.{k}" if path else str(k)) for k, v in data.items()}
    if isinstance(data, list):
        return [_finite_only(v, lost, f"{path}[{i}]") for i, v in enumerate(data)]
    if isinstance(data, float) and not math.isfinite(data):
        lost.append(f"{path}={'NaN' if math.isnan(data) else 'Infinity' if data > 0 else '-Infinity'}")
        return None
    return data


def _dump(data: dict) -> str:
    """结果 → 严格 JSON 文本。先按原来的规则落成纯 JSON 类型（numpy 标量、时间戳经 default=str 变字符串），
    再把非有限数换成 null，最后 ``allow_nan=False`` 兜底——真漏了一个也只会在这里抛错，不会吐出 NaN 字面量。"""
    lost: list[str] = []
    plain: dict[str, Any] = _finite_only(json.loads(json.dumps(data, ensure_ascii=False, default=str)), lost)
    if lost:
        plain["non_finite"] = {
            "values": lost,
            "note": "这些位置的值不是有限数（NaN / Infinity）：JSON 里写成 null——不是 0，也不是漏了。"
                    "算不出的原因看同一条结果里的 note / solved（如隐含波动率越出无套利区间、常数序列的夏普）"}
    return json.dumps(plain, ensure_ascii=False, indent=2, allow_nan=False)


def _pin_pandas_numeric_backend() -> None:
    """关掉 pandas 的 bottleneck 加速。

    可选依赖 empyrical-reloaded 会带进 bottleneck，pandas 见到就用它算 nanstd / nanmean——常数序列的样本标准差
    从严格的 0 变成 1e-17 量级（2026-12-15 实测：一条不交易的净值算出夏普 4e15）。配方的数值不能取决于
    「碰巧装没装某个可选库」：入口统一关掉；指标里另对近零波动判零（``portfolio._sd``）。
    """
    try:
        import pandas as pd
    except ImportError:  # pragma: no cover — 没有 pandas 时配方自己会报不可用
        return
    if pd.get_option("compute.use_bottleneck"):
        pd.set_option("compute.use_bottleneck", False)


def main(argv: list[str] | None = None) -> int:
    _pin_pandas_numeric_backend()
    ap = argparse.ArgumentParser(prog="python -m quantman.lab", description="QuantMan 数值栈配方入口")
    ap.add_argument("recipe", choices=sorted(RECIPES))
    ap.add_argument("--params", required=True, help="参数 JSON 文件")
    ap.add_argument("--out", required=True, help="结果 JSON 文件")
    args = ap.parse_args(argv)
    out = Path(args.out)
    try:
        params = json.loads(Path(args.params).read_text(encoding="utf-8"))
        if not isinstance(params, dict):
            raise ValueError("参数须是 JSON 对象")
    except (OSError, ValueError) as e:  # 参数文件读不了 / 不是对象：用法错误，退出码 2
        out.write_text(json.dumps({"error": f"参数文件不对：{e}", "type": "UsageError"}, ensure_ascii=False), encoding="utf-8")
        return 2
    try:
        mod = importlib.import_module(RECIPES[args.recipe])
        bad = unknown_params(mod, params)
        if bad:
            action = str(params.get("action") or "")
            raise UnknownParams(f"不认识的参数：{'、'.join(bad)}；action {action!r} 认的是："
                                f"{'、'.join(sorted(action_params(mod, action) or ()))}", bad)
        data = mod.run(params, Path.cwd())
        if not isinstance(data, dict):
            raise ValueError(f"配方 {args.recipe} 没有返回对象")
    except Exception as e:  # noqa: BLE001 — 入口把一切错误收敛成 JSON
        from . import LabError

        data = {"error": str(e) or type(e).__name__, "type": "UsageError" if isinstance(e, UnknownParams) else type(e).__name__}
        if isinstance(e, UnknownParams):
            data["unknown_params"] = e.names
        blame = _blame_params(params, e) if isinstance(e, (TypeError, ValueError, AttributeError)) \
            and not isinstance(e, UnknownParams) else []
        if blame:
            # 参数的值或形态不对：点名是哪一个，按用法错误报、不带回溯——此前回的是英文原文加一段回溯
            # （2026-12-24 终验复验 G-142）
            data = {"error": f"{data['error']}——参数 {blame} 的值或形态不对（数给数；列表 / 字符串按文档的写法）",
                    "type": "UsageError"}
        if not blame and not isinstance(e, (LabError, ValueError, KeyError, FileNotFoundError)):
            data["trace"] = traceback.format_exc()[-2000:]
    out.write_text(_dump(data), encoding="utf-8")
    return 1 if "error" in data else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
