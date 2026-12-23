"""QuantMan dashboard 真浏览器冒烟（playwright + chromium，零 token：控制面以 fake provider 起引擎）。

流程：
  概览（是什么、统计、怎么工作）→「它能做什么」（工作流、门禁、17 个工具；数据地图 / 运行环境两块算不出来时写出原因，
  只有加载中才说「稍等几秒」）→ 研究记录（三种看法的切换条、侧栏没有
  引擎原始数据的入口）→ 新建会话 → 发消息（fake 引擎先写产物、建清单，再回文本）→ 实时流里看到工具调用 → 侧栏出现
  任务清单与产物 → 产物预览 → 刷新后历史回看仍在 → 审批卡（拒绝）→ 另开一个「先出计划」的会话 → 计划卡（改选项、
  批准执行）→ 任务库：任务书按领域分组、可读、预置研究在运行记录里 → 研究详情（统一详情头；结果 / 过程 / 证据 / 文件，
  研报可预览）→ 从页面下发一个只读任务并看到它结束 → 按问题（问题详情是路由，刷新还在）→ 案例看法 →
  旧的 #/backtests 落到「它能做什么」页尾的原始记录（没配内置引擎时展开是一句说明、不是 503）→ 数据（数据集总目录如实；下载任务：建、立即运行、看到失败的如实记录、
  改、停 / 开定时、删）→ 文件（系统文件不出现；上传进数据区、检索、删除进回收站、恢复）。并检查各页可见文案不含上游品牌（只允许 powered by HelmOPC）。

fake 引擎由控制文件驱动（HELMOPC_FAKE_DIR）：todos / tools / reply，脚本在流程中写入与删除。
用法：python3 ui_smoke.py <base_url> <screenshot_path> [fake_dir data_root]
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

base = sys.argv[1].rstrip("/")
shot = sys.argv[2]
fake_dir = Path(sys.argv[3]) if len(sys.argv) > 3 else None
data_root = Path(sys.argv[4]) if len(sys.argv) > 4 else None
report = {}
t0 = time.time()


def api(method: str, path: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:300]


def ctrl(name: str, content=None):
    """写 / 删 fake 引擎的控制文件。"""
    if fake_dir is None:
        return
    p = fake_dir / name
    if content is None:
        p.unlink(missing_ok=True)
    else:
        p.write_text(content, encoding="utf-8")


def leaks(body: str) -> bool:
    low = body.lower()
    return ("loadn webui" in low) or ("workdaddy" in low)


REPORT_MD = "# UI 冒烟研报\n\n## 一、结论先行\n\n1. **预置研究的头条结论：年化 12.3%。** 正文来自 fake 引擎的工具调用。\n\n| 指标 | 值 |\n|---|---|\n| 年化 | 12.3% |\n"
PLAN_REPLY = (
    "先给计划：\n\n```plan\n"
    '{"goal": "完成 UI 冒烟用的示例研究", "steps": ["取数据", "算指标"], "files": [], "risks": [], '
    '"questions": [{"q": "用哪个区间？", "options": ["2023 年", "2024 年"], "default": 0}]}\n'
    "```\n"
)


def goto(page, path: str):
    page.goto(base + "/#" + path, wait_until="domcontentloaded")


def open_session_form(page, title: str, plan: str | None = None, first: str | None = None):
    page.click("nav a:has-text('直接对话')")
    page.wait_for_selector("h1:has-text('直接对话')", timeout=10000)
    page.click("button:has-text('直接对话')")
    page.get_by_label("标题").fill(title)
    if plan is not None:
        page.get_by_label("规划").select_option(plan)
    if first:
        page.get_by_label("首条消息").fill(first)
    page.click("button:has-text('新建并进入')")


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1380, "height": 900})
    goto(page, "/")
    page.wait_for_selector("text=可核查的研报", timeout=15000)
    page.wait_for_selector("text=个内置任务书", timeout=15000)
    report["title"] = page.title()
    body = page.inner_text("body")
    # 概览页脚注写的是引擎的名字与版本（HelmOPC；曾用名 loadn）
    report["overview_has_engine_version"] = ("powered by" in body and "helmopc" in body.lower())
    report["overview_explains_product"] = ("怎么工作" in body and "确定性门禁" in body and "独立复核" in body)
    report["overview_stats"] = ("份研报过了门禁" in body and "个内置任务书" in body)
    report["upstream_brand_leak"] = leaks(body)
    page.screenshot(path=shot, full_page=True)

    # ---- 它能做什么：工作流 / 门禁 / 工具矩阵
    page.click("nav >> text=它能做什么")
    page.wait_for_selector("h1:has-text('它能做什么')", timeout=10000)
    page.wait_for_selector(".toolcard", timeout=15000)
    page.wait_for_function("document.querySelectorAll('.toolcard').length >= 14", timeout=15000)
    body = page.inner_text("body")
    report["capabilities_tools"] = page.locator(".toolcard").count() == 17
    report["capabilities_flow"] = page.locator(".flow > div").count() == 4 and "五道门" in body and "数字可溯源" in body
    report["capabilities_brand_leak"] = leaks(body)

    # ---- 它能做什么：数据地图 / 运行环境算不出来时（接口回 status: error 与原因），原因要写出来——
    # 此前运行环境一块对任何非 ready 状态都说「稍等几秒」（2026-12-22 净室实测：没配引擎的机器上后台 60 秒没出结果，页面还让人等）。
    # 真后端要 60 秒才回 error，冒烟等不起：拿真实应答把两块换成 error，用路由换进去（数据地图带 note，运行环境只带 reason——
    # 两条读法都要通）；再换成 loading 看反向：只有 loading 才说「稍等几秒」。
    why = "后台算了超过 60 秒还没出结果（冒烟用的应答）"
    routed = False
    try:
        _st, caps = api("GET", "/api/qm/capabilities")
        caps["data"] = {"status": "error", "reason": why, "note": why, "error": why}
        caps["env"] = {"status": "error", "reason": why}
        page.route("**/api/qm/capabilities",
                   lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(caps, ensure_ascii=False)))
        routed = True
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("text=环境体检没出结果", timeout=15000)
        page.wait_for_selector("text=数据地图没算出来", timeout=15000)
        page.wait_for_timeout(1500)
        body = page.inner_text("body")
        report["capabilities_error_reason_shown"] = (body.count(why) == 2 and "稍等几秒" not in body)
        caps["data"] = {"status": "loading"}
        caps["env"] = {"status": "loading"}
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("text=数据地图在后台统计", timeout=15000)
        page.wait_for_selector("text=环境体检在后台跑", timeout=15000)
        body = page.inner_text("body")
        report["capabilities_loading_still_waits"] = (body.count("稍等几秒") == 2 and why not in body)
    except Exception as e:  # noqa: BLE001
        report["capabilities_error_reason_shown"] = False
        report["capabilities_loading_still_waits"] = False
        report["capabilities_block_state_error"] = str(e)[:300]
    finally:
        if routed:
            page.unroute("**/api/qm/capabilities")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector(".toolcard", timeout=15000)

    # ---- 研究记录：一个入口三种看法（全部记录 / 案例 / 按问题）；系统会话默认隐藏（本机 54 个「心跳巡检」曾把这一页变成噪声墙）
    page.click("nav a:has-text('研究记录')")
    page.wait_for_selector("h1:has-text('研究记录')", timeout=10000)
    page.wait_for_timeout(800)
    body = page.inner_text("body")
    report["studies_system_hidden"] = "心跳巡检" not in body
    report["studies_has_search"] = page.locator("input[placeholder*='搜标题']").count() == 1
    report["studies_view_tabs"] = page.locator("nav.view-tabs a").count() == 3
    # 信息架构的反向用例：侧栏十个入口里没有「案例」「问题」的独立入口（它们是研究记录的看法），
    # 更没有内置引擎的原始数据（回测 / 因子 / 数据源——那只是工具箱里的一件的内部状态）
    nav_text = page.inner_text("nav.nav")
    report["nav_no_raw_engine_entries"] = ("finhack" not in nav_text.lower()) and ("原始数据" not in nav_text) and ("回测" not in nav_text)
    report["nav_single_studies_entry"] = (
        page.locator("nav.nav a").count() == 12
        and page.locator("nav.nav a:has-text('研究记录')").count() == 1
        and page.locator("nav.nav a:has-text('案例')").count() == 0
        and page.locator("nav.nav a:has-text('问题')").count() == 0)

    # ---- 会话 A：工具调用 / 清单 / 产物 / 历史回看 / 审批卡
    open_session_form(page, "ui smoke", plan="0")
    page.wait_for_url("**/session/*", timeout=20000)
    sid = page.url.split("/session/")[-1]
    report["session_id"] = sid
    page.wait_for_selector("text=已连接", timeout=20000)
    # 四种详情共用一个详情头：类型徽标点明「这是对话」，返回按钮写的是来源页的名字而不是含糊的「返回」
    page.wait_for_selector(".detail-head h1:has-text('ui smoke')", timeout=15000)
    report["session_detail_head"] = (
        page.locator("[data-testid=detail-kind]").inner_text().strip() == "对话"
        and page.locator(".detail-head button.back").inner_text().strip() == "← 直接对话"
        and page.locator(".detail-head h1").inner_text().strip() == "ui smoke")
    # fake 引擎一轮只发一个工具调用：第一轮建任务清单，第二轮写产物
    ctrl("todos", json.dumps([{"content": "写一份研报", "status": "in_progress"}], ensure_ascii=False))
    page.fill(".composer textarea", "make a todo list")
    page.click("button:has-text('发送')")
    page.wait_for_selector(".stream >> text=make a todo list", timeout=15000)
    try:
        page.wait_for_selector(".stream .line.done >> text=完成", timeout=120000)
        page.wait_for_selector(".todos li >> text=写一份研报", timeout=15000)
        report["todos_seen"] = True
    except Exception as e:  # noqa: BLE001
        report["todos_seen"] = False
        report["todos_error"] = str(e)[:300]
        report["stream_text"] = page.inner_text(".stream")[:600]
    ctrl("todos")
    ctrl("tools", json.dumps([{"name": "Write", "input": {"file_path": "artifacts/ui-smoke-report.md",
                                                          "content": REPORT_MD}}], ensure_ascii=False))
    page.fill(".composer textarea", "write a report")
    page.click("button:has-text('发送')")
    page.wait_for_selector(".stream >> text=write a report", timeout=15000)
    try:
        page.wait_for_selector(".stream .line.tool >> text=⚙ Write", timeout=120000)
        report["tool_line_seen"] = True
    except Exception as e:  # noqa: BLE001
        report["tool_line_seen"] = False
        report["tool_error"] = str(e)[:300]
        report["stream_text"] = page.inner_text(".stream")[:600]
    try:
        page.wait_for_function("document.querySelectorAll('.stream .line.done').length >= 2", timeout=120000)
        report["turn_finished_line"] = True
    except Exception as e:  # noqa: BLE001
        report["turn_finished_line"] = False
        report["done_error"] = str(e)[:300]
    ctrl("tools")
    stream = page.inner_text(".stream")
    report["reply_seen"] = ("收到" in stream)
    report["tool_line_kept_after_turn"] = ("⚙ Write" in stream)
    try:
        page.wait_for_selector(".artifacts li button.link >> text=ui smoke report", timeout=20000)
        page.click(".artifacts li button.link >> text=ui smoke report")
        page.wait_for_selector(".preview iframe", timeout=15000)
        page.frame_locator(".preview iframe").get_by_text("UI 冒烟研报").wait_for(timeout=20000)
        report["artifact_preview_seen"] = True
        page.click(".preview-head >> button:has-text('关闭')")
    except Exception as e:  # noqa: BLE001
        report["artifact_preview_seen"] = False
        report["artifact_error"] = str(e)[:300]
        report["artifacts_text"] = page.inner_text(".side")
    page.screenshot(path=shot.replace(".png", "-session.png"), full_page=True)

    # 会话页挂着实时流（SSE），网络永远不会 idle：这里只等文档就绪
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("text=已连接", timeout=20000)
    page.wait_for_selector(".stream >> text=write a report", timeout=20000)
    stream = page.inner_text(".stream")
    report["history_after_reload"] = ("⚙ Write" in stream and "收到" in stream and "完成 ·" in stream)
    report["todos_after_reload"] = page.locator(".todos li").count() >= 1
    report["artifacts_after_reload"] = page.locator(".artifacts li").count() >= 1

    status, ab = api("POST", f"/api/sessions/{sid}/approvals",
                     {"action_type": "bash_allow", "params": {"prefix": ["ls", "-l"]}, "note": "需要看目录"})
    report["approval_created"] = [status, ab.get("id") if isinstance(ab, dict) else ab]
    try:
        page.wait_for_selector(".decision >> text=请求审批", timeout=20000)
        card = page.inner_text(".decision")
        report["approval_card_seen"] = ("ls -l" in card)
        page.click(".decision >> button:has-text('拒绝')")
        page.wait_for_selector("text=已拒绝审批", timeout=15000)
        # 卡片是裁决后重新拉取审批列表才消失的（异步）：要等它真的没了
        try:
            page.wait_for_selector(".decision:has-text('请求审批')", state="detached", timeout=10000)
            report["approval_card_gone"] = True
        except Exception:  # noqa: BLE001
            report["approval_card_gone"] = False
    except Exception as e:  # noqa: BLE001
        report["approval_card_seen"] = False
        report["approval_error"] = str(e)[:300]

    # ---- 会话 B：计划卡
    ctrl("reply", PLAN_REPLY)
    open_session_form(page, "plan smoke", plan="1", first="please plan a research task")
    page.wait_for_url("**/session/*", timeout=20000)
    try:
        page.wait_for_selector(".decision >> text=待裁决的计划", timeout=120000)
        card = page.inner_text(".decision")
        steps = page.locator(".decision .plan-steps input").evaluate_all("els => els.map(e => e.value)")
        report["plan_card_seen"] = (steps == ["取数据", "算指标"] and "用哪个区间" in card
                                    and "完成 UI 冒烟用的示例研究" in card)
        page.locator(".decision select").select_option("2024 年")
        page.click(".decision >> button:has-text('批准并执行')")
        page.wait_for_selector("text=计划已批准", timeout=15000)
        report["plan_card_gone"] = page.locator(".decision").count() == 0
        page.wait_for_function("document.querySelectorAll('.stream .line.done').length >= 2", timeout=120000)
        report["plan_exec_turn_done"] = True
        page.screenshot(path=shot.replace(".png", "-plan.png"), full_page=True)
    except Exception as e:  # noqa: BLE001
        report.setdefault("plan_card_seen", False)
        report["plan_error"] = str(e)[:400]
        report["plan_stream"] = page.inner_text(".stream")[:600]
    ctrl("reply")

    # ---- 研究任务：任务库按领域分组、任务书可读、预置研究在运行记录里、研究抽屉四个标签、从页面下发一个只读任务
    if data_root is not None:
        ws = data_root / "research" / "20260101-000000-ui-smoke"
        for sub in ("artifacts", "work"):
            (ws / sub).mkdir(parents=True)
        (ws / "artifacts" / "seed-report.md").write_text(
            "# 冒烟用研报\n\n## 一、结论先行\n\n1. **预置研究的头条结论：年化 12.3%。**\n\n这是预置的研究产物。\n", encoding="utf-8")
        (ws / "work" / "session.json").write_text(
            json.dumps({"started_at": "2026-01-01T00:00:00", "finished_at": "2026-01-01T00:01:00",
                        "idea": "ui smoke", "turns": 2, "result": {"subtype": "success", "num_turns": 2,
                                                                   "duration_ms": 60000, "usage": {"input_tokens": 1000, "output_tokens": 300}}}),
            encoding="utf-8")
        (ws / "work" / "stream.jsonl").write_text(
            '{"type": "assistant", "message": {"id": "msg_20260101000005aaaa", "content": [{"type": "tool_use", "id": "c1", "name": "Write", '
            '"input": {"file_path": "artifacts/seed-report.md"}}]}}\n'
            '{"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "c1", "content": "' + "x" * 300 + '"}]}}\n',
            encoding="utf-8")
        # 第二个预置工作区：研究员停下来问人（work/ASK.md + 未回答的 work/ask.json）
        wa = data_root / "research" / "20260101-000000-ui-ask"
        (wa / "artifacts").mkdir(parents=True)
        (wa / "work").mkdir(parents=True)
        (wa / "work" / "session.json").write_text(
            json.dumps({"started_at": "2026-01-01T00:00:00", "finished_at": "2026-01-01T00:01:00", "idea": "ui ask",
                        "turns": 1, "result": {"subtype": "success", "num_turns": 1, "duration_ms": 1000}}), encoding="utf-8")
        (wa / "work" / "ASK.md").write_text("# 需要你定\n\n「名义收益率」用 tycr 还是 trycr？\n", encoding="utf-8")
        (wa / "work" / "ask.json").write_text(json.dumps({
            "file": "work/ASK.md", "excerpt": "# 需要你定 「名义收益率」用 tycr 还是 trycr？",
            "at": "2026-01-01T00:03:00+0800", "round": 1, "answered": False}), encoding="utf-8")
        # 第三个预置工作区：密钥填错——研究员一步没走（num_turns 0），原因在工作区 stderr.log 的 provider error 行里
        wf = data_root / "research" / "20260101-000000-ui-authfail"
        (wf / "artifacts").mkdir(parents=True)
        (wf / "work").mkdir()
        (wf / "work" / "session.json").write_text(
            json.dumps({"started_at": "2026-01-01T00:00:00", "finished_at": "2026-01-01T00:00:05", "idea": "ui authfail",
                        "result": {"subtype": "success", "num_turns": 0, "duration_ms": 500}}), encoding="utf-8")
        (wf / "work" / "stderr.log").write_text(
            "provider error: HTTPStatusError: HTTP 401: Authentication Fails, Your api key: ****-key is invalid\n"
            "2026-12-15 05:32:36 httpx INFO HTTP Request: POST https://api.deepseek.com/v1/chat/completions \"HTTP/1.1 401 Authorization Required\"\n",
            encoding="utf-8")
        (ws / "work" / "verdict.json").write_text(json.dumps({
            "verdict": "pass", "code": 0, "at": "2026-01-01T00:02:00+0800",
            "gates": [{"gate": "attestations", "passed": True, "detail": "三项声明齐全"}]}), encoding="utf-8")
    page.click("nav a:has-text('任务库')")
    page.wait_for_selector("h1:has-text('任务库')", timeout=10000)
    page.wait_for_selector(".card.task", timeout=15000)
    page.wait_for_function("document.querySelectorAll('.card.task').length >= 5", timeout=15000)
    report["task_library_listed"] = page.locator(".section-head h2").count() >= 3  # 按领域分组的小标题
    # 新用户最关心的一个问题——「我现在能跑哪些」：只要有开源行情就能跑的任务，卡片上直接标出来
    report["tasks_open_data_badge"] = page.locator(".card.task .badge.pass", has_text="开源数据可跑").count() >= 5
    try:
        card = page.locator(".card.task", has_text="A 股数据体检").first
        card.get_by_role("button", name="任务书").click()
        page.wait_for_selector(".modal >> text=数据做一次体检", timeout=10000)
        report["task_brief_readable"] = True
        # 任务书也是「详情」：同一套类型徽标，点明这是一份模板而不是一次研究
        report["task_brief_kind_badge"] = page.locator(".modal [data-testid=detail-kind]").inner_text().strip() == "任务书"
        page.click(".modal >> button:has-text('关闭')")
    except Exception as e:  # noqa: BLE001
        report["task_brief_readable"] = False
        report["task_brief_error"] = str(e)[:300]
    # 任务库页不再有第四份研究列表（页头自己写着「跑过的结果在研究记录里」）：预置的自由研究只从「研究记录」进
    report["tasks_page_has_no_runs_table"] = page.locator("text=显示全部运行").count() == 0
    try:
        page.click("nav a:has-text('研究记录')")
        page.wait_for_selector("tr:has(a[href='#/runs/20260101-000000-ui-smoke'])", timeout=20000)
        page.click("tr:has(a[href='#/runs/20260101-000000-ui-smoke']) a")
        page.wait_for_url("**/runs/*", timeout=15000)
        page.wait_for_selector("h1:has-text('ui smoke')", timeout=15000)
        page.wait_for_selector("text=预置研究的头条结论", timeout=20000)
        report["run_drawer_result"] = True
        # 统一详情头：类型「研究」；返回按钮回来源页（这次是从研究记录点进来的）
        report["run_detail_head"] = (
            page.locator("[data-testid=detail-kind]").inner_text().strip() == "研究"
            and page.locator(".detail-head button.back").inner_text().strip() == "← 研究记录")
        page.locator(".tabs button", has_text="过程").click()
        page.wait_for_selector(".timeline >> text=artifacts/seed-report.md", timeout=15000)
        report["run_drawer_steps"] = True
        page.locator(".tabs button", has_text="证据").click()
        page.wait_for_selector(".gate >> text=声明齐全", timeout=15000)
        report["run_drawer_evidence"] = True
        try:
            page.click("[data-testid=evidence-actions] >> button:has-text('校验证据')")
            page.wait_for_selector("[data-testid=verify-result]", timeout=15000)
            report["evidence_verify"] = "没有封存" in page.inner_text("[data-testid=verify-result]")
        except Exception as e:  # noqa: BLE001
            report["evidence_verify"] = False
            report["evidence_verify_error"] = str(e)[:300]
        page.locator(".tabs button", has_text="文件").click()
        page.wait_for_selector(".artifacts >> text=artifacts/seed-report.md", timeout=15000)
        page.click(".artifacts >> text=artifacts/seed-report.md")
        page.wait_for_selector(".preview iframe", timeout=15000)
        page.frame_locator(".preview iframe").get_by_text("冒烟用研报").wait_for(timeout=20000)
        report["research_artifacts_seen"] = True
        page.click(".preview-head >> button:has-text('关闭')")
        page.screenshot(path=shot.replace(".png", "-run.png"), full_page=False)
        page.click(".detail-head button.back")
        page.wait_for_selector("h1:has-text('研究记录')", timeout=10000)
    except Exception as e:  # noqa: BLE001
        report["research_artifacts_seen"] = False
        report["research_artifacts_error"] = str(e)[:400]
    # 下发：对话框 → 进度卡出现（卡上能看启动日志）→ 跑完消失，任务卡上出现这次的结果入口
    try:
        page.click("nav a:has-text('任务库')")
        page.wait_for_selector("h1:has-text('任务库')", timeout=10000)
        page.wait_for_selector(".card.task", timeout=15000)
        card = page.locator(".card.task", has_text="独立复核一份研报").first
        card.get_by_role("button", name="下发").click()
        page.wait_for_selector(".modal >> text=跳过引擎权限确认", timeout=10000)
        page.click(".modal >> button:has-text('下发')")  # 对话框里的「下发」（卡片上的那个已被对话框盖住）
        page.wait_for_selector("text=已下发「独立复核一份研报」", timeout=15000)
        page.wait_for_selector(".badge.run", timeout=20000)
        report["launch_running_card"] = True
        # 启动日志从页底的运行记录表挪到了进度卡上（那张表已移除）
        report["launch_log_button"] = page.locator(".card:has(.badge.run) button:has-text('日志')").count() == 1
        page.wait_for_selector(".badge.run", state="detached", timeout=120000)
        # 进度卡消失后，任务卡上出现这次的结果入口（列表每 10 秒重取）
        view = card.locator("button", has_text=re.compile("看结果|看详情")).first
        view.wait_for(timeout=45000)
        view.click()
        page.wait_for_selector("text=带着要求续跑一轮", timeout=15000)  # 任务库里的研究：详情页能干预
        # 宽屏（2200）：研究详情分两栏——干预面板挪到右栏 sticky 常驻，主栏铺满。过去内容区卡在 1440px，
        # 2560 的屏右边空出 916px；现在页面铺到视口边，只有「读的东西」（研报正文 / 时间线）限宽。
        page.set_viewport_size({"width": 2200, "height": 1300})
        page.wait_for_timeout(500)
        wide = page.evaluate("""() => {
          const a = document.querySelector('.run-aside').getBoundingClientRect();
          const m = document.querySelector('.run-main').getBoundingClientRect();
          const page_ = document.querySelector('main').getBoundingClientRect();
          return { asideW: Math.round(a.width), asideLeft: Math.round(a.left), mainRight: Math.round(m.right),
                   pageW: Math.round(page_.width), sticky: getComputedStyle(document.querySelector('.run-aside')).position,
                   blank: Math.round(window.innerWidth - page_.right) };
        }""")
        report["wide_detail_two_columns"] = (wide["asideW"] >= 340 and wide["sticky"] == "sticky"
                                             and wide["asideLeft"] > wide["mainRight"] and wide["pageW"] > 1800
                                             and wide["blank"] < 80)
        page.set_viewport_size({"width": 1380, "height": 900})
        page.wait_for_timeout(500)
        # 收回窄屏：右栏回到页签上方（单列），顺序与原来一致
        report["narrow_detail_single_column"] = page.evaluate(
            "() => { const a = document.querySelector('.run-aside').getBoundingClientRect(); const m = document.querySelector('.run-main').getBoundingClientRect(); return a.bottom <= m.top + 1 }")
        page.click(".detail-head button.back")
        page.wait_for_selector("h1:has-text('任务库')", timeout=10000)
        # 宽屏的任务库：领域块并排（期权只有两个任务，过去在 2560 的屏上占左边一小条、右边空着大半）
        page.set_viewport_size({"width": 2200, "height": 1300})
        page.wait_for_timeout(500)
        report["wide_task_grid_columns"] = page.evaluate(
            "() => getComputedStyle(document.querySelector('.task-sections')).gridTemplateColumns.split(' ').filter(Boolean).length") >= 2
        page.set_viewport_size({"width": 1380, "height": 900})
        page.wait_for_timeout(400)
        report["narrow_task_sections_single_column"] = page.evaluate(
            "() => getComputedStyle(document.querySelector('.task-sections')).gridTemplateColumns.split(' ').filter(Boolean).length") == 1
        report["launch_finished"] = True
    except Exception as e:  # noqa: BLE001
        report["launch_finished"] = False
        report["launch_error"] = str(e)[:400]
        try:
            report["table_text"] = page.locator(".table-wrap").last.inner_text()[:800]
            report["launches_api"] = api("GET", "/api/qm/task-runs")[1]["runs"][:2]
        except Exception:  # noqa: BLE001
            pass
    # ---- 上下文页签：按轮统计工具结果字节与 token，点名最吃上下文的工具
    try:
        goto(page, "/runs/20260101-000000-ui-smoke")
        page.locator(".tabs button", has_text="上下文").click()
        page.wait_for_selector("text=吃上下文最多的工具", timeout=15000)
        page.wait_for_selector("td.mono >> text=Write", timeout=15000)
        page.wait_for_selector("text=300 B", timeout=15000)
        report["context_tab"] = True
    except Exception as e:  # noqa: BLE001
        report["context_tab"] = False
        report["context_error"] = str(e)[:300]
    # ---- 研究记录 → 按问题：预置研究被聚成一个问题；问题详情是独立路由（刷新还在），与其他详情共用详情头
    try:
        page.click("nav a:has-text('研究记录')")
        page.wait_for_selector("nav.view-tabs", timeout=10000)
        page.click("nav.view-tabs a:has-text('按问题')")
        page.wait_for_selector("tr:has-text('ui smoke')", timeout=45000)        # 首次要读事件流，后台线程算
        page.click("tr:has-text('ui smoke')")
        page.wait_for_url(lambda u: "/#/topics/" in u, timeout=15000)
        page.wait_for_selector("h1:has-text('ui smoke')", timeout=15000)
        page.wait_for_selector("text=次尝试", timeout=15000)
        report["topic_detail_route"] = True
        report["topic_detail_head"] = (
            page.locator("[data-testid=detail-kind]").inner_text().strip() == "问题"
            and page.locator(".detail-head button.back").inner_text().strip() == "← 按问题")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("h1:has-text('ui smoke')", timeout=15000)        # 是路由不是内联状态：刷新还在
        page.click(".detail-head button.back")
        page.wait_for_selector("nav.view-tabs a.on:has-text('按问题')", timeout=10000)

        import urllib.parse

        report["topics_page"] = api("GET", "/api/qm/topics/detail?key=" + urllib.parse.quote("free:ui smoke"))[0] == 200
        page.click("nav a:has-text('任务库')")
        page.wait_for_selector("h1:has-text('任务库')", timeout=10000)
    except Exception as e:  # noqa: BLE001
        report["topics_page"] = False
        report["topics_error"] = str(e)[:300]
    # ---- 研究员停下来问人：横幅 + 徽标 + 问题全文
    try:
        goto(page, "/runs/20260101-000000-ui-ask")
        page.wait_for_selector("[data-testid=ask-banner]", timeout=15000)
        page.wait_for_selector("[data-testid=waiting-badge]", timeout=15000)
        page.wait_for_selector("[data-testid=ask-banner] >> text=tycr 还是 trycr", timeout=15000)
        report["ask_banner"] = True
    except Exception as e:  # noqa: BLE001
        report["ask_banner"] = False
        report["ask_error"] = str(e)[:300]
    # ---- 密钥填错的研究：详情页直接说「模型端点拒绝了请求 · HTTP 401 · 密钥无效」，列表徽标是「密钥无效」——不用翻日志
    try:
        goto(page, "/runs/20260101-000000-ui-authfail")
        page.wait_for_selector("[data-testid=endpoint-error]", timeout=15000)
        txt = page.inner_text("[data-testid=endpoint-error]")
        report["endpoint_error_notice"] = "HTTP 401" in txt and "密钥" in txt
        goto(page, "/studies")
        page.wait_for_selector("tbody tr", timeout=20000)
        # 徽标由前端在拿到 runs 列表后异步渲染：行先出现、徽标后到——瞬时 count 会随机读到 0
        # （2026-12-15 连跑实证约半数失败）。等徽标出现再数，断言不变（恰好 1 个）。
        badge = page.locator("tr:has(a[href='#/runs/20260101-000000-ui-authfail']) >> text=密钥无效")
        badge.first.wait_for(timeout=15000)
        report["endpoint_error_badge"] = badge.count() == 1
    except Exception as e:  # noqa: BLE001
        report["endpoint_error_notice"] = False
        report["endpoint_error_badge"] = False
        report["endpoint_error_error"] = str(e)[:300]
    # ---- 教训页：记一条（待采纳）→ 采纳 → 状态与计数变化
    try:
        page.click("nav a:has-text('教训')")
        page.wait_for_selector("h1:has-text('教训')", timeout=10000)
        page.click("button:has-text('记一条教训')")
        page.fill("form textarea", "冒烟用教训：表 X 是实际利率曲线，不是名义收益率")
        dom = page.eval_on_selector("form select", "el => [...el.options].map(o => o.value).filter(Boolean)[0]")
        page.select_option("form select", dom)
        page.click("button:has-text('记下（待采纳）')")
        page.wait_for_selector("article:has-text('冒烟用教训') >> .badge.warn", timeout=15000)
        page.click("article:has-text('冒烟用教训') >> button:has-text('采纳')")
        page.wait_for_selector("article:has-text('冒烟用教训') >> text=已采纳", timeout=15000)
        report["lessons_page"] = api("GET", "/api/qm/lessons")[1]["counts"]["adopted"] >= 1
        page.click("nav a:has-text('任务库')")
        page.wait_for_selector("h1:has-text('任务库')", timeout=10000)
    except Exception as e:  # noqa: BLE001
        report["lessons_page"] = False
        report["lessons_error"] = str(e)[:300]
    # ---- 基准页：七个用例都在，还没跑过时如实说
    try:
        page.click("nav a:has-text('基准')")
        page.wait_for_selector("h1:has-text('基准')", timeout=10000)
        page.wait_for_function("document.querySelectorAll('.card.case').length >= 7", timeout=15000)
        page.wait_for_selector("text=还没跑过基准", timeout=15000)
        report["bench_page"] = api("GET", "/api/qm/bench")[1]["cases"].__len__() == 7
        page.click("nav a:has-text('任务库')")
        page.wait_for_selector("h1:has-text('任务库')", timeout=10000)
    except Exception as e:  # noqa: BLE001
        report["bench_page"] = False
        report["bench_error"] = str(e)[:300]
    # ---- 设置页：端点池（缺省只有一个端点时会提示加备用）
    try:
        page.click("nav a:has-text('设置')")
        page.wait_for_selector("h2:has-text('端点池')", timeout=15000)
        page.wait_for_selector("text=只有一个端点", timeout=15000)
        report["pool_section"] = True
        page.click("nav a:has-text('任务库')")
        page.wait_for_selector("h1:has-text('任务库')", timeout=10000)
    except Exception as e:  # noqa: BLE001
        report["pool_section"] = False
        report["pool_error"] = str(e)[:300]
    body = page.inner_text("body")
    report["tasks_page_brand_leak"] = leaks(body)
    page.screenshot(path=shot.replace(".png", "-tasks.png"), full_page=True)

    # ---- 案例是研究记录的一种看法：切换条里切过去，预置研究出现在案例里，头条结论直接可见
    page.click("nav a:has-text('研究记录')")
    page.wait_for_selector("nav.view-tabs", timeout=10000)
    page.click("nav.view-tabs a:has-text('案例')")
    page.wait_for_selector("nav.view-tabs a.on:has-text('案例')", timeout=10000)
    report["cases_view_url"] = page.url.endswith("/cases") and page.locator("h1:has-text('研究记录')").count() == 1
    try:
        page.wait_for_selector(".case >> text=预置研究的头条结论", timeout=20000)
        report["cases_page"] = page.locator(".case").count() >= 1
    except Exception as e:  # noqa: BLE001
        report["cases_page"] = False
        report["cases_error"] = str(e)[:300]
    report["cases_page_brand_leak"] = leaks(page.inner_text("body"))

    # ---- 旧的三个「原始数据」地址不再是一级页面：落到「它能做什么」页尾的内置引擎原始记录，对应那块先展开、其余折叠
    try:
        goto(page, "/backtests")
        page.wait_for_selector("h1:has-text('它能做什么')", timeout=10000)
        page.wait_for_selector("details[data-raw=backtests][open]", timeout=10000)
        page.wait_for_selector("details[data-raw=factors]:not([open])", timeout=10000)
        page.wait_for_selector("nav.nav a.active:has-text('它能做什么')", timeout=10000)
        report["legacy_raw_routes"] = "原始数据" not in page.inner_text("nav.nav")
        # 没配内置引擎（源码检出 / pip 安装就是这样）：展开「数据覆盖」是一句说明，接口不回 5xx
        # （2026-12-22 净室实测：每次展开控制台一条 503）。配了引擎的机器上是一张表——两种都不该有 4xx / 5xx。
        bad: list = []
        page.on("response", lambda r: bad.append((r.status, r.url)) if "/api/qm/finhack/" in r.url and r.status >= 400 else None)
        page.click("details[data-raw=data] summary")
        # 等它取完：一句说明、一张表、或一条错误提示，三者之一出现（骨架屏还在就不算）
        page.wait_for_function(
            "() => { const d = document.querySelector('details[data-raw=data]'); if (!d || !d.open) return false;"
            " if (d.querySelector('.skel')) return false;"
            " return d.innerText.includes('没有配置内置回测引擎') || !!d.querySelector('table') || !!d.querySelector('.error'); }",
            timeout=10000)
        raw_txt = page.inner_text("details[data-raw=data]")
        report["raw_records_no_503"] = (not bad) and ("没有配置内置回测引擎" in raw_txt
                                                       or page.locator("details[data-raw=data] table").count() == 1)
        if bad:
            report["raw_records_bad_responses"] = bad[:3]
    except Exception as e:  # noqa: BLE001
        report["legacy_raw_routes"] = False
        report.setdefault("raw_records_no_503", False)
        report["legacy_raw_error"] = str(e)[:300]

    # ---- 数据：数据集总目录（有数据就列、没有数值栈就如实说）→ 下载任务：建 → 立即运行 → 失败如实入账 → 改 → 停 / 开定时 → 删
    page.on("dialog", lambda d: d.accept())
    try:
        page.click("nav a:has-text('数据')")
        page.wait_for_selector("h1:has-text('数据')", timeout=10000)
        page.wait_for_selector("[data-testid=data-datasets], [data-testid=data-tab-jobs]", timeout=30000)
        page.wait_for_function(
            "document.querySelector('[data-testid=data-dataset-row]') !== null"
            " || /还没有数据|看不了/.test(document.body.innerText)", timeout=30000)
        report["data_page_honest"] = True
        # 直接点某一行的「体检」（没先点过「查看」）也要看得到结果：此前一换数据集就把刚拿到的体检结果清掉了
        # （2026-12-22 净室实测：请求 200、结果永远不显示）
        audit_btn = page.locator("[data-testid=data-dataset-audit]").last
        report["data_audit_direct_click"] = True          # 这台机器看不了数据集（没有数值栈）时没有可体检的行：不适用
        if audit_btn.count():
            audit_btn.click()
            page.wait_for_selector("[data-testid=data-audit-result]", timeout=60000)
            report["data_audit_direct_click"] = "体检" in page.inner_text("[data-testid=data-audit-result]")
        page.click("[data-testid=data-tab-jobs]")
        page.wait_for_function(  # 有任务就有表，没任务就写「还没有下载任务」（两个引擎的选择器不能混在一个字符串里）
            "document.querySelector('[data-testid=data-jobs]') !== null"
            " || document.body.innerText.includes('还没有下载任务')", timeout=10000)
        page.click("[data-testid=data-job-new]")
        page.wait_for_selector("[data-testid=data-job-form]", timeout=10000)
        # 任务名的校验要真的生效：浏览器把 pattern 按 v 标志编译，字符类里没转义的连字符是非法的——非法的正则整条被忽略、
        # 控制台每次报一条 SyntaxError（2026-12-22 净室实测）。带下划线 / 大写的名字必须被判为不匹配。
        page.fill("[data-testid=data-job-id]", "Bad_Id")
        report["data_job_id_pattern"] = page.evaluate(
            "document.querySelector('[data-testid=data-job-id]').validity.patternMismatch === true")
        page.fill("[data-testid=data-job-id]", "e2e-index")
        page.fill("[data-testid=data-job-codes]", "000300.SH")
        page.select_option("[data-testid=data-job-cadence]", "manual")
        page.click("[data-testid=data-job-submit]")
        # 刚建好的任务先就地显示：总目录重取完之前，「已建任务」不能与「还没有下载任务」同屏（2026-12-23 录屏时看到）。
        # 提示与就地显示的那一行是同时出现的——要在等列表重取之前判，等 data-job-row 出现再判就晚了
        page.wait_for_selector("text=已建任务「e2e-index」", timeout=10000)
        report["data_job_fresh_shown_at_once"] = page.locator("text=还没有下载任务").count() == 0
        page.wait_for_selector("[data-testid=data-job-row]", timeout=10000)
        report["data_job_created"] = "e2e-index" in page.inner_text("[data-testid=data-job-row]") and "还没跑过" in page.inner_text(
            "[data-testid=data-job-row]")
        page.click("[data-testid=data-job-run]")
        page.wait_for_selector("text=已让「e2e-index」在后台跑", timeout=10000)
        # 跑一次要留下如实的运行记录，不是假成功。不假设这台机器连不连得上数据源（2026-12-23 实测：连得上开源日线时
        # 22 秒跑完、是「成功」，只等「失败」会白等 90 秒）：连不上（净室、没装数据源）是「失败」+ 原因、新增 0 行；
        # 连得上是「成功」+ 新增的行数。状态徽标、触发起因、行数三样都要对得上。
        page.wait_for_selector("[data-testid=data-job-row] >> text=/成功|部分失败|没留下结果|失败/", timeout=90000)
        status = page.locator("[data-testid=data-job-row] .badge").filter(
            has_text=re.compile(r"^(成功|部分失败|没留下结果|失败)$")).first.inner_text().strip()
        report["data_job_run_status"] = status
        row = page.inner_text("[data-testid=data-job-row]")
        page.click("[data-testid=data-job-history]")
        page.wait_for_selector("[data-testid=data-job-history-box]", timeout=10000)
        page.wait_for_selector("[data-testid=data-job-history-box] .badge", timeout=10000)   # 记录是打开后才取的：等那一条出来再读
        history = page.inner_text("[data-testid=data-job-history-box]")
        if status == "成功":
            report["data_job_run_recorded"] = (
                "手动" in history and "还没跑过" not in row and "成功" in history
                and bool(re.search(r"新增 [1-9]\d* 行", history) or "已是最新" in history))
        else:
            report["data_job_run_recorded"] = (
                "手动" in history and status in history and "还没跑过" not in row
                and ("新增 0 行" in history or page.locator("[data-testid=data-job-history-box] .clamp").count() > 0)
                and not page.locator("[data-testid=data-job-row] >> text=成功").count())
        page.click("[data-testid=data-job-edit]")
        page.wait_for_selector("[data-testid=data-job-form]", timeout=10000)
        page.select_option("[data-testid=data-job-cadence]", "daily")
        page.fill("[data-testid=data-job-at]", "18:30")
        page.click("[data-testid=data-job-submit]")
        page.wait_for_selector("[data-testid=data-job-row] >> text=定时开着", timeout=10000)
        page.click("[data-testid=data-job-toggle]")
        page.wait_for_selector("[data-testid=data-job-row] >> text=定时停了", timeout=10000)
        report["data_job_edit_and_toggle"] = True
        page.click("[data-testid=data-job-remove]")
        page.wait_for_selector("text=还没有下载任务", timeout=10000)
        report["data_job_removed"] = True
    except Exception as e:  # noqa: BLE001
        report["data_job_error"] = str(e)[:300]
        for key in ("data_page_honest", "data_job_created", "data_job_run_recorded", "data_job_edit_and_toggle", "data_job_removed"):
            report.setdefault(key, False)

    # ---- 文件：系统文件不出现 → 上传进数据区 → 检索 → 删除进回收站 → 恢复
    try:
        page.click("nav a:has-text('文件')")
        page.wait_for_selector("h1:has-text('文件')", timeout=10000)
        page.wait_for_function(
            "document.querySelector('[data-testid=files-table]') !== null"
            " || document.body.innerText.includes('没有匹配的文件')", timeout=30000)
        body = page.inner_text("body")
        report["files_page_hides_system_files"] = ("config.yaml" not in body) and ("session.json" not in body) and (".env" not in body)
        page.set_input_files("[data-testid=files-import]",
                             {"name": "e2e-upload.csv", "mimeType": "text/csv", "buffer": b"time,code,close\n2024-01-01,A,1\n"})
        page.click("button:has-text('放进去')")
        page.wait_for_selector("text=已放进数据区", timeout=10000)
        page.fill("[data-testid=files-q]", "e2e-upload")
        page.click("button:has-text('搜索')")
        page.wait_for_selector("[data-testid=files-row]", timeout=10000)
        page.click("[data-testid=files-row-delete]")
        page.wait_for_selector("text=已移进回收站", timeout=10000)
        page.wait_for_selector("text=没有匹配的文件", timeout=10000)
        page.click("[data-testid=files-trash] summary")
        page.wait_for_selector("[data-testid=files-trash-restore]", timeout=10000)
        page.click("[data-testid=files-trash-restore]")
        page.wait_for_selector("[data-testid=files-row]", timeout=10000)
        report["files_upload_delete_restore"] = page.locator("[data-testid=files-row]", has_text="e2e-upload.csv").count() == 1
        # 恢复之后提示要跟着变：不能再写着「已移进回收站」（2026-12-23 录屏时看到）
        page.wait_for_selector("text=已从回收站恢复", timeout=10000)
        report["files_restore_notice"] = page.locator(".notice.ok", has_text="已移进回收站").count() == 0
        # 再删一次留着：下一轮冒烟不该因为上一轮的残留而判错（上传不覆盖同名文件）
        page.click("[data-testid=files-row-delete]")
        page.wait_for_selector("text=已移进回收站", timeout=10000)
    except Exception as e:  # noqa: BLE001
        report["files_page_error"] = str(e)[:300]
        for key in ("files_page_hides_system_files", "files_upload_delete_restore", "files_restore_notice"):
            report.setdefault(key, False)
    browser.close()

report["seconds"] = round(time.time() - t0, 1)
checks = [
    "overview_has_engine_version", "overview_explains_product", "overview_stats",
    "capabilities_tools", "capabilities_flow", "capabilities_error_reason_shown", "capabilities_loading_still_waits",
    "tool_line_seen", "turn_finished_line", "reply_seen",
    "tool_line_kept_after_turn", "todos_seen", "artifact_preview_seen", "history_after_reload",
    "todos_after_reload", "artifacts_after_reload", "approval_card_seen", "approval_card_gone",
    "plan_card_seen", "plan_card_gone", "plan_exec_turn_done", "task_library_listed", "task_brief_readable", "task_brief_kind_badge",
    "tasks_page_has_no_runs_table", "tasks_open_data_badge",
    "studies_system_hidden", "studies_has_search", "studies_view_tabs", "nav_no_raw_engine_entries", "nav_single_studies_entry",
    "session_detail_head", "run_detail_head", "topic_detail_route", "topic_detail_head", "cases_view_url", "legacy_raw_routes", "raw_records_no_503",
    "context_tab", "ask_banner", "endpoint_error_notice", "endpoint_error_badge", "lessons_page", "pool_section", "bench_page", "topics_page", "evidence_verify",
    "run_drawer_result", "run_drawer_steps", "run_drawer_evidence", "research_artifacts_seen",
    "launch_running_card", "launch_log_button", "launch_finished",
    "wide_detail_two_columns", "narrow_detail_single_column", "wide_task_grid_columns", "narrow_task_sections_single_column", "cases_page",
    "data_page_honest", "data_audit_direct_click", "data_job_id_pattern", "data_job_created", "data_job_fresh_shown_at_once", "data_job_run_recorded", "data_job_edit_and_toggle", "data_job_removed",
    "files_page_hides_system_files", "files_upload_delete_restore", "files_restore_notice",
]
report["failed_checks"] = [c for c in checks if report.get(c) is not True]
report["PASS"] = bool(
    report["title"] == "QuantMan"
    and not report["failed_checks"]
    and not report["upstream_brand_leak"]
    and not report.get("capabilities_brand_leak")
    and not report.get("tasks_page_brand_leak")
    and not report.get("cases_page_brand_leak"))
print(json.dumps(report, ensure_ascii=False, indent=2))
sys.exit(0 if report["PASS"] else 1)
