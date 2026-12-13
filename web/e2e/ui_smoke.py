"""QuantMan dashboard 真浏览器冒烟（playwright + chromium，零 token：控制面以 fake provider 起引擎）。

流程：
  概览 → 新建会话 → 发消息（fake 引擎先写产物、建清单，再回文本）→ 实时流里看到工具调用 →
  侧栏出现任务清单与产物 → 产物预览 → 刷新页面后历史回看仍在 → 审批卡（拒绝）→
  另开一个「先出计划」的会话 → 计划卡（改选项、批准执行）→ 「研究任务」页：任务库、下发一个只读任务、
  研究产物预览。并检查页面可见文案不含上游品牌（只允许 powered by loadn）。

fake 引擎由控制文件驱动（LOADN_FAKE_DIR）：todos / tools / reply，脚本在流程中写入与删除。
用法：python3 qm_ui_smoke.py <base_url> <screenshot_path> [fake_dir data_root]
"""
import json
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


REPORT_MD = "# UI 冒烟研报\n\n## 小结\n\n正文来自 fake 引擎的工具调用。\n\n| 指标 | 值 |\n|---|---|\n| 年化 | 12.3% |\n"
PLAN_REPLY = (
    "先给计划：\n\n```plan\n"
    '{"goal": "完成 UI 冒烟用的示例研究", "steps": ["取数据", "算指标"], "files": [], "risks": [], '
    '"questions": [{"q": "用哪个区间？", "options": ["2023 年", "2024 年"], "default": 0}]}\n'
    "```\n"
)

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1380, "height": 900})
    page.goto(base + "/", wait_until="networkidle")
    report["title"] = page.title()
    page.wait_for_selector("text=agent 框架", timeout=15000)
    body = page.inner_text("body")
    report["overview_has_loadn_version"] = ("loadn 0." in body)
    report["trading_badge"] = ("read-only" in body)
    report["upstream_brand_leak"] = ("loadn webui" in body.lower()) or ("workdaddy" in body.lower())
    page.screenshot(path=shot, full_page=True)

    # ---- 会话 A：工具调用 / 清单 / 产物 / 历史回看 / 审批卡
    page.click("nav >> text=研究会话")
    page.wait_for_selector("h1:has-text('研究会话')", timeout=10000)
    page.fill("input[placeholder*='低波动因子']", "ui smoke")
    page.locator("form.card select").nth(1).select_option("0")  # 规划：不规划，直接执行
    page.click("button:has-text('新建研究会话')")
    page.wait_for_url("**/session/*", timeout=20000)
    sid = page.url.split("/session/")[-1]
    report["session_id"] = sid
    page.wait_for_selector("text=已连接", timeout=20000)
    # fake 引擎一轮只发一个工具调用：第一轮建任务清单，第二轮写产物
    ctrl("todos", json.dumps([{"content": "写一份研报", "status": "in_progress"}], ensure_ascii=False))
    page.fill("input[placeholder*='研究员']", "make a todo list")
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
    page.fill("input[placeholder*='研究员']", "write a report")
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
        # 卡片是裁决后重新拉取审批列表才消失的（异步）：要等它真的没了，不能在提示出现的瞬间数个数——
        # 2026-12-13 升到 loadn 0.7.94 后这一步稳定抢跑（列表还没刷新就数了）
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
    page.click("nav >> text=研究会话")
    page.wait_for_selector("h1:has-text('研究会话')", timeout=10000)
    page.fill("input[placeholder*='低波动因子']", "plan smoke")
    page.locator("form.card select").nth(1).select_option("1")  # 规划：先出计划，批准后再执行
    page.fill("textarea", "please plan a research task")
    page.click("button:has-text('新建研究会话')")
    page.wait_for_url("**/session/*", timeout=20000)
    try:
        page.wait_for_selector(".decision >> text=待裁决的计划", timeout=120000)
        card = page.inner_text(".decision")
        # 步骤是可编辑的输入框：文字不在 inner_text 里，取输入框的值
        steps = page.locator(".decision .plan-steps input").evaluate_all("els => els.map(e => e.value)")
        report["plan_card_seen"] = (steps == ["取数据", "算指标"] and "用哪个区间" in card
                                    and "完成 UI 冒烟用的示例研究" in card)
        page.locator(".decision select").select_option("2024 年")
        page.click(".decision >> button:has-text('批准并执行')")
        page.wait_for_selector("text=计划已批准", timeout=15000)
        report["plan_card_gone"] = page.locator(".decision").count() == 0
        # 规划轮与执行轮各留一条「完成」状态行
        page.wait_for_function("document.querySelectorAll('.stream .line.done').length >= 2", timeout=120000)
        report["plan_exec_turn_done"] = True
        page.screenshot(path=shot.replace(".png", "-plan.png"), full_page=True)
    except Exception as e:  # noqa: BLE001
        report.setdefault("plan_card_seen", False)
        report["plan_error"] = str(e)[:400]
        report["plan_stream"] = page.inner_text(".stream")[:600]
    ctrl("reply")

    # ---- 研究任务控制台：任务库可见、任务书可展开、研究产物预览、从页面下发一个只读任务并看到它结束
    if data_root is not None:
        ws = data_root / "research" / "20260101-000000-ui-smoke"
        (ws / "artifacts").mkdir(parents=True)
        (ws / "work").mkdir()
        (ws / "artifacts" / "seed-report.md").write_text("# 冒烟用研报\n\n这是预置的研究产物。\n", encoding="utf-8")
        (ws / "work" / "session.json").write_text(
            json.dumps({"started_at": "2026-01-01T00:00:00", "finished_at": "2026-01-01T00:01:00",
                        "idea": "ui smoke"}), encoding="utf-8")
    page.click("nav >> text=研究任务")
    page.wait_for_selector("h1:has-text('研究任务')", timeout=10000)
    page.wait_for_selector(".card:has-text('data-health')", timeout=15000)
    page.click(".card:has-text('data-health') >> button:has-text('看任务书')")
    page.wait_for_selector(".card:has-text('data-health') >> .task-body >> text=数据做一次体检", timeout=10000)
    report["task_library_listed"] = page.locator(".cards >> .card").count() >= 5
    try:
        page.wait_for_selector("tr:has-text('ui-smoke')", timeout=20000)
        page.click("tr:has-text('ui-smoke') >> button:has-text('看产物')")
        page.wait_for_selector(".artifacts >> text=artifacts/seed-report.md", timeout=15000)
        page.click(".artifacts >> text=artifacts/seed-report.md")
        page.wait_for_selector(".preview iframe", timeout=15000)
        page.frame_locator(".preview iframe").get_by_text("冒烟用研报").wait_for(timeout=20000)
        report["research_artifacts_seen"] = True
        page.click(".preview-head >> button:has-text('关闭')")
        page.click("button:has-text('收起')")
    except Exception as e:  # noqa: BLE001
        report["research_artifacts_seen"] = False
        report["research_artifacts_error"] = str(e)[:300]
    page.click("label:has-text('允许自主执行') >> input[type=checkbox]")
    page.click(".card:has-text('independent-review') >> button:has-text('下发')")
    page.wait_for_selector("text=已下发 independent-review", timeout=15000)
    page.wait_for_selector("table >> text=independent-review", timeout=15000)
    try:
        page.wait_for_selector("tr:has-text('independent-review') >> text=已结束", timeout=90000)
        report["launch_finished"] = True
    except Exception as e:  # noqa: BLE001
        report["launch_finished"] = False
        report["launch_error"] = str(e)[:300]
    page.click("button:has-text('重新核对门禁')")
    page.wait_for_selector("table >> text=independent-review", timeout=20000)
    body = page.inner_text("body")
    report["tasks_page_brand_leak"] = ("loadn webui" in body.lower()) or ("workdaddy" in body.lower())
    page.screenshot(path=shot.replace(".png", "-tasks.png"), full_page=True)
    browser.close()

report["seconds"] = round(time.time() - t0, 1)
checks = [
    "overview_has_loadn_version", "tool_line_seen", "turn_finished_line", "reply_seen",
    "tool_line_kept_after_turn", "todos_seen", "artifact_preview_seen", "history_after_reload",
    "todos_after_reload", "artifacts_after_reload", "approval_card_seen", "approval_card_gone",
    "plan_card_seen", "plan_card_gone", "plan_exec_turn_done", "research_artifacts_seen",
    "task_library_listed", "launch_finished",
]
report["failed_checks"] = [c for c in checks if report.get(c) is not True]
report["PASS"] = bool(
    report["title"] == "QuantMan"
    and not report["failed_checks"]
    and not report["upstream_brand_leak"]
    and not report.get("tasks_page_brand_leak"))
print(json.dumps(report, ensure_ascii=False, indent=2))
sys.exit(0 if report["PASS"] else 1)
