# -*- coding: utf-8 -*-
"""
汽水音乐 iOS 自动化脚本 — 自动看广告获取免费听歌权限
====================================================
功能：
  1. 启动汽水音乐 App
  2. 全局弹窗清理（会员续费 / 看视频领时长 等）
  3. 监测右上角"免"字按钮，点击进入广告
  4. 等待广告倒计时结束
  5. 领取奖励
  6. 获得30天畅听或达到明确上限后，关闭汽水音乐并结束脚本

技术栈：
  - OCR 文字识别（优先）：ascript.ios.screen.Ocr
  - 图像识别（兜底）  ：ascript.ios.screen.FindImages
  - 动作执行          ：ascript.ios.action
  - 应用管理          ：ascript.ios.system
"""

import re
import time
import traceback
import unicodedata

# ============== 基础模块导入 ==============
from ascript.ios import action, system  # type: ignore
from ascript.ios.system import R, app_start, screen_size, notify  # type: ignore
from ascript.ios.screen import Ocr, FindImages  # type: ignore
from ascript.ios import node # type: ignore
from ascript.ios.node import Selector # type: ignore


# ============== 全局配置 ==============

# 汽水音乐 App 名称 / Bundle ID（二选一，bundle_id 优先且更稳定）
APP_NAME = "汽水音乐"
APP_BUNDLE_ID = "com.soda.music"

# 主循环控制
MAX_IDLE_ROUNDS = 10        # 连续多少轮没领到奖励后结束脚本
COMPLETION_CHECK_INTERVAL = 2.0  # 轮询完成状态的间隔（秒）；每次点击前必定复查

# OCR 默认引擎（iOS 推荐 vision 或 paddle）
OCR_ENGINE = "vision"       # "vision"(iOS16+原生) / "paddle" / "mlkit"

# 区域配置（基于屏幕百分比，适配不同分辨率）
# 右上角"免"字按钮区域：屏幕右上 1/4
REGION_TOP_RIGHT = None     # 运行时根据屏幕尺寸动态计算
# 全屏区域
REGION_FULL = None
# 直播间关闭按钮模板图是否存在（启动时检查一次）
HAS_LIVE_ROOM_TEMPLATE = False


# ============== 工具函数 ==============

def log(msg: str):
    """统一日志打印"""
    ts = time.strftime("%H:%M:%S", time.localtime())
    print(f"[{ts}] {msg}")


class _TaskCompleted(BaseException):
    """控制流信号：穿过各阶段的异常处理，统一结束任务。不要当作普通错误吞掉。"""
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


_success_count = 0
_pending_reward = False
_completed_exit = False
_last_completion_check = 0.0
_last_completion_error = 0.0

_AWARD = r"(?:恭喜(?:已)?获得|成功获得|已获得|获得)"
_REWARD_30 = r"30天(?:免费)?畅听(?:时长|权益|权限)?"
_LIMIT_TEXT = (
    r"(?:(?:今日|今天|当日)?(?:的)?(?:免费)?(?:畅听|听歌)(?:时长|时间|权益|额度)?"
    r"(?:已|已经)(?:达到|到达|达)(?:到)?(?:上限|最大值|30天(?:上限)?))"
    r"|(?:(?:今日|今天|当日)(?:的)?(?:观看|看)?广告(?:奖励|次数|领取次数)?"
    r"(?:已|已经)(?:达到|达)上限)"
    r"|(?:(?:今日|今天|当日)(?:的)?(?:免费)?(?:畅听|听歌)(?:时长|时间|额度)"
    r"(?:已|已经)?(?:用完|耗尽|领完))"
)


def _normalize_ocr(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or ""))).strip("!！。~…")


def _possible_prefix(text):
    """判断文字是否可能是完成提示被 OCR 拆开后的前半部分。"""
    phrases = [
        "恭喜获得30天免费畅听时长", "恭喜已获得30天畅听", "成功获得30天畅听",
        "已获得30天畅听", "获得30天免费畅听",
    ]
    # 奖励文字中间可省略「免费」，分别列出。
    for prefix in ("恭喜获得", "恭喜已获得", "成功获得", "已获得", "获得"):
        for free in ("", "免费"):
            for suffix in ("", "时长", "权益", "权限"):
                phrases.append(prefix + "30天" + free + "畅听" + suffix)
    if any(phrase.startswith(text) and phrase != text for phrase in phrases):
        return True
    return bool(re.match(r"(?:今日|今天|当日|免费畅听|免费听歌|畅听|听歌)", text)) and len(text) < 24


def match_completion(results, w, h):
    """从同一次 OCR 中识别已完成状态；普通奖励、宣传文案和右上角「30天」不算完成。"""
    items = []
    for r in results or []:
        if not isinstance(r, dict):
            continue
        text = _normalize_ocr(r.get("text", ""))
        try:
            x = float(r.get("center_x", 0) or 0)
            y = float(r.get("center_y", 0) or 0)
            confidence = float(r.get("confidence", 1) or 0)
        except (TypeError, ValueError):
            continue
        # 忽略顶部通知区域及低置信度文字
        if not text or confidence < 0.5 or y < h * 0.15 or y > h or x < 0 or x > w:
            continue
        items.append({"text": text, "x": x, "y": y})
    items.sort(key=lambda it: (it["y"], it["x"]))

    def follows(a, b):
        dy = b["y"] - a["y"]
        if abs(dy) <= h * 0.018:
            return b["x"] > a["x"] and b["x"] - a["x"] <= w * 0.70
        return 0 < dy <= h * 0.16 and abs(b["x"] - a["x"]) <= w * 0.60

    def is_promotional_context(first, last):
        for it in items:
            if it is first or it is last:
                continue
            dy = first["y"] - it["y"]
            if 0 < dy <= h * 0.075 and abs(first["x"] - it["x"]) <= w * 0.40:
                if re.search(r"(?:再看|再观看|观看广告即可|看广告即可|即可|最高可|最多可|有机会|开通.*可)", it["text"]):
                    return True
        return False

    # 只组合连续、相邻的 OCR 文字。先把同一水平行的碎片按从左到右合并，
    # 再与正下方相邻行组合，避免无关页面导致组合数量爆炸。
    lines = []
    for it in items:
        if lines and abs(it["y"] - lines[-1][0]["y"]) <= h * 0.018:
            lines[-1].append(it)
        else:
            lines.append([it])
    for line in lines:
        line.sort(key=lambda it: it["x"])

    row_groups = []
    for line in lines:
        groups = []
        for start in range(len(line)):
            for length in range(1, min(4, len(line) - start) + 1):
                chain = line[start:start + length]
                if all(follows(x, y) for x, y in zip(chain, chain[1:])):
                    groups.append(chain)
        row_groups.append(groups)

    candidates = []
    for i, groups in enumerate(row_groups):
        for group in groups:
            candidates.append(group)
            # 合并后续最多两行；仅在当前内容可能是完成提示的开头时继续。
            stack = [(i, group)]
            while stack:
                row, chain = stack.pop()
                if row + 1 >= len(row_groups) or row - i >= 2 or len(chain) >= 4:
                    continue
                text = "".join(it["text"] for it in chain)
                if not _possible_prefix(text):
                    continue
                for nxt in row_groups[row + 1]:
                    if len(chain) + len(nxt) <= 4 and follows(chain[-1], nxt[0]):
                        combined = chain + nxt
                        candidates.append(combined)
                        stack.append((row + 1, combined))

    for chain in candidates:
        texts = [it["text"] for it in chain]
        combined = "".join(texts)
        if re.fullmatch(_AWARD + _REWARD_30, combined):
            if not is_promotional_context(chain[0], chain[-1]):
                return "30天畅听: " + " / ".join(texts)
        if re.fullmatch(
            "(?:" + _LIMIT_TEXT + r")(?:[,，;；]?(?:请)?(?:明天|明日)(?:再来|再试|继续)(?:吧)?)?",
            combined,
        ):
            return "已达领取上限: " + combined

    # 兜底：未识别到「恭喜获得」时，必须同时看到30天奖励、权益截止时间和弹窗底部特征。
    for reward in items:
        if not re.fullmatch(_REWARD_30, reward["text"]):
            continue
        expiry = any(
            re.match(r"^权益截止\d{4}年", it["text"])
            and 0 < it["y"] - reward["y"] <= h * 0.14
            for it in items
        )
        footer = any(
            (it["text"] == "提醒我每天来" or re.fullmatch(r"\d+(?:\.\d+)?元开会员", it["text"]))
            and 0 < it["y"] - reward["y"] <= h * 0.25
            for it in items
        )
        if expiry and footer and not is_promotional_context(reward, reward):
            # 上方若有明确的其他奖励/宣传说明，不使用兜底判断
            above = [
                it["text"] for it in items
                if 0 < reward["y"] - it["y"] <= h * 0.14
                and abs(reward["x"] - it["x"]) <= w * 0.40
            ]
            if any(re.search(r"获得|开通会员|可领|看广告|观看广告", t) for t in above):
                continue
            return "30天畅听: " + reward["text"] + " / 权益截止"
    return None


