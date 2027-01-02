# StreamWatch 项目进度

## 2027-01-01 开播监控 Web 面板

- 工作电脑 API 已由既有 `api_server.py` 提供，监听 `127.0.0.1:18082` 与 `100.127.202.63:18082`，计划任务 `StreamWatchAPI` 登录自启。本次未改后端接口。
- 路由器新增 `/www/stream.html`、`/www/cgi-bin/stream`，Token 仅保存在工作电脑 `.api_token` 与路由器 `/etc/n30_stream.token`（600），由 CGI 注入 `Authorization: Bearer`，页面与文档不含 Token。
- `/www/manage.html` 按方案 A 调整电脑端排版：上方 2×2 系统入口，下方 AScript / 部落冲突 / 开播监控三等分；手机端仍为单列卡片。
- 为让 `check-once` 在 uHTTPd 下跑完，`script_timeout` 调到 120 秒，`network_timeout` 调到 110 秒。
- 本地备份：`K:\desk\N30PRO\manage.html`、`K:\desk\N30PRO\stream-page\stream.html`、`K:\desk\N30PRO\stream-page\stream.cgi`。
- 路由器改前备份：`/mnt/usb/backups/stream-page-20270101/`。
- 验证：Tailscale / 局域网页面与 CGI 转发通过；`check-once` 经 CGI 约 42 秒返回成功；公网域名受 Cloudflare Access 保护，未登录请求返回跳转或 403。

## 2027-01-01 开播监控页重做（方案 A）与缓存接口对接

- 选用方案 A（三栏满屏玻璃工作台，对齐 `coc.html` 桌面控台），手机端自动切换为不裁切的单列卡片布局。
- 修复背景图路径为 `/luci-static/argon/img/glacier-bg.jpg`，与 `manage.html` / `ascript.html` 保持一致的珍珠冰蓝 Liquid Glass 风格。
- `/www/cgi-bin/stream` 新增 `GET action=live`，转发至工作电脑 `/api/live`（读取 `live_cache.json`）；页面自动刷新只读本地缓存与 status/watchlist/notified/logs，仅手动点刷新或「立即检查一次」时触发 `POST /api/check-once`（超时 ≥ 100s）。
- 改前备份：`/mnt/usb/backups/stream-page-v2-20270101/`；本地副本已同步（MD5 一致，不含 Token）。
