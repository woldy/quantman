"""QuantMan dashboard 的登录门冒烟（playwright + chromium）：对着一份**带访问令牌**的控制面验证
401 是一扇看得见的门——2026-12-15 实况：换网络打开面板，接口全 401，页面上只有一行
`请求失败：{"error":"unauthorized"}` 加一堆 0，用户以为「登录上去就 401」。

流程：无令牌 → 登录门（含取令牌的方法）且不再刷 401 → 填错 → 仍是门 → 填对 → 概览恢复。
用法：python3 ui_gate.py <base_url> <screenshot_path>（访问令牌经环境变量 QM_GATE_TOKEN 传入）
输出：一行 JSON（PASS / checks / failed_checks）。
"""
import json
import os
import sys

from playwright.sync_api import sync_playwright

base = sys.argv[1].rstrip("/")
shot = sys.argv[2]
token = os.environ["QM_GATE_TOKEN"]
checks = {}


def record(name: str, ok: bool, detail="") -> None:
    checks[name] = {"ok": bool(ok), "detail": str(detail)[:300]}


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1380, "height": 900})
    hits = []
    page.on("response", lambda r: hits.append(r.status) if "/api/" in r.url else None)

    # ---- 无令牌：门 + 不再刷 401
    page.goto(base + "/", wait_until="domcontentloaded")
    page.wait_for_selector("[data-testid=auth-gate]", timeout=15000)
    body = page.inner_text("body")
    record("gate_shown_without_token", True)
    record("gate_explains_how_to_get_token", "需要访问令牌" in body and "cat ~/.quantman/var/server_token" in body, body[:200])
    record("gate_has_input_and_button", page.get_by_label("访问令牌").count() == 1 and page.locator("button:has-text('保存并刷新')").count() == 1)
    record("no_raw_unauthorized_text", "unauthorized" not in body, body[:200])
    record("sidebar_says_token_needed", "需要访问令牌" in page.inner_text(".side-foot"))
    record("overview_zeros_not_shown", "份研报过了门禁" not in body, "未登录时不该渲染一堆 0 的概览")
    n0 = sum(1 for s in hits if s == 401)
    # 覆盖两个轮询周期（10s / 15s）。必须用 page.wait_for_timeout 而不是 time.sleep：
    # Python 阻塞期间 Playwright 同步接口不派发响应事件，用 sleep 量出来的「新增 0」是假象。
    page.wait_for_timeout(25000)
    page.evaluate("1")
    n1 = sum(1 for s in hits if s == 401)
    record("polling_stops_on_401", n1 == n0, f"首屏 401={n0}，20 秒后新增 {n1 - n0}")
    page.screenshot(path=shot)

    # ---- 填错：仍是门
    page.get_by_label("访问令牌").fill("wrong-token-000")
    page.click("button:has-text('保存并刷新')")
    page.wait_for_selector("[data-testid=auth-gate]", timeout=15000)
    record("wrong_token_keeps_gate", True)

    # ---- 填对：概览恢复、轮询回到 200
    page.get_by_label("访问令牌").fill(token)
    page.click("button:has-text('保存并刷新')")
    page.wait_for_selector("text=可核查的研报", timeout=15000)
    page.wait_for_selector("text=个内置任务书", timeout=15000)
    record("gate_gone_with_right_token", page.locator("[data-testid=auth-gate]").count() == 0)
    before = len(hits)
    page.wait_for_timeout(25000)          # 覆盖概览页两个轮询周期（10s）
    page.evaluate("1")
    tail = hits[before:]
    record("polling_resumes_200", len(tail) > 0 and all(s == 200 for s in tail),
           f"登录后 25 秒的接口状态 {sorted(set(tail))}，共 {len(tail)} 个")
    page.screenshot(path=shot.replace(".png", "_after.png"))
    browser.close()

failed = [k for k, v in checks.items() if not v["ok"]]
print(json.dumps({"PASS": not failed, "checks": checks, "failed_checks": failed}, ensure_ascii=False))
