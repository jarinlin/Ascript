# -*- coding: utf-8 -*-
"""
动漫共和国 (com.sdmnfowa.soad.p1) 每日任务配置
目标：仅自动化获取「金币」与「SVIP 时长」的每日任务。
"""

APP_PKG = "com.sdmnfowa.soad.p1"
APP_NAME = "动漫共和国"
ASCRIPT_PKG = "com.aojoy.airscript"
MIUI_SEC_PKG = "com.miui.securitycenter"

# ============================================================
# 任务范围配置（严格按需求只做以下三组）
# ============================================================
ENABLE_CHECKIN = True          # 1. 每日签到 + 签到后「看视频再领」1条广告
ENABLE_SVIP_VIDEOS = True      # 2. 看视频 领SVIP 尊享（3条）
ENABLE_COIN_ADS = True         # 3. 看广告领金币（3条）

# 明确排除的任务（正式脚本绝不执行）
EXCLUDED_TASKS = (
    "看视频领奖励",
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
