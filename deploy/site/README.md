# 官网 quantman.cn 的部署

官网是 `site/` 下的 VitePress 静态站点（中英首页 + 从 `docs/` 同步过来的文档区），构建产物是纯静态文件，
放在任何静态托管上都行。这里是「一台云主机 + nginx」的做法；用对象存储 + CDN（腾讯云 COS、阿里云 OSS、
GitHub Pages、Cloudflare Pages）只需要把同一个目录传上去，注意两件事：

- `/docs/install` 这种地址要能回落到 `/docs/install.html`（VitePress 的 cleanUrls）。**不要回落到 `/index.html`**——
  那是单页应用的写法，在这里直接打开或刷新文档链接拿到的会是首页，搜索引擎抓到的也全是首页；都不存在时应该返回
  404 状态码和站点自带的 `404.html`。
- `/.well-known/` 不要被改写。

## 一次性准备（服务器上）

前提：**域名已备案**——中国内地主机上用 80/443 对外提供网站服务，未备案的域名会被云厂商拦截；没备案就只能选
香港或海外地域的主机 / CDN。`quantman.cn` 的 DNS 在阿里云解析：A 记录 `@` 与 `www` 都指向这台主机的公网 IP。

```bash
sudo apt update && sudo apt install -y nginx certbot python3-certbot-nginx rsync
sudo mkdir -p /var/www/quantman.cn && sudo chown "$USER" /var/www/quantman.cn     # 发布账号要能写
sudo cp deploy/site/nginx-quantman.cn.conf /etc/nginx/sites-available/quantman.cn  # Debian/Ubuntu；自行编译的 nginx 放 conf/vhost/
sudo ln -s ../sites-available/quantman.cn /etc/nginx/sites-enabled/quantman.cn
```

首次没有证书时，把配置里 443 那个 server 整段先注释掉，只留 80；DNS 生效后签证书（会自动补上 443 与跳转）：

```bash
sudo certbot --nginx -d quantman.cn -d www.quantman.cn --redirect -m you@example.com --agree-tos
sudo nginx -t && sudo systemctl reload nginx
```

`nginx-quantman.cn.conf` 里的写法（文档地址回落、404、缓存分级、压缩、安全头）在 quantman.cn 的线上环境逐项验证过；
换别的托管时照着这几条行为核对一遍即可。

## 发布

在能构建的机器上（Node 22）：

```bash
deploy/site/deploy.sh user@your-server          # 默认目录 /var/www/quantman.cn
SKIP_BUILD=1 deploy/site/deploy.sh user@your-server /path/to/dir   # 不重新构建；目标目录属主不是登录用户时再加 REMOTE_SUDO=1
```

脚本做四件事：构建 → 传到 `<目标目录>.new` → 在服务器上逐文件核对 sha256 → 当前版本换到 `<目标目录>.prev`、
新版本就位。校验不过或任何一步失败都停在切换之前。**上一版一直留在 `.prev`**，回滚就是在服务器上把两个目录换回来：

```bash
mv /path/to/dir /path/to/dir.bad && mv /path/to/dir.prev /path/to/dir
```

纯静态文件，发布不需要 reload nginx。

## 发布后核对（从外网看，不要在服务器本机 curl 自己的域名）

```bash
curl -sI https://quantman.cn/ | head -3                   # HTTP/2 200，content-type: text/html
curl -s  https://quantman.cn/docs/install | grep -c 安装  # 文档页（cleanUrls 回落），不是首页
curl -sI https://quantman.cn/no-such-page | head -1       # 404
curl -sI -H 'Accept-Encoding: gzip' https://quantman.cn/ | grep -i content-encoding   # gzip
```

再用浏览器打开首页、一篇文档和一个不存在的地址各看一眼。站点前面如果有 WAF，扫描器的请求被拦是正常的；
正常页面的请求被拦（403/406）时去 WAF 的审计日志里看命中的规则。

## quantman.cn 线上现状（维护者用）

- **拓扑**：一台中国内地的云主机，nginx 直接服务静态文件；同一台机器上还有别的站点，所以改 nginx 配置要克制——
  只动 `quantman.cn` 自己的那个文件，`nginx -t` 通过再 reload，并遵守那台机器的 reload 纪律（可用内存下限、两次
  reload 的间隔）。主机与登录方式记在内部运维记录里，不写进仓库。
- **站点目录**：`/data/www/quantman`（属主是 nginx 的运行用户），发布命令：
  `SKIP_BUILD=1 REMOTE_SUDO=1 deploy/site/deploy.sh <登录用户>@<主机> /data/www/quantman`。
- **证书**：certbot（nginx 插件）签发并自动续期，一张证书覆盖 `quantman.cn` 与 `www.quantman.cn`。
- **备案**：页脚的备案号写在 `site/docs/.vitepress/config.ts` 的 `ICP` 常量里，指向工信部的备案系统；中国内地主机上
  这个必须显示。
- **站点配置**：以服务器上的文件为准（里面带 certbot 托管的行和 WAF 片段），仓库里的 `nginx-quantman.cn.conf` 是
  去掉这些环境相关行之后的等价写法。

## 本地预览与改内容

```bash
cd site && npm ci && npm run dev        # http://localhost:5173
```

文档区的唯一真源是仓库的 `docs/`：`site/scripts/sync-docs.py` 在每次构建前把它们同步进站点（并改写指向仓库
其他文件的相对链接）。首页（中英）在 `site/docs/index.md` 与 `site/docs/en/index.md`。徽标在
`site/docs/public/logo.svg`，品牌色沿用 dashboard 的 `--accent`（`site/docs/.vitepress/theme/custom.css`）。

**构建用的 Vite 是钉过的**：`site/package.json` 的 `overrides` 把 `vite` 钉在 6.4.x（当前 6.4.6）。原因是 VitePress 1.6.4
（当前最新的稳定版）把 `vite` 写死在 `^5.4.14`，而 Vite 5.4 带着一批不再修的开发服务器漏洞，依赖更新机器人报「修不了」。
Vite 只在构建时用到，不进发布产物。**解除条件**：VitePress 2.0 出稳定版并且不再要求 Vite 5 时，删掉这个 `overrides`
并重新生成锁文件。动过站点依赖都要重新跑 `python3 deploy/site/test_site.py dist`。