def check_completion(force=False):
    """检测完成后立即跳出当前阶段，统一关闭 App 并结束脚本。"""
    global _last_completion_check, _last_completion_error
    now = time.time()
    if not force and _last_completion_check and now - _last_completion_check < COMPLETION_CHECK_INTERVAL:
        return
    w, h = screen_size() or (1170, 2532)
    rect = [0, int(h * 0.15), w, h]
    reason = None
    try:
        try:
            results = Ocr.paddleocr(rect=rect)
        except Exception as e:
            log(f"  [完成检测] paddleocr 异常，改用 vision: {e}")
            results = Ocr.vision(rect=rect)
        if not results:
            results = Ocr.vision(rect=rect)
        reason = match_completion(results if isinstance(results, list) else [], w, h)
    except Exception as e:
        if time.time() - _last_completion_error > 10:
            log(f"  [完成检测] 识别失败，稍后重试: {e}")
            _last_completion_error = time.time()
    finally:
        _last_completion_check = time.time()
    if reason:
        raise _TaskCompleted(reason)


def close_qishui_app() -> bool:
    """按 Bundle ID 终止汽水音乐；无法终止时尝试返回桌面。"""
    bundle_id = APP_BUNDLE_ID or "com.soda.music"
    for attempt in range(1, 3):
        try:
            stopped = system.app_stop(bundle_id=bundle_id)
            time.sleep(0.8)
            current = None
            try:
                current = system.app_current()
            except Exception:
                pass
            foreground = getattr(current, "bundle_id", None)
            if stopped and foreground != bundle_id:
                log(f"  已退出汽水音乐 ({bundle_id})")
                return True
            log(f"  退出汽水音乐未确认成功（第 {attempt}/2 次），前台应用: {foreground}")
        except Exception as e:
            log(f"  退出汽水音乐异常（第 {attempt}/2 次）: {e}")
    try:
        current = system.app_current()
        if getattr(current, "bundle_id", None) == bundle_id:
            action.home()
            log("  汽水音乐仍在前台，已返回手机桌面")
    except Exception as e:
        log(f"  返回桌面失败: {e}")
    return False


def safe_click(x: int, y: int, desc: str = "", verify=None):
    """
    安全点击：带日志 + 异常捕获 + 点击前遮挡检查（2026-12-24）
    verify: 可选复查函数 verify(x, y)->bool，确认目标仍在原位
    说明：如果后续切换 HID 通道，只需修改此函数内部实现
    """
    global _last_completion_check
    try:
        check_completion(force=True)
        if not _guard_busy and not ensure_clickable(x, y, desc, verify):
            return False
        log(f"点击 [{desc}] -> ({x}, {y})")
        action.click(x, y)
        time.sleep(0.8)  # 点击后等待界面响应
        _last_completion_check = 0.0
        return True
    except Exception as e:
        log(f"点击失败 [{desc}]: {e}")
        return False


# ============== 顶部通知横幅 / 遮挡防护（2026-12-24 新增） ==============
# 背景：点击屏幕上方按钮（右上角「免」字、领取成功、直播间关闭、开屏跳过等）时，
#       如果此刻有别的 App 消息通知横幅从顶部弹出，点击会落到横幅上，误打开别的消息。
# 做法：
#   1) 点击前截图，比较点击位置附近颜色 与 屏幕上部左右边缘参考颜色；
#      同时 OCR 顶部区域，目标文字必须仍在原位置。任一不满足 → 视为被遮挡，不点。
#   2) 被遮挡时等待横幅自动收起（最多 OCCLUSION_WAIT 秒），期间若有可安全关闭的弹窗则先关掉；
#      超时仍被遮挡 → 放弃本次点击（返回 False），由上层重新定位再试。
#   3) 对没有文字可比对的图标按钮，记录点击前一刻的参考颜色，点击后若画面已切到别的页面
#      会在后续流程中体现；文字按钮点击前的复查本身就能避免点到横幅。

OCCLUSION_WAIT = 10          # 被遮挡时最长等待秒数
TOP_GUARD_RATIO = 0.22       # 点击点 y 小于屏幕高度的这个比例时，启用顶部遮挡检查
_GUARD_TOP_TEXTS = ("免", "领取成功", "跳过", "完成", "关闭", "×", "✕", "✖", "更多直播", "30天")
_guard_busy = False


def _guard_wh():
    w, h = screen_size() or (1170, 2532)
    return w, h


def _capture_rgb():
    try:
        from ascript.ios import screen as _screen
        img = _screen.capture()
        if img is None:
            return None
        return img.convert("RGB")
    except Exception as e:
        log(f"  [遮挡检查] 截图失败: {e}")
        return None


def _avg_color(img, cx, cy, r=6):
    w, h = img.size
    rs = gs = bs = n = 0
    for x in range(max(0, int(cx) - r), min(w, int(cx) + r + 1), 2):
        for y in range(max(0, int(cy) - r), min(h, int(cy) + r + 1), 2):
            p = img.getpixel((x, y))
            rs += p[0]; gs += p[1]; bs += p[2]; n += 1
    if n == 0:
        return (0, 0, 0)
    return (rs / n, gs / n, bs / n)


def _cdist(a, b):
    return sum((a[i] - b[i]) ** 2 for i in range(3)) ** 0.5


def banner_over_point(x, y, img=None):
    """
    截图判断点击点 (x,y) 是否被顶部通知横幅盖住。
    原理：iOS 通知横幅是从顶部下来的圆角卡片，几乎横跨整个屏幕宽度，
          卡片内部颜色比较均匀，且与卡片外（左右边缘 / 下方）背景不同。
    判定：点击点周围颜色 与 横幅内部参考点（屏幕宽 50%、与点击点同一高度）接近，
          且该参考点 与 屏幕左右边缘（x≈1.5% / 98.5%，横幅外侧）颜色明显不同，
          同时点击点颜色也与左右边缘明显不同 → 认为点击点在横幅上。
    返回 True=被横幅遮挡。截图失败时返回 False（不阻塞原流程）。
    """
    if img is None:
        img = _capture_rgb()
    if img is None:
        return False
    try:
        w, h = img.size
        # 截图尺寸与点击坐标尺寸不一致时按比例换算
        sw, sh = _guard_wh()
        sx = w / float(sw) if sw else 1.0
        sy = h / float(sh) if sh else 1.0
        px, py = x * sx, y * sy
        c_click = _avg_color(img, px, py)
        c_mid = _avg_color(img, w * 0.50, py)
        c_left = _avg_color(img, w * 0.012, py)
        c_right = _avg_color(img, w * 0.988, py)
        # 左右边缘也可能一个被遮一个没被遮，取与中间差异较小的那个作为"外部背景"
        d_mid_out = min(_cdist(c_mid, c_left), _cdist(c_mid, c_right))
        d_click_mid = _cdist(c_click, c_mid)
        d_click_out = min(_cdist(c_click, c_left), _cdist(c_click, c_right))
        covered = d_mid_out > 28 and d_click_mid < 22 and d_click_out > 28
        if not covered:
            # 辅助：通知横幅右上角通常有 "现在"/"分钟前" 时间字样
            try:
                sw2, sh2 = _guard_wh()
                if paddle_find_first(r"现在|分钟前|小时前", [int(sw2 * 0.70), int(sh2 * 0.035), sw2, int(sh2 * 0.14)]):
                    covered = True
                    log("  [遮挡检查] 顶部检测到通知横幅时间字样（现在/分钟前）")
            except Exception:
                pass
        if covered:
            log(f"  [遮挡检查] ({int(x)},{int(y)}) 疑似被顶部横幅遮挡 "
                f"click={tuple(int(v) for v in c_click)} mid={tuple(int(v) for v in c_mid)} "
                f"edgeL={tuple(int(v) for v in c_left)} edgeR={tuple(int(v) for v in c_right)}")
        return covered
    except Exception as e:
        log(f"  [遮挡检查] 图像分析异常: {e}")
        return False


