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

## 2027-01-02 拉取与接口响应加速

- `stream_watch.py`：`check_once()` 用线程池并发查 RPLAY 与 Twitch；Twitch GraphQL 分批并发并复用 HTTPS 连接，单批超时 8 秒，单批失败不影响其他批次。
- RPLAY 续期：拦截并丢弃 image/media/font/stylesheet，放行 Cloudflare 与页面脚本/XHR/fetch；监听到有效 `/live/livestreams` 立即结束；页面未发列表请求时，在主世界等待 `window.turnstile` 就绪后再走显式兜底。常驻轮询在 pass 剩余不足 120 秒时后台提前续期。接口路径、Bearer 鉴权、20:45–23:30 窗口、`notified_today.json` 当日去重、屏幕外窗口参数保持不变。
- `api_server.py`：`runtime_status()` 改为带锁内存缓存（TTL 10 秒，后台线程刷新）。`POST /api/check-once` 在 pass 有效时走纯 HTTP 并发检查，返回体增加 `cached_at`、在播数量和最新 `live` 缓存；`CHECK_LOCK` 仍拒绝并发重复触发。
- 实测：有效 pass 时 `--once` 由约 2176ms 降到约 1063ms；浏览器续期由约 37356ms 降到约 17043ms；Twitch 全量由约 1642ms 降到约 438ms。`GET /api/status` 由约 2089ms 降到平均 5.7ms，`GET /api/live` 平均 3.2ms，字段与原先兼容。`POST /api/check-once` 约 901ms 返回，未启动浏览器，并带回最新缓存。`py_compile` 通过。已重启计划任务 `StreamWatchAPI`。
