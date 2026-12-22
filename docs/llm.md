# 模型端点配置（LLM）

QuantMan 是 agent：它靠大模型来读任务、调工具、写研报。**装好之后第一件事是配模型端点**——
没配的话任何研究任务都跑不出去（`quantman doctor` 会直接判必需项失败）。

配置只有一处：`$QUANTMAN_HOME/config.yaml` 的 `engines.helmopc` 段（缺省 `~/.quantman/config.yaml`）。
命令行 `quantman research` 与 dashboard 会话读的是同一份——这是 2026-12-14 补上的缺口：此前命令行这条路
不读配置文件，只有控制面读，改了配置文件命令行研究还是打不到自己的端点。

## 一条命令搞定

前提：数据根已经建好——先跑过 `quantman init`（见[安装与排错](install.md)）。`model set` 只改数据根里已有的 `config.yaml`，
不替你建数据根：全新数据根上它退出码 2 并提示先 `init`（`init` 还要写 server 段、任务包与引擎目录，不是建一个配置文件就完事）。

```bash
quantman model presets                      # 看内置预设
quantman model set --preset deepseek --api-key-stdin
# 粘贴密钥回车（不回显、不进 shell 历史）
quantman model test                         # 真打一次：列模型 + 一条极短对话
```

三条密钥入径，按安全程度选：

| 写法 | 说明 |
|---|---|
| `--api-key-stdin` | 从标准输入读一行。`echo "$KEY" \| quantman model set …` 或交互粘贴（有提示、不回显）。读到空行或什么都没喂（比如 `KEY` 没设）报错退出（退出码 2），配置不动。**推荐** |
| `--api-key-env DEEPSEEK_API_KEY` | 从环境变量读。CI / 容器里最合适，密钥不出现在进程命令行 |
| `--api-key sk-…` | 直接给。会留在 shell 历史里，只在一次性容器里用。空白值报错退出（退出码 2），不会悄悄清掉原密钥 |

不带任何 `--api-key*` 表示保留原密钥（只改模型时就这么写）；终端可交互时会现场问一次（不回显，留空跳过）。

**改哪项就给哪项，没给的保留配置里现有的值**（`provider / base_url / model` 与密钥同一条规矩）：

```bash
quantman model set --model deepseek-reasoner            # 只换模型：地址、协议、密钥都是原来的
quantman model set --preset zhipu --api-key-stdin       # 带 --preset 才是换网关：没给的三项取预设的值
```

不带 `--preset` 时**不会**拿缺省预设去补没给的项；只有配置里一项端点都没有（全新数据根）时才按缺省预设 `zhipu` 补齐，
并在输出里写明「哪几项没给、配置里也没有：按缺省预设 zhipu 补的」。

## 预设

| 预设 | 协议 | 地址 | 默认模型 | 备注 |
|---|---|---|---|---|
| `zhipu` | openai_compat | `https://open.bigmodel.cn/api/paas/v4` | `glm-4.6` | 国内直连，**缺省预设** |
| `deepseek` | openai_compat | `https://api.deepseek.com/v1` | `deepseek-chat` | 国内直连；推理用 `deepseek-reasoner` |
| `qwen` | openai_compat | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | 兼容模式 |
| `moonshot` | openai_compat | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` | 国内直连 |
| `siliconflow` | openai_compat | `https://api.siliconflow.cn/v1` | `Qwen/Qwen2.5-7B-Instruct` | 聚合开源模型 |
| `volcengine` | openai_compat | `https://ark.cn-beijing.volces.com/api/v3` | `doubao-1-5-pro-32k-250115` | 模型名可填接入点 ID |
| `openai` | openai_compat | `https://api.openai.com/v1` | `gpt-4o-mini` | 国内需代理 |
| `openrouter` | openai_compat | `https://openrouter.ai/api/v1` | `openai/gpt-4o-mini` | 聚合网关 |
| `anthropic` | anthropic | `https://api.anthropic.com` | `claude-sonnet-4-5` | 国内需代理 |
| `ollama` | openai_compat | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` | 本机推理，先 `ollama pull` |
| `vllm` | openai_compat | `http://127.0.0.1:8000/v1` | `Qwen/Qwen2.5-7B-Instruct` | 本机/内网推理 |

