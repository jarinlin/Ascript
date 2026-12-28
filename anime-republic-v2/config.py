# -*- coding: utf-8 -*-
"""
动漫共和国 (com.sdmnfowa.soad.p1) 每日任务配置（v2 防检测与兼容增强版）
目标：自动化获取「金币」与「SVIP 时长」的每日任务，并降低自动化特征、提升多 SDK/弹窗/误跳转兼容能力。

本机专属配置请写在同目录的 local_config.py 中（可选，不提交仓库），
它会在本文件末尾被自动加载并覆盖这里的默认值。
"""

APP_PKG = "com.sdmnfowa.soad.p1"
APP_NAME = "动漫共和国"
ASCRIPT_PKG = "com.aojoy.airscript"
MIUI_SEC_PKG = "com.miui.securitycenter"

# ============================================================
# 任务范围配置
# ============================================================
ENABLE_CHECKIN = True          # 1. 每日签到 + 签到后「看视频再领」1条广告
ENABLE_SVIP_VIDEOS = True      # 2. 看视频 领SVIP 尊享（3条）
ENABLE_COIN_ADS = True         # 3. 看广告领金币（3条）

# 4. 可选：看视频领奖励（累计观看 60 分钟 +60 金币），默认不做。
ENABLE_WATCH_REWARD_60MIN = False
WATCH_REWARD_TARGET_MINUTES = 60   # 目标累计观看分钟数
WATCH_REWARD_POLL_SEC = 60         # 挂机期间状态检查基准间隔（秒，v2 会自动抖动）
WATCH_REWARD_MAX_ROUNDS = 8        # 最多「挂机 -> 回任务中心核验」的轮数

# 明确排除的任务（正式脚本绝不执行）
EXCLUDED_TASKS = (
    "看广告补充投屏时长",
    "看广告补充视频时长",
    "看广告解锁下载",
)

# 每次运行最多观看的广告条数（0 = 不限制，跑完全部目标任务；调试时可改为 1 或 2）
MAX_ADS_PER_RUN = 0

# 单条广告最长等待时间（秒）
AD_MAX_TIMEOUT_SEC = 95

# 广告要求点击跳转第三方 App 时的默认停留时长（秒，v2 会叠加随机正偏移）
DEFAULT_JUMP_STAY_SEC = 13

# 广告倒计时结束后自动跳转第三方 App 时的停留时长（秒，v2 会叠加随机抖动）
AUTO_JUMP_STAY_SEC = 3

# OCR 引擎：mlkit 速度快且中英文识别稳定；可切换为 "paddle"
OCR_ENGINE = "mlkit"

# ============================================================
# v2 防检测 / 拟人化配置
# ============================================================
ENABLE_HUMANIZE = True

# 控件内安全点击边界留白比例（0.18 表示避开最外圈 18% 边缘，防止点偏或点到边缘像素）
CLICK_MARGIN_RATIO = 0.18

# 裸坐标点击时的随机抖动像素半径
COORD_JITTER_PX = 6

# 随机按压时长范围（毫秒，用于 action.click(x, y, dur)）
PRESS_DUR_MIN_MS = 38
PRESS_DUR_MAX_MS = 118

# 通用延时抖动比例（±25%）
DELAY_JITTER_RATIO = 0.25

# 倒计时归零/奖励达成后的自然阅读缓冲（秒），避免毫秒级秒关广告
POST_REWARD_DELAY_MIN_SEC = 0.9
POST_REWARD_DELAY_MAX_SEC = 2.6

# 连续两条广告之间的自然间隔（秒）
INTER_AD_PAUSE_MIN_SEC = 2.5
INTER_AD_PAUSE_MAX_SEC = 6.2

# 插屏广告出现后关闭前的自然停留（秒），确保 SDK 正常计次且不像机器人秒关
INTERSTITIAL_DWELL_MIN_SEC = 0.8
INTERSTITIAL_DWELL_MAX_SEC = 2.1

# 滑动拟人化参数（随机起终点偏移与滑动时长范围）
SWIPE_DUR_MIN_MS = 320
SWIPE_DUR_MAX_MS = 620
SWIPE_DRIFT_RATIO = 0.045

# 是否启用安全的任务顺序随机化（签到优先，SVIP 与金币广告顺序随机，60 分钟看番放最后）
ENABLE_TASK_ORDER_RANDOMIZE = True

# 任务中心/看番挂机期间偶发自然微浏览概率（0.0 = 关闭）
MICRO_BROWSE_PROB = 0.22
WATCH_MICRO_BROWSE_PROB = 0.20

# 重试指数退避基准参数
BACKOFF_BASE_SEC = 1.5
BACKOFF_FACTOR = 1.7
BACKOFF_MAX_SEC = 18.0

# ============================================================
# v2 兼容与恢复机制配置
# ============================================================
# 倒计时停滞恢复阈值（秒）
AD_CD_STALL_SEC = 8.0

# 无倒计时且 OCR 长时间空白或完全不变（黑屏/卡死试玩广告）的恢复阈值（秒）
AD_SCREEN_STALL_SEC = 14.0

# 误跳转至浏览器/应用商店时的短停留恢复范围（秒）
ACCIDENTAL_REDIRECT_STAY_MIN_SEC = 1.2
ACCIDENTAL_REDIRECT_STAY_MAX_SEC = 2.6

# 是否启用顶栏角落纯图标（无文字/未知 ID）关闭按钮启发式识别
ENABLE_CORNER_ICON_CLOSE = True

# ============================================================
# 可选：Telegram 完成通知（默认关闭）
# ============================================================
ENABLE_TG_NOTIFY = False
TG_BOT_TOKEN = ""
TG_CHAT_ID = ""
TG_API_BASE = "https://api.telegram.org"

# ============================================================
# 自动加载本机专属配置 local_config.py（若存在则覆盖上面的默认值）
# ============================================================
try:
    from . import local_config as _local_config
except Exception:
    try:
        import local_config as _local_config
    except Exception:
        _local_config = None

if _local_config is not None:
    for _name in dir(_local_config):
        if not _name.startswith("_"):
            globals()[_name] = getattr(_local_config, _name)