def _target_text_present(pattern, x, y, tol_ratio=0.06):
    """
    OCR 复查：目标文字仍在点击点附近（允许少量偏移）。
    注意：实测点击点附近的小区域 OCR 可能漏掉小字（如「免」只识别出旁边的「1天」），
    所以依次尝试：点击点附近区域 → 与入口检测相同的右上角区域 → 整个顶部横条。
    """
    w, h = _guard_wh()
    tol = max(w, h) * tol_ratio
    rects = [
        [int(max(0, x - w * 0.25)), int(max(0, y - h * 0.05)),
         int(min(w, x + w * 0.25)), int(min(h, y + h * 0.05))],
        [int(w * 0.65), int(h * 0.04), int(w * 0.92), int(h * 0.12)],
        [0, 0, w, int(h * 0.18)],
    ]
    try:
        for rect in rects:
            results = Ocr.paddleocr(rect=rect, pattern=pattern)
            if results and isinstance(results, list):
                for it in results:
                    cx = it.get("center_x", 0)
                    cy = it.get("center_y", 0)
                    if cx > 0 and abs(cx - x) <= tol and abs(cy - y) <= tol:
                        return True
                    rx, ry = cx + rect[0], cy + rect[1]
                    if cx > 0 and abs(rx - x) <= tol and abs(ry - y) <= tol:
                        return True
    except Exception as e:
        log(f"  [遮挡检查] OCR 复查异常: {e}")
        return False  # 无法确认目标时不点击
    return False


def _target_image_present(template_name, rect, x, y, confidence=0.75):
    """找图复查：模板仍在点击点附近。"""
    try:
        res = FindImages.find(R.img(template_name), rect=rect, confidence=confidence)
        if not res:
            return False
        cx = res.get("center_x", 0)
        cy = res.get("center_y", 0)
        w, h = _guard_wh()
        tol = max(w, h) * 0.05
        return abs(cx - x) <= tol and abs(cy - y) <= tol
    except Exception as e:
        log(f"  [遮挡检查] 找图复查异常: {e}")
        return False


def ensure_clickable(x, y, desc="", verify=None, wait=OCCLUSION_WAIT) -> bool:
    """
    点击前遮挡检查。verify 是可选的复查函数 verify(x, y)->bool（目标文字/图标是否仍在原位）。
    被遮挡时等待其消失；期间尝试关闭可安全关闭的弹窗。返回 True=可以点击。
    """
    global _guard_busy
    w, h = _guard_wh()
    top_click = y < h * TOP_GUARD_RATIO
    if not top_click and verify is None:
        return True
    deadline = time.time() + wait
    logged = False
    while True:
        blocked = False
        reason = ""
        if top_click and banner_over_point(x, y):
            blocked = True
            reason = "顶部横幅"
        if not blocked and verify is not None and not verify(x, y):
            blocked = True
            reason = "目标已不在原位置(可能被遮挡)"
        if not blocked:
            if logged:
                log(f"  [遮挡检查] [{desc}] 遮挡已消失，继续点击")
                check_completion(force=True)
            return True
        if not logged:
            log(f"  ⏸ [{desc}] 点击前检查：{reason}，暂不点击，等待消失...")
            logged = True
        if time.time() >= deadline:
            log(f"  ⛔ [{desc}] 等待 {wait}s 后仍被遮挡，放弃本次点击")
            return False
        # 若是可安全关闭的弹窗（恭喜获得 / 续费会员），先关掉
        if not _guard_busy:
            _guard_busy = True
            try:
                close_membership_popup()
            except Exception:
                pass
            finally:
                _guard_busy = False
        time.sleep(1.0)


def init_regions():
    """根据屏幕尺寸初始化搜索区域，并检查资源文件"""
    global REGION_TOP_RIGHT, REGION_FULL, HAS_LIVE_ROOM_TEMPLATE
    w, h = screen_size() or (1080, 1920)
    log(f"屏幕尺寸: {w} x {h}")
    # 右上角区域：x 从 60%~100%，y 从 0%~20%
    REGION_TOP_RIGHT = [int(w * 0.6), 0, w, int(h * 0.2)]
    REGION_FULL = [0, 0, w, h]
    # 检查直播间关闭按钮模板图是否存在
    import os as _os
    template_path = R.img("img_zhibojian-close01.png")
    HAS_LIVE_ROOM_TEMPLATE = _os.path.exists(template_path)
    log(f"直播间关闭按钮模板图: {'✅ 存在 ' + template_path if HAS_LIVE_ROOM_TEMPLATE else '❌ 不存在（将使用 OCR 兜底方案）'}")


# ============== 阶段一：启动 App ==============

def launch_app() -> bool:
    """启动汽水音乐 App（发指令后立即返回，不阻塞，让 skip_splash_ad 能立刻跟上）"""
    log("=" * 50)
    log("阶段一：启动汽水音乐 App")
    try:
        if APP_BUNDLE_ID:
            ok = app_start(bundle_id=APP_BUNDLE_ID)
        else:
            ok = app_start(name=APP_NAME)
        if ok:
            log("App 启动指令已发送，立即开始监控开屏跳过...")
            return True
        else:
            log("App 启动失败，尝试找图点击桌面图标...")
            return try_click_app_icon()
    except Exception as e:
        log(f"启动 App 异常: {e}")
        return try_click_app_icon()


def try_click_app_icon() -> bool:
    """兜底：通过找图点击桌面汽水音乐图标"""
    icon_path = R.img("qishuiyinyue.png")
    log(f"尝试找图点击桌面图标: {icon_path}")
    try:
        for attempt in range(3):
            pos = FindImages.find(icon_path, confidence=0.8)
            if pos:
                return safe_click(pos["center_x"], pos["center_y"], "汽水音乐图标")
            log(f"  第 {attempt+1} 次未找到图标，重试...")
            time.sleep(1)
        log("未找到汽水音乐图标，请检查图片或屏幕内容。")
        return False
    except Exception as e:
        log(f"找图点击图标异常: {e}")
        return False


# ============== 阶段二：全局弹窗清理 ==============

# 弹窗关键词黑名单（出现即尝试关闭）
POPUP_KEYWORDS = [
    "续费会员", "会员享专属", "开通会员", "立即开通",
    "看视频领取", "领取更多时长", "看视频得",
   
]

# 弹窗关闭按钮关键词
CLOSE_KEYWORDS = [
    "关闭", "叉", "×", "✕", "✖",
    "取消", "以后再说", "稍后", "暂不", "跳过",
]

# ============== 阶段一 B：开屏广告跳过 ==============

# 开屏「跳过」按钮常见文案（带倒计时的 3 秒跳过 / 跳过广告 / 跳过 Xs 等）
SPLASH_SKIP_KEYWORDS = [
    "跳过广告", "跳过", "跳过广告 ",
]


def skip_splash_ad(timeout=5) -> bool:
    """
    启动 App 后立即检测并跳过开屏广告（paddleocr 精准识别版）
    使用 Ocr.paddleocr 在右上角小区域精准识别「跳过」文字，识别率高 (~98%)。
    rect 按屏幕比例动态计算：x:80%~97%, y:6%~10%。
    """
    log("阶段一B：检测并跳过开屏广告（paddleocr 精准识别中...）")
    from ascript.ios.system import screen_size as _ss  # type: ignore
    w, h = _ss() or (1080, 1920)
    # 右上角跳过按钮区域（经实测在 x:80%~97%, y:6%~10% 范围）
    rect_skip = [int(w * 0.80), int(h * 0.06), int(w * 0.97), int(h * 0.10)]

    deadline = time.time() + timeout
    scan_count = 0

    while time.time() < deadline:
        check_completion()
        scan_count += 1
        try:
            # 核心：paddleocr 精准匹配「跳过」文字
            results = Ocr.paddleocr(rect=rect_skip, pattern=r"跳过")
            if results and isinstance(results, list) and len(results) > 0:
                for item in results:
                    cx = item.get("center_x", 0)
                    cy = item.get("center_y", 0)
                    if cx > 0 and cy > 0:
                        text = item.get("text", "")
                        if not re.fullmatch(r"(?:\d+[sS秒]?)?跳过(?:广告)?(?:\d+[sS秒]?)?", _normalize_ocr(text).strip("|>›»<×")):
                            continue
                        conf = item.get("confidence", 0)
                        log(f"  [扫描#{scan_count} paddleocr 命中] '{text}' 置信度={conf:.2f} ({cx},{cy})")
                        if safe_click(cx, cy, "'跳过'(开屏)",
                                      verify=lambda vx, vy: _target_text_present(r"跳过", vx, vy)):
                            time.sleep(0.2)
                            return True
                        continue
        except Exception as e:
            log(f"  扫描#{scan_count} paddleocr 异常: {e}")

        time.sleep(0.1)
    log(f"  扫描结束（共 {scan_count} 次），未检测到开屏跳过按钮")
    return False


