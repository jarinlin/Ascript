# -*- coding: utf-8 -*-
"""
多 SDK 广告兼容、误跳转分类恢复、纯图标关闭按钮识别与通用弹窗/卡死检测引擎。
纯 Python 标准库实现，不直接依赖 AScript 运行时，便于本地单元测试。
"""

import re


# 外部跳转包名分类表
INSTALLER_PKGS = (
    "com.android.packageinstaller",
    "com.google.android.packageinstaller",
    "com.miui.packageinstaller",
    "com.oplus.appdetail",
    "com.coloros.appdetail",
    "com.huawei.appmarket.installer",
)

APP_STORE_PKGS = (
    "com.android.vending",
    "com.xiaomi.market",
    "com.huawei.appmarket",
    "com.heytap.market",
    "com.oppo.market",
    "com.bbk.appstore",
    "com.tencent.android.qqdownloader",
    "com.baidu.appsearch",
    "com.qihoo.appstore",
    "com.wandoujia.phoenix2",
    "com.coolapk.market",
    "com.netease.mumu.store",
    "com.mumu.store",
    "com.android.market",
)

BROWSER_PKGS = (
    "com.android.browser",
    "com.android.chrome",
    "org.chromium.webview_shell",
    "com.UCMobile",
    "com.quark.browser",
    "com.tencent.mtt",
    "com.baidu.searchbox",
    "com.microsoft.emmx",
    "org.mozilla.firefox",
    "com.heytap.browser",
    "com.miui.browser",
    "com.huawei.browser",
    "com.vivo.browser",
    "mark.via",
)

# 通用弹窗兼容正则
UPDATE_POPUP_CONTEXT_RE = re.compile(
    r"发现新版本|版本更新|新版本上线|立即更新|升级版本|检查更新|软件更新"
)
UPDATE_POPUP_DISMISS_RE = re.compile(
    r"^(暂不更新|以后再说|下次再说|暂不升级|忽略此版本|暂不|取消|关闭|残忍拒绝)$"
)

TEEN_MODE_CONTEXT_RE = re.compile(r"青少年模式|未成年人保护|开启青少年模式")
TEEN_MODE_DISMISS_RE = re.compile(r"^(我知道了|知道了|暂不开启|以后再说|关闭|取消)$")

NETWORK_RETRY_CONTEXT_RE = re.compile(
    r"网络异常|网络连接失败|网络不给力|加载失败|请求失败|暂无网络|服务器开小差"
)
NETWORK_RETRY_ACTION_RE = re.compile(r"^(点击重试|重试|重新加载|刷新重试|刷新)$")

DOWNLOAD_CONFIRM_CONTEXT_RE = re.compile(
    r"是否下载|确认下载|开始下载|即将下载|应用下载|安全下载|允许安装|未知来源|安装包"
)
DOWNLOAD_CONFIRM_CANCEL_RE = re.compile(
    r"^(取消|暂不下载|暂不安装|拒绝|不允许|放弃|关闭|以后再说)$"
)
# 广告播放页内的下载/安装确认：只认明确的取消类文字。「关闭」在广告页通常是广告自身的关闭按钮，
# 奖励未达成时点它会弹出挽留/直接退出广告，因此广告页内不把「关闭」当作取消按钮。
DOWNLOAD_CONFIRM_CANCEL_IN_AD_RE = re.compile(
    r"^(取消|暂不下载|暂不安装|拒绝|不允许|放弃|以后再说)$"
)

# 试玩/互动广告可安全轻触以解除卡死的提示词（绝不点下载/安装）
PLAYABLE_NUDGE_RE = re.compile(r"点击继续|继续试玩|继续观看|点击开始|跳过试玩|跳过互动")

# 角落纯图标关闭按钮允许的控件类名关键词
_ICON_CLASS_HINTS = ("imageview", "imagebutton", "view", "framelayout", "relativelayout", "linearlayout")

# 明确不能当作纯图标关闭按钮误点的 ID 关键词（如诱导遮罩、音量/静音、反馈、Logo）
_ICON_FORBIDDEN_ID_HINTS = (
    "shade",
    "mute",
    "sound",
    "voice",
    "volume",
    "feedback",
    "dislike",
    "logo",
    "download",
    "install",
    "cta",
    "detail",
)


