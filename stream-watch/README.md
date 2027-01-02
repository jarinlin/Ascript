# RPLAY + Twitch 开播提醒

关注主播开播 -> Telegram @asmrst_bot 通知。无需登录 RPLAY/Twitch。

## 用法（Windows 工作电脑）
1. 整个文件夹放 K 盘任意位置（如 K:\desk\stream-watch）。
2. 双击 start.bat：首次自动建 venv、装 playwright + chromium，然后开始轮询（60 秒一轮）。
3. 确认能跑后，双击 install-autostart.bat：创建登录自启计划任务 StreamWatch（无窗口后台跑）。
4. 停用自启：uninstall-autostart.bat。手动停：任务管理器结束 pythonw，或 schtasks /End /TN StreamWatch。
5. 自测：test.bat（发 TG 测试 + 查一轮）。

## 说明
- 名单在 watchlist.json：RPLAY 46 位（creatorOid）、Twitch 37 位（login），增删改这里。
- TG token/chat_id 在 .tg_token / .tg_chat_id，别外传。
- RPLAY 接口需浏览器校验（Turnstile）：平时用缓存 pass 纯 HTTP 轮询；
  pass 约 1 小时过期，过期时脚本会自动开一个 Chromium 窗口十几秒续期，属正常，别关它。
  若续期失败本轮跳过 RPLAY（不误报），下轮重试；Twitch 不受影响。
- 去重：state.json 记录已通知场次，同一场只通知一次；首次运行会通知当前正在播的。
- 日志：watch.log。
- 前提：电脑能正常访问 rplay.live / twitch.tv / api.telegram.org（Clash 分流即可）。