def ocr_find_text(keywords, rect=None, mode=None, timeout=0):
    """
    在屏幕上查找匹配关键词列表的文字
    返回第一个匹配的 OCR 结果: {text, confidence, x, y, center_x, center_y} 或 None
    """
    engine = mode or OCR_ENGINE
    start = time.time()
    while True:
        try:
            # 使用 Ocr.find：逐个关键词尝试
            for kw in keywords:
                result = Ocr.find(kw, rect=rect, mode=engine)
                if result:
                    log(f"  OCR 命中关键词: '{kw}' -> 实际文本: '{result.get('text', '')}' "
                        f"位置: ({result.get('center_x', 0)}, {result.get('center_y', 0)})")
                    return result
        except Exception as e:
            log(f"  OCR 识别异常: {e}")
        # 超时判断
        if timeout <= 0 or (time.time() - start) >= timeout:
            return None
        time.sleep(0.8)


def ocr_find_mid_first(keywords, mode=None):
    """
    【弹窗优先查找】先在屏幕中间区域（高度 20%~85%，弹窗集中区）搜索关键词，
    找不到再全屏搜。返回第一个命中的 OCR 结果或 None。

    为什么要这样做：
      - 弹窗按钮（领取奖励 / 继续观看 / 坚持退出）都在屏幕中间
      - 顶部状态栏有「领取成功×」等小字，和弹窗按钮同字会导致 OCR 先命中错按钮
    """
    from ascript.ios.system import screen_size as _ss  # type: ignore
    w, h = _ss() or (1080, 1920)
    mid_rect = [0, int(h * 0.2), w, int(h * 0.85)]
    engine = mode or OCR_ENGINE
    try:
        for kw in keywords:
            r = Ocr.find(kw, rect=mid_rect, mode=engine)
            if r:
                log(f"  [中间区命中] '{kw}' -> '{r.get('text','')}' 位置({r.get('center_x',0)},{r.get('center_y',0)})")
                return r
        for kw in keywords:
            r = Ocr.find(kw, rect=REGION_FULL, mode=engine)
            if r:
                log(f"  [全屏命中] '{kw}' -> '{r.get('text','')}' 位置({r.get('center_x',0)},{r.get('center_y',0)})")
                return r
    except Exception as e:
        log(f"  OCR 中间优先查找异常: {e}")
    return None


def paddle_find_first(pattern, rect, log_label=""):
    """
    用 Ocr.paddleocr 在指定小区域精准识别关键词，返回第一个有效命中结果 dict 或 None。
    比 vision 引擎的 Ocr.find 更快、识别率更高（用户推荐方案）。
    pattern 是正则；rect = [x1, y1, x2, y2]。
    """
    try:
        results = Ocr.paddleocr(rect=rect, pattern=pattern)
        if results and isinstance(results, list):
            for item in results:
                cx = item.get("center_x", 0)
                cy = item.get("center_y", 0)
                if cx > 0 and cy > 0:
                    if log_label:
                        log(f"  [{log_label}] '{pattern}' -> '{item.get('text','')}' "
                            f"置信度={item.get('confidence',0):.2f} ({cx},{cy})")
                    return item
    except Exception as e:
        log(f"  paddle_find '{pattern}' 异常: {e}")
    return None


# 【弹窗内优先点击的按钮】出现这些按钮时，不要打叉关闭，而是优先点击它们
#   - 领取奖励 / 领取成功 是用户明确要求点的
#   - 注意："继续观看"不在这里！它有"中间区(恢复广告)"和"底部(下载诱导)"两种，
#           必须由 check_and_click_continue_watching 在中间区单独识别，避免误点底部下载按钮
PRIORITY_CLICK_KEYWORDS = ["领取奖励", "领取成功", "立即领取", "确认领取"]


def close_membership_popup() -> bool:
    """
    检测并关闭"续费会员"弹窗（开屏进入播放界面后唯一需要处理的弹窗）。
    判定特征：底部出现"元开通"文字（如"12元开通"、"连续包月9元开通"）。
    处理：点击弹窗外部遮罩区域（屏幕中上方）关闭弹窗。
          不用右滑——右滑会触发 iOS 边缘返回手势把 App 切到后台。
    返回：是否检测到并执行了关闭。
    """
    from ascript.ios.system import screen_size as _ss  # type: ignore
    w, h = _ss() or (1080, 1920)
    check_completion()
    # 用户实测 [56,2435,1223,2676] @ 1284x2778
    # 约为 x:4.4%~95.3%, y:87.7%~96.3%，按屏幕比例动态计算
    bottom_rect = [int(w * 0.044), int(h * 0.877), int(w * 0.953), int(h * 0.963)]
    try:
        results = Ocr.paddleocr(rect=bottom_rect, pattern=r"元开通")
        if results and isinstance(results, list) and len(results) > 0:
            item = results[0]
            log(f"  [续费会员弹窗] 检测到底部 '{item.get('text','')}'，点击弹窗外部关闭")
            # 点击弹窗上方遮罩区域（y:30% 处，弹窗在 y:87% 以下）
            clicked = safe_click(int(w * 0.5), int(h * 0.30), "续费会员弹窗外部遮罩")
            time.sleep(1.2)
            return clicked
    except Exception as e:
        log(f"  续费会员弹窗检测异常: {e}")
    # 2026-12-24 新增：启动后可能弹出「恭喜获得 30天畅听」底部弹窗（含"8元开会员"/"提醒我每天来"），
    # 会挡住右上角「免」字的点击。只点弹窗右上角的 × 关闭，绝不点"开会员"。
    if close_congrats_popup():
        return True
    return close_member_sheet()

def close_congrats_popup() -> bool:
    """
    检测并关闭「恭喜获得 X天畅听」底部弹窗（2026-12-24 新增）。
    判定特征：屏幕下半部分出现 "恭喜获得" 或 "提醒我每天来"。
    处理：优先用模板图 img_popup_close_sheet.png 匹配弹窗右上角的 × 圆钮并点击；
          模板不存在或没匹配到时，按屏幕比例点击 × 的实测位置（x≈89.2%, y≈61.9%）。
    绝不点击 "X元开会员" / "提醒我每天来"。
    """
    from ascript.ios.system import screen_size as _ss  # type: ignore
    import os as _os
    w, h = _ss() or (1080, 1920)
    check_completion(force=True)
    lower_rect = [0, int(h * 0.45), w, h]
    hit = paddle_find_first(r"提醒我每天来", lower_rect)
    if not hit:
        # 「恭喜获得 X天畅听」需同时看到 "天畅听"，避免误关「恭喜获得 VIP听歌时长 / 免费畅听」入口弹窗
        c = paddle_find_first(r"恭喜获得", lower_rect)
        if c and paddle_find_first(r"天畅听", lower_rect) and not paddle_find_first(r"免费畅听", lower_rect):
            hit = c
    if not hit:
        return False
    log(f"  [恭喜获得弹窗] 检测到 '{hit.get('text','')}'，准备点弹窗右上角 × 关闭")
    # × 所在区域：弹窗右上角（实测圆心 1043,1568 @1170x2532）
    rect_x = [int(w * 0.80), int(h * 0.55), w, int(h * 0.68)]
    try:
        tpl = R.img("img_popup_close_sheet.png")
        if _os.path.exists(tpl):
            res = FindImages.find(tpl, rect=rect_x, confidence=0.75)
            if res:
                cx = res.get("center_x", 0)
                cy = res.get("center_y", 0)
                if cx > 0 and cy > 0:
                    log(f"  [恭喜获得弹窗] 模板匹配到 × (置信度={res.get('confidence',0):.2f})")
                    clicked = safe_click(cx, cy, "恭喜获得弹窗 × (模板)")
                    time.sleep(1.2)
                    return clicked
            log("  [恭喜获得弹窗] 模板未匹配到 ×，改用比例坐标")
    except Exception as e:
        log(f"  [恭喜获得弹窗] 模板匹配异常: {e}，改用比例坐标")
    clicked = safe_click(int(w * 0.892), int(h * 0.619), "恭喜获得弹窗 × (比例坐标)")
    time.sleep(1.2)
    return clicked


