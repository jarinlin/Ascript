# Anime Republic Daily Task Script (Android AScript)

自动化运行「动漫共和国」（`com.sdmnfowa.soad.p1`）的 Android AScript 每日任务脚本，已双端实测兼容 **Redmi 24090RA29C**（Android 16，`1220×2712`）与 **MuMu 12 模拟器**（`720×1280`）。

## 自动化范围（严格限定）

默认执行可获取 **金币** 和 **SVIP 时长** 的三组每日任务：
1. **每日签到 + 签到翻倍**：点击「签到」→「立即签到」→「看视频再领 XX 金币」看 1 条广告。
2. **看视频 领SVIP 尊享**：依次完成 3 个「看视频」格子（`+360分钟` / `+360分钟` / `+720分钟`）。
3. **看广告领金币**：按标题同行精确匹配按钮，依次完成 3 条广告（每次 `+200金币`）。
4. **可选：看视频领奖励**（累计观看 60 分钟 `+60金币`）：由 `ENABLE_WATCH_REWARD_60MIN` 控制，**默认关闭**。

### 明确排除（绝不执行）
- `看广告补充投屏时长`（看广告补充视频时长）
- `看广告解锁下载`

## 可选任务：看视频领奖励（60 分钟）

- `ENABLE_WATCH_REWARD_60MIN = False`（默认不做）。需要做的设备在同目录 `local_config.py` 中设为 `True`。
- `WATCH_REWARD_TARGET_MINUTES = 60`：目标累计分钟数；`WATCH_REWARD_POLL_SEC = 60`：挂机期间检查播放状态的间隔；`WATCH_REWARD_MAX_ROUNDS = 8`：最多核验轮数。
- 执行流程：三组广告任务结束后，在任务中心读取「今日已观看 X / 60 分钟」。
  - 已满且出现「领取」时直接领取；显示「已完成 / 已领取」则结束。
  - 未满时点击该卡片「去观看」（跳到首页），进入首页 **「热播榜」第一名** 的播放页并开始播放。
  - 挂机期间定期检查：暂停则点中央播放键继续；加载失败点「重试」；播前贴片只点「跳过」；连续多次暂停则尝试切换下一集；跳出 App 自动拉回；不在播放页则重新进入热播榜第一名。单集播完后应用会自动切到下一集。
  - 按剩余分钟数加约 2 分钟缓冲挂机，然后返回任务中心核验进度；若因缓冲或切集仍未满 60 分钟，则回去补播剩余时间，循环直到 60/60 并领取成功。

## 可选：Telegram 完成通知

- `ENABLE_TG_NOTIFY = False`（默认关闭）、`TG_BOT_TOKEN = ""`、`TG_CHAT_ID = ""`、`TG_API_BASE = "https://api.telegram.org"`。
- 开启后，脚本结束时用标准库 `urllib.request` 调用 `{TG_API_BASE}/bot{TG_BOT_TOKEN}/sendMessage`，发送汇总：签到 / 签到翻倍、SVIP 进度、金币广告进度、看番 60 分钟进度、当前金币、耗时。发送失败只写日志，不影响任务。

## 本机专属配置 local_config.py

在 `config.py` 同目录放置可选的 `local_config.py`，其中的变量会覆盖 `config.py` 的默认值。例如：

```python
ENABLE_WATCH_REWARD_60MIN = True
ENABLE_TG_NOTIFY = True
TG_BOT_TOKEN = "你的机器人 token"
TG_CHAT_ID = "你的 chat id"
```

`local_config.py` 已加入 `.gitignore`，不要提交到仓库，也不要放进分享给别人的压缩包。

## 广告状态机特性
- **全量 7 家广告 SDK 静态拆包适配**：已完成 `dm.apk` 静态扫描，覆盖 ToBid/WindMill、BeiZi Fusion、GroMore 三套聚合层及快手 KWAD、倍孜 BeiZi（+ASNP）、Sigmob、穿山甲 CSJ、优量汇 GDT、百度百青藤、美数 Meishu 全部 7 家广告联盟，详见 [AD_SDKS.md](./AD_SDKS.md)。
- **原生控件 ID + OCR 双通道识别**：常规界面与支持原生控件树的广告使用 `Selector`（批量 ID 优先匹配），动态插件与视频播放中自动通过 ML Kit OCR 识别文案与按钮。
- **精准区分提前领奖弹窗与退出挽留弹窗**：识别倍孜 BeiZi「点击进入浏览5秒 提前领奖」遮罩并安全取消以恢复倒计时，同时保护快手/Sigmob/穿山甲退出挽留框不误放弃奖励。
- **通用倒计时停滞防卡死**：持续监测顶栏倒计时秒数，连续停滞 `>= 8s` 自动排查遮罩弹窗或触发互动恢复。
- **MIUI / HyperOS 权限弹窗与多级跳转拉回**：自动处理 `com.miui.securitycenter` 启动确认框，跳转美团/大众点评/浏览器等第三方 App 停留满时长后直接通过 `system.open("com.sdmnfowa.soad.p1")` 拉回主程序。
- **双端动态分辨率适配**：启动时动态读取屏幕宽高，所有坐标与容差均按比例计算。

## 文件说明
- `__init__.py`：主入口与全量广告 SDK 通用状态机
- `config.py`：任务开关、排除列表、超时与试跑上限（`MAX_ADS_PER_RUN`）、可选的 60 分钟观看任务与 TG 通知配置
- `local_config.py`：可选的本机专属覆盖配置（不入库）
- `AD_SDKS.md`：`dm.apk` 广告 SDK 全量扫描清单、控件 ID / 文案表与弹窗处理策略
- `README.md`：使用说明
