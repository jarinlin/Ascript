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
- `/www/cgi-bin/stream` 新增 `GET action=live`，转发至工作电脑 `/api/live`（读取 `live_cache.json`）；页面自动刷新只读本地缓存与 status/watchlist/notified/logs。「立即检查一次」触发 `POST /api/check-once`（超时 ≥ 100s）。
- 改前备份：`/mnt/usb/backups/stream-page-v2-20270101/`；本地副本已同步（MD5 一致，不含 Token）。

## 2027-01-02 拉取与接口响应加速

- `stream_watch.py`：`check_once()` 用线程池并发查 RPLAY 与 Twitch；Twitch GraphQL 分批并发并复用 HTTPS 连接，单批超时 8 秒，单批失败不影响其他批次。
- RPLAY 续期：拦截并丢弃 image/media/font/stylesheet，放行 Cloudflare 与页面脚本/XHR/fetch；监听到有效 `/live/livestreams` 立即结束；页面未发列表请求时，在主世界等待 `window.turnstile` 就绪后再走显式兜底。常驻轮询在 pass 剩余不足 120 秒时后台提前续期。接口路径、Bearer 鉴权、`notified_today.json` 当日去重、屏幕外窗口参数保持不变。
- `api_server.py`：`runtime_status()` 改为带锁内存缓存（TTL 10 秒，后台线程刷新）。`POST /api/check-once` 在 pass 有效时走纯 HTTP 并发检查，返回体增加 `cached_at`、在播数量和最新 `live` 缓存；`CHECK_LOCK` 仍拒绝并发重复触发。
- 实测：有效 pass 时 `--once` 由约 2176ms 降到约 1063ms；浏览器续期由约 37356ms 降到约 17043ms；Twitch 全量由约 1642ms 降到约 438ms。`GET /api/status` 由约 2089ms 降到平均 5.7ms，`GET /api/live` 平均 3.2ms，字段与原先兼容。`POST /api/check-once` 约 901ms 返回，未启动浏览器，并带回最新缓存。`py_compile` 通过。已重启计划任务 `StreamWatchAPI`。

## 2027-01-02 右上角刷新改为只读缓存

- 路由器 `/www/stream.html` 右上角刷新改为重新读取缓存接口，不再调用 `POST /api/check-once`。真正重新查询平台仍由「立即检查一次」触发。
- 页面 MD5 `875962a692b59f8aac64cde5a2e248fa`。改前备份 `/mnt/usb/backups/stream-page-refresh-20270102/stream.html`。后端接口未改。

## 2027-01-02 改为 7×24 常驻与静默守护

- 前后端主目录改为 `K:\desk\Ascript-repo\stream-watch\`，前端在 `web/stream.html`、`web/stream.cgi`。
- 去掉 20:45–23:30 窗口和 2 小时 45 分任务上限。轮询改为全天：19:00–01:00 每 300 秒，其余时段每 900 秒。当日去重按自然日日期键重置。
- Session 1 实测 headed Chrome + Turnstile 续期成功。SYSTEM / Session 0 计划任务需要提升权限，第二次 UAC 被取消，未能完成 Session 0 实测。因续期依赖有界面 Chrome 和当前用户环境，采用登录自启 + `pythonw` 守护，不用 Windows Service。
- 新增 `watchdog.py`、`service_ctl.py`、`poll_schedule.py`、`runtime_lock.py`。计划任务改为 `StreamWatchWatchdog`。旧任务 `StreamWatch`、`StreamWatchAPI` 删除。
- `/api/status` 增加 `run_mode`、`poll_interval_sec`、`poll_profile`、`watchdog_running`、`service_mode`。面板「监控时段」改为展示全天运行和当前轮询间隔。

## 2027-01-02 新增主播校验、静默续期与页面提示收敛

- 新增主播改为只填链接或 ID。后端 `GET /api/resolve` 查询 RPLAY / Twitch 真实名称，页面确认后再写入名单；查不到或填错会直接失败，不再手填显示名。
- 去掉「已刷新」「已刷新日志与本地缓存」「正在检查」「本轮检查完成」等成功提示，失败时仍保留错误提示。
- RPLAY 续期 Chrome 继续屏幕外运行，并在启动后从任务栏隐藏。实测隐藏前任务栏可见，隐藏后不再出现对应窗口。
- 修复静默守护下 `watch.log` 打印含表情标题时因 GBK 控制台编码导致 watcher 退出的问题。
- 路由器已部署 `/www/stream.html`（MD5 `5b02c6d436f827a9cf9e8d9030751ab2`）和 `/www/cgi-bin/stream`（MD5 `7c220b34124ae883e537f83f6ea66b54`）。改前备份 `/mnt/usb/backups/stream-page-add-silent-20270102/`。

## 2027-01-02 删除成功提示与在播缓存同步

- 删除主播成功后，页面中央弹出「删除成功」，约 1.6 秒后自动消失。
- `/api/live` 按当前关注名单过滤在播缓存；删除时同步从 `live_cache.json` 去掉该主播。刷新后「当前在播」不再显示已删除用户。
- 路由器已部署 `/www/stream.html`（MD5 `120568324e45967d8428a01a1fba5dcd`）。改前备份 `/mnt/usb/backups/stream-page-delete-notice-20270102/`。

## 2027-01-02 内网页面连不上：守护进程已停

- 内网页 `http://192.168.1.2/stream.html` 能打开，但 CGI 返回 502。原因是工作电脑上的 watchdog / watcher / API 在 15:24:08 退出后没有再拉起，`18082` 无监听。
- 已重新启动守护，内网 status / live 恢复。`http://192.168.1.2/stream.html` 可刷新到最新缓存。
- 计划任务增加每 5 分钟保活触发；守护异常退出时写入 `watchdog.log`。

## 2027-01-02 Twitch 批次偶发断连

- 长驻轮询间隔 15 分钟后，HTTPS keep-alive 连接已被对端关闭，复用时出现 `Remote end closed connection without response`，常见失败 1/4 批次，`twitch_ok=False`。
- 连接池超过 30 秒的空闲连接直接丢弃；请求失败最多重试 3 次；失败批次再补查。
- 修复后 18:38 首轮与间隔 15 分钟后的 18:53 轮询均为 `twitch_ok=True`，日志不再出现批次断连。

## 2027-01-02 新增小爱音箱语音播报

- 开播提醒新增独立小爱音箱渠道，Telegram 推送和 `notified_today.json` 去重逻辑保持不变。
- 音箱请求走独立后台队列，超时 5 秒；服务不可达、超时或 `503 queue_full` 只写日志，不阻塞轮询。
- 使用独立应用凭据，本地配置 `.mispeaker.json`（已加入 `.gitignore`），模板为 `.mispeaker.example.json`。
- 播报文案单独生成，控制在短口语；同一轮超过 3 位开播时合并汇总。
- `/api/status` 增加 `mispeaker.enabled` 与最近一次推送结果，不含密钥。
- 手动验证：`.venv\Scripts\python.exe stream_watch.py --test-mispeaker`，实测返回入队成功。
