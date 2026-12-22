"""数据下载任务：定义得住、增量跑、记得清、到点才跑、不并发。

对赌的不是「命令能敲」，而是：令牌进不了任务文件；库里已有的日子不重拉；失败如实记成失败（不编行数）；
「最近一个应跑时刻之后没跑过」才算到期——刚跑过的、失败的、停用的、手动的都不该再跑；同一个任务不能同时跑两次。
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
import types
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from quantman import datajobs as J


def _ok(rows: int = 0, errors: list | None = None, per: list | None = None, up_to_date: int = 0):
    return types.SimpleNamespace(ok=True, output_tail="", data={
        "rows": rows, "errors": errors or [], "per_code": per or [], "written": ["2024.parquet"] if rows else [],
        "up_to_date": up_to_date})


def _bad(error: str = "本机未装 akshare"):
    return types.SimpleNamespace(ok=False, output_tail="", data={"error": error, "errors": [], "per_code": [], "rows": 0})


def _spec(**over) -> dict:
    return {"id": "idx", "source": "open", "market": "cn_index", "codes": ["000300.SH"], "start": "2015-01-01", **over}


def _capture(seen: list, result=None):
    def runner(home, spec, *, full, timeout):
        seen.append({"id": spec["id"], "full": full, "timeout": timeout, "home": str(home)})
        if isinstance(result, Exception):
            raise result
        return result if result is not None else _ok(rows=12)

    return runner


# ───────── 定义 ─────────
def test_job_roundtrip_and_what_lands_on_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "_now", lambda: TUE.isoformat())      # 周二 02:06 建：今天 18:30 那个应跑时刻还没到
    job = J.add(tmp_path, _spec(cadence="daily", at="18:30", title="指数日线"))
    assert job["created"] and "end" not in job, "end 缺省 today，不落盘"
    text = J.jobs_dir(tmp_path).joinpath("idx.yaml").read_text(encoding="utf-8")
    assert "token" not in text.lower() and "created:" in text and "codes:" in text
    listed = J.list_jobs(tmp_path, now=TUE + timedelta(hours=2))
    assert listed[0]["id"] == "idx" and listed[0]["last"] is None and listed[0]["next_due"]
    assert listed[0]["due"] is False, "刚建的定时任务：到它的第一个应跑时刻才到期（创建之前的那个应跑时刻不算）"
    changed = J.edit(tmp_path, "idx", {"codes": "000300.SH，000905.SH", "end": "2025-12-31", "notes": "备注"})
    assert changed["codes"] == ["000300.SH", "000905.SH"] and changed["end"] == "2025-12-31"
    assert changed["created"] == job["created"] and changed["at"] == "18:30"
    J.edit(tmp_path, "idx", {"end": None, "notes": None})
    assert "end" not in J.load(tmp_path, "idx") and "notes" not in J.load(tmp_path, "idx"), "给了空值就是清掉这个可选项"
    with pytest.raises(J.JobError, match="已经有同名任务"):
        J.add(tmp_path, _spec())
    J.remove(tmp_path, "idx")
    assert not J.jobs_dir(tmp_path).joinpath("idx.yaml").exists() and J.list_jobs(tmp_path) == []


@pytest.mark.parametrize(("spec", "needle"), [
    ({"id": "x", "tushare_token": "abc"}, "令牌不进任务文件"),
    ({"id": "x", "api_key": "abc"}, "令牌不进任务文件"),
    ({"id": "x", "whatever": 1}, "不认识的字段"),
    (_spec(id="Bad_ID"), "id 要是"),
    ({"id": "x", "start": "2024-01-01"}, "source 须是"),
    ({"id": "x", "source": "open", "start": "2024-01-01", "market": "cn_index"}, "codes 要是非空"),
    ({"id": "x", "source": "open", "start": "2024-01-01", "market": "fx", "codes": ["X"]}, "market"),
    ({"id": "x", "source": "options", "start": "2024-01-01"}, "exchanges 要是非空"),
    ({"id": "x", "source": "options", "start": "2024-01-01", "exchanges": ["SSE", "NYSE"]}, "不认识"),
    (_spec(codes=["000300.SH; rm -rf /"]), "意外"),
    (_spec(cadence="daily"), "要给 at"),
    (_spec(cadence="weekly", at="25:00"), "要给 at"),
    (_spec(cadence="manual", at="18:30"), "不用给 at"),
    (_spec(start="2024/01/01"), "start 要写成"),
    (_spec(start="2024-13-40"), "start 要写成 YYYY-MM-DD 的真实日期"),
    (_spec(end="2024-02-30"), "end 要写成 YYYY-MM-DD 的真实日期"),
    (_spec(end="2014-12-31"), "end 早于 start"),
    (_spec(adjust="xx"), "adjust 须是"),
    (_spec(enabled="yes"), "enabled 要是"),
])
def test_bad_definitions_are_refused_and_nothing_is_written(tmp_path, spec, needle):
    with pytest.raises(J.JobError, match=needle):
        J.add(tmp_path, spec)
    assert not J.jobs_dir(tmp_path).exists() or not list(J.jobs_dir(tmp_path).glob("*.yaml"))


def test_edit_cannot_change_identity_and_a_broken_file_is_named(tmp_path):
    J.add(tmp_path, _spec())
    for changes in ({"id": "other"}, {"created": "2020-01-01T00:00:00+08:00"}, {"nope": 1}):
        with pytest.raises(J.JobError, match="不能改|不认识"):
            J.edit(tmp_path, "idx", changes)
    J.jobs_dir(tmp_path).joinpath("idx.yaml").write_text("id: idx\nsource: open\nstart: 2024-01-01\ncodes: [000300.SH]\n", encoding="utf-8")
    with pytest.raises(J.JobError, match="不合规"):
        J.load(tmp_path, "idx")
    assert "不合规" in J.list_jobs(tmp_path)[0]["broken"]
    # 任务文件里的日期同样要是真实日期：不合规的任务点名，不等到运行时才炸
    J.jobs_dir(tmp_path).joinpath("idx.yaml").write_text("id: idx\nsource: open\nmarket: cn_index\nstart: '2024-13-40'\ncodes: [000300.SH]\n",
                                                         encoding="utf-8")
    with pytest.raises(J.JobError, match="start 要写成 YYYY-MM-DD 的真实日期"):
        J.load(tmp_path, "idx")
    # 不加引号的 2024-13-40 被 YAML 当时刻去解析，在它自己那一层就抛 ValueError：同样点名，不甩一段回溯
    J.jobs_dir(tmp_path).joinpath("idx.yaml").write_text("id: idx\nsource: open\nmarket: cn_index\nstart: 2024-13-40\ncodes: [000300.SH]\n",
                                                         encoding="utf-8")
    with pytest.raises(J.JobError, match="任务文件坏了"):
        J.load(tmp_path, "idx")
    assert "任务文件坏了" in J.list_jobs(tmp_path)[0]["broken"]


def test_real_dates_are_accepted_including_leap_day_and_today(tmp_path):
    """校验只拦不真实的日期：闰年的 02-29、`end: today`（文档里的写法）照旧认。"""
    job = J.add(tmp_path, _spec(start="2024-02-29", end="2025-02-28"))
    assert (job["start"], job["end"]) == ("2024-02-29", "2025-02-28") and "end" in job
    job = J.add(tmp_path, _spec(id="leap", start="2023-03-01", end="2024-02-29"))
    assert job["end"] == "2024-02-29"
    with pytest.raises(J.JobError, match="end 要写成 YYYY-MM-DD 的真实日期"):
        J.add(tmp_path, _spec(id="noleap", start="2023-03-01", end="2023-02-29"))


def test_cli_refuses_impossible_dates_and_names_the_argument(tmp_path, capsys):
    """`--start 2024-13-40` 此前能「已建任务」，到运行时才失败并把原因记进运行记录；现在建任务时就退出码 2，
    说清是哪个参数、错在哪，不落盘。"""
    from quantman import cli

    home = ["--home", str(tmp_path)]
    rc = cli.main(["data", "job", "add", "--id", "t", "--source", "open", "--market", "cn_index", "--codes", "000300.SH",
                   "--start", "2024-13-40", *home])
    err = capsys.readouterr().err
    assert rc == 2 and "start" in err and "2024-13-40" in err and "月份" in err, err
    assert not list(J.jobs_dir(tmp_path).glob("*.yaml")), "不合法就不落盘"
    J.add(tmp_path, _spec())
    rc = cli.main(["data", "job", "edit", "idx", "--end", "2024-02-30", *home])
    err = capsys.readouterr().err
    assert rc == 2 and "end" in err and "2024-02-30" in err and "这个月没有这一天" in err, err
    assert "end" not in J.load(tmp_path, "idx"), "改任务被拒：任务文件不动"
    # 文档里的写法照旧认
    assert cli.main(["data", "job", "edit", "idx", "--end", "today", *home]) == 0
    assert cli.main(["data", "job", "edit", "idx", "--start", "2024-02-29", *home]) == 0
    assert J.load(tmp_path, "idx")["start"] == "2024-02-29"


# ───────── 运行 ─────────
def test_run_passes_the_right_parameters_and_records_the_outcome(tmp_path):
    J.add(tmp_path, _spec())
    seen: list = []
    rec = J.run(tmp_path, "idx", runner=_capture(seen))
    assert seen == [{"id": "idx", "full": False, "timeout": J.DEFAULT_TIMEOUT_S, "home": str(tmp_path)}]
    recipe, params = J.lab_params(J.load(tmp_path, "idx"))
    assert recipe == "open-data" and params["incremental"] is True and params["end"] == time.strftime("%Y-%m-%d")
    assert J.lab_params(J.load(tmp_path, "idx"), full=True)[1]["incremental"] is False
    assert (rec["status"], rec["rows"], rec["trigger"]) == ("ok", 12, "manual") and rec["finished"] >= rec["started"]
    rows = J.history(tmp_path, "idx")
    assert len(rows) == 1 and rows[0] == rec and J.last_record(tmp_path, "idx") == rec
    assert not J.jobs_dir(tmp_path).joinpath("idx.lock").exists(), "跑完锁要清掉"
    opt, params = J.lab_params(J.validate({"id": "o", "source": "options", "exchanges": ["sse"], "start": "2015-02-09"}))
    assert opt == "options" and params == {"action": "fetch", "exchanges": ["SSE"], "start": "2015-02-09"}


def test_record_keeps_backfill_and_replacement_and_counts_only_what_landed(tmp_path):
    """运行记录三处口径（2026-12-22 净室复查）：
    ① 补历史的标记不丢（此前 per_code 的字段白名单把 backfill / backfill_note 筛掉了，文档说有、文件里没有）；
    ② 整库替换示例行情要写明（几个分片、一句说明）——此前只有手动 fetch-open 的标准输出里有；
    ③「新增行数」只算落盘去重后真实多出来的行：整段重拉（补历史 / --full）记成「重拉 N 行，新增 M 行」，
    此前记的是拉到的行数（--full 重拉报「新增 4353 行」而库里一行没多）。"""
    J.add(tmp_path, _spec())
    res = types.SimpleNamespace(ok=True, output_tail="", data={
        "rows": 3000, "new_rows": 954, "errors": [], "written": ["2015.parquet", "2016.parquet"], "up_to_date": 1,
        "per_code": [{"code": "000300.SH", "rows": 3000, "new_rows": 954, "from": "2015-01-01", "range": ["2015-01-05", "2026-12-21"],
                      "backfill": True, "backfill_note": "库里最早一天晚于任务起点：这一段从头重拉，补齐缺的历史"},
                     {"code": "000905.SH", "rows": 0, "up_to_date": True, "range": ["2026-12-19", "2026-12-19"], "from": "2026-12-20"}],
        "replaced_synthetic": {"files": 5, "note": "库里原是示例行情（合成数据），已被这次拉到的真实行情整库替换"},
        "refetch": True})
    rec = J.run(tmp_path, "idx", runner=_capture([], res))
    assert (rec["status"], rec["rows"], rec["fetched"], rec["refetch"]) == ("ok", 954, 3000, True)
    kept = next(p for p in rec["per_code"] if p["code"] == "000300.SH")
    assert kept["backfill"] is True and "补齐缺的历史" in kept["backfill_note"] and kept["new_rows"] == 954
    assert kept["rows"] == 3000 and "source" not in kept, "拉到的行数照旧留着；上游走哪条路不进运行记录"
    assert rec["replaced_synthetic"] == res.data["replaced_synthetic"]
    assert rec["up_to_date"] == 1 and rec["per_code"][1]["up_to_date"] is True
    # 普通的增量运行：没有补历史、没替换示例行情，就不写这几项；--full 整段重拉由 datajobs 自己标出来
    rec = J.run(tmp_path, "idx", runner=_capture([], _ok(rows=12)))
    assert "refetch" not in rec and "replaced_synthetic" not in rec and (rec["rows"], rec["fetched"]) == (12, 12)
    refetched = _ok(rows=12, per=[{"code": "000300.SH", "rows": 12, "new_rows": 0}])
    refetched.data["new_rows"] = 0
    rec = J.run(tmp_path, "idx", full=True, runner=_capture([], refetched))
    assert rec["refetch"] is True and (rec["rows"], rec["fetched"]) == (0, 12), "--full：拉回 12 行、库里一行没多"
    # 数值栈没给 new_rows（比如期权任务）：沿用原来的口径，拿拉到的行数当新增
    rec = J.run(tmp_path, "idx", runner=_capture([], _ok(rows=7)))
    assert (rec["rows"], rec["fetched"]) == (7, 7) and "refetch" not in rec
    # 数值栈没标、但拉回来的比落盘的多（有库里已有的日子）：同样按整段重拉记，文本里才分得清
    landed = _ok(rows=5)
    landed.data["new_rows"] = 2
    rec = J.run(tmp_path, "idx", runner=_capture([], landed))
    assert (rec["rows"], rec["fetched"], rec["refetch"]) == (2, 5, True)


@pytest.mark.parametrize(("result", "status", "needle"), [
    (_ok(rows=3, errors=[{"code": "000905.SH", "error": "限流"}]), "partial", None),
    (_ok(up_to_date=2, errors=[{"code": "000905.SH", "error": "限流"}]), "partial", None),
    (_ok(errors=[{"code": "000300.SH", "error": "限流"}]), "failed", "全部失败"),
    (_bad("数值栈返回了非零"), "failed", "数值栈返回了非零"),
    (RuntimeError("boom"), "failed", "RuntimeError: boom"),
])
def test_failures_are_recorded_as_failures(tmp_path, result, status, needle):
    J.add(tmp_path, _spec())
    rec = J.run(tmp_path, "idx", runner=_capture([], result))
    assert rec["status"] == status
    if needle:
        assert needle in rec["error"]
    if status == "partial":
        assert "error" not in rec and rec["errors"][0]["code"] == "000905.SH"


def test_missing_numerical_stack_is_a_recorded_failure_not_a_crash(tmp_path):
    from quantman.lab import LabUnavailable

    J.add(tmp_path, _spec())
    rec = J.run(tmp_path, "idx", runner=_capture([], LabUnavailable("没有带 numpy / pandas 的解释器")))
    assert rec["status"] == "failed" and "没有带 numpy" in rec["error"]


def test_the_same_job_never_runs_twice_at_once(tmp_path):
    J.add(tmp_path, _spec())
    other = subprocess.Popen(["sleep", "30"])            # 一个确实活着的别的进程
    try:
        J.jobs_dir(tmp_path).joinpath("idx.lock").write_text(json.dumps({"pid": other.pid, "started": "2026-12-21T10:00:00+08:00"}),
                                                            encoding="utf-8")
        with pytest.raises(J.JobError, match="还没跑完"):
            J.run(tmp_path, "idx", runner=_capture([]))
        assert "idx" not in J._HELD, "被拒之后不能把本进程的占用标记留下"
        with pytest.raises(J.JobError, match="正在跑"):
            J.remove(tmp_path, "idx")
        assert J.list_jobs(tmp_path)[0]["running"] is True
    finally:
        other.kill()
        other.wait()
    # 进程没了：锁算过期的，先记一条 lost，再照常跑
    rec = J.run(tmp_path, "idx", runner=_capture([]))
    assert rec["status"] == "ok"
    rows = J.history(tmp_path, "idx")
    assert [r["status"] for r in rows] == ["ok", "lost"] and rows[1]["error"].startswith("上一次运行的进程不在了")
    assert J.list_jobs(tmp_path)[0]["running"] is False and J.last_attempt(tmp_path, "idx") == J._local(rec["finished"])


def test_in_process_concurrency_is_refused_too(tmp_path):
    J.add(tmp_path, _spec())
    started, release = threading.Event(), threading.Event()
    seen: list = []

    def slow(home, spec, *, full, timeout):
        seen.append(1)
        started.set()
        release.wait(10)
        return _ok()

    worker = threading.Thread(target=J.run, args=(tmp_path, "idx"), kwargs={"runner": slow})
    worker.start()
    assert started.wait(10)
    try:
        with pytest.raises(J.JobError, match="本进程里跑"):
            J.run(tmp_path, "idx", runner=_capture([]))
    finally:
        release.set()
        worker.join(10)
    assert seen == [1] and "idx" not in J._HELD


# ───────── 到期 ─────────
MON = datetime.fromisoformat("2026-12-21T10:00:00+08:00")      # 周一


@pytest.mark.parametrize(("cadence", "at", "enabled", "last", "now", "due"), [
    ("daily", "18:30", True, None, "2026-12-21T10:00:00+08:00", True),                # 从没跑过：先跑一次把数据拉起来
    ("daily", "18:30", True, "2026-12-21T18:31:00+08:00", "2026-12-21T19:00:00+08:00", False),   # 今天到点后刚跑过
    ("daily", "18:30", True, "2026-12-21T18:31:00+08:00", "2026-12-22T10:00:00+08:00", False),   # 第二天还没到点
    ("daily", "18:30", True, "2026-12-21T10:00:00+08:00", "2026-12-21T19:00:00+08:00", True),    # 今天到点之前跑的不算
    ("daily", "18:30", False, None, "2026-12-21T19:00:00+08:00", False),             # 停用的不跑
    ("manual", None, True, None, "2026-12-21T19:00:00+08:00", False),                # 手动的永不自动跑
    ("weekly", "09:00", True, "2026-12-21T08:00:00+08:00", "2026-12-21T10:00:00+08:00", True),    # 周一到点前跑的不算
    ("weekly", "09:00", True, "2026-12-21T09:30:00+08:00", "2026-12-23T10:00:00+08:00", False),   # 本周已跑
    ("weekly", "09:00", True, "2026-12-14T09:30:00+08:00", "2026-12-22T10:00:00+08:00", True),    # 上周跑的，本周到点了
])
def test_due_means_scheduled_since_the_last_attempt(cadence, at, enabled, last, now, due):
    spec = J.validate(_spec(cadence=cadence, **({"at": at} if at else {}), enabled=enabled))
    assert J.is_due(spec, J._local(last), datetime.fromisoformat(now)) is due


def test_next_scheduled_is_the_one_after_now():
    assert J.next_scheduled(J.validate(_spec(cadence="daily", at="18:30")), MON) == "2026-12-21T18:30:00+08:00"
    assert J.next_scheduled(J.validate(_spec(cadence="weekly", at="09:00")), MON.replace(hour=12)) == "2026-12-28T09:00:00+08:00"
    assert J.next_scheduled(J.validate(_spec()), MON) is None


TUE = datetime.fromisoformat("2026-12-22T02:06:00+08:00")      # 周二凌晨：净室里建到期探针的时刻


def test_due_ignores_slots_before_the_job_existed():
    """到期只看任务创建之后的应跑时刻：新建的任务到它的第一个应跑时刻才跑。此前「从没跑过」就算到期——
    周二 02:06 建的 daily 23:59、weekly 18:30，`job show` 写着下次到期在今晚 / 下周一，`run --due` 却当场把它们跑了
    （serve 同一逻辑：建好一分钟内就跑）。"""
    daily = J.validate(_spec(cadence="daily", at="23:59", created=TUE.isoformat()))
    assert J.is_due(daily, None, TUE + timedelta(hours=2)) is False
    assert J.is_due(daily, None, datetime.fromisoformat("2026-12-22T23:58:59+08:00")) is False, "还差一秒：第一个应跑时刻没到"
    assert J.is_due(daily, None, datetime.fromisoformat("2026-12-22T23:59:00+08:00")) is True, "到了今晚 23:59：它的第一个应跑时刻"
    assert J.is_due(daily, None, datetime.fromisoformat("2026-12-22T23:59:01+08:00")) is True
    # 那之后跑过一次：下一个应跑时刻之前不再到期（与原先一样）
    assert J.is_due(daily, datetime.fromisoformat("2026-12-23T00:00:00+08:00"), datetime.fromisoformat("2026-12-23T10:00:00+08:00")) is False
    weekly = J.validate(_spec(cadence="weekly", at="18:30", created=TUE.isoformat()))
    assert J.is_due(weekly, None, datetime.fromisoformat("2026-12-22T19:00:00+08:00")) is False, "周一那个应跑时刻在创建之前，不算"
    assert J.is_due(weekly, None, datetime.fromisoformat("2026-12-28T18:29:00+08:00")) is False
    assert J.is_due(weekly, None, datetime.fromisoformat("2026-12-28T18:30:00+08:00")) is True, "下周一 18:30：它的第一个应跑时刻"
    assert J.is_due(weekly, None, datetime.fromisoformat("2026-12-28T18:31:00+08:00")) is True
    # 恰好建在应跑的那一秒：那一次也不算它欠的（「较晚者」是创建时间，应跑时刻不比它晚），等下一天
    on_slot = J.validate(_spec(cadence="daily", at="23:59", created="2026-12-22T23:59:00+08:00"))
    assert J.is_due(on_slot, None, datetime.fromisoformat("2026-12-22T23:59:00+08:00")) is False
    assert J.is_due(on_slot, None, datetime.fromisoformat("2026-12-23T23:59:00+08:00")) is True
    # 创建时间晚于上次运行时以创建为准；上次运行晚于创建时（老的、跑过的任务）与原先一样
    assert J.is_due(daily, datetime.fromisoformat("2026-12-22T01:00:00+08:00"), TUE + timedelta(hours=2)) is False
    assert J.is_due(daily, datetime.fromisoformat("2026-12-22T01:00:00+08:00"), datetime.fromisoformat("2026-12-23T00:00:00+08:00")) is True
    # 没有 created 的旧任务文件：沿用原来的口径（从没跑过就算到期）
    assert J.is_due(J.validate(_spec(cadence="daily", at="23:59")), None, TUE + timedelta(hours=2)) is True


def test_run_due_leaves_freshly_created_jobs_alone_until_their_first_slot(tmp_path, monkeypatch):
    clock = {"t": TUE}
    monkeypatch.setattr(J, "_now", lambda: clock["t"].isoformat(timespec="seconds"))   # 建任务与运行记录用的是同一个钟
    J.add(tmp_path, _spec(id="fresh-daily", cadence="daily", at="23:59"))
    J.add(tmp_path, _spec(id="fresh-weekly", cadence="weekly", at="18:30"))
    clock["t"] = datetime.fromisoformat("2026-12-01T10:00:00+08:00")
    J.add(tmp_path, _spec(id="old-daily", cadence="daily", at="23:59"))      # 建了很久、从没跑过：照旧补跑
    clock["t"] = TUE + timedelta(hours=2)
    seen: list = []
    done = J.run_due(tmp_path, now=clock["t"], runner=_capture(seen))
    assert [r["id"] for r in done] == ["old-daily"] and [s["id"] for s in seen] == ["old-daily"]
    listed = {j["id"]: j for j in J.list_jobs(tmp_path, now=clock["t"])}
    assert listed["fresh-daily"]["due"] is False and listed["fresh-daily"]["next_due"] == "2026-12-22T23:59:00+08:00"
    assert listed["fresh-weekly"]["due"] is False and listed["fresh-weekly"]["next_due"] == "2026-12-28T18:30:00+08:00"
    assert J.history(tmp_path, "fresh-daily") == [] and J.history(tmp_path, "fresh-weekly") == []
    clock["t"] = datetime.fromisoformat("2026-12-23T00:00:00+08:00")        # 周二 23:59 过了
    seen.clear()
    done = J.run_due(tmp_path, now=clock["t"], runner=_capture(seen))
    assert sorted(r["id"] for r in done) == ["fresh-daily", "old-daily"], "日任务到点了；周任务还要等到下周一"
    assert J.history(tmp_path, "fresh-weekly") == []
    clock["t"] = datetime.fromisoformat("2026-12-28T18:31:00+08:00")        # 下周一
    seen.clear()
    done = J.run_due(tmp_path, now=clock["t"], runner=_capture(seen))
    assert sorted(r["id"] for r in done) == ["fresh-daily", "fresh-weekly", "old-daily"], "周任务到它的第一个应跑时刻；日任务照旧每天到点"
    assert next(r for r in done if r["id"] == "fresh-weekly")["trigger"] == "schedule"


def test_run_due_runs_exactly_the_due_ones(tmp_path, monkeypatch):
    clock = {"t": datetime.fromisoformat("2026-12-20T10:00:00+08:00")}      # 任务建在「现在」之前：到期只看创建之后的应跑时刻
    monkeypatch.setattr(J, "_now", lambda: clock["t"].isoformat(timespec="seconds"))
    J.add(tmp_path, _spec(id="due-never", cadence="daily", at="18:30"))
    J.add(tmp_path, _spec(id="due-done", cadence="daily", at="18:30"))
    J.add(tmp_path, _spec(id="off", cadence="daily", at="18:30", enabled=False))
    J.add(tmp_path, _spec(id="byhand"))
    J._append(tmp_path, "due-done", {"status": "failed", "finished": "2026-12-21T18:31:00+08:00", "rows": 0})
    J._append(tmp_path, "off", {"status": "ok", "finished": "2026-01-01T18:31:00+08:00", "rows": 1})
    seen: list = []
    clock["t"] = now = datetime.fromisoformat("2026-12-21T19:00:00+08:00")
    done = J.run_due(tmp_path, now=now, runner=_capture(seen, _bad("限流")))
    assert [r["id"] for r in done] == ["due-never"] and seen[0]["id"] == "due-never"
    assert done[0]["trigger"] == "schedule" and done[0]["status"] == "failed"
    assert [r["status"] for r in J.history(tmp_path, "due-never")] == ["failed"]
    assert J.history(tmp_path, "due-done") and J.last_attempt(tmp_path, "due-done") is not None
    assert J.run_due(tmp_path, now=now, runner=_capture(seen)) == [], "失败的那一次也算跑过：不会每分钟重试把上游打爆"


# ───────── 调度线程 ─────────
def test_scheduler_ticks_only_when_the_data_root_has_jobs(tmp_path, monkeypatch):
    ticks: list = []
    monkeypatch.setattr(J, "tick_once", lambda home, now=None: ticks.append(home) or [])
    monkeypatch.setattr(threading, "excepthook", lambda arg: None)

    class Stop(BaseException):
        pass

    def fake_sleep(seconds: float) -> None:
        ticks.append(("sleep", seconds))
        if len(ticks) >= 3:                      # 第一拍走完，第二拍刚要等就停
            raise Stop

    monkeypatch.setattr(J, "_sleep", fake_sleep)
    thread = J.start_scheduler(tmp_path, tick=7)
    thread.join(10)
    assert not thread.is_alive() and thread.daemon and thread.name == "quantman-data-jobs"
    assert ticks == [("sleep", 7), tmp_path, ("sleep", 7)], "每一拍：先等一个间隔，再查一次（传数据根）"
    assert J.tick_once(tmp_path) == [] and J.tick_once(tmp_path / "nope") == [], "没有任务目录就什么都不做"


# ───────── 命令行 ─────────
def test_cli_job_commands(tmp_path, capsys, monkeypatch):
    from quantman import cli

    home = ["--home", str(tmp_path)]
    base = ["data", "job"]
    rc = cli.main([*base, "add", "--id", "idx", "--source", "open", "--market", "cn_index", "--codes", "000300.SH，000905.SH",
                   "--start", "2015-01-01", "--cadence", "daily", "--at", "18:30", "--title", "指数日线", *home])
    out = capsys.readouterr().out
    assert rc == 0 and "已建任务" in out and "000905.SH" in out and "daily 18:30 之后" in out
    rc = cli.main([*base, "add", "--id", "idx", "--source", "open", "--market", "cn_index", "--codes", "000300.SH", "--start", "2015-01-01", *home])
    assert rc == 2 and "已经有同名任务" in capsys.readouterr().err
    with pytest.raises(SystemExit) as refused:      # argparse 直接拒绝：命令行上没有给令牌留位置
        cli.main([*base, "add", "--id", "x", "--tushare-token", "abc", "--source", "open", "--market", "cn_index",
                  "--codes", "000300.SH", "--start", "2015-01-01", *home])
    assert refused.value.code == 2 and "unrecognized arguments" in capsys.readouterr().err
    seen: list = []
    monkeypatch.setattr(J, "_lab_run", _capture(seen))
    rc = cli.main([*base, "run", "idx", "--json", *home])
    rec = json.loads(capsys.readouterr().out)
    assert rc == 0 and rec["status"] == "ok" and seen[0]["id"] == "idx"
    rc = cli.main([*base, "run", "idx", *home])
    assert rc == 0 and "idx：ok  新增 12 行" in capsys.readouterr().out
    refetched = _ok(rows=12)
    refetched.data["new_rows"] = 0
    monkeypatch.setattr(J, "_lab_run", _capture(seen, refetched))
    rc = cli.main([*base, "run", "idx", "--full", *home])
    out = capsys.readouterr().out
    assert rc == 0 and seen[-1]["full"] is True and "idx：ok  重拉 12 行，新增 0 行" in out, out
    monkeypatch.setattr(J, "_lab_run", _capture([], _bad("限流")))
    rc = cli.main([*base, "run", "idx", *home])
    assert rc == 1 and "原因：限流" in capsys.readouterr().out
    rc = cli.main([*base, "run", "--full", "--due", *home])
    assert rc == 2
    rc = cli.main([*base, "run", "--due", *home])
    assert rc == 0 and "跑了 0 个到期的任务" in capsys.readouterr().out, "刚失败过的这一轮不再自动重试"
    rc = cli.main([*base, "history", "idx", "--limit", "1", *home])
    lines = capsys.readouterr().out.strip().splitlines()
    assert rc == 0 and len(lines) == 1 and "failed" in lines[0] and "manual" in lines[0]
    rc = cli.main([*base, "disable", "idx", *home])
    assert rc == 0 and "定时已停掉" in capsys.readouterr().out
    rc = cli.main([*base, "edit", "idx", "--end", "2025-12-31", *home])
    assert rc == 0 and "2025-12-31" in capsys.readouterr().out
    rc = cli.main([*base, "show", "idx", "--json", *home])
    shown = json.loads(capsys.readouterr().out)
    assert rc == 0 and shown["job"]["enabled"] is False and len(shown["history"]) == 4
    rc = cli.main([*base, "list", "--json", *home])
    listed = json.loads(capsys.readouterr().out)
    assert rc == 0 and listed[0]["id"] == "idx" and listed[0]["last"]["status"] == "failed"
    rc = cli.main([*base, "remove", "nope", *home])
    assert rc == 2 and "没有任务" in capsys.readouterr().err
    rc = cli.main([*base, "remove", "idx", *home])
    assert rc == 0 and J.list_jobs(tmp_path) == []


def test_history_and_summary_text_say_backfill_refetch_and_replacement(tmp_path, capsys):
    """`job history` / `job show` 的文本里，补历史的代码、整段重拉、「重拉 N 行，新增 M 行」、替换了示例行情都要看得见
    ——此前历史只有「新增 4353 行」，--full 重拉与真的新增分不出来，替换示例行情整个数据根里没有一个字。"""
    from quantman import cli

    home = ["--home", str(tmp_path)]
    J._append(tmp_path, "idx", {"id": "idx", "status": "ok", "trigger": "manual", "finished": "2026-12-22T10:00:00+08:00", "seconds": 3.5,
                                "rows": 4862, "fetched": 5816, "refetch": True, "up_to_date": 0,
                                "per_code": [{"code": "000300.SH", "rows": 2908, "new_rows": 2431, "backfill": True,
                                              "backfill_note": "库里最早一天晚于任务起点：这一段从头重拉，补齐缺的历史"},
                                             {"code": "000905.SH", "rows": 2908, "new_rows": 2431, "backfill": True}],
                                "replaced_synthetic": {"files": 5, "note": "库里原是示例行情（合成数据），已被这次拉到的真实行情整库替换"}})
    J._append(tmp_path, "idx", {"id": "idx", "status": "ok", "trigger": "cli", "finished": "2026-12-22T11:00:00+08:00", "seconds": 1.0,
                                "rows": 12, "fetched": 12, "up_to_date": 2})
    J.add(tmp_path, _spec())
    rc = cli.main(["data", "job", "history", "idx", *home])
    out = capsys.readouterr().out
    assert rc == 0
    newest, older = out.splitlines()          # 新的在前
    assert "重拉 5816 行，新增 4862 行" in older and "补历史 2 个代码" in older and "示例行情" in older and "5 个分片" in older, older
    assert "新增      12 行" in newest and "重拉" not in newest and "补历史" not in newest, newest
    rc = cli.main(["data", "job", "show", "idx", *home])
    out = capsys.readouterr().out
    assert rc == 0 and "重拉 5816 行，新增 4862 行" in out and "补历史 2 个代码" in out and "5 个分片" in out, out


# ───────── 数据源库随 finhack 的环境走（配置项穿透） ─────────
def test_open_jobs_declare_their_data_source_lib_and_a_borrowed_interpreter_is_recorded(tmp_path, monkeypatch):
    """开源日线任务把「要 akshare」交给数值运行时（自己的环境没有、finhack 的环境有就借用）；借了就记进运行记录。"""
    from quantman import lab

    seen: list[dict] = []

    def fake(recipe, params, **kw):
        seen.append({"recipe": recipe, **kw})
        return types.SimpleNamespace(ok=True, output_tail="", data={"rows": 3, "errors": [], "per_code": [], "up_to_date": 0},
                                     borrowed=recipe == "open-data")

    monkeypatch.setattr(lab.runtime, "run", fake)
    J.add(tmp_path, _spec())
    J.add(tmp_path, {"id": "opt", "source": "options", "exchanges": ["SSE"], "start": "2015-02-09"})
    rec = J.run(tmp_path, "idx")
    assert seen[-1]["recipe"] == "open-data" and seen[-1]["needs"] == ("akshare",)
    assert rec["status"] == "ok" and rec["interpreter"] == "finhack", "借的是 finhack 的解释器：运行记录里写着"
    rec = J.run(tmp_path, "opt")
    assert seen[-1]["recipe"] == "options" and seen[-1]["needs"] == (), "期权是裸 HTTP，不要 tushare 包"
    assert rec["status"] == "ok" and "interpreter" not in rec, "没借就不写这一项"


# ───────── 接进服务进程 ─────────
def test_serve_starts_the_download_scheduler(tmp_path, monkeypatch):
    """serve 必须把到期检查挂起来——否则定了时的任务在只用面板的人那里永远不跑。控制面包与 uvicorn 换成桩：
    这里只看 serve 有没有在交出主循环之前把调度线程起来（传的是数据根）。"""
    import os
    import sys

    import quantman.engine as engine
    from quantman import server

    (tmp_path / "config.yaml").write_text("quantman: {}\n", encoding="utf-8")
    calls: list = []
    monkeypatch.setattr(J, "start_scheduler", lambda home: calls.append(("scheduler", Path(home))))
    monkeypatch.setattr(engine, "webui", lambda: types.SimpleNamespace(__name__="qm_fake_ui"))
    ui, api, app_mod, cfg = (types.ModuleType(n) for n in ("qm_fake_ui", "qm_fake_ui.api", "qm_fake_ui.api.app", "qm_fake_ui.config"))
    app_mod.app = object()
    cfg.CONFIG = types.SimpleNamespace(server=types.SimpleNamespace(host="127.0.0.1", port=0))
    cfg.ensure_dirs = lambda: None
    for name, mod in (("qm_fake_ui", ui), ("qm_fake_ui.api", api), ("qm_fake_ui.api.app", app_mod), ("qm_fake_ui.config", cfg)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=lambda *a, **k: calls.append(("uvicorn", k.get("host"), k.get("port")))))
    # serve 会往进程环境里写数据根相关的变量（apply_serve_env、白标开关）：这里只看调度线程有没有起来，
    # 环境一个都不许留——留着的话后面的引擎类用例会去那个临时数据根里找引擎（2026-12-21 全量因此 8 条假红）。
    monkeypatch.setattr(server, "apply_serve_env", lambda root: None)
    before = dict(os.environ)
    try:
        assert server.serve(tmp_path) == 0
    finally:
        os.environ.clear()
        os.environ.update(before)
    assert dict(os.environ).keys() == before.keys(), "serve 不许把临时数据根的变量留在进程环境里"
    assert [c[0] for c in calls] == ["scheduler", "uvicorn"], calls
    assert calls[0][1] == tmp_path and calls[1][1:] == ("127.0.0.1", 0)
