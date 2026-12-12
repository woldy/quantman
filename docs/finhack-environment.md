# finhack 环境准备

QuantMan **不分发也不 import** finhack：它把 finhack 当外部程序，经命令行与 HTTP 接口调用。
`quantman doctor` 会探测 finhack 是否可用；不可用时按下文处理。

## 1. 复用已有环境（本机现状）

`/root/anaconda3/envs/finhack-dev/bin/finhack`（Python 3.13.5，`finhack 0.0.3.dev2`）。
`quantman doctor` 会自动探测这个候选路径；也可在命令行显式指定：

```bash
quantman doctor --finhack-bin /root/anaconda3/envs/finhack-dev/bin/finhack
```

## 2. 自建环境（其他机器 / 容器）

finhack 的 PyPI 版本是 2024 年的旧版，**必须从源码安装**；Python 版本须在 3.10 到 3.13 之间。

```bash
git clone https://github.com/FinHackCN/finhack.git third_party/finhack
python3.12 -m venv .venv-finhack
.venv-finhack/bin/pip install --upgrade pip
.venv-finhack/bin/pip install -e third_party/finhack            # 可选数据源：pip install -e "third_party/finhack[akshare]"
quantman doctor --finhack-bin "$PWD/.venv-finhack/bin/finhack"
```

## 3. 禁止事项

- **不要**对 `/data/ssd2/finhack-dev/finhack` 执行 `pip install -e`：会向只读源码树写入 `egg-info`。
  需要自建环境时先复制源码（见上），`third_party/` 已在 `.gitignore` 中。
- **不要**修改 `demo_project` 内的任何代码。QuantMan 的策略与回测写在 `quantman init` 创建的自建项目里。

## 4. finhack 的许可

finhack 采用 GPL-3.0 与商业双授权（见其仓库 README「项目许可」）。使用与分发前请自行确认授权条款；
QuantMan 不代为授予任何 finhack 权利。

## 5. HTTP 服务（可选）

dashboard 的量化页面与部分工具经 finhack 自带的 HTTP 接口取数。在 finhack 项目目录下启动：

```bash
finhack server run            # 默认端口 5000；`quantman doctor` 的可选项会转为 ✓
```
