# RPLAY + Twitch 开播提醒

关注主播开播后通过 Telegram 通知。监控进程和 API 以 7×24 常驻方式运行。家里的小爱音箱可作为额外语音播报渠道，失败不影响 Telegram。

## 目录
- 后端：`stream_watch.py`、`api_server.py`、`mispeaker_notify.py`、`watchlist.json`、`watchdog.py`、`service_ctl.py`
- 前端：`web/stream.html`、`web/stream.cgi`（对应路由器 `/www/stream.html`、`/www/cgi-bin/stream`）
- `web/stream.cgi` 与 `web/stream.html` 使用 LF 换行

## 运行方式
采用「当前用户登录自启 + `pythonw.exe` 静默守护」，不使用 Windows Service / Session 0。
原因：RPLAY 续期使用有界面的真实 Chrome 过 Turnstile，并依赖当前用户的 Clash / 浏览器配置。交互会话中已实测续期成功。

守护进程负责：
- 登录后自动拉起 `stream_watch.py` 与 `api_server.py`
- 子进程退出后自动重启
- 用命名互斥锁防止多开
- 全程无窗口

API 继续只监听 `127.0.0.1:18082` 和 `100.127.202.63:18082`。

## 轮询频率
- `19:00–01:00`：每 300 秒
- 其余时段：每 900 秒
- 参数在 `poll_schedule.py`

当日去重仍按自然日：`notified_today.json` 的日期不是今天时自动清空。

## 服务管理
在本目录执行：

```bat
.venv\Scripts\python.exe service_ctl.py install
.venv\Scripts\python.exe service_ctl.py start
.venv\Scripts\python.exe service_ctl.py stop
.venv\Scripts\python.exe service_ctl.py restart
.venv\Scripts\python.exe service_ctl.py status
.venv\Scripts\python.exe service_ctl.py uninstall
```

- `install-autostart.bat`：安装登录自启并立即启动
- `uninstall-autostart.bat`：停止并删除自启
- `start.bat`：启动守护
- `test.bat`：发 TG 测试并手动查一轮
- 小爱音箱测试：`.venv\Scripts\python.exe stream_watch.py --test-mispeaker`

旧计划任务 `StreamWatch`、`StreamWatchAPI` 已由 `StreamWatchWatchdog` 取代。

## 说明
- 名单在 `watchlist.json`
- 面板新增主播时粘贴直播链接或 ID，先查询平台真实名称并确认后再写入名单
- 页面「立即检查」只更新缓存，不发送 Telegram，也不触发小爱音箱；后台轮询仍按当日去重通知
- 小爱音箱配置在 `.mispeaker.json`，模板见 `.mispeaker.example.json`。未配置或 `enabled: false` 时静默跳过
- 音箱播报文案单独生成，不复用 Telegram 长文案；超过 3 位同时开播时合并成一句汇总
- 右上角刷新和「刷新日志」只重新读取缓存与日志
- RPLAY 续期仍使用有界面 Chrome，窗口移出屏幕并从任务栏隐藏
- TG、API 与小爱音箱凭据文件不要外传
- 日志：`watch.log`、`api.log`、`watchdog.log`
- 前提：电脑能访问 rplay.live / twitch.tv / api.telegram.org