def classify_external_pkg(pkg, app_pkg, ascript_pkg, miui_sec_pkg):
    """
    将前台包名分类，供广告状态机采取针对性恢复策略：
      - "self": 动漫共和国自身
      - "ascript": AScript 自身
      - "miui_perm": MIUI 权限弹窗
      - "installer": 系统安装器（绝不安装，立刻取消并返回）
      - "app_store": 应用商店（非主动跳转时快速安全返回）
      - "browser": 浏览器（非主动跳转时短停留返回）
      - "third_party": 其他第三方 App（按主动/被动跳转策略停留后返回）
      - "unknown": 空包名
    """
    p = str(pkg or "").strip()
    if not p:
        return "unknown"
    if p == app_pkg:
        return "self"
    if p == ascript_pkg:
        return "ascript"
    if p == miui_sec_pkg:
        return "miui_perm"
    pl = p.lower()
    if p in INSTALLER_PKGS or "packageinstaller" in pl or "appinstaller" in pl:
        return "installer"
    if p in APP_STORE_PKGS or "appstore" in pl or "appmarket" in pl or ".market" in pl:
        return "app_store"
    if p in BROWSER_PKGS or "browser" in pl or "chrome" in pl or "webview" in pl:
        return "browser"
    return "third_party"


def extract_bounds(node):
    """从 AScript Node 提取 (left, top, right, bottom)，失败返回 None"""
    if node is None:
        return None
    for attr in ("rect", "bounds"):
        r = getattr(node, attr, None)
        if r is None:
            continue
        if all(hasattr(r, k) for k in ("left", "top", "right", "bottom")):
            l, t, ri, b = int(r.left), int(r.top), int(r.right), int(r.bottom)
            if ri > l and b > t:
                return (l, t, ri, b)
        if isinstance(r, (list, tuple)) and len(r) == 4:
            l, t, ri, b = int(r[0]), int(r[1]), int(r[2]), int(r[3])
            if ri > l and b > t:
                return (l, t, ri, b)
    return None


def find_corner_icon_close_candidates(nodes, screen_w, screen_h, top_bar_ratio=0.16):
    """
    多 SDK 纯图标关闭按钮启发式识别（当原生 ID 表与 OCR 均未命中时）：
    扫描屏幕顶栏右上角与左上角的小型、无长文本的图标控件（例如未知聚合 SDK 的纯 × ImageView）。
    返回按优先级排序的 [(node, bounds, corner_tag), ...]，右上优先于左上。
    """
    if not nodes or screen_w <= 0 or screen_h <= 0:
        return []

    top_max_y = int(screen_h * top_bar_ratio)
    max_icon_w = max(48, int(screen_w * 0.16))
    max_icon_h = max(48, int(screen_h * 0.085))
    min_icon_sz = 16

    right_zone_min_x = int(screen_w * 0.74)
    left_zone_max_x = int(screen_w * 0.26)

    candidates = []
    for n in nodes:
        b = extract_bounds(n)
        if b is None:
            continue
        l, t, r, bo = b
        w, h = r - l, bo - t
        if w < min_icon_sz or h < min_icon_sz or w > max_icon_w or h > max_icon_h:
            continue
        cx = (l + r) / 2.0
        cy = (t + bo) / 2.0
        if cy > top_max_y or cy < screen_h * 0.012:
            continue

        # 排除明显长文本或倒计时文本
        txt = str(getattr(n, "text", "") or "").strip()
        desc = str(getattr(n, "desc", "") or getattr(n, "contentDescription", "") or "").strip()
        if len(txt) > 3 or re.search(r"\d+\s*[sS秒]", txt):
            continue

        # 排除诱导遮罩、静音、反馈、下载按钮
        rid = str(getattr(n, "id", "") or "").lower()
        if any(bad in rid for bad in _ICON_FORBIDDEN_ID_HINTS):
            continue

        cls = str(getattr(n, "type", "") or getattr(n, "className", "") or "").lower()
        clickable = bool(getattr(n, "clickable", False))
        desc_close = bool(re.search(r"关闭|跳过|close|skip|dismiss|^[xX×✕✖]$", desc, re.I))
        id_close = bool(re.search(r"close|skip|cancel|dismiss|back", rid))
        if not (clickable or desc_close or id_close or any(h in cls for h in _ICON_CLASS_HINTS)):
            continue

        # 宽高比接近正方形或小横条
        aspect = max(w, h) / float(min(w, h))
        if aspect > 2.8 and not (desc_close or id_close):
            continue

        if cx >= right_zone_min_x:
            corner = "top_right"
            # 右上角越靠右、越具关闭语义优先级越高
            score = 100 + (30 if id_close else 0) + (25 if desc_close else 0) + (15 if clickable else 0)
            score += int((cx / float(screen_w)) * 10)
        elif cx <= left_zone_max_x:
            corner = "top_left"
            score = 70 + (30 if id_close else 0) + (25 if desc_close else 0) + (15 if clickable else 0)
            score += int((1.0 - cx / float(screen_w)) * 10)
        else:
            continue

        candidates.append((score, n, b, corner))

    candidates.sort(key=lambda x: x[0], reverse=True)
    return [(n, b, corner) for _, n, b, corner in candidates]