def close_member_sheet() -> bool:
    """
    检测并关闭「开通会员畅听千万曲库」会员购买底部弹窗（2026-12-24 新增，新账号冷启动后出现）。
    判定特征：屏幕中下部出现 "开通会员畅听" 或 "免费听歌"。
    处理：只点弹窗右上角 × 关闭（模板 img_popup_close_member.png，失败则按比例坐标 x≈89.5%, y≈33.5%）。
    绝不点 "立即开通" / "立即领"。
    """
    from ascript.ios.system import screen_size as _ss  # type: ignore
    import os as _os
    w, h = _ss() or (1080, 1920)
    hit = paddle_find_first(r"开通会员畅听|免费听歌", [0, int(h * 0.25), w, h])
    if not hit:
        return False
    log(f"  [会员购买弹窗] 检测到 '{hit.get('text','')}'，点弹窗右上角 × 关闭（不点开通）")
    rect_x = [int(w * 0.80), int(h * 0.28), w, int(h * 0.39)]
    try:
        tpl = R.img("img_popup_close_member.png")
        if _os.path.exists(tpl):
            res = FindImages.find(tpl, rect=rect_x, confidence=0.75)
            if res:
                cx = res.get("center_x", 0)
                cy = res.get("center_y", 0)
                if cx > 0 and cy > 0:
                    log(f"  [会员购买弹窗] 模板匹配到 × (置信度={res.get('confidence',0):.2f})")
                    clicked = safe_click(cx, cy, "会员购买弹窗 × (模板)")
                    time.sleep(1.2)
                    return clicked
            log("  [会员购买弹窗] 模板未匹配到 ×，改用比例坐标")
    except Exception as e:
        log(f"  [会员购买弹窗] 模板匹配异常: {e}，改用比例坐标")
    clicked = safe_click(int(w * 0.895), int(h * 0.335), "会员购买弹窗 × (比例坐标)")
    time.sleep(1.2)
    return clicked


# 兼容旧调用名
check_and_back_from_membership_page = close_membership_popup


def check_and_close_thirdparty_download() -> bool:
    """
    检测是否跳转到了第三方应用下载页面（广告倒计时结束、出现"领取成功"后可能触发）。
    判定特征：左上角出现"完成"按钮（App Store 下载页 / 广告落地页的关闭入口）。
    处理：直接点击"完成"关闭该页面，回到汽水音乐。
    返回：是否检测到第三方下载页（True=已点击"完成"尝试关闭）。
    """
    from ascript.ios.system import screen_size as _ss  # type: ignore
    w, h = _ss() or (1080, 1920)
    # 左上角"完成"按钮区域（用户实测 [29,211,237,315] @ 1284x2778，
    # 约为 x:2%~18%, y:7.5%~11.3%，按屏幕比例动态计算）
    rect_done = [int(w * 0.02), int(h * 0.075), int(w * 0.19), int(h * 0.115)]
    try:
        results = Ocr.paddleocr(rect=rect_done, pattern=r"完成")
        if results and isinstance(results, list) and len(results) > 0:
            item = results[0]
            cx = item.get("center_x", 0)
            cy = item.get("center_y", 0)
            if cx > 0 and cy > 0:
                log(f"  [第三方下载页] 检测到左上角 '完成'，点击关闭 ({cx},{cy})")
                safe_click(cx, cy, "'完成'按钮",
                           verify=lambda vx, vy: _target_text_present(r"完成", vx, vy))
                time.sleep(1.0)
                return True
    except Exception as e:
        log(f"  第三方下载页检测异常: {e}")
    return False


def dismiss_popups(max_rounds=3) -> int:
    """
    弹窗清理（精简版）：只处理"续费会员"弹窗（底部"元开通"）。
    其他弹窗目前未发现，不做任何处理（不查 POPUP_KEYWORDS、不找关闭按钮、不点屏幕中心）。
    返回：已处理的弹窗数量
    """
    log("阶段二：弹窗清理（仅处理续费会员弹窗）")
    handled = 0
    for _ in range(max_rounds):
        if close_membership_popup():
            handled += 1
            time.sleep(1.0)
            continue
        break
    if handled == 0:
        log("  未检测到续费会员弹窗，无需清理。")
    log(f"弹窗清理结束，共处理 {handled} 个")
    return handled


# ============== 阶段三：监测"免"字按钮并进入广告 ==============


def light_background_cleanup() -> bool:
    """
    轻量级背景清理：只检测续费会员弹窗（底部"元开通"）→ 右滑关闭。
    其他弹窗不处理。paddleocr 小区域识别 ~0.6s，不阻塞主识别节奏。
    """
    return close_membership_popup()


def _detect_membership_popup(rect_pay) -> bool:
    """内部辅助：检测底部是否有'元开通'续费会员弹窗。返回 True=有弹窗。"""
    try:
        results = Ocr.paddleocr(rect=rect_pay, pattern=r"元开通")
        return bool(results and isinstance(results, list) and len(results) > 0)
    except Exception:
        return False


def wait_for_mian_button(timeout=60, allow_mian=True) -> bool:
    """
    监测进广告入口。按 allow_mian 决定是否搜索右上角"免"字：
      - allow_mian=True  (第1轮/开屏后场景) ：
          1) 先搜"立即解锁"/"立即领取"弹窗按钮 → 点击
          2) 再搜右上角"免"字 → 点击。
             点击策略：检测到有"元开通"续费会员弹窗 → 最多重试 2 次（点击+验证）；
                      没有续费会员弹窗 → 直接点 1 次就返回（不再验证/重试）。
          3) 都没有 → 每 8s 清理一次续费会员弹窗。
      - allow_mian=False (第2轮及以后/进入广告后回到播放界面)：
          只搜 1) 和 3)，**不搜"免"字**（免字只在开屏后出现，后续轮次根本没有）。

    timeout: 最长等待秒数（0 表示只检查一次不等待）
    返回: 是否成功点击进入广告
    """
    if allow_mian:
        log("阶段三：监测进广告入口（优先'立即解锁/领取'弹窗，其次'免'字）")
    else:
        log("阶段三：监测进广告入口（仅'立即解锁/领取'弹窗，不再找'免'字）")
    from ascript.ios.system import screen_size as _ss  # type: ignore
    w, h = _ss() or (1080, 1920)
    rect_mian = [int(w * 0.65), int(h * 0.04), int(w * 0.92), int(h * 0.12)]
    rect_unlock = [int(w * 0.029), int(h * 0.52), int(w * 0.981), int(h * 0.982)]
    rect_pay = [int(w * 0.044), int(h * 0.877), int(w * 0.953), int(h * 0.963)]

    deadline = time.time() + timeout if timeout > 0 else 0
    check_count = 0
    last_err_log = 0.0
    last_cleanup = 0.0
    CLEANUP_INTERVAL = 8
    REVERIFY_WAIT = 0.7

    while True:
        check_count += 1
        check_completion()

        # ========== 1) 最高优先："立即解锁"/"立即领取"（弹窗进广告按钮） ==========
        unlock_hit = None
        try:
            results = Ocr.paddleocr(rect=rect_unlock, pattern=r"立即(解锁|领取)")
            if results and isinstance(results, list) and len(results) > 0:
                item = results[0]
                cx = item.get("center_x", 0)
                cy = item.get("center_y", 0)
                if cx > 0 and cy > 0:
                    unlock_hit = (item, cx, cy)
        except Exception as e:
            if time.time() - last_err_log > 5:
                log(f"  paddleocr 识别异常: {e}")
                last_err_log = time.time()

        if unlock_hit is not None:
            item, cx, cy = unlock_hit
            text = item.get("text", "")
            conf = item.get("confidence", 0)
            log(f"  [扫描#{check_count} 命中] '{text}' 置信度={conf:.2f} ({cx},{cy}) → 点击进入广告")
            clicked = safe_click(cx, cy, f"'{text}'按钮",
                                 verify=lambda vx, vy: _target_text_present(r"立即(解锁|领取)", vx, vy))
            time.sleep(1.5)
            return clicked

        # ========== 2) 只有 allow_mian=True 时才搜"免"字按钮 ==========
        if allow_mian:
            mian_hit = None
            try:
                results = Ocr.paddleocr(rect=rect_mian, pattern=r"免")
                if results and isinstance(results, list) and len(results) > 0:
                    item = results[0]
                    cx = item.get("center_x", 0)
                    cy = item.get("center_y", 0)
                    if cx > 0 and cy > 0:
                        mian_hit = (item, cx, cy)
            except Exception as e:
                if time.time() - last_err_log > 5:
                    log(f"  paddleocr 识别异常: {e}")
                    last_err_log = time.time()

            if mian_hit is not None:
                item, cx, cy = mian_hit
                text = item.get("text", "")
                conf = item.get("confidence", 0)

                # 【关键策略】先看有没有续费会员弹窗，决定重试次数：
                #   有弹窗 → MAX_RETRY = 2（点击+验证，最多2次）
                #   无弹窗 → MAX_RETRY = 1（直接点一次，不再验证浪费时间）
                has_popup = _detect_membership_popup(rect_pay)
                MAX_RETRY = 2 if has_popup else 1
                log(f"  [扫描#{check_count} 命中] '免' -> '{text}' 置信度={conf:.2f} ({cx},{cy})"
                    f"  检测到续费弹窗={'是' if has_popup else '否'} → 重试上限={MAX_RETRY}")

                for attempt in range(1, MAX_RETRY + 1):
                    log(f"  [点击尝试 {attempt}/{MAX_RETRY}] '免'字按钮 ({cx},{cy})")
                    if not safe_click(cx, cy, f"'免'字按钮(尝试{attempt})",
                                      verify=lambda vx, vy: _target_text_present(r"免", vx, vy)):
                        log("  [跳过本次点击] '免'字被遮挡或已消失，重新识别")
                        break

                    # 只有有弹窗/MAX_RETRY>1 时才验证是否生效，否则直接成功返回
                    if MAX_RETRY == 1:
                        log(f"  [成功] 无续费会员弹窗，点击 1 次即生效，进入广告")
                        time.sleep(1.0)
                        return True

                    # MAX_RETRY>=2：验证免字是否消失
                    time.sleep(REVERIFY_WAIT)
                    verify_hit = None
                    try:
                        vr = Ocr.paddleocr(rect=rect_mian, pattern=r"免")
                        if vr and isinstance(vr, list) and len(vr) > 0:
                            vi = vr[0]
                            vx = vi.get("center_x", 0)
                            vy = vi.get("center_y", 0)
                            if vx > 0 and vy > 0:
                                verify_hit = (vx, vy, vi.get("confidence", 0))
                    except Exception:
                        verify_hit = None

                    if verify_hit is None:
                        log(f"  [成功] 点击后'免'字消失（尝试 {attempt} 次生效）")
                        time.sleep(0.8)
                        return True

                    vx, vy, vconf = verify_hit
                    log(f"  [未生效] 点击后'免'字仍在屏上 ({vx},{vy}) 置信度={vconf:.2f}，继续重试点击")

                log(f"  [重试耗尽] 连续 {MAX_RETRY} 次点击'免'字未触发跳转，本轮放弃")

        # ========== 3) 都没命中 → 每 8s 清理一次续费会员弹窗 ==========
        now = time.time()
        if now - last_cleanup >= CLEANUP_INTERVAL:
            try:
                light_background_cleanup()
            except Exception as e:
                log(f"  背景清理异常: {e}")
            last_cleanup = now

        if timeout > 0 and time.time() >= deadline:
            log(f"  等待进广告入口超时 ({timeout}s)，本轮跳过")
            return False
        if timeout == 0:
            log("  单次检查：未发现进广告入口")
            return False
        time.sleep(0.2)


