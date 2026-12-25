# -*- coding: utf-8 -*-
"""
动漫共和国 (com.sdmnfowa.soad.p1) 每日任务配置
目标：自动化获取「金币」与「SVIP 时长」的每日任务。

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
#    开启后每次进入首页「热播榜」第一名挂机播放，分段回任务中心核验进度，
#    未满 60 分钟会自动补播，直到 60/60 并领取奖励。
ENABLE_WATCH_REWARD_60MIN = False
WATCH_REWARD_TARGET_MINUTES = 60   # 目标累计观看分钟数
WATCH_REWARD_POLL_SEC = 60         # 挂机期间状态检查间隔（秒）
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

# 广告要求点击跳转第三方 App 时的默认停留时长（秒）
DEFAULT_JUMP_STAY_SEC = 13

# 广告倒计时结束后自动跳转第三方 App 时的停留时长（秒）
AUTO_JUMP_STAY_SEC = 3

# OCR 引擎：mlkit 速度快且中英文识别稳定；可切换为 "paddle"
OCR_ENGINE = "mlkit"

# ============================================================
# 可选：Telegram 完成通知（默认关闭）
# 任务全部结束后，把签到/翻倍、SVIP、金币广告、看番 60 分钟进度、当前金币与耗时
# 汇总发送到 TG 机器人。建议把 token 与 chat id 写在 local_config.py 中。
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
