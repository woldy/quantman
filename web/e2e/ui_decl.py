"""QuantMan dashboard 的「研究声明」冒烟（playwright + chromium）：门禁条目的分级记号与研究声明清单、
任务库对写错任务书的点名，都必须真的渲染出来（有过 build 全绿、按钮压根没渲染的事故）。

前置：调用方在数据根里预置了一个研究工作区（verdict.json 带 warn / risk 两条诊断、attestations.json 带五个声明键）
和一份写错的任务书。用法：python3 ui_decl.py <base_url> <screenshot_path> <工作区 slug>
输出：一行 JSON（PASS / checks / failed_checks）。
"""
import json
import sys

from playwright.sync_api import sync_playwright

base = sys.argv[1].rstrip("/")
shot = sys.argv[2]
slug = sys.argv[3]
checks = {}


def record(name: str, ok: bool, detail="") -> None:
    checks[name] = {"ok": bool(ok), "detail": str(detail)[:300]}


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1380, "height": 900})

    # ---- 研究详情 → 证据页签：门禁条目的 ! / ‼ 与研究声明清单
    page.goto(f"{base}/#/runs/{slug}", wait_until="domcontentloaded")
    page.locator(".tabs button", has_text="证据").click()
    page.wait_for_selector(".gates .gate", timeout=20000)
    page.wait_for_selector(".gate.risk", timeout=15000)
    record("warn_gate_rendered", page.locator(".gate.warn").count() >= 1
           and page.locator(".gate.warn .mk").first.inner_text().strip() == "!",
           page.locator(".gate.warn").count())
    risk = page.locator(".gate.risk")
    record("risk_gate_rendered_red", risk.count() == 1 and risk.first.locator(".mk").inner_text().strip() == "‼"
           and "参数化前视" in risk.first.locator("b").inner_text(), risk.first.inner_text()[:120])
    record("verdict_gates_still_green", page.locator(".gate.pass").count() >= 4
           and page.locator(".gate.fail").count() == 0, "诊断不参与裁决：裁决类仍是绿的")
    dd = page.locator(".decl dd")
    page.wait_for_selector(".decl dd", timeout=10000)
    texts = [dd.nth(i).inner_text().strip() for i in range(dd.count())]
    record("declaration_list_shown", dd.count() == 5 and any("3" == t for t in texts) and "glm-4.6" in texts
           and "2025-04" in texts and "2018-01-02" in texts, texts)
    page.screenshot(path=shot)

    # ---- 任务库：写错的任务书被点名，列表照常
    page.click("nav a:has-text('任务库')")
    page.wait_for_selector("h1:has-text('任务库')", timeout=15000)
    page.wait_for_selector("text=份任务书写错了", timeout=15000)
    body = page.inner_text("body")
    record("broken_task_named", "zz-broken.md" in body and "任务库为空" not in body)
    browser.close()

failed = [k for k, v in checks.items() if not v["ok"]]
print(json.dumps({"PASS": not failed, "checks": checks, "failed_checks": failed}, ensure_ascii=False))
