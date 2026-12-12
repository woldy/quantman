"""QuantMan dashboard 真浏览器冒烟（playwright + chromium，零 token：控制面以 fake provider 起引擎）。

流程：打开首页 → 概览显示 loadn 版本 → 新建研究会话（不发首条消息）→ 进入会话、等实时流连上 →
在会话页发消息 → 实时流里出现引擎回复 → 「研究任务」页：任务库可见、任务书可展开、从页面下发一个只读任务
并看到它结束。并检查页面可见文案不含上游品牌（只允许 powered by loadn）。
用法：python3 qm_ui_smoke.py <base_url> <screenshot_path>
"""
import json
import sys
import time

from playwright.sync_api import sync_playwright

base = sys.argv[1].rstrip("/")
shot = sys.argv[2]
report = {}
t0 = time.time()

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1280, "height": 860})
    page.goto(base + "/", wait_until="networkidle")
    report["title"] = page.title()
    page.wait_for_selector("text=agent 框架", timeout=15000)
    body = page.inner_text("body")
    report["overview_has_loadn_version"] = ("loadn 0." in body)
    report["trading_badge"] = ("read-only" in body)
    report["upstream_brand_leak"] = ("loadn webui" in body.lower()) or ("workdaddy" in body.lower())
    page.screenshot(path=shot, full_page=True)

    page.click("nav >> text=研究会话")
    page.wait_for_selector("h1:has-text('研究会话')", timeout=10000)
    page.fill("input[placeholder*='低波动因子']", "ui smoke")
    page.click("button:has-text('新建研究会话')")
    page.wait_for_url("**/session/*", timeout=20000)
    report["session_id"] = page.url.split("/session/")[-1]
    page.wait_for_selector("text=已连接", timeout=20000)
    page.fill("input[placeholder*='研究员']", "hello from dashboard")
    page.click("button:has-text('发送')")
    page.wait_for_selector(".stream >> text=hello from dashboard", timeout=15000)
    try:
        page.wait_for_selector(".stream >> text=收到", timeout=120000)
        report["engine_reply_seen"] = True
    except Exception as e:  # noqa: BLE001
        report["engine_reply_seen"] = False
        report["reply_error"] = str(e)[:300]
        report["stream_text"] = page.inner_text(".stream")[:600]
        report["status"] = page.inner_text("main >> p.muted")
    report["result_line_seen"] = ("tokens 入" in page.inner_text(".stream"))
    page.screenshot(path=shot.replace(".png", "-session.png"), full_page=True)

    # 研究任务控制台：任务库可见、任务书可展开、从页面下发一个只读任务（fake provider）并看到它结束
    page.click("nav >> text=研究任务")
    page.wait_for_selector("h1:has-text('研究任务')", timeout=10000)
    page.wait_for_selector(".card:has-text('data-health')", timeout=15000)
    page.click(".card:has-text('data-health') >> button:has-text('看任务书')")
    page.wait_for_selector(".card:has-text('data-health') >> .task-body >> text=数据做一次体检", timeout=10000)
    report["task_library_listed"] = page.locator(".cards >> .card").count() >= 5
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
report["PASS"] = bool(
    report["title"] == "QuantMan"
    and report["overview_has_loadn_version"]
    and report.get("engine_reply_seen")
    and report.get("task_library_listed")
    and report.get("launch_finished")
    and not report["upstream_brand_leak"]
    and not report.get("tasks_page_brand_leak"))
print(json.dumps(report, ensure_ascii=False, indent=2))
sys.exit(0 if report["PASS"] else 1)
