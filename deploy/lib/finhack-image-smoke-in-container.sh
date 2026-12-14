#!/bin/sh
# 在「自带 finhack 的完整镜像」里实测（由 deploy/finhack-image-smoke.sh 挂进来，以镜像的缺省用户运行）。
# 不挂宿主的 finhack 环境：finhack 只能来自镜像里的 /opt/fh。行情目录只读挂在 /mnt/market（真实回测用）。
# 数据根用容器里的临时目录（容器退出即丢，不碰数据卷）。模型用 fake provider，零 token。
# 退出码：0 = 全部通过。
set -u
FB=/opt/fh/bin/finhack
export PYTHONDONTWRITEBYTECODE=1
fail=0
ok() { echo "  ✓ $1"; }
bad() { echo "  ✗ $1"; fail=1; }

if [ ! -x "$FB" ]; then
  echo "镜像里没有 $FB——这是精简镜像（app-slim）；本实测要完整镜像（app）"
  exit 2
fi

echo "== 0 镜像里的 finhack"
if command -v finhack >/dev/null 2>&1; then
  bad "PATH 上有裸 finhack——引擎在同一个容器里，裸命令会绕开 quantman finhack 的守卫"
else
  ok "PATH 上没有裸 finhack（要用就写全路径或走 quantman finhack）"
fi
"$FB" --version
/opt/fh/bin/python -c "import finhack, sys; print('  finhack', finhack.__version__, '/ Python', sys.version.split()[0], '/ 装在', finhack.__file__)"
if touch /opt/fh/.probe 2>/dev/null; then bad "/opt/fh 对运行用户可写"; rm -f /opt/fh/.probe; else ok "/opt/fh 对运行用户只读"; fi

echo "== 1 quantman init：自建 finhack 项目 + 行情只读挂接（finhack 来自镜像）"
quantman init --home /tmp/qm --finhack-bin "$FB" --finhack-market /mnt/market > /tmp/init.out 2>&1
rc=$?
echo "  init-exit=$rc"
tail -n 10 /tmp/init.out | cut -c1-200 | sed 's/^/  /'
[ "$rc" = 0 ] && ok "init 退出码 0" || bad "init 退出码 $rc"
[ -f /tmp/qm/finhack_project/.proj ] && ok "自建项目已建（.proj）" || bad "自建项目没建成"
if [ -L /tmp/qm/finhack_project/data/market ]; then
  ok "行情挂接是符号链接 → $(readlink /tmp/qm/finhack_project/data/market)"
else
  bad "行情没有以符号链接挂接：$(ls -ld /tmp/qm/finhack_project/data/market 2>&1 | cut -c1-120)"
fi
if grep -q 'finhack_bin: "/opt/fh/bin/finhack"' /tmp/qm/config.yaml; then
  ok "config.yaml 记下 finhack.bin"
else
  bad "config.yaml 没记下 finhack.bin（$(grep -n finhack_bin /tmp/qm/config.yaml | cut -c1-120)）"
fi

echo "== 2 doctor（不带 --finhack-bin，读数据根配置）：finhack 项必须 ok"
quantman doctor --home /tmp/qm --json > /tmp/doctor.json 2>/tmp/doctor.err
python - <<'PY'
import json
probes = {p["name"]: p for p in json.load(open("/tmp/doctor.json"))}
for name in ("loadn_engine", "loadn_seams", "finhack", "finhack_server", "analysis_python"):
    p = probes.get(name) or {}
    print(f"  {name:16s} {p.get('status', '缺失'):4s} {str(p.get('detail', ''))[:170]}")
print(f"  （其余：llm={probes.get('llm', {}).get('status')} licenses={probes.get('licenses', {}).get('status')}）")
raise SystemExit(0 if probes.get("finhack", {}).get("status") == "ok" else 1)
PY
[ $? = 0 ] && ok "doctor 的 finhack 项 ok" || bad "doctor 的 finhack 项不是 ok"

echo "== 3 finhack check --target=data（命令行透传，带守卫）"
quantman finhack --home /tmp/qm -- check --target=data > /tmp/check.out 2>&1
rc=$?
echo "  check-exit=$rc"
tail -n 4 /tmp/check.out | cut -c1-200 | sed 's/^/  /'
[ "$rc" = 0 ] && ok "数据体检退出码 0" || bad "数据体检退出码 $rc"

echo "== 3b 守卫：会写共享行情目录的命令必须被拒"
quantman finhack --home /tmp/qm -- collector run --vendor=tushare > /tmp/guard.out 2>&1
rc=$?
if [ "$rc" != 0 ] && grep -q "已拒绝执行" /tmp/guard.out; then
  ok "collector 被拒（退出码 $rc）"
else
  bad "collector 没被拒（退出码 $rc）：$(head -c 200 /tmp/guard.out)"
fi

echo "== 4 真实回测（透传路径）：买入持有 600036.SH，2024-01-02 ~ 2024-02-29，日频，100 万"
mkdir -p /tmp/ws/work /tmp/ws/artifacts /tmp/ws/notes
cd /tmp/ws || exit 2
quantman finhack --home /tmp/qm -- trader run --vendor=backtest market=cn_stock start_time=2024-01-02 end_time=2024-02-29 freq=1d strategy=buyhold cash=1000000 > /tmp/backtest.out 2>&1
rc=$?
echo "  backtest-exit=$rc"
grep -E "回测结果已保存|超额收益" /tmp/backtest.out | tail -n 2 | cut -c1-220 | sed 's/^/  /'
[ "$rc" = 0 ] && ok "回测退出码 0" || { bad "回测退出码 $rc"; tail -n 12 /tmp/backtest.out | cut -c1-200 | sed 's/^/  /'; }
if [ -n "$(ls /tmp/ws/work/finhack_runs 2>/dev/null)" ]; then ok "研究工作区里留了运行记录"; else bad "没有运行记录"; fi
grep -q "回测结果已保存" /tmp/backtest.out && ok "产出了结果文件" || bad "没有产出结果文件"