预设只是把 `provider / base_url / model` 三个字段填好，**都可以用 `--provider / --base-url / --model` 覆盖**：

```bash
quantman model set --preset zhipu --model glm-4.5-air --api-key-stdin
quantman model set --provider openai_compat --base-url https://my-gw.internal/v1 --model my-model --api-key-env MY_KEY
```

## 两种协议

| provider | 打哪里 | 密钥怎么带 | 适用 |
|---|---|---|---|
| `openai_compat` | `{base_url}/chat/completions` | `Authorization: Bearer <key>` | 绝大多数网关：GLM / DeepSeek / Qwen / OpenAI / Moonshot / Ollama / vLLM |
| `anthropic` | `{base_url}/v1/messages` | `x-api-key: <key>` + `anthropic-version` | Anthropic 官方与 Anthropic 形态网关（如智谱的 `/api/anthropic`） |

`base_url` 带不带 `/v1` 都认：`openai_compat` 没带会自动补，`anthropic` 带了会自动去掉。

`provider` 只认这两个值（别名 `openai` / `openai-compatible` / `claude` 也认）：`model set --provider` 给别的值退出码 2、配置不动；
手改进 `config.yaml` 的表外值 `doctor` 判必需项失败——写了也只是把失败推迟到起研究的那一刻（引擎不认这个 provider）。

## 解析顺序

1. 环境变量 `HELMOPC_PROVIDER / HELMOPC_BASE_URL / HELMOPC_API_KEY / HELMOPC_MODEL`（容器与 CI 走这条）；
2. `config.yaml` 的 `engines.helmopc` 段（`quantman model set` 写的就是这里）；
3. 都没有时，引擎会回落到 `~/.claude/settings.json` 的 `env` 段——**`quantman model show` 会明确标出这是回落**，
   因为那是别的工具的设置，换机器、换用户就失效。开源部署不该依赖它。

引擎另外还认 `ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN / ANTHROPIC_MODEL`（与 claude CLI 共用），
QuantMan 把它们当环境层的一部分，命令行与 dashboard 行为一致。**只设了这几个变量、环境变量与 `config.yaml` 里都没写
`provider` 时，按 `anthropic` 协议解析**（打 `{base_url}/v1/messages`、带 `x-api-key`，与回落到 `~/.claude/settings.json`
那条路是同一个判断）；`model show` 的 provider 一行会标「由 ANTHROPIC_… 推断」。地址其实是 OpenAI 兼容网关的，就同时设
`HELMOPC_PROVIDER=openai_compat`——环境变量或配置里写了 provider 的一律不推断。

## dashboard 里配

侧栏「设置 → 模型端点」：选预设自动填三项，密钥框留空表示不改，保存后新起的研究立即生效
（正在跑的会话沿用旧值）。页面上「测试连接」与 `quantman model test` 打的是同一个请求。

密钥**只写不读**：接口永远只回指纹（`sk-a…mnop`：首尾各 4 位，过短的全遮成 `********`；端点池的命令行与接口是同一个指纹），
文件权限 0600。直接调接口时 `api_key` 不传表示保留原值；只有空白的值回 `400`、文件不动（页面留空不会发这个字段）。

## 常见报错