# ============== 阶段三B：自动进入第一个广告（新增 2026-12-24） ==============

def _top_right_ad_state():
    """
    检查右上角当前状态，用于判断是否已经进入广告：
      返回 "in_ad"   ：右上角出现 领取成功 / 秒后可领… / 跳过（广告页特征）
           "mian"    ：右上角仍是「免」字入口（还在播放界面，没进广告）
           "unknown" ：都没识别到
    """
    from ascript.ios.system import screen_size as _ss  # type: ignore
    w, h = _ss() or (1080, 1920)
    rect_top_right = [int(w * 0.50), int(h * 0.03), w, int(h * 0.15)]
    if paddle_find_first(r"领取成功|秒后|跳过", rect_top_right):
        return "in_ad"
    rect_more_live = [int(w * 0.694), int(h * 0.099), int(w * 0.971), int(h * 0.145)]
    if paddle_find_first(r"更多直播", rect_more_live):
        return "in_ad"
    rect_mian = [int(w * 0.65), int(h * 0.04), int(w * 0.92), int(h * 0.12)]
    if paddle_find_first(r"免", rect_mian):
        return "mian"
    return "unknown"


def enter_first_ad(max_attempts=4) -> bool:
    """
    自动进入第一个广告，替代原来"等待用户手动进入第一个广告"。
    复用 wait_for_mian_button(allow_mian=True)：
      1) 先找弹窗里的「立即解锁 / 立即领取」按钮并点击
      2) 再找右上角「免」字按钮并点击（有续费弹窗时会点击+验证，最多 2 次）
      3) 都没有则定期关闭续费会员弹窗
    点击后检查右上角状态确认是否真的进入广告；没进去就重试，最多 max_attempts 轮。
    不做任何坐标盲点，找不到入口就放弃并交给后面的循环继续等待。
    返回：是否确认（或点击后推测）已进入广告。
    """
    log("=" * 50)
    log("阶段三B：自动进入第一个广告（免字 / 立即解锁 / 立即领取）")
    for attempt in range(1, max_attempts + 1):
        check_completion(force=True)
        state = _top_right_ad_state()
        if state == "in_ad":
            log(f"  ✅ 已在广告界面（第 {attempt} 轮检查），无需再点入口")
            return True

        log(f"  [自动进广告 第 {attempt}/{max_attempts} 轮] 当前右上角状态: {state}")
        fw0, fh0 = screen_size() or (1080, 1920)
        pre = paddle_find_first(r"免费畅听", [0, int(fh0 * 0.40), fw0, int(fh0 * 0.70)], "免费畅听(入口弹窗)")
        if pre:
            safe_click(pre["center_x"], pre["center_y"], "'免费畅听'按钮")
            time.sleep(2.5)
            st2 = _top_right_ad_state()
            if st2 != "mian":
                log(f"  ✅ 点击'免费畅听'后进入广告流程（右上角状态: {st2}）")
                return True
            continue
        try:
            close_membership_popup()
        except Exception as e:
            log(f"  关闭续费弹窗异常: {e}")

        clicked = wait_for_mian_button(timeout=15, allow_mian=True)
        if not clicked:
            log("  本轮未找到进广告入口，稍后重试")
            time.sleep(2)
            continue

        # 点了入口后可能还会再弹一层「立即解锁/立即领取」，补点一次（最多等 5s，单次检查循环）
        time.sleep(2.0)
        state = _top_right_ad_state()
        if state != "in_ad":
            fw, fh = screen_size() or (1080, 1920)
            follow = paddle_find_first(
                r"免费畅听",
                [0, int(fh * 0.40), fw, int(fh * 0.70)],
                "免费畅听(入口弹窗)")
            if not follow:
                follow = paddle_find_first(
                r"立即(解锁|领取)",
                [int(fw * 0.029), int(fh * 0.52), int(fw * 0.981), int(fh * 0.982)],
                "入口后续弹窗")
            if follow:
                safe_click(follow["center_x"], follow["center_y"], "入口后续弹窗按钮")
                time.sleep(2.0)
                state = _top_right_ad_state()

        if state == "in_ad":
            log(f"  ✅ 已自动进入第一个广告（第 {attempt} 轮）")
            return True
        if state == "unknown":
            # 右上角既没有免字也没有广告特征：可能广告还在加载，或广告页样式不同，视为已进入
            log(f"  ✅ 点击入口后右上角'免'字已消失（第 {attempt} 轮），视为已进入广告")
            return True
        log(f"  ⚠️ 点击入口后右上角仍是'免'字，判定未进入广告，重试")
        time.sleep(1.5)

    log(f"  ❌ 尝试 {max_attempts} 轮仍未能自动进入第一个广告，交给后续循环继续等待（不做盲点）")
    return False


# ============== 阶段四：等待广告倒计时结束 ==============

COUNTDOWN_KEYWORDS = [
    "秒后可领取", "秒后领取", "秒后关闭", "秒后获得",
   ]


def check_and_click_continue_watching() -> bool:
    """
    检测并点击"继续观看"按钮——【仅限屏幕中间显眼位置】。

    重要区分（两种"继续观看"绝不能混）：
      - 中间显眼区（y:25%~68%）：广告中途误点关闭后弹出的恢复对话框 → 该点，继续看广告
      - 屏幕底部：广告商诱导下载应用按钮（如"继续观看下载红果短剧"）→ 绝不点，会跳下载页

    所以只在中间区域检测，绝不在底部/全屏检测。
    返回 True 表示已点击中间的"继续观看"。
    """
    from ascript.ios.system import screen_size as _ss  # type: ignore
    w, h = _ss() or (1080, 1920)
    # 中间显眼区域（用户实测 [96,706,1184,1889] @ 1284x2778，
    # 约为 x:7.5%~92%, y:25.4%~68%，按屏幕比例动态计算）
    rect_continue = [int(w * 0.07), int(h * 0.25), int(w * 0.93), int(h * 0.68)]
    item = paddle_find_first(r"继续观看", rect_continue, "继续观看(中间区)")
    if item:
        ok = safe_click(item["center_x"], item["center_y"], "继续观看(中间区)")
        if ok:
            time.sleep(2.5)
            return True
    return False