echo "== 5 真实回测（研究工具路径 fh.run_cli）：同一笔，FinhackCLI 工具走的就是它"
cd /tmp/ws || exit 2
python - <<'PY'
from pathlib import Path
from quantman import finhack as fh

args = ["trader", "run", "--vendor=backtest", "market=cn_stock", "start_time=2024-01-02",
        "end_time=2024-02-29", "freq=1d", "strategy=buyhold", "cash=1000000"]
res = fh.run_cli(args, root=Path("/tmp/qm"), runs_dir=Path("/tmp/ws/work/finhack_runs"))
print(f"  退出码 {res.returncode} ｜ 耗时 {res.duration_s}s ｜ 项目 {res.cwd}")
print(f"  finhack：{res.cmd[0]} ｜ FINHACK_RULE_MODE={res.env.get('FINHACK_RULE_MODE')} ｜ 运行记录 {Path(res.record).name if res.record else '无'}")
bad = res.returncode != 0 or not res.saved_result or res.env.get("FINHACK_RULE_MODE") != "versioned" \
    or res.cmd[0] != "/opt/fh/bin/finhack"
if res.returncode != 0:
    print(res.stderr_tail[-600:])
if res.saved_result:
    # 不传 finhack 参数：走候选路径解析（引擎里的工具就是这么调的），落到镜像里的 /opt/fh
    ind = fh.read_backtest_result(res.saved_result)["indicators"]
    print("  指标：" + "  ".join(f"{k}={ind[k]:.6f}" for k in ("total_return", "annual_return", "max_drawdown") if k in ind))
    if "total_return" not in ind:
        bad = True
print("  ✗ 研究工具路径没跑通" if bad else "  ✓ 研究工具路径跑通（结果 pkl 经 finhack 自己的解释器读出指标）")
raise SystemExit(1 if bad else 0)
PY
[ $? = 0 ] && ok "研究工具路径" || bad "研究工具路径"

echo "== 6 finhack 自带 HTTP 服务 + QuantMan 只读反代（都在容器里）"
cd /tmp/qm/finhack_project || exit 2
FINHACK_CACHE_TYPE=file setsid "$FB" server run port=5000 > /tmp/finhack-server.log 2>&1 < /dev/null &
sleep 20
cd /tmp/qm || exit 2
LOADN_PROVIDER=fake QUANTMAN_FINHACK_SERVER=http://127.0.0.1:5000 setsid quantman serve --home /tmp/qm --host 127.0.0.1 --port 8793 > /tmp/serve.log 2>&1 < /dev/null &
sleep 15
python - <<'PY'
import urllib.request
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
bad = 0
for p in ("/api/qm/health", "/api/qm/finhack/vendors", "/api/qm/finhack/backtests"):
    try:
        with op.open("http://127.0.0.1:8793" + p, timeout=40) as r:
            body = r.read().decode("utf-8", "replace")
            print(f"  {p} {r.status} {len(body)} 字节 {body[:100]!r}")
            bad += r.status != 200
    except OSError as e:
        bad += 1
        print(f"  {p} ERR {e!r}"[:200])
raise SystemExit(1 if bad else 0)
PY
[ $? = 0 ] && ok "三条只读接口都是 200" || { bad "只读反代没全通"; tail -n 12 /tmp/serve.log /tmp/finhack-server.log | cut -c1-200 | sed 's/^/  /'; }
pkill -f "quantman serve" 2>/dev/null
pkill -f "server run" 2>/dev/null

echo "== 7 没挂行情目录时：init 只告警，照样建项目，不造出指向别处的链接"
quantman init --home /tmp/qm-nomarket --finhack-bin "$FB" --finhack-market /mnt/no-such-market > /tmp/init2.out 2>&1
rc=$?
echo "  init-exit=$rc"
grep -n "行情" /tmp/init2.out | cut -c1-200 | sed 's/^/  /'
[ "$rc" = 0 ] && ok "init 退出码 0" || bad "init 退出码 $rc"
[ -f /tmp/qm-nomarket/finhack_project/.proj ] && ok "没有行情也照样建了项目" || bad "没有行情就没建项目"
grep -q "行情源不存在，未挂接：/mnt/no-such-market" /tmp/init2.out && ok "告警点名了用户给的路径" || bad "告警没点名用户给的路径"
if grep -q "/data/ssd2/finhack-dev" /tmp/init2.out; then bad "告警里出现了开发机路径"; else ok "没有退回开发机路径"; fi
if [ -e /tmp/qm-nomarket/finhack_project/data/market ]; then
  bad "没挂行情却多出一个 market：$(ls -ld /tmp/qm-nomarket/finhack_project/data/market | cut -c1-140)"
else
  ok "没有行情时 data/market 不存在（没有指向当前目录或别处的链接）"
fi

echo "finhack-image-smoke（容器内）rc=$fail"
exit $fail
