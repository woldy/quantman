#!/bin/sh
# 在 QuantMan 容器里实测 finhack（由 deploy/finhack-smoke.sh 挂进来执行）。约定三个只读挂载：
#   $FINHACK_ENV      → 同路径（console 脚本的 shebang 是绝对路径，挪了就跑不起来）
#   $FINHACK_SRC      → 同路径（finhack 是 egg-link 可编辑安装，包元数据 egg-info 在源码树里）
#   行情目录          → /mnt/market
# 数据根用容器里的临时目录（/tmp/qm），容器退出即丢，不碰命名卷。
set -u
: "${FINHACK_ENV:?}" "${FINHACK_SRC:?}"
FB="$FINHACK_ENV/bin/finhack"
PY="$FINHACK_ENV/bin/python"
export PYTHONDONTWRITEBYTECODE=1

echo "== 1 只读挂载确实写不进去"
if touch "$FINHACK_SRC/.quantman-ro-probe" 2>/dev/null; then echo "源码树：可写（意外）"; else echo "源码树：只读 ✓"; fi
if touch /mnt/market/.quantman-ro-probe 2>/dev/null; then echo "行情目录：可写（意外）"; else echo "行情目录：只读 ✓"; fi
"$PY" -c "import finhack, sys; print('finhack', getattr(finhack, '__version__', '?'), '/ Python', sys.version.split()[0])" 2>&1 | tail -2

echo "== 2 quantman init（自建 finhack 项目 + 行情只读挂接）"
quantman init --home /tmp/qm --finhack-bin "$FB" --finhack-market /mnt/market 2>&1 | tail -8

echo "== 3 quantman doctor --home /tmp/qm（finhack 路径与服务地址读数据根配置）"
quantman doctor --home /tmp/qm 2>&1 | tail -12
echo "doctor-exit=$?"

echo "== 4 finhack check --target=data（不带 --finhack-bin，读配置）"
quantman finhack --home /tmp/qm -- check --target=data 2>&1 | tail -4
echo "check-exit=$?"

echo "== 5 真实回测：买入持有 600036.SH，2024-01-02 ~ 2024-02-29，日频，100 万"
mkdir -p /tmp/ws/work /tmp/ws/artifacts /tmp/ws/notes
cd /tmp/ws || exit 2
quantman finhack --home /tmp/qm -- trader run --vendor=backtest market=cn_stock start_time=2024-01-02 end_time=2024-02-29 freq=1d strategy=buyhold cash=1000000 > /tmp/backtest.out 2>&1
rc=$?
echo "backtest-exit=$rc"
grep -E "回测结果已保存|超额收益" /tmp/backtest.out | tail -2 | cut -c1-200
ls /tmp/ws/work/finhack_runs 2>/dev/null | head -3
PKL=$(find /tmp/qm/finhack_project -name "*.pkl" -newer /tmp/qm/config.yaml 2>/dev/null | head -1)
echo "结果文件：$PKL"
if [ -n "$PKL" ]; then
  python - "$PKL" <<'PY'
import sys
from quantman import finhack as fh
ind = fh.read_backtest_result(sys.argv[1])["indicators"]
keys = ("total_return", "annual_return", "excess_return", "max_drawdown", "sharpe_ratio",
        "tracking_error", "information_ratio")
print("指标：" + "  ".join(f"{k}={ind[k]:.6f}" for k in keys if k in ind))
PY
fi

echo "== 6 finhack 自带 HTTP 服务 + QuantMan 只读反代（都在容器里）"
cd /tmp/qm/finhack_project || exit 2
FINHACK_CACHE_TYPE=file setsid "$FB" server run port=5000 > /tmp/finhack-server.log 2>&1 < /dev/null &
sleep 15
cd /tmp/qm || exit 2
HELMOPC_PROVIDER=fake QUANTMAN_FINHACK_SERVER=http://127.0.0.1:5000 setsid quantman serve --home /tmp/qm --host 127.0.0.1 --port 8793 > /tmp/serve.log 2>&1 < /dev/null &
sleep 12
python - <<'PY'
import urllib.request
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
bad = 0
for p in ("/api/qm/health", "/api/qm/finhack/vendors", "/api/qm/finhack/backtests"):
    try:
        with op.open("http://127.0.0.1:8793" + p, timeout=25) as r:
            body = r.read().decode("utf-8", "replace")
            print(p, r.status, len(body), body[:120].replace("\n", " "))
            bad += r.status != 200
    except Exception as e:  # noqa: BLE001
        bad += 1
        print(p, "ERR", repr(e)[:200])
raise SystemExit(1 if bad else 0)
PY
proxy=$?
echo "proxy-exit=$proxy"
pkill -f "quantman serve" 2>/dev/null
pkill -f "server run" 2>/dev/null
echo "container-finhack-check-done rc=$rc proxy=$proxy"
[ "$rc" = 0 ] && [ "$proxy" = 0 ]