def wait_ad_countdown(timeout=30) -> bool:
    """
    阶段四：在广告界面等待倒计时结束。
    支持两种广告类型：
      1) 视频广告：倒计时结束 → 右上角出现"领取成功" → 返回，交给 claim_reward 处理
      2) 直播间广告：无倒计时，直接进入直播间 → 右上角显示"更多直播" → 
         点击关闭按钮(×) → 关闭后右上角出现"领取成功" → 返回
    轮询优先级：领取成功 > 更多直播(直播间需关闭) > 秒后可领奖励(仅打印日志)
    """
    log("阶段四：等待广告倒计时结束（支持视频广告 & 直播间广告）")
    from ascript.ios.system import screen_size as _ss  # type: ignore
    w, h = _ss() or (1080, 1920)
    # 右上角"领取成功"区域（视频广告结束 或 直播间关闭后）
    rect_claim_top = [int(w * 0.55), int(h * 0.03), w, int(h * 0.14)]
    # 右上角倒计时文案区域（仅打印日志）
    rect_countdown = [int(w * 0.58), int(h * 0.045), int(w * 0.97), int(h * 0.09)]
    # 直播间底部区域（检测是否为直播间广告）
    # 用户实测 [118,1691,1170,2183] @ 1284x2778 → x:9.2%~91.1%, y:60.9%~78.6%
    rect_live_room = [int(w * 0.092), int(h * 0.609), int(w * 0.911), int(h * 0.786)]
    # 直播间右上角"更多直播"区域（检测是否在直播间内，需要关闭）
    # 用户实测 [890,274,1247,403] @ 1284x2778 → x:69.4%~97.1%, y:9.9%~14.5%
    rect_more_live = [int(w * 0.694), int(h * 0.099), int(w * 0.971), int(h * 0.145)]
    # 直播间左上角"关注"按钮区域（"更多直播"未识别时的兜底判定）
    # 用户实测 [0,139,719,296] @ 1284x2778 → x:0%~56%, y:5%~10.65%
    rect_follow = [0, int(h * 0.05), int(w * 0.56), int(h * 0.107)]
    # 直播间右上角关闭按钮(×)区域（用 FindImages 匹配模板图）
    # 用户实测 [795,153,1284,277] @ 1284x2778 → x:61.9%~100%, y:5.5%~10%
    rect_close_btn = [int(w * 0.619), int(h * 0.055), w, int(h * 0.10)]

    deadline = time.time() + timeout
    last_sec = -1
    checks = 0
    is_live_room_logged = False

    while time.time() < deadline:
        checks += 1
        check_completion()

        # ========== 1) 最高优先：检测"领取成功"是否出现 ==========
        # （视频广告倒计时结束，或 直播间关闭后 都会出现）
        hit_claim = paddle_find_first(r"领取成功", rect_claim_top, "倒计时结束标志")
        if hit_claim:
            log(f"  检测到'领取成功'出现（轮询 {checks} 次）→ 返回，交给 claim_reward 执行两步点击")
            return True

        # ========== 2) 次高优先：检测是否在直播间内（需要关闭） ==========
        # 先快速判断是否是直播间（首次发现时打印日志）
        if not is_live_room_logged:
            live_check = paddle_find_first(r"直播间", rect_live_room, "直播间检测")
            if live_check:
                log(f"  检测到直播间广告（轮询 {checks} 次）→ 将尝试关闭直播间")
                is_live_room_logged = True

        # 检测右上角是否有"更多直播"文字（确认在直播间内，需要关闭）
        more_live_hit = paddle_find_first(r"更多直播", rect_more_live, "直播间识别")
        # 兜底：未识别到"更多直播"时，检测左上角"关注"按钮确认是否仍为直播间
        follow_hit = None
        if not more_live_hit:
            follow_hit = paddle_find_first(r"关注", rect_follow, "关注按钮(左上角)")

        if more_live_hit or follow_hit:
            if more_live_hit:
                log(f"  命中'更多直播' → 确认在直播间内，尝试点击关闭按钮...")
            else:
                log(f"  未命中'更多直播'，但左上角命中'关注' → 确认仍为直播间，尝试点击关闭按钮...")
            close_clicked = False
            
            # 优先：使用 FindImages 匹配关闭按钮模板图（如果模板存在）
            if HAS_LIVE_ROOM_TEMPLATE:
                try:
                    template_path = R.img("img_zhibojian-close01.png")
                    result = FindImages.find(template_path, rect=rect_close_btn)
                    if result:
                        cx = result.get("center_x", 0)
                        cy = result.get("center_y", 0)
                        conf = result.get("confidence", 0)
                        log(f"  FindImages 匹配到img_zhibojian-close01关闭按钮 (置信度={conf:.2f}) @ ({cx},{cy}) → 点击")
                        if not safe_click(cx, cy, f"直播间关闭按钮(模板匹配,置信度={conf:.2f})",
                                          verify=lambda vx, vy, _r=rect_close_btn: (
                                              not banner_over_point(vx, vy)) and _target_image_present(
                                              "img_zhibojian-close01.png", _r, vx, vy, 0.7)):
                            close_clicked = False
                            continue
                        time.sleep(1.5)
                        log(f"  已点击关闭按钮（模板匹配），继续等待'领取成功'出现...")
                        close_clicked = True
                except Exception as e:
                    log(f"  FindImages 匹配异常: {e}，改用 OCR 方案")
            
            # 兜底：使用 OCR 在关闭按钮区域识别 × 符号
            if not close_clicked:
                log(f"  使用 OCR 兜底识别关闭按钮...")
                close_hit = paddle_find_first(r"[×✕✖]", rect_close_btn, "关闭按钮OCR")
                if close_hit:
                    cx = close_hit.get("center_x", 0)
                    cy = close_hit.get("center_y", 0)
                    log(f"  OCR 命中关闭符号 @ ({cx},{cy}) → 点击")
                    if not safe_click(cx, cy, "关闭按钮(OCR)"):
                        continue
                    time.sleep(1.5)
                    log(f"  已点击关闭按钮（OCR），继续等待'领取成功'出现...")
                    close_clicked = True

            # 最终兜底：部分直播间背景干扰图色/OCR，用控件搜索 label="关闭" 的按钮
            # （iOS Selector 无 mode 参数；仅在前面两层都失败时才走，避免频繁 WDA dump）
            if not close_clicked:
                try:
                    log(f"  使用 Selector 控件搜索兜底（label='关闭'）...")
                    nodes = Selector().label("关闭").find_all() or []
                    node = None
                    for candidate in nodes:
                        rect = candidate.rect
                        nx, ny = rect.center.x, rect.center.y
                        # 只点直播间右上角关闭区域内的控件，其他关闭按钮一律不理睬
                        if (rect_close_btn[0] <= nx <= rect_close_btn[2]
                                and rect_close_btn[1] <= ny <= rect_close_btn[3]):
                            node = candidate
                            break
                    if node:
                        cx, cy = int(node.rect.center.x), int(node.rect.center.y)
                        log(f"  Selector 命中直播间'关闭'控件 → ({cx},{cy})")
                        if not safe_click(cx, cy, "关闭按钮(Selector)"):
                            continue
                        time.sleep(1.5)
                        log(f"  已点击关闭按钮（Selector），继续等待'领取成功'出现...")
                        close_clicked = True
                    else:
                        log(f"  Selector 未找到 label='关闭' 的控件")
                except Exception as e:
                    log(f"  Selector 控件搜索异常: {e}")

            if close_clicked:
                continue  # 关闭后继续循环，等待领取成功出现
            else:
                log(f"  未找到关闭按钮，本轮跳过")

        # ========== 3) 最低优先：倒计时文案 → 仅打印日志 ==========
        cd_hit = paddle_find_first(r"秒后可领奖励", rect_countdown, "倒计时")
        if cd_hit:
            text = cd_hit.get("text", "")
            sec = None
            for ch in text:
                if ch.isdigit():
                    sec = int(ch)
                    break
            if sec is not None and sec != last_sec:
                log(f"  广告倒计时中... {text}")
                last_sec = sec

        time.sleep(0.8)

    log(f"  等待超时 ({timeout}s)，'领取成功'未出现（本轮可能没有广告可领）")
    return False