| 现象 | 原因 | 怎么办 |
|---|---|---|
| `HTTP 401 / 403` | 密钥无效、带多了前缀或空格 | 重新粘贴；注意有些网关要 `Bearer ` 前缀有的不要——QuantMan 统一加 `Bearer`，别自己再写 |
| `HTTP 404` | 地址不对 | OpenAI 兼容一般以 `/v1` 结尾；Anthropic 形态**不要**带 `/v1` |
| `连接被拒绝` | 服务没起 / 端口错 | 本地 Ollama 默认 11434、vLLM 默认 8000；容器里要用宿主地址而不是 127.0.0.1 |
| `连接超时` | 网络不通 / 需要代理 | 设 `HTTPS_PROXY`；国内访问 OpenAI、Anthropic 需要出海 |
| `连接失败：域名解析不到 <域名>` | `base_url` 的域名写错，或这台机器 / 容器的 DNS 解析不了它（内网域名常见） | 核对域名拼写；容器里确认 DNS 与网络；要走代理的设 `HTTPS_PROXY` |
| `HTTP 429` | 限流或余额不足 | 查账户额度与速率限制；长任务并发别超过 2 |
| `TLS 失败` | 证书 / 公司网关 | 设 `SSL_CERT_FILE` 或 `HTTPS_PROXY` |

## 与引擎（HelmOPC）的关系

> HelmOPC 是 loadn 的新名字（2026-12 更名）：配置节 `engines.helmopc`、环境变量 `HELMOPC_*`、命令 `helmopc` 是正式名。v0.1.0 的数据根写的是 `engines.loadn` / `LOADN_*`——上游 v1.0 之前两套都认，`quantman model set` 写一次就把配置节搬成新名（段里的 `task_timeout_s` / `pass_env` 原样保留）。过渡期 QuantMan 注入引擎的环境变量两套名字都给。

`engines.helmopc` 段是 helmopc-web 控制面的原生配置：它起引擎时会把这一段翻译成 `HELMOPC_*` 环境变量注入子进程。
QuantMan 做的两件事是：①把这一段**生成**到 `init` 的模板里并给出 `model set/test` 这样的命令行入口；
②在命令行研究这条路上**补齐同样的注入**（控制面自己不管这条路）。两边同源，不会出现「dashboard 能跑、命令行不能跑」。

## 端点池：多个端点按优先级排队，被限流的自动换

只有一个端点时，网关的「5 小时使用上限」或账户速率限制一打断，长研究就只能等人。端点池把处置收进产品：

```bash
quantman model endpoints                                   # 看全池：谁在下一次下发时用、谁在冷却
quantman model endpoint-add --name spare --preset deepseek --model deepseek-chat --priority 20 --api-key-stdin
quantman model endpoint-test --name spare                  # 只测这一个（真打一次）
quantman model endpoint-remove --name spare
```

- 配置在 `config.yaml` 的 `engines.endpoints`（按 `priority` 升序；数字小的先用）；原来的 `engines.helmopc` 是「缺省端点」
  （优先级 1000），照旧生效——不用池的人什么都不用改。容器用环境变量配端点时，它就是唯一的那个端点。
- 下发时取第一个不在冷却里的；某一轮被限流打断（判定读研究工作区的 stderr：`[1308]` 用量上限 → 冷却到报错里的重置时刻，
  `[1302]` / `HTTP 429` 速率限制 → 冷却 10 分钟），就给它记冷却、换下一个**接着同一个会话续跑**；全都在冷却时等到最早恢复
  （`task run --no-wait-endpoints` 可改成直接停下，退出码 4）。
- 冷却记录在 `var/endpoint_cooldown.json`，每次冷却追加一行到 `var/endpoint_events.jsonl`；dashboard「设置 → 端点池」能看到同样的信息并增删测。
- 池里端点的密钥只写不读：接口与命令行都只回指纹（与 `model show` 同一套：首尾各 4 位，过短的全遮）。
- `endpoint-add` 更新已有端点时，没给 `--priority` 保留原优先级（与密钥同一条规矩）；新增的才是 100。接口
  `POST /api/qm/llm/endpoints` 不传 `priority` 同理。

不做「轮换」（把不同任务分给不同供应商）：QuantMan 的瓶颈是额度与限流，不是并行度。
