# 官网 quantman.cn 的部署

官网是 `site/` 下的 VitePress 静态站点（中英首页 + 从 `docs/` 同步过来的文档区），构建产物是纯静态文件，
放在任何静态托管上都行。这里是「一台云主机 + nginx」的做法；用对象存储 + CDN（腾讯云 COS、阿里云 OSS、
GitHub Pages、Cloudflare Pages）只需要把同一个目录传上去，注意两件事：`/docs/install` 这种地址要能回落到
`/docs/install.html`（VitePress 的 cleanUrls），以及 `/.well-known/` 不要被改写。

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

## 发布

在能构建的机器上（Node 22）：

```bash
deploy/site/deploy.sh user@your-server          # 默认目录 /var/www/quantman.cn
```

脚本会构建、先传到 `.new` 目录、再原子切换；回滚就是把上一次的目录换回来（切换时旧的会留在 `.old` 直到成功）。

## 发布后核对（从外网看，不要在服务器本机 curl 自己的域名）

```bash
curl -sI https://quantman.cn/ | head -3                 # 200，content-type: text/html
curl -sI https://quantman.cn/docs/install | head -3     # 200（cleanUrls 回落）
curl -s https://quantman.cn/sitemap.xml | head -3        # 站点地图
```

## 本地预览与改内容

```bash
cd site && npm ci && npm run dev        # http://localhost:5173
```

文档区的唯一真源是仓库的 `docs/`：`site/scripts/sync-docs.py` 在每次构建前把它们同步进站点（并改写指向仓库
其他文件的相对链接）。首页（中英）在 `site/docs/index.md` 与 `site/docs/en/index.md`。徽标在
`site/docs/public/logo.svg`，品牌色沿用 dashboard 的 `--accent`（`site/docs/.vitepress/theme/custom.css`）。