# ============== 阶段五：领取奖励 ==============

def claim_reward() -> int:
    """
    领取奖励流程（确定性两步走，用户已捋清，无多余分支）：

    确定业务链：
      倒计时结束 → 右上角出现"领取成功" → 点击它
        → **肯定会**弹出中间对话框包含"领取奖励"按钮
          → 点击"领取奖励" → **肯定会**进入新一轮广告（下一轮 wait_ad_countdown）

    所以完全不需要其他判断（继续观看、第三方下载页、立即领取…都不处理）。
    失败唯一情况：超时没找到"领取成功"或"领取奖励"。

    返回值：1=两步都成功，已进入下一轮广告；0=超时失败
    """
    global _success_count, _pending_reward
    log("阶段五：领取奖励（确定两步：点领取成功 → 点领取奖励 → 进入下一轮广告）")
    from ascript.ios.system import screen_size as _ss  # type: ignore
    w, h = _ss() or (1080, 1920)
    # 右上角"领取成功"专属区（倒计时结束标志）
    rect_claim_top = [int(w * 0.55), int(h * 0.03), w, int(h * 0.14)]
    # "领取奖励"弹窗按钮专属区（用户实测 [175,712,1108,1923]，超出绝不点）
    rect_reward_btn = [int(w * 0.13), int(h * 0.25), int(w * 0.87), int(h * 0.70)]

    # ========== 第一步：等并点右上角"领取成功" ==========
    log("  [步骤 1/2] 等待右上角出现'领取成功'...")
    hit_claim = None
    deadline1 = time.time() + 20  # 倒计时刚结束，领取成功按钮应该很快出现，20s 足够
    checks1 = 0
    while time.time() < deadline1:
        checks1 += 1
        check_completion()
        hit_claim = paddle_find_first(r"领取成功", rect_claim_top, "领取成功(右上角)")
        if hit_claim:
            break
        time.sleep(0.35)
    if not hit_claim:
        log(f"  [失败] 20s 内未等到右上角'领取成功'（轮询 {checks1} 次），本轮放弃")
        return 0
    cx1 = hit_claim["center_x"]
    cy1 = hit_claim["center_y"]
    log(f"  [命中] '领取成功' @ ({cx1:.1f},{cy1:.1f}) 置信度={hit_claim.get('confidence',0):.2f} → 点击")
    if not safe_click(cx1, cy1, "'领取成功'(右上角)",
                      verify=lambda vx, vy: _target_text_present(r"领取成功", vx, vy)):
        # 被遮挡放弃点击：再等目标重新出现并重试一次
        log("  [重试] '领取成功'点击被遮挡，重新定位后再试一次")
        again = paddle_find_first(r"领取成功", rect_claim_top, "领取成功(右上角,重试)")
        if not again or not safe_click(again["center_x"], again["center_y"], "'领取成功'(右上角,重试)",
                                       verify=lambda vx, vy: _target_text_present(r"领取成功", vx, vy)):
            log("  [失败] '领取成功'仍被遮挡，本轮放弃")
            return 0

    # 若第一步领取后直接出现30天弹窗，本次奖励仍计入总数。
    _pending_reward = True

    # ========== 第二步：点完"领取成功"，肯定会弹"领取奖励"对话框，等它出现并点击 ==========
    log("  [步骤 2/2] 等待中间弹窗出现'领取奖励'按钮...")
    time.sleep(0.6)  # 弹窗动画留一点时间（不要上来就找，大概率第一帧还没画出来）
    hit_reward = None
    deadline2 = time.time() + 15  # 点击后弹窗 15s 内肯定出来
    checks2 = 0
    while time.time() < deadline2:
        checks2 += 1
        check_completion()
        hit_reward = paddle_find_first(r"领取奖励", rect_reward_btn, "领取奖励(弹窗)")
        if hit_reward:
            break
        time.sleep(0.35)
    if not hit_reward:
        log(f"  [失败] 点击'领取成功'后 15s 内未等到'领取奖励'弹窗（轮询 {checks2} 次），本轮放弃")
        return 0
    cx2 = hit_reward["center_x"]
    cy2 = hit_reward["center_y"]
    log(f"  [命中] '领取奖励' @ ({cx2:.1f},{cy2:.1f}) 置信度={hit_reward.get('confidence',0):.2f} → 点击（进入下一轮广告）")
    clicked = safe_click(cx2, cy2, "'领取奖励'(弹窗)",
                         verify=lambda vx, vy: _target_text_present(r"领取奖励", vx, vy))
    if not clicked:
        check_completion(force=True)
        _pending_reward = False
        log("  [失败] '领取奖励'点击未成功，本轮不计入成功次数")
        return 0
    _pending_reward = False
    _success_count += 1
    time.sleep(1.5)  # 给 App 跳转新广告一点时间，下一轮 wait_ad_countdown 接着等
    check_completion(force=True)

    log("  [成功] 两步领取完成，自动进入下一轮广告倒计时")
    return 1


# ============== 主流程 ==============

def run_ad_loop() -> int:
    """等待广告结束并领取奖励，直到达到上限或连续多轮无奖励。"""
    global _pending_reward
    log("\n" + "#" * 60)
    log("🎯 进入核心广告领取循环（获得30天畅听后自动退出）")
    log("#" * 60)
    round_idx = 0
    idle_count = 0

    while True:
        round_idx += 1
        log(f"\n---- 第 {round_idx} 轮广告循环 ----")
        check_completion(force=True)

        got_ad = wait_ad_countdown(timeout=30)
        claim_res = claim_reward() if got_ad else 0
        _pending_reward = False

        if claim_res == 1:
            idle_count = 0
            log(f"  ✅ 第 {round_idx} 轮领取成功！累计成功次数 = {_success_count}")
            time.sleep(1)
            continue

        idle_count += 1
        reason = "领取失败" if got_ad else "未检测到广告倒计时结束"
        log(f"  第 {round_idx} 轮：{reason}（连续 {idle_count}/{MAX_IDLE_ROUNDS} 轮无广告奖励）")
        check_completion(force=True)
        if idle_count >= MAX_IDLE_ROUNDS:
            log(f"  ⚠️  连续 {MAX_IDLE_ROUNDS} 轮没领到广告奖励，结束脚本")
            break

        try:
            if _top_right_ad_state() == "mian":
                log("  检测到回到播放首页（右上角'免'字），尝试重新自动进入广告")
                enter_first_ad(max_attempts=2)
        except Exception as e:
            log(f"  重新进入广告异常: {e}")
        time.sleep(3)

    return _success_count


def main():
    """脚本入口主函数"""
    global _success_count, _pending_reward, _completed_exit, _last_completion_check
    _success_count = 0
    _pending_reward = False
    _completed_exit = False
    _last_completion_check = 0.0
    log("🎵 汽水音乐自动看广告脚本启动")
    try:
        init_regions()
        Ocr.set_engine(OCR_ENGINE)

        # 脚本启动时若汽水音乐已在前台且已完成，直接退出，不再重新打开或点击。
        current = None
        try:
            current = system.app_current()
        except Exception:
            pass
        if getattr(current, "bundle_id", None) == (APP_BUNDLE_ID or "com.soda.music"):
            check_completion(force=True)

        if not launch_app():
            log("❌ 无法启动汽水音乐 App，脚本终止")
            return
        skip_splash_ad(timeout=5)
        check_completion(force=True)
        enter_first_ad(max_attempts=4)
        total = run_ad_loop()
        log("=" * 60)
        log(f"✅ 脚本运行结束，共成功领取 {total} 次奖励")
        try:
            notify(f"汽水音乐精简版完成，成功 {total} 次")
        except Exception:
            pass
    except _TaskCompleted as done:
        _completed_exit = True
        if _pending_reward:
            _success_count += 1
        _pending_reward = False
        log(f"✅ 检测到完成状态（{done.reason}），本次成功领取 {_success_count} 次，准备退出")
        try:
            close_qishui_app()
        except Exception as e:
            log(f"  关闭汽水音乐失败: {e}")
    except KeyboardInterrupt:
        log("脚本已被手动停止")
    except Exception as e:
        log(f"❌ 脚本主流程异常: {e}")
        traceback.print_exc()
    finally:
        log("脚本退出")


# ============== 入口：AScript 工程约定顶层直接执行 ==============
main()
if _completed_exit:
    try:
        system.exit()
    except Exception as e:
        log(f"结束脚本时出现异常: {e}")
