# 动漫共和国 每日任务自动化脚本 v2（防检测与兼容增强版）

> 独立开发目录：`anime-republic-v2/`（完全不影响原版 `anime-republic/` 与既有 Windows 定时任务 `AnimeRepublicDailyEmu`）。
> 适用设备：Android（兼容 `720×1280` MuMu 12 模拟器与 `1220×2712` 真机），基于 AScript 4.x 内置 Python 运行时（零第三方依赖）。

## 一、原版审计发现的自动化特征与兼容缺口

1. **固定像素正中心点击**：原版 `click_node` 与 `click_ocr` 每次都精准点击控件正中心（例如今日日志中 `(593, 867)` 与 `(556, 299)` 连续多次完全一致），缺少按压时长抖动。
2. **机械直线定速滑动**：`scroll_task_page` 每次严格沿 `x=0.5W`、固定 `400ms` 笔直滑动。
3. **固定节拍与秒关广告**：延时全部为固定常量；检测到奖励达成后立即点击关闭，缺少倒计时后自然反应缓冲与广告间冷却。
4. **固定任务执行顺序**：每次严格按「签到 → SVIP → 金币」顺序连续跑完，缺乏自然浏览行为。
5. **兼容缺口**：
   - 今日实测日志显示 Tobid 插屏关闭后任务进度已推进 `(0/3)→(3/3)`，但原版误判为「激励视频未播放」导致统计为 `+0`；
   - 未知聚合 SDK 的顶栏纯图标 `×`（无文字/未收录 ID）与左上角关闭按钮缺少启发式识别；
   - 黑屏/卡死试玩 WebView 缺少无倒计时静止帧恢复；
   - 误跳转至系统安装器、应用商店、浏览器缺少分类拦截与差异化停留恢复。

## 二、v2 核心机制

### 1. 防检测 / 拟人化（`humanize.py`）
- **安全边界随机落点**：`sample_point_in_bounds` 在控件内缩 `18%` 安全边距内采用截断高斯分布采样，避开边缘误触且绝不反复钉死正中心。
- **随机按压时长**：`human_click_point` 优先调用 `action.click(x, y, dur)`（`38–118ms` 三角分布），自动兼容仅支持 2 参数的运行环境。
- **拟人化滑动**：`build_human_swipe` 为起终点引入轻微偏移、自然横向/纵向漂移与 `320–620ms` 随机速度。
- **自然节拍与退避**：通用延时自动 `±25%` 抖动；奖励达成后等待 `0.9–2.6s` 自然阅读缓冲再关闭；插屏关闭前停留 `0.8–2.1s`；连续广告间冷却 `2.5–6.2s`；重试采用带抖动的指数退避。
- **安全任务乱序与偶发微浏览**：签到保持优先，SVIP 与金币广告顺序随机化；任务页与 60 分钟看番挂机期间偶发温和微滑动（看番仅滑播放器下方区域）。

### 2. 多场景兼容与恢复（`compat.py` + `__init__.py`）
- **多 SDK 广告兼容**：完整保留原版 7 大广告联盟 + 3 大聚合层原生 ID 表与 Tobid `skip_shade` 无障碍专属安全规则；新增顶栏右上/左上纯图标关闭按钮启发式识别（`find_corner_icon_close_candidates`）与多角落相对比例轮换兜底（`FallbackCloseTracker`）。
- **插屏计次识别**：关闭插屏返回任务中心后核对进度快照，若任务计数实际推进则正确计入完成。
- **分类误跳转恢复**：`classify_external_pkg` 区分系统安装器（立刻取消下载/安装并拉回）、误跳应用商店/浏览器（短停留 `1.2–2.6s` 安全返回）、主动跳转广告（`要求秒数 + 随机正偏移`）。
- **双模式卡死恢复**：`StallDetector` 同时监控倒计时冻结（`>=8s`）与黑屏/试玩静止画面（`>=14s`），依次执行安全轻触、纯图标关闭或返回键脱离。
- **通用弹窗兼容**：扩展拦截版本更新、青少年模式、应用内下载/安装确认弹窗（绝不误点安装）与网络异常重试提示。
- **结构化观测日志**：输出到 `/storage/emulated/0/airscript/model/anime_republic_v2/run.log`，并在汇总中附带点击、滑动、跳转恢复、卡死恢复、弹窗、图标关闭与插屏计次指标。

## 三、主要配置项（`config.py` / 本机 `local_config.py`）

- `ENABLE_HUMANIZE = True`：总开关。
- `CLICK_MARGIN_RATIO = 0.18`、`PRESS_DUR_MIN_MS / MAX_MS = 38 / 118`。
- `POST_REWARD_DELAY_MIN_SEC / MAX_SEC = 0.9 / 2.6`、`INTER_AD_PAUSE_MIN_SEC / MAX_SEC = 2.5 / 6.2`。
- `ENABLE_TASK_ORDER_RANDOMIZE = True`、`MICRO_BROWSE_PROB = 0.22`。
- `AD_CD_STALL_SEC = 8.0`、`AD_SCREEN_STALL_SEC = 14.0`、`ENABLE_CORNER_ICON_CLOSE = True`。

## 四、MuMu 12 模拟器部署与运行

```powershell
# 推送 v2 到模拟器独立目录 /storage/emulated/0/airscript/model/anime_republic_v2/ 并立即运行
powershell -ExecutionPolicy Bypass -File .\run_daily_emu_v2.ps1

# 仅推送文件不运行
powershell -ExecutionPolicy Bypass -File .\run_daily_emu_v2.ps1 -PushOnly

# 本地单元测试（Mock AScript API）
python -m unittest discover -s tests -v
```