class FallbackCloseTracker:
    """
    安全的多角落兜底关闭坐标轮换器（全部基于相对比例，兼容不同分辨率）：
    依次尝试右上角内侧、右上角顶栏跳过区、左上角宿主/SDK 关闭区、右上角更外侧，
    避免反复点击同一个无效死像素。
    """

    DEFAULT_ZONES = (
        ("top_right_inner", 0.918, 0.092),
        ("top_right_bar", 0.885, 0.068),
        ("top_left_bar", 0.088, 0.068),
        ("top_right_edge", 0.935, 0.055),
    )

    def __init__(self, zones=None):
        self._zones = tuple(zones) if zones else self.DEFAULT_ZONES
        self._idx = 0

    def next_zone(self, screen_w, screen_h):
        name, rx_ratio, ry_ratio = self._zones[self._idx % len(self._zones)]
        self._idx += 1
        return name, int(screen_w * rx_ratio), int(screen_h * ry_ratio)

    def reset(self):
        self._idx = 0


class StallDetector:
    """
    广告异常停滞检测器：
      1. 倒计时冻结（cur_cd 连续 >= cd_stall_sec 未变化）
      2. 黑屏 / 卡死试玩广告（无倒计时且 OCR 文本指纹连续 >= screen_stall_sec 为空或完全不变）
    """

    def __init__(self, cd_stall_sec=8.0, screen_stall_sec=14.0):
        self.cd_stall_sec = float(cd_stall_sec)
        self.screen_stall_sec = float(screen_stall_sec)
        self.last_cd = None
        self.last_cd_ts = None
        self.last_fp = None
        self.last_fp_ts = None

    def reset(self, now_ts):
        self.last_cd = None
        self.last_cd_ts = now_ts
        self.last_fp = None
        self.last_fp_ts = now_ts

    def update(self, now_ts, cur_cd, ocr_items):
        """
        更新当前帧状态并返回 (stall_kind, stalled_sec)：
          - stall_kind: None | "countdown_frozen" | "black_screen" | "static_screen"
        """
        if self.last_cd_ts is None:
            self.last_cd_ts = now_ts
        if self.last_fp_ts is None:
            self.last_fp_ts = now_ts

        # 1. 倒计时停滞检测
        if cur_cd is not None:
            if cur_cd != self.last_cd:
                self.last_cd = cur_cd
                self.last_cd_ts = now_ts
            else:
                dt = now_ts - self.last_cd_ts
                if dt >= self.cd_stall_sec:
                    self.last_cd_ts = now_ts
                    return "countdown_frozen", dt
            # 有正常倒计时时不报黑屏/静止卡死
            self.last_fp = None
            self.last_fp_ts = now_ts
            return None, 0.0

        self.last_cd = None
        self.last_cd_ts = now_ts

        # 2. 无倒计时：检测黑屏或试玩/WebView 画面长期静止
        texts = []
        for x in (ocr_items or []):
            if isinstance(x, dict):
                t = str(x.get("text", "") or "").strip()
            else:
                t = str(getattr(x, "text", "") or "").strip()
            if t:
                texts.append(t)
        fp = "|".join(texts[:12])
        if fp != self.last_fp:
            self.last_fp = fp
            self.last_fp_ts = now_ts
            return None, 0.0

        dt_fp = now_ts - self.last_fp_ts
        if dt_fp >= self.screen_stall_sec:
            self.last_fp_ts = now_ts
            kind = "black_screen" if not fp else "static_screen"
            return kind, dt_fp
        return None, 0.0
