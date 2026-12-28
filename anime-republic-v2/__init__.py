# -*- coding: utf-8 -*-
"""
动漫共和国 每日任务自动化脚本（Android AScript）
适用设备：Android（兼容 1220x2712 红米真机 与 720x1280 MuMu 12 模拟器）
自动化范围：
  1. 每日签到 + 签到后「看视频再领」翻倍广告
  2. 看视频 领SVIP 尊享（3/3）
  3. 看广告领金币（3/3）
可选任务：看视频领奖励（累计观看 60 分钟 +60 金币），由 config.ENABLE_WATCH_REWARD_60MIN 控制，默认关闭。
明确不做：看广告补充投屏/视频时长、看广告解锁下载。
可选通知：任务结束后可发送 Telegram 汇总（ENABLE_TG_NOTIFY，默认关闭）。

已静态扫描 dm.apk 全量广告 SDK 并原生+OCR 双通道适配：
  - 聚合层：ToBid/WindMill、BeiZi Fusion、GroMore
  - 广告联盟：快手 KWAD、倍孜 BeiZi (+ASNP bsyad)、Sigmob、穿山甲 CSJ/Pangle、
              优量汇 GDT、百度百青藤 MobAds、美数 Meishu
"""

import os
import re
import time
import traceback

LOG_FILE = "/storage/emulated/0/airscript/model/anime_republic_v2/run.log"
from ascript.android import action, system
from ascript.android.node import Selector
from ascript.android.screen import Ocr

try:
    from . import config as cfg
    from . import humanize as hz
    from . import compat
except Exception:
    import config as cfg
    import humanize as hz
    import compat


# 运行统计（含 v2 防检测与兼容恢复指标）
STATS = {
    "ads_watched": 0,
    "checkin_done": False,
    "checkin_double_done": False,
    "svip_watched": 0,
    "coin_ads_watched": 0,
    "watch_reward": "未开启",
    # 当日真实状态（区别于本轮执行数）：already_done=进入时当天就已完成；done=结束时当天已完成
    "checkin_already_done": False,
    "svip_already_done": False,
    "svip_done": False,
    "coin_already_done": False,
    "coin_done": False,
    "watch_already_done": False,
    "watch_done": False,
    "watch_segments": 0,
    # v2 观测指标
    "human_clicks": 0,
    "human_swipes": 0,
    "redirects_recovered": 0,
    "stalls_recovered": 0,
    "popups_dismissed": 0,
    "icon_closes": 0,
    "interstitial_counted": 0,
    "task_order": [],
}

# ============== 全量广告 SDK 原生控件 ID 表（静态拆包 dm.apk 提取） ==============

# 1. 倍孜 BeiZi / ASNP 提前领奖/加速机会遮罩弹窗的「关闭弹窗并恢复原倒计时」按钮
PRIVILEGE_CANCEL_IDS = (
    "beizi_reward_video_cancel_privilege_dialog_tv",
    "beizi_custom_reward_video_cancel_privilege_dialog_tv",
    "bsyad_plg_reward_qget_close",
    "bsyad_plg_tv_cancel",
)

# 2. 广告内非核心次级弹窗（下载详情/合规/优惠券/金牛/订阅弹窗）关闭或取消按钮
SUB_DIALOG_DISMISS_IDS = (
    "beizi_download_dialog_close_iv",
    "beizi_download_dialog_market_cancel_tv",
    "adscope_download_dialog_close_iv",
    "adscope_custom_dialog_cancel_tv",
    "ms_dialog_meishu_download_cancel",
    "ms_dialog_close",
    "ksad_reward_jinniu_dialog_btn_close",
    "ksad_reward_order_dialog_btn_close",
    "ksad_live_subscribe_dialog_btn_close",
    "ksad_card_close",
    "ksad_card_app_close",
    "ksad_install_cancel",
    "ksad_install_tips_close",
)

# 3. 未领奖前误触退出时的「继续观看/留下看看」挽留确认按钮
RETENTION_CONTINUE_IDS = (
    "ksad_continue_btn",
    "ksad_reward_time_close_dialog_btn_continue",
    "ksad_reward_close_extend_dialog_btn_continue",
    "ksad_reward_task_dialog_continue",
    "ksad_reward_jinniu_dialog_btn_continue",
    "ksad_interstitial_intercept_dialog_btn_continue",
    "ksad_live_subscribe_dialog_btn_continue",
    "ksad_web_exit_intercept_positive_btn",
)

# 4. 已领奖后挽留弹窗（「再看一个获取更多奖励」等）的「坚持退出/放弃」按钮
RETENTION_EXIT_IDS = (
    "ksad_reward_time_close_dialog_btn_deny",
    "ksad_reward_close_extend_dialog_btn_deny",
    "ksad_reward_task_dialog_abandon",
    "ksad_reward_jinniu_dialog_btn_deny",
    "ksad_interstitial_intercept_dialog_btn_deny",
    "ksad_web_exit_intercept_negative_btn",
)

# 5. 奖励已达成 / 落地页后的各家 SDK 原生关闭/跳过按钮
AD_CLOSE_IDS = (
    # 快手 KWAD
    "ksad_end_close_btn",
    "ksad_close_btn",
    "ksad_detail_close_btn",
    "ksad_right_close",
    "ksad_ad_endcard_close_root",
    "ksad_live_end_page_close_btn",
    "ksad_live_subscribe_end_btn_close",
    "ksad_reward_order_end_btn_close",
    "ksad_interstitial_close_outer",
    "ksad_skip_view_skip",
    "ksad_skip_icon",
    "ksad_web_tip_close_btn",
    "ksad_kwad_web_navi_close",
    "ksad_auto_close_btn",
    "ksad_top_toolbar_close_tip",
    # 倍孜 BeiZi & ASNP (bsyad)
    "beizi_reward_video_ad_end_car_close_tv",
    "beizi_reward_video_ad_get_rewards_close_tv",
    "beizi_interstitial_ad_close_iv",
    "beizi_close",
    "beizi_close_view",
    "bsyad_plg_iv_ad_close",
    "bsyad_plg_iv_close",
    "bsyad_plg_iv_patch_close",
    "bsyad_plg_tv_skip",
    "bsyad_plg_btn_circle_skip",
    # Sigmob
    "sig_ad_close",
    "sig_ad_rl_close",
    "sig_native_video_back",
    "sig_native_video_back_rl",
    # 美数 Meishu
    "ms_reward_close_button",
    "ms_reward_close_button_parent",
    "ms_reward_skip_button",
    "ms_skipView",
    "ms_skipView_container",
    "ms_btn_close",
    "ms_img_close",
    "ms_interstitial_v2_close",
    "ms_reward_back",
    "ms_reward_back_layout",
)

# 6. 应用内落地页返回/关闭按钮（仅在停留满时长后点击）
INAPP_LANDING_CLOSE_IDS = (
    "ksad_kwad_web_navi_close",
    "ksad_kwad_web_navi_back",
    "beizi_download_appinfo_back",
    "asnp_download_detail_back",
    "ms_ic_back",
)

# 7. 各家 SDK 原生倒计时控件 ID
COUNTDOWN_IDS = (
    "beizi_reward_video_ad_get_rewards_close_tv",
    "bsyad_plg_tv_countdown",
    "bsyad_plg_btn_skip_countdown",
    "ksad_video_count_down",
    "ksad_total_count_down_text",
    "ksad_reward_deep_task_count_down",
    "ksad_skip_view_timer",
    "sig_ad_timer",
    "ms_instream_count_down",
)


def log(msg, cat="STEP"):
    ts = time.strftime("%H:%M:%S")
    line = "[AnimeRepV2 {}] [{}] {}".format(ts, cat, msg)
    print(line, flush=True)
    try:
        log_dir = os.path.dirname(LOG_FILE)
        if log_dir and not os.path.exists(log_dir):
            os.makedirs(log_dir, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def sleep_exact(sec):
    if sec and sec > 0:
        time.sleep(sec)


def sleep_s(sec, jitter=True):
    if not sec or sec <= 0:
        return
    if jitter and getattr(cfg, "ENABLE_HUMANIZE", True):
        actual = hz.sample_delay(sec, getattr(cfg, "DELAY_JITTER_RATIO", 0.25))
    else:
        actual = float(sec)
    time.sleep(actual)


def sleep_backoff(attempt, label="重试"):
    delay = hz.sample_backoff_delay(
        attempt,
        base_sec=getattr(cfg, "BACKOFF_BASE_SEC", 1.5),
        factor=getattr(cfg, "BACKOFF_FACTOR", 1.7),
        max_sec=getattr(cfg, "BACKOFF_MAX_SEC", 18.0),
    )
    log("{} 第{}次退避等待 {:.2f}s".format(label, attempt, delay), "PACE")
    time.sleep(delay)
    return delay


def _raw_click(x, y, dur_ms=None):
    """兼容支持 dur 参数的 AScript action.click(x, y, dur) 与旧版 2 参数签名"""
    ix, iy = int(x), int(y)
    if dur_ms is not None:
        try:
            action.click(ix, iy, int(dur_ms))
            return
        except TypeError:
            pass
    action.click(ix, iy)


def human_click_point(x, y, label="", jitter=True):
    """拟人化坐标点击：带安全抖动与随机按压时长"""
    humanize_on = getattr(cfg, "ENABLE_HUMANIZE", True)
    if humanize_on and jitter:
        rad = int(getattr(cfg, "COORD_JITTER_PX", 6))
        tx, ty = hz.jitter_point(x, y, rad, rad, SCREEN_W, SCREEN_H)
    else:
        tx = int(hz.clamp(int(x), 1, max(1, SCREEN_W - 2)))
        ty = int(hz.clamp(int(y), 1, max(1, SCREEN_H - 2)))
    dur = (
        hz.sample_press_duration_ms(
            getattr(cfg, "PRESS_DUR_MIN_MS", 38),
            getattr(cfg, "PRESS_DUR_MAX_MS", 118),
        )
        if humanize_on
        else None
    )
    if label:
        log("点击 {}: ({}, {}) dur={}ms".format(label, tx, ty, dur if dur is not None else "def"), "TOUCH")
    _raw_click(tx, ty, dur)
    STATS["human_clicks"] += 1
    return tx, ty


def human_click_bounds(bounds, label=""):
    """在控件边界内按截断高斯分布采样安全落点并点击（避免反复点正中心）"""
    if getattr(cfg, "ENABLE_HUMANIZE", True):
        pt = hz.sample_point_in_bounds(
            bounds,
            margin_ratio=getattr(cfg, "CLICK_MARGIN_RATIO", 0.18),
            screen_w=SCREEN_W,
            screen_h=SCREEN_H,
        )
    else:
        pt = (int((bounds[0] + bounds[2]) / 2), int((bounds[1] + bounds[3]) / 2))
    if pt is None:
        return False
    human_click_point(pt[0], pt[1], label=label, jitter=False)
    return True


def human_swipe(x1, y1, x2, y2, base_dur_ms=420, label=""):
    """拟人化滑动：加入起终点偏移、轻微横向/纵向漂移与随机速度"""
    if getattr(cfg, "ENABLE_HUMANIZE", True):
        nx1, ny1, nx2, ny2, dur = hz.build_human_swipe(
            x1,
            y1,
            x2,
            y2,
            base_dur_ms=base_dur_ms,
            min_dur_ms=getattr(cfg, "SWIPE_DUR_MIN_MS", 320),
            max_dur_ms=getattr(cfg, "SWIPE_DUR_MAX_MS", 620),
            drift_ratio=getattr(cfg, "SWIPE_DRIFT_RATIO", 0.045),
            screen_w=SCREEN_W,
            screen_h=SCREEN_H,
        )
    else:
        nx1, ny1, nx2, ny2, dur = int(x1), int(y1), int(x2), int(y2), int(base_dur_ms)
    if label:
        log("滑动 {}: ({},{})->({},{}) {}ms".format(label, nx1, ny1, nx2, ny2, dur), "TOUCH")
    action.slide(nx1, ny1, nx2, ny2, dur)
    STATS["human_swipes"] += 1
    return nx1, ny1, nx2, ny2, dur


def get_screen_size():
    """获取当前屏幕宽高（兼容 1220x2712 真机与 720x1280 模拟器）"""
    try:
        from ascript.android import screen
        if hasattr(screen, "width") and hasattr(screen, "height"):
            w, h = screen.width, screen.height
            if w and h:
                return int(w), int(h)
        if hasattr(screen, "bitmap"):
            bmp = screen.bitmap()
            if bmp is not None:
                w = bmp.getWidth() if hasattr(bmp, "getWidth") else getattr(bmp, "width", 0)
                h = bmp.getHeight() if hasattr(bmp, "getHeight") else getattr(bmp, "height", 0)
                if w >= 360 and h >= 640:
                    return int(w), int(h)
    except Exception:
        pass
    try:
        from android.content.res import Resources
        dm = Resources.getSystem().getDisplayMetrics()
        if dm and dm.widthPixels >= 360 and dm.heightPixels >= 640:
            return int(dm.widthPixels), int(dm.heightPixels)
    except Exception:
        pass
    try:
        for mode in (0, 1, 2):
            nodes = Selector(mode).find_all(40)
            if nodes:
                max_w, max_h = 0, 0
                for n in nodes:
                    r = getattr(n, "rect", None)
                    if r is not None:
                        max_w = max(max_w, int(getattr(r, "right", 0)))
                        max_h = max(max_h, int(getattr(r, "bottom", 0)))
                if max_w >= 360 and max_h >= 640:
                    return max_w, max_h
    except Exception:
        pass
    return 1220, 2712


SCREEN_W, SCREEN_H = 1220, 2712


def rx(ratio):
    return int(SCREEN_W * ratio)


def ry(ratio):
    return int(SCREEN_H * ratio)


def node_center(node):
    """兼容不同版本 AScript Node 的坐标读取"""
    if node is None:
        return None
    for attr in ("rect", "bounds"):
        r = getattr(node, attr, None)
        if r is not None:
            if hasattr(r, "centerX") and hasattr(r, "centerY"):
                cx, cy = int(r.centerX()), int(r.centerY())
                if 0 <= cx <= SCREEN_W and 0 <= cy <= SCREEN_H and (cx > 0 or cy > 0):
                    return cx, cy
            if all(hasattr(r, k) for k in ("left", "top", "right", "bottom")):
                if r.right > r.left and r.bottom > r.top:
                    return int((r.left + r.right) / 2), int((r.top + r.bottom) / 2)
            if isinstance(r, (list, tuple)) and len(r) == 4:
                if r[2] > r[0] and r[3] > r[1]:
                    return int((r[0] + r[2]) / 2), int((r[1] + r[3]) / 2)
    return None


def click_node(node, label=""):
    if node is None:
        return False
    tag = label or str(getattr(node, "text", "") or "")
    b = compat.extract_bounds(node)
    if b is not None:
        return human_click_bounds(b, label="控件-" + tag)
    pos = node_center(node)
    if pos:
        human_click_point(pos[0], pos[1], label="控件-" + tag, jitter=True)
        return True
    try:
        node.click()
        log("点击控件(node.click) {}".format(tag), "TOUCH")
        return True
    except Exception:
        return False


def find_node_text(text_pattern):
    try:
        return Selector().text(text_pattern).find()
    except Exception:
        return None


def find_all_nodes_text(text_pattern):
    try:
        res = Selector().text(text_pattern).find_all()
        return res if res else []
    except Exception:
        return []


def find_node_desc(desc_pattern):
    try:
        return Selector().desc(desc_pattern).find()
    except Exception:
        return None


def find_node_id(short_id):
    """按原生 resource-id 查找控件（兼容带包名前缀或不带前缀）"""
    full_id = short_id if ":id/" in short_id else "{}:id/{}".format(cfg.APP_PKG, short_id)
    try:
        n = Selector().id(full_id).find()
        if n is not None and node_center(n) is not None:
            return n
    except Exception:
        pass
    return None


def find_first_node_by_ids(id_list):
    """批量在当前页面控件树中按 ID 集合一次匹配（避免逐个多次遍历）"""
    target_set = set()
    for sid in id_list:
        target_set.add(sid)
        if ":id/" not in sid:
            target_set.add("{}:id/{}".format(cfg.APP_PKG, sid))
    try:
        nodes = Selector(2).find_all(120)
        if not nodes:
            nodes = Selector(0).find_all(120)
        if not nodes:
            return None, ""
        # 按 id_list 优先级返回第一个命中且可见的节点
        found_map = {}
        for n in nodes:
            nid = getattr(n, "id", None) or getattr(n, "viewIdResourceName", None) or ""
            nid = str(nid)
            if not nid:
                continue
            short = nid.split(":id/")[-1] if ":id/" in nid else nid
            if nid in target_set or short in target_set:
                if node_center(n) is not None and short not in found_map:
                    found_map[short] = n
        for sid in id_list:
            short = sid.split(":id/")[-1] if ":id/" in sid else sid
            if short in found_map:
                return found_map[short], short
    except Exception:
        pass
    return None, ""


def get_foreground_pkg():
    """获取当前前台应用包名（忽略 AScript 悬浮窗、系统状态栏、MIUI 底部手势条）"""
    ignore = {cfg.ASCRIPT_PKG, "com.android.systemui"}
    for mode in (2, 0):
        try:
            nodes = Selector(mode).find_all(60)
            if not nodes:
                continue
            counts = {}
            for n in nodes:
                pkg = getattr(n, "packageName", None) or getattr(n, "package", None)
                if not pkg or str(pkg) in ignore:
                    continue
                pkg = str(pkg)
                r = getattr(n, "rect", None)
                if pkg == "com.miui.home" and r is not None:
                    top = getattr(r, "top", 0)
                    bottom = getattr(r, "bottom", 0)
                    if top > int(SCREEN_H * 0.92) and (bottom - top) < 150:
                        continue
                counts[pkg] = counts.get(pkg, 0) + 1
            if counts:
                if cfg.MIUI_SEC_PKG in counts:
                    return cfg.MIUI_SEC_PKG
                non_home = {k: v for k, v in counts.items() if k != "com.miui.home"}
                if non_home:
                    return max(non_home.items(), key=lambda kv: kv[1])[0]
                return "com.miui.home"
        except Exception:
            pass
    return ""


def ocr_all(rect=None):
    """获取当前屏幕（或区域）全部 OCR 结果列表"""
    try:
        items = Ocr.find_all(text=None, rect=rect, confidence=0.3)
        return items if items else []
    except Exception as e:
        log("OCR 异常: {}".format(e))
        return []


def ocr_match(items, pattern, max_y=None, min_y=None):
    """在 OCR 结果列表中按正则匹配，可限制 Y 坐标范围"""
    rx_pat = re.compile(pattern)
    for it in items:
        txt = str(it.get("text", "")).strip()
        if not txt:
            continue
        cy = int(it.get("center_y", 0))
        if max_y is not None and cy > max_y:
            continue
        if min_y is not None and cy < min_y:
            continue
        if rx_pat.search(txt):
            return it
    return None


def click_ocr(item, label=""):
    tag = "OCR-{}[{}]".format(label, item.get("text", ""))
    rect = item.get("rect")
    if rect is not None:
        b = None
        if all(hasattr(rect, k) for k in ("left", "top", "right", "bottom")):
            b = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        elif isinstance(rect, (list, tuple)) and len(rect) == 4:
            b = tuple(int(v) for v in rect)
        if b is not None and b[2] > b[0] and b[3] > b[1]:
            human_click_bounds(b, label=tag)
            return
    cx, cy = int(item["center_x"]), int(item["center_y"])
    human_click_point(cx, cy, label=tag, jitter=True)


def bring_anime_to_front(wait_sec=2.5):
    log("拉起动漫共和国 ({})".format(cfg.APP_PKG))
    system.open(cfg.APP_PKG)
    sleep_s(wait_sec)


def handle_miui_permission_dialog(allow=True):
    """处理 MIUI/HyperOS「启动应用：动漫共和国 想要打开 XXX，是否允许？」"""
    pkg = get_foreground_pkg()
    if pkg == cfg.MIUI_SEC_PKG or find_node_text("启动应用") or find_node_text("想要打开"):
        btn_txt = "本次允许" if allow else "拒绝"
        btn = find_node_text(btn_txt)
        if btn:
            click_node(btn, "MIUI弹窗-" + btn_txt)
            sleep_s(2.0)
            return True
        items = ocr_all(rect=[0, ry(0.60), SCREEN_W, SCREEN_H])
        it = ocr_match(items, btn_txt)
        if it:
            click_ocr(it, "MIUI弹窗-" + btn_txt)
            sleep_s(2.0)
            return True
    return False


def _is_checkin_dialog_open():
    """判断是否正停留在签到弹窗/恭喜获得金币弹窗（精准区分任务中心主页面）"""
    if find_node_text("恭喜获得金币") or find_node_text("看视频，奖励翻倍") or find_node_text("看视频再领"):
        return True
    if find_node_text("^立即签到$") or find_node_text("^今日已签到$"):
        return True
    # 签到弹窗覆盖时，当前焦点窗口不含底部导航「我的」Tab 且不含「领SVIP」
    if find_node_text("每日签到") and not _find_bottom_tab("我的") and not find_node_text("领SVIP"):
        return True
    return False


def is_on_task_center():
    """判断是否在动漫共和国「任务中心」主页面（排除签到/奖励/插屏弹窗遮挡）"""
    if get_foreground_pkg() != cfg.APP_PKG:
        return False
    if find_node_text("视频加载中") or _is_checkin_dialog_open():
        return False
    if is_interstitial_showing():
        return False  # 插屏广告覆盖在任务中心上，不能当作已在任务中心
    if find_node_text("日常任务") or find_node_text("任务中心") or find_node_text("看视频 领SVIP"):
        return True
    return False


def dismiss_home_or_checkin_popup():
    """关闭首页/任务页可能弹出的非目标弹窗（如签到完成/恭喜获得金币弹窗）"""
    if not _is_checkin_dialog_open():
        return False
    close_btn = find_node_desc(".*关闭.*") or find_node_text("^[xX×✕✖]$") or find_node_text("^关闭$")
    if close_btn:
        click_node(close_btn, "关闭签到/奖励弹窗")
        sleep_s(1.5)
        if not _is_checkin_dialog_open():
            return True
    if find_node_text("恭喜获得金币"):
        log("未找到关闭控件，点击恭喜获得金币弹窗底部 X 兜底坐标")
        human_click_point(rx(0.50), ry(0.775), "签到空白兜底")
        sleep_s(1.5)
        if not _is_checkin_dialog_open():
            return True
    log("签到/奖励弹窗无明确关闭控件，按返回键关闭")
    press_back()
    sleep_s(1.5)
    if _is_checkin_dialog_open():
        log("返回键后签到/奖励弹窗仍在，点击顶部空白处关闭")
        human_click_point(rx(0.50), ry(0.08), "顶部空白兜底")
        sleep_s(1.5)
    return not _is_checkin_dialog_open()


# ============== 通用弹窗拦截（非目标弹窗） ==============

# 激励视频广告场景特征：出现这些时绝不做通用弹窗关闭，交给 watch_reward_ad 处理
_AD_SCENE_TEXT_RE = re.compile(
    r"[提堤]前领[奖獎]|继续领[奖獎]|观看\s*\d+\s*秒|奖励将于\s*\d+|点击跳转拿奖励|点击下载拿奖励|残忍离开|"
    r"\d+\s*秒后可|后可领取奖励|广告加载中|视频加载中|跳过广告|\d+\s*秒后可跳过"
)
_AD_SCENE_IDS = (
    PRIVILEGE_CANCEL_IDS + COUNTDOWN_IDS + RETENTION_CONTINUE_IDS + RETENTION_EXIT_IDS + SUB_DIALOG_DISMISS_IDS
    + (
        "ksad_end_close_btn", "ksad_close_btn", "ksad_reward_order_end_btn_close",
        "beizi_reward_video_ad_end_car_close_tv", "beizi_reward_video_ad_get_rewards_close_tv",
        "ms_reward_close_button", "ms_reward_close_button_parent", "ms_reward_skip_button",
        "ksad_skip_view_skip", "bsyad_plg_tv_skip", "ms_skipView", "sig_ad_close",
    )
)

# 任何情况下都不允许被通用弹窗逻辑点击的目标按钮
_POPUP_FORBIDDEN_CLICK_RE = re.compile(
    r"立即签到|看视频再领|^领取$|去观看|^翻倍$|^签到$|重试|继续播放|下一集|继续观看|留下看看|"
    r"开启青少年|进入青少年|去评分|去评价|去设置|立即升级|立即更新|立即开通|开通会员|立即参与|立即查看|去看看|"
    r"^同意|始终允许|总是允许|^任务$|^首页$|^我的$|^选集$|评论|弹幕|全屏|返回|^跳过"
)

_POPUP_UPDATE_CTX_RE = re.compile(r"发现新版本|版本更新|软件更新|有新版本|立即升级|立即更新|更新提示|版本升级")
_POPUP_UPDATE_BTN_RE = re.compile(r"^(暂不更新|暂不升级|稍后更新|稍后再说|以后再说|下次再说|忽略此版本|忽略|取消|关闭)$")

_POPUP_NOTICE_CTX_RE = re.compile(r"青少年模式|官方公告|系统公告|温馨提示|重要通知|公告|好评|评分|评价|隐私政策|用户协议|不再提示|通知权限|开启通知")
_POPUP_NOTICE_BTN_RE = re.compile(r"^(我知道了|知道了|知道啦|暂不开启|暂不|以后再说|稍后再说|残忍拒绝|取消|关闭|好的|下次再说|不同意|暂不开启通知)$")

_POPUP_PROMO_CTX_RE = re.compile(r"立即开通|开通会员|限时特惠|立即参与|立即查看|去看看|限时优惠|新人专享|会员专享|立即抢购|立即领取")

_POPUP_CLOSE_ICON_TEXT_RE = re.compile(r"^[xX×✕✖]$")
_POPUP_CLOSE_DESC_RE = re.compile(r"^(关闭|关闭弹窗|close|dismiss|cancel)$", re.I)
_POPUP_CLOSE_ID_RE = re.compile(r"(^|_)(close|dismiss|cancel|iv_close|btn_close)(_|$)|close", re.I)


def _node_text(node):
    return str(getattr(node, "text", "") or "").strip()


def _node_short_id(node):
    nid = str(getattr(node, "id", None) or getattr(node, "viewIdResourceName", None) or "")
    return nid.split(":id/")[-1] if ":id/" in nid else nid


def _is_reward_ad_scene(nodes=None):
    """是否处于激励视频广告（含开屏/广告 SDK 页面）场景，此时不做通用弹窗关闭"""
    pkg = get_foreground_pkg()
    if pkg and pkg not in (cfg.APP_PKG, cfg.ASCRIPT_PKG, cfg.MIUI_SEC_PKG, "com.miui.home"):
        # 第三方 App / 广告 SDK 独立页面：不在这里乱点
        if not re.search(r"permission|packageinstaller|systemui|^android$", pkg):
            return True
    if nodes is None:
        nodes = _all_nodes()
    ad_ids = set()
    for sid in _AD_SCENE_IDS:
        ad_ids.add(sid.split(":id/")[-1])
    for n in nodes:
        sid = _node_short_id(n)
        if sid and sid in ad_ids:
            return True
        for txt in (_node_text(n), _node_desc(n)):
            if txt and _AD_SCENE_TEXT_RE.search(txt):
                return True
    return False


def _popup_click_allowed(node, in_player, icon=False):
    """防误点：排除目标按钮、底部 Tab、左上角返回、播放器控制区"""
    label = _node_text(node) or _node_desc(node)
    if label and _POPUP_FORBIDDEN_CLICK_RE.search(label):
        return False
    p = node_center(node)
    if not p:
        return False
    x, y = p
    if y > ry(0.90):
        return False  # 底部导航区
    if x < rx(0.14) and y < ry(0.12):
        return False  # 左上角返回
    if icon:
        b = _node_bounds(node)
        if b and ((b[2] - b[0]) > rx(0.25) or (b[3] - b[1]) > ry(0.15)):
            return False  # 关闭图标应当是小控件
        if in_player and y < ry(0.38):
            return False  # 播放器区域的返回/全屏/弹幕等控件
    return True


def _find_popup_close_control(nodes, in_player, text_btn_re=None):
    """在弹窗语境下寻找安全的关闭控件：优先文字按钮，其次关闭图标/desc=关闭/close 类 ID"""
    if text_btn_re is not None:
        for n in nodes:
            t = _node_text(n)
            if t and text_btn_re.match(t) and _popup_click_allowed(n, in_player):
                return n, t
    for n in nodes:
        t = _node_text(n)
        d = _node_desc(n)
        sid = _node_short_id(n)
        is_icon = False
        label = ""
        if t and _POPUP_CLOSE_ICON_TEXT_RE.match(t):
            is_icon, label = True, t
        elif d and _POPUP_CLOSE_DESC_RE.match(d) and not t:
            is_icon, label = True, "desc:" + d
        elif sid and _POPUP_CLOSE_ID_RE.search(sid) and (not t or _POPUP_CLOSE_ICON_TEXT_RE.match(t) or t in ("关闭", "取消")):
            is_icon, label = True, "id:" + sid
        elif t in ("关闭", "取消") and text_btn_re is None:
            label = t
        if label and _popup_click_allowed(n, in_player, icon=is_icon):
            return n, label
    return None, ""


def _handle_system_dialogs(nodes):
    """通用 Android 系统弹窗：无响应(ANR) 点「等待」；权限/启动应用弹窗点「拒绝/不允许」"""
    texts = [_node_text(n) for n in nodes]
    joined = "\n".join(t for t in texts if t)
    if re.search(r"无响应|没有响应|isn't responding|is not responding", joined):
        for n in nodes:
            if _node_text(n) in ("等待", "Wait"):
                click_node(n, "系统弹窗-无响应-等待")
                sleep_s(2.0)
                return True
    if handle_miui_permission_dialog(allow=False):
        return True
    if re.search(r"是否允许|允许.*?(访问|发送|使用)|需要.*?权限|权限申请|请求.*?权限", joined):
        for want in ("拒绝", "不允许", "禁止", "禁止后不再询问", "仅在使用中允许", "仅在使用该应用时允许", "仅限这一次"):
            for n in nodes:
                if _node_text(n) == want:
                    click_node(n, "系统权限弹窗-" + want)
                    sleep_s(1.5)
                    return True
    return False


# ============== 插屏广告（Tobid/WindMill 等，非激励视频）拦截 ==============
# 实测 2026-12-26：点击签到翻倍「看视频 +120」->「看视频再领」后，弹出的不是激励视频，
# 而是 Tobid 插屏（Activity: com.windmill.sdk.host.stub.StubActivityStandard_TL_Portrait）：
#   com.windmill.sdk.core:id/tobid_interstitial_click_group   卡片容器
#   com.windmill.sdk.core:id/tobid_interstitial_skip_ll       右上角可点击「关闭」容器 [532,275][612,323] (720x1280)
#   com.windmill.sdk.core:id/tobid_interstitial_skip_text     文字「关闭」
#   com.windmill.sdk.core:id/tobid_interstitial_cta_bt        「查看详情」（绝不点击）
# 插屏半透明覆盖在任务中心上，OCR 仍能读到底层「看视频 领SVIP」「任务」，旧逻辑误判为广告未拉起。
_INTERSTITIAL_MARK_ID_RE = re.compile(r"(^|_)(tobid_interstitial|interstitial)(_|$)", re.I)
_INTERSTITIAL_CLOSE_IDS = (
    "tobid_interstitial_skip_ll",
    "tobid_interstitial_skip_text",
    "tobid_interstitial_skip_shade",
    "tobid_interstitial_close",
    "tobid_interstitial_close_iv",
    "beizi_interstitial_ad_close_iv",
    "ms_interstitial_v2_close",
    "ksad_interstitial_close_outer",
)
_INTERSTITIAL_CLOSE_TEXT_RE = re.compile(r"^(关闭|跳过|关闭广告|[xX×✕✖])$")
_INTERSTITIAL_COUNTDOWN_RE = re.compile(r"\d")


def _interstitial_nodes():
    """返回当前插屏广告的控件列表；没有插屏时返回空列表"""
    nodes = _all_nodes()
    marked = []
    for n in nodes:
        sid = _node_short_id(n)
        if sid and ("tobid_interstitial" in sid or sid in _INTERSTITIAL_CLOSE_IDS):
            marked.append(n)
    return nodes, marked


def is_interstitial_showing():
    try:
        return bool(_interstitial_nodes()[1])
    except Exception:
        return False



def _close_ad_landing_page():
    """关闭误入的广告落地页（如倍孜 BZDpActivity 的 dp_close_iv 左上角返回），返回是否处理"""
    try:
        n, sid = find_first_node_by_ids(("dp_close_iv",))
        if n is None:
            return False
        try:
            n.click()
            log("关闭广告落地页-无障碍点击 " + sid)
        except Exception:
            click_node(n, "关闭广告落地页-" + sid)
        sleep_s(2.0)
        return True
    except Exception as e:
        log("关闭广告落地页异常（忽略）: {}".format(e))
        return False


def _handle_interstitial_retention():
    """插屏返回键挽留弹窗：奖励未到账时点「继续观看」；仅在确认要离开时由调用方决定"""
    if find_node_text("奖励还没到账") or find_node_text("确定要离开吗"):
        cont = find_node_text("^继续观看$")
        if cont is not None:
            try:
                cont.click()
            except Exception:
                click_node(cont, "插屏挽留-继续观看")
            log("插屏挽留弹窗：奖励未到账，点击「继续观看」")
            sleep_s(1.5)
            return True
    return False


def dismiss_blocking_interstitial(max_wait=8.0):
    """
    关闭挡路的插屏广告（Tobid/WindMill 插屏等，非激励视频）。
    只点击插屏自身的关闭控件（skip_ll / skip_text / 关闭类 ID，或插屏卡片右上区域的「关闭/跳过/×」），
    绝不点击「查看详情」等 CTA，也不点击带倒计时数字的按钮；关闭控件尚未出现时最多等待 max_wait 秒。
    返回是否关闭了插屏。
    """
    try:
        nodes, marked = _interstitial_nodes()
        if not marked:
            return False
        deadline = time.time() + max_wait
        while True:
            target, label = None, ""
            by_id = {}
            for n in nodes:
                sid = _node_short_id(n)
                if sid and sid not in by_id and node_center(n):
                    by_id[sid] = n
            for sid in _INTERSTITIAL_CLOSE_IDS:
                n = by_id.get(sid)
                if n is None:
                    continue
                if sid == "tobid_interstitial_skip_shade":
                    continue  # 透明诱导点击遮罩，只用于识别插屏，绝不作为点击目标
                txt = _node_text(n)
                if txt and _INTERSTITIAL_COUNTDOWN_RE.search(txt) and not _INTERSTITIAL_CLOSE_TEXT_RE.match(txt):
                    continue  # 关闭按钮仍在倒计时
                target, label = n, "id:" + sid
                break
            if target is None:
                # 兜底：插屏卡片范围内右上区域的「关闭 / 跳过 / ×」文字或描述
                card = None
                for n in marked:
                    b = _node_bounds(n)
                    if b and (card is None or (b[2] - b[0]) * (b[3] - b[1]) > (card[2] - card[0]) * (card[3] - card[1])):
                        card = b
                for n in nodes:
                    t = _node_text(n) or _node_desc(n)
                    if not t or not _INTERSTITIAL_CLOSE_TEXT_RE.match(t.strip()):
                        continue
                    pos = node_center(n)
                    if not pos:
                        continue
                    if card:
                        cw = card[2] - card[0]
                        ch = card[3] - card[1]
                        if not (pos[0] >= card[0] + cw * 0.55 and card[1] - ry(0.06) <= pos[1] <= card[1] + ch * 0.35):
                            continue
                    elif not (pos[0] > rx(0.55) and ry(0.05) < pos[1] < ry(0.45)):
                        continue
                    target, label = n, "text:" + t.strip()
                    break
            if target is not None:
                # 关闭插屏前加入自然短暂停留，避免毫秒级秒关被平台判定异常
                if getattr(cfg, "ENABLE_HUMANIZE", True):
                    dwell = hz.sample_post_reward_delay(
                        getattr(cfg, "INTERSTITIAL_DWELL_MIN_SEC", 0.8),
                        getattr(cfg, "INTERSTITIAL_DWELL_MAX_SEC", 2.1),
                    )
                    log("插屏广告关闭前自然停留 {:.2f}s".format(dwell), "PACE")
                    sleep_exact(dwell)
                # 必须用控件自身的无障碍点击：实测坐标点击「关闭」会被当成广告点击，
                # 打开 BZDpActivity 落地页（日志 closeTap=false），插屏仍在；
                # node.click() 才会真正关闭插屏并结算奖励。
                clicked = False
                try:
                    target.click()
                    clicked = True
                    log("无障碍点击控件 关闭插屏广告-{}: {}".format(label, node_center(target)))
                except Exception as e:
                    log("插屏关闭控件 node.click 失败: {}".format(type(e).__name__))
                if not clicked:
                    # Tobid 插屏的「关闭」上方盖着透明诱导遮罩 skip_shade，坐标点击会被当成广告点击
                    # 误跳 BZDpActivity 落地页；Tobid 插屏只允许无障碍 node.click()，失败则等下一轮重试或走返回键兜底。
                    is_tobid = "tobid_interstitial" in label or any(
                        "tobid_interstitial" in (_node_short_id(x) or "") for x in marked)
                    if is_tobid:
                        log("Tobid 插屏关闭仅使用无障碍点击，不回退坐标点击: {}".format(label))
                    else:
                        click_node(target, "关闭插屏广告-" + label)
                sleep_s(1.8)
                if not is_interstitial_showing():
                    log("插屏广告已关闭")
                    return True
                log("点击插屏关闭后插屏仍在，继续尝试")
            if time.time() >= deadline:
                break
            sleep_s(1.0)
            nodes, marked = _interstitial_nodes()
            if not marked:
                log("插屏广告已自行消失")
                return True
        # 兜底：关闭控件一直没出现时按一次返回键（仅在确认仍是 Tobid 插屏时）
        if is_interstitial_showing():
            log("插屏广告关闭控件不可用，按返回键尝试关闭插屏")
            press_back()
            sleep_s(1.8)
            if not is_interstitial_showing():
                log("插屏广告已通过返回键关闭")
                return True
        log("检测到插屏广告，但未能关闭")
        return False
    except Exception as e:
        log("插屏广告处理异常（忽略）: {}".format(e))
        return False


def dismiss_common_popups(in_player=False):
    """
    安全关闭非目标弹窗（版本更新、青少年模式、公告/通知、隐私/评分引导、签到奖励残留弹窗、
    活动/会员推广插屏、系统无响应/权限弹窗）。
    防误点：
      - 激励视频广告场景直接跳过；
      - 目标按钮（立即签到/看视频再领/领取/去观看/翻倍/重试/继续播放/下一集 等）永不点击；
      - 「取消/关闭/X」只在检测到弹窗语境时点击；关闭图标排除底部导航、左上角返回，
        播放页（in_player=True）时还排除播放器区域（顶部 38%）的控件；
      - 「恭喜获得金币」且仍需点「看视频再领」翻倍、或出现「立即签到」时不关闭。
    返回是否关闭了弹窗。
    """
    try:
        nodes = _all_nodes()
        if not nodes:
            return False

        if _handle_system_dialogs(nodes):
            return True

        if _close_ad_landing_page():
            return True
        if _handle_interstitial_retention():
            return True

        # Tobid/WindMill 等插屏广告（右上角「关闭」，非激励视频）：按插屏自身控件识别并关闭
        if dismiss_blocking_interstitial():
            return True

        if get_foreground_pkg() not in (cfg.APP_PKG, cfg.ASCRIPT_PKG):
            return False

        if _is_reward_ad_scene(nodes):
            return False

        texts = [_node_text(n) for n in nodes if _node_text(n)]
        joined = "\n".join(texts)

        # 目标弹窗：签到 / 翻倍广告入口，保留给任务流程处理
        if "立即签到" in joined:
            return False
        if "恭喜获得金币" in joined and "看视频再领" in joined and not STATS.get("checkin_double_done"):
            return False

        # 签到/奖励残留弹窗（复用原逻辑）
        if "每日签到领金币" in joined and "今日已签到" not in joined:
            return False  # 签到弹窗尚未签到，保留给签到流程
        if ("今日已签到" in joined or "每日签到领金币" in joined or "恭喜获得金币" in joined):
            if dismiss_home_or_checkin_popup():
                log("通用弹窗拦截：已关闭签到/奖励残留弹窗")
                return True

        # v2 扩展兼容：下载/安装确认、网络异常重试、版本更新、青少年模式弹窗
        if compat.DOWNLOAD_CONFIRM_CONTEXT_RE.search(joined):
            for n in nodes:
                t = _node_text(n)
                if t and compat.DOWNLOAD_CONFIRM_CANCEL_RE.match(t):
                    click_node(n, "通用弹窗-取消下载安装-" + t)
                    STATS["popups_dismissed"] += 1
                    sleep_s(1.2)
                    return True
        if compat.NETWORK_RETRY_CONTEXT_RE.search(joined):
            for n in nodes:
                t = _node_text(n)
                if t and compat.NETWORK_RETRY_ACTION_RE.match(t):
                    click_node(n, "通用弹窗-网络重试-" + t)
                    STATS["popups_dismissed"] += 1
                    sleep_backoff(1, "网络重试")
                    return True
        if compat.TEEN_MODE_CONTEXT_RE.search(joined):
            for n in nodes:
                t = _node_text(n)
                if t and compat.TEEN_MODE_DISMISS_RE.match(t):
                    click_node(n, "通用弹窗-关闭青少年模式-" + t)
                    STATS["popups_dismissed"] += 1
                    sleep_s(1.2)
                    return True
        if compat.UPDATE_POPUP_CONTEXT_RE.search(joined):
            for n in nodes:
                t = _node_text(n)
                if t and compat.UPDATE_POPUP_DISMISS_RE.match(t):
                    click_node(n, "通用弹窗-忽略更新-" + t)
                    STATS["popups_dismissed"] += 1
                    sleep_s(1.2)
                    return True

        target, label, kind = None, "", ""
        if _POPUP_UPDATE_CTX_RE.search(joined):
            target, label = _find_popup_close_control(nodes, in_player, _POPUP_UPDATE_BTN_RE)
            kind = "版本更新"
        if target is None and _POPUP_NOTICE_CTX_RE.search(joined):
            target, label = _find_popup_close_control(nodes, in_player, _POPUP_NOTICE_BTN_RE)
            kind = "公告/青少年/隐私/评分"
        if target is None and _POPUP_PROMO_CTX_RE.search(joined):
            # 推广弹窗：只点关闭图标/关闭，不点推广按钮本身
            target, label = _find_popup_close_control(nodes, in_player, None)
            kind = "活动/会员推广"
        if target is None:
            # 通用插屏：仅当存在 Dialog 类窗口且有明确关闭控件时才关闭
            has_dialog = any("dialog" in str(getattr(n, "className", "") or "").lower() for n in nodes)
            if has_dialog:
                target, label = _find_popup_close_control(nodes, in_player, None)
                kind = "通用插屏"

        if target is not None:
            click_node(target, "通用弹窗拦截-{}-{}".format(kind, label))
            sleep_s(1.5)
            return True
    except Exception as e:
        log("通用弹窗拦截异常（忽略）: {}".format(e))
    return False


def log_screen_diagnostics(context="页面诊断"):
    """进入目标页面失败时记录当前前台包名、插屏状态、可见控件文本及 OCR 兜底，避免盲区"""
    try:
        pkg = get_foreground_pkg()
        inter = is_interstitial_showing()
        texts = []
        seen = set()
        for n in _all_nodes():
            for raw in (getattr(n, "text", None), _node_desc(n)):
                t = str(raw or "").strip()
                if t and t not in seen:
                    seen.add(t)
                    texts.append(t)
                if len(texts) >= 18:
                    break
            if len(texts) >= 18:
                break
        node_summary = " | ".join(texts)[:260]
        ocr_summary = ""
        if len(texts) < 4:
            try:
                items = ocr_all()
                ocr_texts = [str(it.get("text", "")).strip() for it in items if str(it.get("text", "")).strip()]
                ocr_summary = " | ".join(ocr_texts[:18])[:260]
            except Exception:
                ocr_summary = "(OCR异常)"
        msg = "诊断[{}]: pkg={} | 插屏={} | 控件({})=[{}]".format(
            context, pkg or "未知", inter, len(texts), node_summary
        )
        if ocr_summary:
            msg += " | OCR=[{}]".format(ocr_summary)
        log(msg)
    except Exception as e:
        log("诊断[{}]异常: {}".format(context, e))


def cold_restart_anime_app(reason=""):
    """强行停止动漫共和国并冷启动拉回前台（用于切 Tab 异常/页面卡死时恢复）"""
    log("执行冷重启恢复（{}）...".format(reason or "页面恢复"))
    stopped = False
    try:
        out = _shell_text("am force-stop {}".format(cfg.APP_PKG))
        if out is not None and _pkg_process_alive(cfg.APP_PKG) is False:
            stopped = True
            log("冷重启：已通过 am force-stop 停止动漫共和国")
    except Exception:
        pass
    if not stopped:
        try:
            _press_home()
            sleep_s(1.0)
            stopped = _stop_via_app_info()
        except Exception as e:
            log("冷重启：应用信息页停止异常: {}".format(e))
    sleep_s(1.5)
    bring_anime_to_front(5.0)
    return stopped


def ensure_task_center(max_retry=6):
    """确保打开动漫共和国并切到「任务」Tab"""
    for i in range(max_retry):
        dismiss_common_popups(in_player=False)
        pkg = get_foreground_pkg()
        if pkg != cfg.APP_PKG:
            if pkg == cfg.MIUI_SEC_PKG:
                handle_miui_permission_dialog(allow=False)
            bring_anime_to_front(3.0)
            continue

        if is_on_task_center():
            return True

        if find_node_text("每日签到领金币"):
            if find_node_text("今日已签到"):
                dismiss_home_or_checkin_popup()
                continue
            return True
        if find_node_text("恭喜获得金币"):
            if find_node_text("看视频再领") and not STATS["checkin_double_done"]:
                return True
            dismiss_home_or_checkin_popup()
            continue

        tab = find_node_text("^任务$")
        if tab:
            pos = node_center(tab)
            if pos and pos[1] > ry(0.88):
                human_click_point(pos[0], pos[1] - max(15, ry(0.011)), "底部任务Tab")
                log("点击底部「任务」Tab: ({}, {})".format(pos[0], pos[1] - max(15, ry(0.011))))
                sleep_s(2.5)
                continue

        # 可能在开屏广告中，先尝试原生跳过控件，再 OCR 顶栏
        skip_node, skip_id = find_first_node_by_ids(("ksad_skip_view_skip", "bsyad_plg_tv_skip", "ms_skipView", "sig_ad_close"))
        if skip_node:
            click_node(skip_node, "开屏原生跳过-" + skip_id)
            sleep_s(2.0)
            continue
        top_ocr = ocr_all(rect=[0, 0, SCREEN_W, ry(0.18)])
        skip_it = ocr_match(top_ocr, r"跳过|关闭")
        if skip_it:
            click_ocr(skip_it, "开屏跳过")
            sleep_s(2.0)
            continue

        log("未直接识别到任务页，尝试点击底部任务 Tab 兜底坐标")
        human_click_point(rx(0.625), ry(0.966), "底部任务Tab兜底")
        sleep_s(2.5)

    ok = is_on_task_center()
    if not ok:
        log_screen_diagnostics("ensure_task_center失败")
    return ok


def parse_required_seconds(items):
    """从广告文案（如「看10秒可直接拿奖励」「浏览15秒」「体验8秒」）解析需要停留的秒数"""
    for it in items:
        txt = str(it.get("text", ""))
        m = re.search(r"(?:看|浏览|体验|停留|试玩)\s*(\d+)\s*秒", txt)
        if m:
            sec = int(m.group(1))
            if 3 <= sec <= 60:
                return sec + 3
    return cfg.DEFAULT_JUMP_STAY_SEC


def extract_countdown_sec(items, top_bar_max_y):
    """从原生倒计时控件或顶栏 OCR 中提取当前剩余倒计时秒数（用于检测倒计时是否停滞）"""
    # 1. 优先读原生倒计时控件
    cd_node, _ = find_first_node_by_ids(COUNTDOWN_IDS)
    if cd_node is not None:
        ntxt = str(getattr(cd_node, "text", "") or "")
        m = re.search(r"(\d+)\s*[sS秒]", ntxt) or re.search(r"(\d+)", ntxt)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 90:
                return val
    # 2. 从顶栏 OCR 提取
    for it in items:
        cy = int(it.get("center_y", 0))
        if cy > top_bar_max_y:
            continue
        txt = str(it.get("text", "")).strip()
        for pat in (
            r"观看\s*(\d+)\s*秒",
            r"奖励将于\s*(\d+)\s*[sS秒]",
            r"(\d+)\s*[sS秒](?:后可领|可领|后|跳过)",
            r"(?:跳过|再看)\s*(\d+)",
            r"^(\d{1,2})\s*[sS秒]?$",
        ):
            m = re.search(pat, txt)
            if m:
                val = int(m.group(1))
                if 1 <= val <= 90:
                    return val
    return None


def watch_reward_ad(tag="广告"):
    """
    全量 7 家广告 SDK 通用激励视频状态机：
    - 兼容快手 KWAD / 倍孜 BeiZi (+ASNP bsyad) / Sigmob / 穿山甲 CSJ / 优量汇 GDT / 百度 MobAds / 美数 Meishu
    - 原生控件 ID 优先 + OCR 兜底双通道识别关闭、跳过、挽留、提前领奖/加速弹窗
    - 区分 BeiZi「提前领奖」弹窗的「残忍离开」（取消弹窗恢复倒计时）与普通退出挽留弹窗的「残忍离开」（放弃奖励）
    - 内置通用倒计时停滞检测（连续 >=8s 倒计时不动自动排查遮罩弹窗或触发互动）
    - 支持多级第三方 App 跳转、MIUI 权限弹窗、以及应用内落地页浏览与返回
    """
    log("开始观看{}...".format(tag))
    start_ts = time.time()
    reward_earned = False
    intentional_jump = False
    jump_stay_sec = cfg.DEFAULT_JUMP_STAY_SEC
    jump_done_count = 0
    outside_start_ts = None
    last_outside_pkg = ""
    top_bar_max_y = ry(0.16)
    ad_entered = False
    reload_clicks = 0
    interstitial_closes = 0
    interstitial_without_reward = False

    # v2 状态：奖励后自然缓冲、多角落兜底轮换器、倒计时/黑屏双模式停滞检测
    reward_earned_ts = None
    post_reward_dwell = 0.0
    fallback_tracker = compat.FallbackCloseTracker()
    stall_detector = compat.StallDetector(
        cd_stall_sec=getattr(cfg, "AD_CD_STALL_SEC", 8.0),
        screen_stall_sec=getattr(cfg, "AD_SCREEN_STALL_SEC", 14.0),
    )
    stall_detector.reset(time.time())
    last_cd_val = None
    stall_recover_count = 0
    redirect_stay_target = None

    sleep_s(3.5)

    while time.time() - start_ts < cfg.AD_MAX_TIMEOUT_SEC:
        # 0. 拉起的若是插屏广告（Tobid 等，非激励视频），关闭它；若关闭后回到任务中心且没看过激励视频，
        #    视为本次激励广告未成功播放，返回 False 交给任务流程重新点击入口
        if _close_ad_landing_page():
            sleep_s(1.0)
            continue

        if interstitial_closes < 3 and is_interstitial_showing():
            interstitial_closes += 1
            log("{} 检测到弹出的是插屏广告（非激励视频），尝试关闭 (第{}次)".format(tag, interstitial_closes))
            played_reward = reward_earned or last_cd_val is not None or (ad_entered and time.time() - start_ts > 20)
            if dismiss_blocking_interstitial():
                if not played_reward:
                    interstitial_without_reward = True
            sleep_s(1.0)
            continue

        pkg = get_foreground_pkg()

        # 1. 处理 MIUI「启动应用」权限拦截弹窗
        if pkg == cfg.MIUI_SEC_PKG or find_node_text("启动应用"):
            allow_jump = intentional_jump or (not reward_earned)
            log("检测到 MIUI 启动应用弹窗，allow={}".format(allow_jump))
            handle_miui_permission_dialog(allow=allow_jump)
            if allow_jump:
                outside_start_ts = time.time()
            continue

        # 2. v2 分类外部跳转恢复（安装器立即拦截取消；误跳浏览器/应用商店短停留安全返回；主动跳转拟人化停留）
        ext_kind = compat.classify_external_pkg(pkg, cfg.APP_PKG, cfg.ASCRIPT_PKG, cfg.MIUI_SEC_PKG)
        if ext_kind in ("installer", "app_store", "browser", "third_party"):
            ad_entered = True
            if ext_kind == "installer":
                log("拦截到系统安装器跳转 [{}]，尝试取消并立即拉回动漫共和国".format(pkg), "RECOVER")
                for cancel_pat in ("^取消$", "^暂不安装$", "^拒绝$", "^不允许$"):
                    cn = find_node_text(cancel_pat)
                    if cn is not None:
                        click_node(cn, "取消安装器")
                        sleep_s(0.6)
                        break
                bring_anime_to_front(2.2)
                STATS["redirects_recovered"] += 1
                outside_start_ts = None
                last_outside_pkg = ""
                redirect_stay_target = None
                continue

            if outside_start_ts is None:
                outside_start_ts = time.time()
                last_outside_pkg = pkg
                if ext_kind in ("app_store", "browser") and (not intentional_jump or reward_earned):
                    redirect_stay_target = hz.sample_post_reward_delay(
                        getattr(cfg, "ACCIDENTAL_REDIRECT_STAY_MIN_SEC", 1.2),
                        getattr(cfg, "ACCIDENTAL_REDIRECT_STAY_MAX_SEC", 2.6),
                    )
                elif intentional_jump:
                    redirect_stay_target = float(jump_stay_sec) + hz.sample_post_reward_delay(0.8, 2.8)
                else:
                    redirect_stay_target = float(cfg.AUTO_JUMP_STAY_SEC) + hz.sample_post_reward_delay(0.4, 1.6)
                log(
                    "已跳转至外部应用 [{}] (类型={})，计划停留 {:.1f}s（主动跳转={}）".format(
                        pkg, ext_kind, redirect_stay_target, intentional_jump
                    ),
                    "RECOVER",
                )
            elif pkg != last_outside_pkg:
                log("检测到多级跳转: {} -> {} ({})".format(last_outside_pkg, pkg, ext_kind), "RECOVER")
                last_outside_pkg = pkg

            elapsed_out = time.time() - outside_start_ts
            if elapsed_out >= (redirect_stay_target or cfg.AUTO_JUMP_STAY_SEC):
                log("外部应用 [{}] 停留 {:.1f}s 达标，拉回动漫共和国".format(pkg, elapsed_out), "RECOVER")
                bring_anime_to_front(2.5)
                STATS["redirects_recovered"] += 1
                outside_start_ts = None
                last_outside_pkg = ""
                redirect_stay_target = None
                if intentional_jump:
                    jump_done_count += 1
                    intentional_jump = False
                continue

            sleep_s(1.4)
            continue
        else:
            outside_start_ts = None
            redirect_stay_target = None

        # 3. 检查是否已经回到动漫共和国任务中心（或签到弹窗）
        elapsed_now = time.time() - start_ts
        if is_on_task_center() or find_node_text("每日签到领金币"):
            if interstitial_without_reward and not reward_earned and last_cd_val is None:
                log("{} 关闭插屏广告后回到任务中心，激励视频未实际播放，返回重试".format(tag))
                return False
            if ad_entered:
                log("{} 已结束并回到主界面（耗时 {:.1f}s）".format(tag, elapsed_now))
                STATS["ads_watched"] += 1
                return True
            if elapsed_now > 12:
                log("{} 等待 {:.1f}s 仍停留在任务中心，广告可能未成功拉起".format(tag, elapsed_now))
                return False
            sleep_s(1.5)
            continue

        # 3b. 若仍停留在「恭喜获得金币」弹窗（视频加载中 / 加载失败恢复按钮）
        if find_node_text("视频加载中") or find_node_text("广告加载中"):
            log("{} 正在加载视频，继续等待...".format(tag))
            sleep_s(2.0)
            continue
        if find_node_text("恭喜获得金币"):
            btn_retry = find_node_text("看视频再领")
            if btn_retry and not ad_entered and reload_clicks < 2:
                reload_clicks += 1
                log("{} 广告加载未触发，重试点击「看视频再领」(第{}次)".format(tag, reload_clicks), "AD")
                click_node(btn_retry, "重试-看视频再领")
                sleep_backoff(reload_clicks, "广告加载重试")
                continue
            elif btn_retry and not ad_entered and reload_clicks >= 2:
                log("{} 多次重试仍无法加载广告，跳过本条".format(tag))
                return False
            elif ad_entered:
                log("{} 已回到恭喜获得金币弹窗（耗时 {:.1f}s）".format(tag, elapsed_now))
                STATS["ads_watched"] += 1
                return True

        # 3c. 原生控件快速通道（无需等 OCR，直接处理倍孜提前领奖弹窗、下载/次级弹窗）
        priv_cancel, priv_id = find_first_node_by_ids(PRIVILEGE_CANCEL_IDS)
        if priv_cancel is not None:
            ad_entered = True
            log("原生识别到倍孜/ASNP 提前领奖弹窗 [{}]，点击取消以恢复正常倒计时".format(priv_id))
            click_node(priv_cancel, "取消提前领奖弹窗-" + priv_id)
            stall_detector.reset(time.time())
            sleep_s(2.0)
            continue

        sub_dismiss, sub_id = find_first_node_by_ids(SUB_DIALOG_DISMISS_IDS)
        if sub_dismiss is not None:
            ad_entered = True
            log("原生识别到广告内次级/下载弹窗 [{}]，关闭".format(sub_id))
            click_node(sub_dismiss, "关闭次级弹窗-" + sub_id)
            sleep_s(1.5)
            continue

        # 4. 在广告页内：使用 OCR 识别全部文字（解决视频播放中 uiautomator 无法 idle 或动态插件 UI 问题）
        items = ocr_all()
        all_txt = " | ".join(str(x.get("text", "")) for x in items[:20])
        if all_txt:
            log("广告页 OCR: {}".format(all_txt[:150]))

        # 4.0 若 OCR 看到「视频加载中」或半透明「恭喜获得金币」弹窗，不可误判为已回到任务中心
        if ocr_match(items, r"视频加载|广告加载|正在加载"):
            log("{} OCR 检测到视频加载中，继续等待...".format(tag))
            sleep_s(2.0)
            continue

        # 4.0b OCR 二次确认：仅当确实进入过广告且当前无半透明奖励弹窗时，才认作已回到任务中心
        has_popup_ocr = bool(ocr_match(items, r"恭喜获得金币|看视频再领"))
        if not has_popup_ocr and ocr_match(items, r"日常任务|任务中心|看视频.*领SVIP"):
            if interstitial_without_reward and not reward_earned and last_cd_val is None:
                log("{} 关闭插屏广告后 OCR 确认回到任务中心，激励视频未实际播放，返回重试".format(tag))
                return False
            if ad_entered:
                log("{} 已通过 OCR 确认回到任务中心（耗时 {:.1f}s）".format(tag, time.time() - start_ts))
                STATS["ads_watched"] += 1
                return True
            if time.time() - start_ts > 12:
                log("{} OCR 长时间停留在任务中心，判定广告未拉起".format(tag))
                return False
            sleep_s(1.5)
            continue

        if not has_popup_ocr:
            ad_entered = True

        # 4a. 检测是否已获得奖励（覆盖全部 7 家 SDK 与宿主悬浮条「已获得奖励 · 关闭 ×」）
        if ocr_match(
            items,
            r"已完成任务|已完成观看任务|恭喜获得奖励|恭喜已获得奖励|恭喜提前获得奖励|已经获得奖励|已获得奖励|已成功领取|奖励已发放|奖励已领取|已领取奖励|任务完成|领取成功|试玩时长达标",
        ):
            if not reward_earned:
                reward_earned = True
                reward_earned_ts = time.time()
                post_reward_dwell = (
                    hz.sample_post_reward_delay(
                        getattr(cfg, "POST_REWARD_DELAY_MIN_SEC", 0.9),
                        getattr(cfg, "POST_REWARD_DELAY_MAX_SEC", 2.6),
                    )
                    if getattr(cfg, "ENABLE_HUMANIZE", True)
                    else 0.0
                )
                log("检测到奖励已达成！自然缓冲 {:.2f}s 后再关闭".format(post_reward_dwell), "AD")

        # 4a1. 奖励刚达成时先等待自然阅读缓冲，避免倒计时归零瞬间毫秒级秒关
        reward_ready_to_close = reward_earned and (
            reward_earned_ts is None or (time.time() - reward_earned_ts) >= post_reward_dwell
        )
        if reward_earned and not reward_ready_to_close:
            rem = max(0.2, post_reward_dwell - (time.time() - reward_earned_ts))
            sleep_exact(min(rem, 1.5))
            continue

        # 4a2. 宿主自带顶栏「已获得奖励 · 关闭 ×」直接点即可安全关闭
        if reward_ready_to_close:
            host_done_btn = ocr_match(items, r"已获得奖励.{0,4}关闭", max_y=top_bar_max_y)
            if host_done_btn:
                click_ocr(host_done_btn, "宿主悬浮条-已获得奖励关闭")
                sleep_s(2.5)
                continue

        # 4a3. 应用内广告下载/安装确认弹窗安全取消（绝不误点安装）
        if ocr_match(items, compat.DOWNLOAD_CONFIRM_CONTEXT_RE.pattern):
            dl_cancel = ocr_match(items, compat.DOWNLOAD_CONFIRM_CANCEL_IN_AD_RE.pattern)
            if dl_cancel:
                log("广告内识别到下载/安装确认弹窗，取消 [{}]".format(dl_cancel.get("text", "")), "RECOVER")
                click_ocr(dl_cancel, "广告内取消下载")
                STATS["popups_dismissed"] += 1
                sleep_s(1.5)
                continue

        # 4b0. 倍孜 / ASNP「提前领奖 / 获取加速机会」弹窗 OCR 兜底（防止原生 ID 未取到时卡死）
        is_privilege_popup = bool(
            ocr_match(items, r"[提堤]前领[奖獎]|继续领[奖獎]|机会只有一次|抓住机会.{0,4}领取奖励|获取加速机会|点击进入浏览\s*\d+\s*秒")
        )
        if not reward_earned and is_privilege_popup:
            # 优先点弹窗底部的「残忍离开」关闭提前领奖弹窗，安全恢复主视频倒计时（不跳出不卡 WebView）
            cancel_priv = ocr_match(items, r"残忍离开|暂不需要|放弃加速|关闭弹窗")
            if cancel_priv:
                log("OCR 识别到提前领奖遮罩弹窗，点击「{}」关闭遮罩并恢复正常倒计时".format(cancel_priv.get("text", "")))
                click_ocr(cancel_priv, "OCR-取消提前领奖弹窗")
                stall_detector.reset(time.time())
                sleep_s(2.0)
                continue

        # 4b. 检测普通退出挽留弹窗（覆盖快手/Sigmob/穿山甲/优量汇/百度/ASNP）
        # 注意：前面 4b0 已排除倍孜提前领奖弹窗，此处遇到的「残忍离开/放弃奖励/坚持退出」才是真正的退出挽留弹窗
        if not is_privilege_popup:
            if not reward_earned:
                cont_node, cont_id = find_first_node_by_ids(RETENTION_CONTINUE_IDS)
                if cont_node is not None:
                    click_node(cont_node, "原生挽留-继续观看-" + cont_id)
                    sleep_s(2.0)
                    continue
                if ocr_match(items, r"放弃奖励|要放弃领取|确认要离开|残忍离开|坚持退出|继续观看|留下看看|再看.*秒可得"):
                    cont = ocr_match(items, r"继续观看|留下看看|继续领取|继续体验|再看")
                    if cont:
                        click_ocr(cont, "挽留弹窗-继续观看")
                        sleep_s(2.0)
                        continue
            else:
                # 奖励已拿到后，若弹出「再看一个获取更多奖励 / 是否要继续观看视频」挽留框，果断退出
                exit_node, exit_id = find_first_node_by_ids(RETENTION_EXIT_IDS)
                if exit_node is not None:
                    click_node(exit_node, "原生挽留-已领奖退出-" + exit_id)
                    sleep_s(2.0)
                    continue
                if ocr_match(items, r"再看一个|是否要继续观看|放弃奖励|残忍离开|坚持退出|关闭广告|确认关闭"):
                    leave = ocr_match(items, r"坚持退出|残忍离开|关闭广告|放弃|确认关闭|直接退出|退出")
                    if leave:
                        click_ocr(leave, "挽留弹窗-已领奖退出")
                        sleep_s(2.0)
                        continue

        # 4c. 奖励未达成时：检测「必须点击跳转/浏览拿奖励」提示
        # 覆盖快手（「点击跳转拿奖励 / 点击下载拿奖励」）和 ASNP（「点击浏览N秒可获得奖励 / 点击可获得奖励」）
        if not reward_earned and jump_done_count < 2:
            must_click_prompt = ocr_match(
                items,
                r"点击.{0,4}拿奖励|点击.{0,4}领奖励|点击浏览\s*\d+\s*秒|点击继续浏览\s*\d+\s*秒|点击可获得奖励|点击广告领取奖励|需要浏览页面才能领取奖励",
            )
            if must_click_prompt:
                jump_btn = ocr_match(
                    items,
                    r"点击.{0,4}拿奖励|点击.{0,4}领奖励|点击跳转|点击体验|去体验|立即体验|点击前往|点击浏览|查看详情",
                    min_y=ry(0.20),
                    max_y=ry(0.92),
                ) or must_click_prompt
                jump_stay_sec = parse_required_seconds(items)
                intentional_jump = True
                log("识别到强制互动跳转广告，要求停留 {}s，主动点击跳转".format(jump_stay_sec))
                click_ocr(jump_btn, "点击跳转拿奖励")
                sleep_s(3.0)
                continue

        # 4d. 奖励已达成，或进入落地卡片页：优先用原生关闭控件，再 OCR 顶栏，最后兜底坐标
        is_landing_card = bool(
            ocr_match(items, r"点击跳转继续体验|返回看视频")
            or (ocr_match(items, r"查看详情") and ocr_match(items, r"立即打开"))
        )
        if reward_earned or is_landing_card:
            # 1) 原生关闭/跳过控件（排除仍带倒计时数字的 beizi_reward_video_ad_get_rewards_close_tv）
            close_node, close_id = find_first_node_by_ids(AD_CLOSE_IDS)
            if close_node is not None:
                ntxt = str(getattr(close_node, "text", "") or "")
                still_counting = (not reward_earned) and bool(re.search(r"\d+\s*[sS秒]", ntxt))
                if not still_counting:
                    click_node(close_node, "原生关闭-" + close_id)
                    sleep_s(2.5)
                    continue

            # 2) OCR 顶栏「跳过」
            skip_btn = ocr_match(items, r"跳过$", max_y=top_bar_max_y)
            if skip_btn:
                txt = str(skip_btn.get("text", "")).strip()
                if len(txt) <= 4:
                    click_ocr(skip_btn, "广告顶栏-跳过")
                else:
                    sx, sy = rx(0.889), int(skip_btn.get("center_y", ry(0.074)))
                    log("顶栏「跳过」文字被合并 [{}]，点击右侧跳过区: ({}, {})".format(txt, sx, sy))
                    human_click_point(sx, sy, "顶栏右侧跳过区")
                sleep_s(2.5)
                continue

            # 3) OCR 顶栏「关闭」（含宿主左上角「关闭 ×」）
            close_txt = ocr_match(items, r"关闭", max_y=top_bar_max_y)
            if close_txt:
                click_ocr(close_txt, "广告顶栏-关闭")
                sleep_s(2.5)
                continue

            # 4) OCR 顶栏 X / ×
            x_btn = ocr_match(items, r"^[xX×✕✖]$", max_y=top_bar_max_y)
            if x_btn:
                click_ocr(x_btn, "广告顶栏-X")
                sleep_s(2.5)
                continue

            # 5) 应用内落地页返回按钮
            land_btn, land_id = find_first_node_by_ids(INAPP_LANDING_CLOSE_IDS)
            if land_btn is not None:
                click_node(land_btn, "落地页关闭-" + land_id)
                sleep_s(2.0)
                continue

            # 6) v2 顶栏角落纯图标（无文字/未知 ID）关闭按钮启发式识别（右上 + 左上）
            if getattr(cfg, "ENABLE_CORNER_ICON_CLOSE", True):
                icon_cands = compat.find_corner_icon_close_candidates(_all_nodes(), SCREEN_W, SCREEN_H)
                if icon_cands:
                    _, icon_b, corner_tag = icon_cands[0]
                    log("识别到顶栏纯图标关闭候选 ({}) bounds={}".format(corner_tag, icon_b), "COMPAT")
                    human_click_bounds(icon_b, label="纯图标关闭-" + corner_tag)
                    STATS["icon_closes"] += 1
                    sleep_s(2.2)
                    continue

            # 7) v2 多角落相对比例兜底轮换（带随机抖动，避免反复点同一个死像素）
            zone_name, zx, zy = fallback_tracker.next_zone(SCREEN_W, SCREEN_H)
            log("奖励已达成但未识别到关闭按钮，轮换点击兜底区 [{}]".format(zone_name), "COMPAT")
            human_click_point(zx, zy, label="兜底关闭-" + zone_name, jitter=True)
            sleep_s(2.0)
            continue

        # 4e. v2 双模式异常停滞检测（倒计时冻结 + 黑屏/静止试玩 WebView 卡死）
        cur_cd = extract_countdown_sec(items, top_bar_max_y)
        last_cd_val = cur_cd
        now_ts = time.time()
        stall_kind, stalled_sec = stall_detector.update(now_ts, cur_cd, items)
        if stall_kind and stall_recover_count < 4:
            stall_recover_count += 1
            STATS["stalls_recovered"] += 1
            log(
                "检测到广告异常停滞 [{}] 已持续 {:.1f}s（第{}次恢复）".format(
                    stall_kind, stalled_sec, stall_recover_count
                ),
                "RECOVER",
            )
            if stall_kind == "countdown_frozen":
                recover_btn = (
                    ocr_match(items, r"继续观看|留下看看|继续体验|暂不|取消|知道了|我知道了")
                    or ocr_match(items, compat.PLAYABLE_NUDGE_RE.pattern)
                    or ocr_match(items, r"残忍离开", min_y=ry(0.55))
                    or ocr_match(items, r"点击跳转|点击浏览|去看看|立即查看", min_y=ry(0.35), max_y=ry(0.85))
                )
                if recover_btn:
                    click_ocr(recover_btn, "倒计时停滞恢复")
                    sleep_s(2.5)
                    continue
            else:
                # black_screen / static_screen：优先试玩安全轻触，其次角落纯图标关闭，最后返回键兜底
                nudge = ocr_match(items, compat.PLAYABLE_NUDGE_RE.pattern)
                if nudge:
                    click_ocr(nudge, "试玩卡死轻触恢复")
                    sleep_s(2.2)
                    continue
                # 走到这里说明奖励尚未达成（已达成时上面的关闭流程会 continue）。
                # 正常播放中的视频广告经常长时间没有文字或文字不变，OCR 指纹静止并不等于卡死；
                # 此时点角落图标或按返回键会提前关闭/退出广告导致拿不到奖励，因此只记录、不点击，
                # 交给后面的 35s/45s 超时兜底与 95s 总超时处理。
                log("奖励尚未达成，静止/黑屏画面不做关闭或返回操作，继续等待", "RECOVER")

        # 4f. 超时兜底：仅当超过 45 秒，或超过 35 秒且顶栏已无倒计时数字时，才尝试点击顶栏跳过/关闭
        elapsed_play = time.time() - start_ts
        if elapsed_play > 45 or (elapsed_play > 35 and cur_cd is None):
            close_node, close_id = find_first_node_by_ids(AD_CLOSE_IDS)
            if close_node is not None:
                ntxt = str(getattr(close_node, "text", "") or "")
                if not re.search(r"\d+\s*[sS秒]", ntxt) or elapsed_play > 55:
                    log("播放超 {:.0f}s，尝试点击原生关闭 [{}]".format(elapsed_play, close_id))
                    click_node(close_node, "超时原生关闭-" + close_id)
                    sleep_s(2.5)
                    continue
            skip_btn = ocr_match(items, r"跳过|关闭", max_y=top_bar_max_y)
            if skip_btn:
                txt = str(skip_btn.get("text", "")).strip()
                log("播放超 {:.0f}s 且无倒计时，尝试点击顶栏 [{}]".format(elapsed_play, txt))
                if "跳过" in txt and len(txt) > 4:
                    human_click_point(rx(0.889), int(skip_btn.get("center_y", ry(0.074))), "超时顶栏跳过区")
                else:
                    click_ocr(skip_btn, "超时尝试关闭")
                sleep_s(2.5)
                continue

        sleep_s(2.0)

    log("警告：{} 超时 ({}s)，尝试强制拉回主界面".format(tag, cfg.AD_MAX_TIMEOUT_SEC))
    bring_anime_to_front(2.5)
    return False


def reached_ad_limit():
    return cfg.MAX_ADS_PER_RUN > 0 and STATS["ads_watched"] >= cfg.MAX_ADS_PER_RUN


def scroll_task_page(direction="down"):
    if direction == "down":
        human_swipe(rx(0.5), ry(0.80), rx(0.5), ry(0.32), 420, "任务页下滑")
    else:
        human_swipe(rx(0.5), ry(0.32), rx(0.5), ry(0.80), 420, "任务页上滑")
    sleep_s(1.5)


# ============== 启动防缓存：切换底部导航栏刷新任务中心 ==============

_BOTTOM_TAB_RATIO = {"首页": 0.125, "新片": 0.375, "任务": 0.625, "我的": 0.875}


def _find_bottom_tab(label):
    """查找底部导航栏上的 Tab 文本控件（必须位于屏幕底部区域，避免误匹配页面内容）"""
    for n in find_all_nodes_text("^{}$".format(label)):
        p = node_center(n)
        if p and p[1] > ry(0.88):
            return n
    return None


def click_bottom_tab(label):
    """点击底部导航栏 Tab：优先按文本控件定位，找不到时按屏幕比例兜底（4 个 Tab 等分）"""
    node = _find_bottom_tab(label)
    p = node_center(node) if node else None
    if p:
        x, y = p[0], p[1] - max(15, ry(0.011))
        how = "控件"
    else:
        x, y = rx(_BOTTOM_TAB_RATIO.get(label, 0.625)), ry(0.966)
        how = "比例兜底"
    human_click_point(x, y, "底部Tab-" + label)
    log("点击底部「{}」Tab（{}）: ({}, {})".format(label, how, x, y))
    sleep_s(2.5)
    return True


def _task_center_state_snapshot():
    """抓取任务中心当前可见的关键状态文本，用于对比刷新前后是否变化"""
    keys = []
    pats = (r"已连签.*", r"今日已签到.*", r"^今天$", r"^第\d+天$", r"今日已看\s*\d+\s*/\s*\d+",
            r"^签到$", r"^翻倍$", r"^看视频\s*\+\d+.*", r"^已签到$", r"^\s*\(\d+/\d+\)\s*$",
            r"今日已观看.*", r"^\d{3,7}$")
    for n in _all_nodes():
        t = str(getattr(n, "text", "") or "").strip()
        if not t:
            continue
        for p in pats:
            if re.search(p, t):
                keys.append(t)
                break
    return sorted(keys)


def refresh_task_center_by_tabs():
    """
    启动防缓存：App 隔夜停留在任务中心时，页面可能仍显示刷新前的旧状态
    （实测：手动签到成功后，停留的任务中心仍显示「今天 +120」「签到」，
    切到首页再切回任务后才显示「今日已签到」「看视频 +120」）。
    因此首次进入任务中心后，主动切到底部「首页」（失败再试「我的」「新片」），
    再切回「任务」，强制任务中心重新加载当天最新状态，然后回到顶部。
    全部通过底部 Tab 文本控件定位 + 屏幕比例兜底，兼容不同分辨率。
    """
    dismiss_common_popups(in_player=False)
    if not is_on_task_center():
        if not ensure_task_center():
            log("启动防缓存：未能进入任务中心，跳过底部导航刷新")
            return False
    before = _task_center_state_snapshot()
    switched = None
    for label in ("首页", "首页", "我的", "新片"):
        dismiss_common_popups(in_player=False)
        click_bottom_tab(label)
        sleep_s(1.0)
        dismiss_common_popups(in_player=False)
        if not is_on_task_center():
            switched = label
            break
        log("启动防缓存：点击「{}」后仍在任务中心，继续尝试切离".format(label))
    if not switched:
        log("启动防缓存：未能切离任务中心，仍继续尝试切回「任务」")
    click_bottom_tab("任务")
    sleep_s(1.5)
    dismiss_common_popups(in_player=False)
    ok = is_on_task_center()
    if not ok:
        ok = ensure_task_center()
    if not ok:
        log_screen_diagnostics("启动防缓存-切回任务失败")
        cold_restart_anime_app("启动防缓存切回任务失败")
        ok = ensure_task_center(max_retry=8)
    if ok:
        scroll_task_to_top()
    after = _task_center_state_snapshot()
    log("启动防缓存：已切换底部「{}」再切回「任务」，任务中心={}，刷新前状态={}，刷新后状态={}".format(
        switched or "未切离", ok, before, after))
    if before and after and before != after:
        log("启动防缓存：任务中心状态在切换底部导航后发生变化，说明原页面为未刷新的旧状态")
    return ok


# ============== 结束收尾：退出动漫共和国并清理其进程 ==============

def _press_home():
    for fn in (lambda: action.Key.home(), lambda: action.home()):
        try:
            fn()
            return True
        except Exception:
            continue
    return False


def _press_recents():
    for fn in (lambda: action.Key.recents(), lambda: action.recents()):
        try:
            fn()
            return True
        except Exception:
            continue
    return False


def _shell_text(cmd):
    """尝试通过 AScript 内置 shell 执行命令，返回输出文本；不可用时返回 None"""
    try:
        res = system.shell(cmd)
    except Exception:
        return None
    if res is None:
        return None
    # AScript 的 shell 不可用时返回 code=-1 / error=['Shell died (or access was not granted)']、res=[]，
    # 此时必须视为「无法检测」(None)，否则会被误判为进程不存在而跳过强行停止。
    code = getattr(res, "code", 0)
    if isinstance(code, int) and code != 0:
        return None
    err = getattr(res, "error", None)
    if err:
        return None
    out = getattr(res, "res", res)
    if isinstance(out, (list, tuple)):
        out = "\n".join(str(x) for x in out)
    return str(out)


def _pkg_process_alive(pkg):
    """检测指定包名进程是否存活：True/False；无法检测时返回 None"""
    out = _shell_text("ps -A -o NAME")
    if out is not None and not out.strip():
        out = None
    if out is None or (pkg not in out and "airscript" not in out and "system_server" not in out):
        out2 = _shell_text("pidof " + pkg)
        if out2 is None:
            return None
        out2 = out2.strip()
        if not out2:
            return False
        return bool(re.search(r"\d+", out2))
    for line in out.splitlines():
        name = line.strip().split()[-1] if line.strip() else ""
        if name == pkg or name.startswith(pkg + ":"):
            return True
    return False


def _node_enabled(node):
    try:
        v = getattr(node, "enabled", None)
        if v is None:
            return True
        return bool(v)
    except Exception:
        return True


_FORCE_STOP_LABELS = ("强行停止", "强制停止", "结束运行", "停止运行", "强制结束")


def _find_force_stop_button():
    for label in _FORCE_STOP_LABELS:
        for n in find_all_nodes_text("^" + label + "$"):
            if node_center(n):
                return n, label
        for n in find_all_nodes_text(label):
            t = str(getattr(n, "text", "") or "")
            if node_center(n) and "？" not in t and "?" not in t and len(t) <= 6:
                return n, label
    return None, ""


def _on_app_info_page():
    if find_node_text("^应用信息$") or find_node_desc("^应用信息$"):
        return True
    if find_node_text("^卸载$") and _find_force_stop_button()[0] is not None:
        return True
    return False


def _stop_via_app_info():
    """
    通用无 root 方案：打开动漫共和国的「应用信息」页，点击「强行停止」（各 ROM 文案兼容），
    并在确认弹窗中确认。只在确认当前页面是「动漫共和国」的应用信息页后才点击，绝不点「卸载」。
    """
    try:
        system.open_app_setting(cfg.APP_PKG)
    except Exception as e:
        log("退出清理：打开应用信息页失败: {}".format(type(e).__name__))
        return False
    sleep_s(2.5)
    page_ok = False
    for _ in range(4):
        if _on_app_info_page():
            page_ok = True
            break
        sleep_s(1.0)
    if not page_ok:
        log("退出清理：未识别到应用信息页")
        return False
    app_name = str(getattr(cfg, "APP_NAME", "动漫共和国"))
    if not (find_node_text("^" + re.escape(app_name) + "$") or find_node_text(app_name)):
        log("退出清理：应用信息页未显示「{}」，为避免误操作不点击".format(app_name))
        return False
    btn, label = _find_force_stop_button()
    if btn is None:
        # 部分 ROM 需要向下滚动才能看到停止按钮
        human_swipe(rx(0.5), ry(0.75), rx(0.5), ry(0.35), 400, "应用信息下滑")
        sleep_s(1.2)
        btn, label = _find_force_stop_button()
    if btn is None:
        log("退出清理：应用信息页未找到「强行停止」按钮")
        return False
    if not _node_enabled(btn):
        log("退出清理：「{}」按钮不可点击，动漫共和国已不在运行".format(label))
        return True
    click_node(btn, "应用信息-" + label)
    sleep_s(1.5)
    # 确认弹窗：优先点与停止同义的按钮，其次「确定」；绝不点「取消」
    for _ in range(3):
        confirm = None
        for t in _FORCE_STOP_LABELS + ("确定", "确认", "OK"):
            for n in find_all_nodes_text("^" + t + "$"):
                p = node_center(n)
                if p and p[1] > ry(0.30):
                    confirm = n
                    break
            if confirm is not None:
                break
        if confirm is None:
            break
        # 若页面已回到应用信息且没有弹窗（停止按钮仍在且没有取消按钮），不再点击
        if not (find_node_text("^取消$") or find_node_text("强行停止.*[?？]") or find_node_text("要.*停止")):
            break
        click_node(confirm, "强行停止-确认")
        sleep_s(1.5)
    btn2, label2 = _find_force_stop_button()
    if btn2 is not None and not _node_enabled(btn2):
        log("退出清理：已通过应用信息页「{}」停止动漫共和国".format(label2))
        return True
    alive = _pkg_process_alive(cfg.APP_PKG)
    if alive is False:
        log("退出清理：已通过应用信息页停止动漫共和国（进程已不存在）")
        return True
    log("退出清理：应用信息页强行停止后状态未确认（按钮可用={}，进程存活={}）".format(
        _node_enabled(btn2) if btn2 is not None else "未找到", alive))
    return alive is False


def _clear_via_recents():
    """
    兜底方案：打开最近任务，定位「动漫共和国」卡片并向上滑动清除。
    只滑动目标卡片，绝不点击「全部清除」，避免清掉 AScript 自身。
    """
    if not _press_recents():
        return False
    sleep_s(2.0)
    app_name = str(getattr(cfg, "APP_NAME", "动漫共和国"))
    for attempt in range(5):
        target = None
        cands = []
        try:
            cands += list(find_all_nodes_text(app_name) or [])
        except Exception:
            pass
        try:
            n = find_node_desc(".*" + app_name + ".*")
            if n:
                cands.append(n)
        except Exception:
            pass
        for n in cands:
            b = _node_bounds(n)
            if b and (b[2] - b[0]) >= rx(0.35) and (b[3] - b[1]) >= ry(0.20):
                target = b
                break
        if target:
            cx = (target[0] + target[2]) // 2
            cy = (target[1] + target[3]) // 2
            human_swipe(cx, cy, cx, max(ry(0.05), target[1] - ry(0.10)), 340, "最近任务上滑清理")
            log("退出清理：最近任务中上滑清除「{}」卡片".format(app_name))
            sleep_s(1.5)
            _press_home()
            sleep_s(1.0)
            return True
        # 目标卡片不在中间：横向滑动切换卡片（按比例，从右向左）
        human_swipe(rx(0.80), ry(0.50), rx(0.25), ry(0.50), 360, "最近任务左滑")
        sleep_s(1.2)
    log("退出清理：最近任务中未定位到「{}」卡片".format(app_name))
    _press_home()
    return False


def exit_and_clear_anime_background():
    """
    脚本结束后退出动漫共和国并清理其进程（不会影响 AScript 自身 com.aojoy.airscript）。
    顺序：回到桌面 -> （若有权限）shell am force-stop -> 应用信息页「强行停止」 -> 最近任务定向滑动清除。
    """
    log("=== 收尾：退出动漫共和国并清理后台 ===")
    try:
        dismiss_common_popups(in_player=False)
    except Exception:
        pass
    _press_home()
    sleep_s(1.5)

    alive = _pkg_process_alive(cfg.APP_PKG)
    log("退出清理：清理前动漫共和国进程存活={}".format(alive))
    if alive is not False:
        out = _shell_text("am force-stop " + cfg.APP_PKG)
        if out is not None:
            sleep_s(1.5)
            alive = _pkg_process_alive(cfg.APP_PKG)
            log("退出清理：尝试 shell am force-stop 后进程存活={}（输出: {}）".format(alive, (out or "").strip()[:80]))
    if alive is not False:
        if _stop_via_app_info():
            alive = False
    if alive is not False:
        _clear_via_recents()
        alive = _pkg_process_alive(cfg.APP_PKG)

    _press_home()
    sleep_s(1.0)
    anime_alive = _pkg_process_alive(cfg.APP_PKG)
    as_alive = _pkg_process_alive(cfg.ASCRIPT_PKG)
    log("退出清理完成：动漫共和国进程存活={}，AScript 进程存活={}".format(anime_alive, as_alive))
    return anime_alive is False



def _calendar_today_state():
    """
    任务中心顶部签到日历判断今天是否已签到，返回 True / False / None（无法判断）。
    - 顶部文案「今日已签到，可观看视频金币翻倍领取」=> 已签
    - 顶部文案「已连签 N 天…」=> 未签
    - 日历中标签为「今天」的那一格：下方是「已签」=> 已签；下方是「+120」等奖励 => 未签
    - 已签到后「今天」会变成「第N天」，此时若日历里没有「今天」且有「第N天」为已签，结合顶部文案判断
    注意：不能用「已连签 N 天」对应的「第N天」下方是否「已签」来判断——未签到时第 N 天是昨天，
    昨天必然是「已签」，旧逻辑因此把未签到误判为已签到。
    """
    if find_node_text("今日已签到"):
        return True
    today = find_node_text("^今天$")
    tp = node_center(today) if today else None
    if tp:
        for n in _all_nodes():
            t = str(getattr(n, "text", "") or "").strip()
            p = node_center(n)
            if not p or abs(p[0] - tp[0]) > rx(0.06) or p[1] <= tp[1] or p[1] > tp[1] + ry(0.10):
                continue
            if t == "已签":
                return True
            if re.match(r"^\+\s*\d+", t):
                return False
        return False
    if find_node_text("已连签"):
        return False
    return None


def _calendar_shows_today_signed():
    return _calendar_today_state() is True


def _daily_checkin_row_button():
    """
    日常任务列表中「每日签到」那一行右侧按钮，返回 (状态, 节点)：
    状态: sign=「签到」(未签到) / double=「翻倍」「看视频 +120」等(已签到但翻倍未领) /
          done=「已签到」「已完成」等(签到与翻倍均完成) / None=该行不可见或未识别
    """
    title = None
    for n in find_all_nodes_text("^每日签到$"):
        p = node_center(n)
        # 日常任务列表里的「每日签到」位于左侧偏中；顶部签到卡片标题在最左侧，排除
        if p and p[0] > rx(0.18) and ry(0.10) < p[1] < ry(0.92):
            title = n
            break
    if title is None:
        if find_node_text("每日签到领金币"):
            title = find_node_text("每日签到领金币")
        else:
            return None, None
    tp = node_center(title)
    if not tp:
        return None, None
    tol = max(70, ry(0.06))
    best = None
    for n in _all_nodes():
        t = str(getattr(n, "text", "") or "").strip()
        p = node_center(n)
        if not t or not p or p[0] < rx(0.62) or abs(p[1] - tp[1]) > tol:
            continue
        state = None
        if t == "签到" or t == "立即签到":
            state = "sign"
        elif t == "翻倍" or re.match(r"^看视频\s*\+?\d*", t) or "翻倍" in t:
            state = "double"
        elif t in ("已签到", "已完成", "已领取", "明日再来"):
            state = "done"
        if state:
            if best is None or abs(p[1] - tp[1]) < best[2]:
                best = (state, n, abs(p[1] - tp[1]))
    if best:
        return best[0], best[1]
    return None, None


def _locate_daily_checkin_row():
    """滚动任务中心直到日常任务「每日签到」行可见，返回 (状态, 节点)"""
    state, node = _daily_checkin_row_button()
    if state:
        return state, node
    for _ in range(2):
        scroll_task_page("down")
        state, node = _daily_checkin_row_button()
        if state:
            return state, node
    for _ in range(3):
        scroll_task_page("up")
        state, node = _daily_checkin_row_button()
        if state:
            return state, node
    return None, None


def _mark_checkin_already_done(reason):
    log("今日已完成签到及翻倍（{}），跳过".format(reason))
    STATS["checkin_done"] = True
    STATS["checkin_double_done"] = True
    STATS["checkin_already_done"] = True


def _do_checkin_double(node, label):
    click_node(node, label)
    sleep_s(2.5)
    # 有的版本点击后先弹出「看视频再领」确认弹窗
    again = find_node_text("看视频再领")
    if again:
        click_node(again, "弹窗-看视频再领")
    ok = watch_reward_ad("签到翻倍广告")
    if ok:
        STATS["checkin_double_done"] = True
    sleep_s(2.0)
    dismiss_home_or_checkin_popup()
    dismiss_common_popups(in_player=False)
    if not ok and not reached_ad_limit():
        # 翻倍入口若只弹出了插屏等非激励广告，回到任务中心后重试一次
        ensure_task_center()
        dismiss_common_popups(in_player=False)
        st_retry, node_retry = _locate_daily_checkin_row()
        if st_retry == "double" and node_retry is not None:
            log("签到翻倍尚未领取，重新点击翻倍入口重试一次")
            click_node(node_retry, "签到卡片-翻倍(重试)")
            sleep_s(2.5)
            again = find_node_text("看视频再领")
            if again:
                click_node(again, "弹窗-看视频再领(重试)")
            if watch_reward_ad("签到翻倍广告(重试)"):
                STATS["checkin_double_done"] = True
            sleep_s(2.0)
            dismiss_home_or_checkin_popup()
            dismiss_common_popups(in_player=False)


def do_daily_checkin():
    """任务组 1：每日签到 + 签到后「看视频再领」翻倍广告"""
    if not cfg.ENABLE_CHECKIN:
        return
    log("=== [1/3] 检查每日签到与签到翻倍 ===")
    dismiss_common_popups(in_player=False)
    if not ensure_task_center():
        log("未能进入任务中心，跳过签到")
        return

    state, node = _locate_daily_checkin_row()
    cal = _calendar_today_state()
    log("签到状态检测：日常任务「每日签到」行按钮={}，顶部日历={}".format(
        state or "未识别", {True: "已签", False: "未签", None: "未知"}[cal]))

    if state == "done":
        _mark_checkin_already_done("日常任务卡片「已签到」")
        return

    if state == "double":
        STATS["checkin_done"] = True
        if reached_ad_limit():
            log("已达到本次广告上限，跳过签到翻倍")
            return
        log("今日已签到，翻倍尚未领取，开始领取签到翻倍")
        _do_checkin_double(node, "签到卡片-翻倍")
        st2, _ = _locate_daily_checkin_row()
        if st2 == "done":
            STATS["checkin_double_done"] = True
        log("签到翻倍处理后，日常任务「每日签到」行按钮={}".format(st2 or "未识别"))
        return

    if state is None and cal is True:
        _mark_checkin_already_done("顶部显示今日已签到")
        return

    if state == "sign":
        click_node(node, "日常任务-签到")
        sleep_s(2.5)
    else:
        scroll_task_to_top()
        today_node = find_node_text("^今天$")
        if today_node and cal is False:
            click_node(today_node, "签到日历-今天")
            sleep_s(2.5)
        else:
            log("未找到签到入口，签到状态未确认")
            return

    if find_node_text("恭喜获得金币") and find_node_text("看视频再领"):
        STATS["checkin_done"] = True
    else:
        btn_now = find_node_text("立即签到")
        if btn_now:
            click_node(btn_now, "弹窗-立即签到")
            STATS["checkin_done"] = True
            sleep_s(3.0)

    btn_video_again = find_node_text("看视频再领")
    if btn_video_again and not reached_ad_limit():
        STATS["checkin_done"] = True
        click_node(btn_video_again, "弹窗-看视频再领")
        if watch_reward_ad("签到翻倍广告"):
            STATS["checkin_double_done"] = True
        sleep_s(2.0)
        dismiss_home_or_checkin_popup()
        return

    dismiss_home_or_checkin_popup()
    dismiss_common_popups(in_player=False)
    # 签到后翻倍入口可能变成日常任务行的「看视频 +120」按钮
    st2, node2 = _locate_daily_checkin_row()
    if st2 in ("sign", "double", "done"):
        STATS["checkin_done"] = True
    if st2 == "double" and not reached_ad_limit():
        log("签到完成，日常任务行出现翻倍按钮，继续领取签到翻倍")
        _do_checkin_double(node2, "签到卡片-翻倍")
        st3, _ = _locate_daily_checkin_row()
        if st3 == "done":
            STATS["checkin_double_done"] = True
    elif st2 == "done":
        STATS["checkin_double_done"] = True
    elif st2 == "sign":
        STATS["checkin_done"] = False
        log("签到后日常任务行仍显示「签到」，签到未确认成功")


def do_svip_videos():
    """任务组 2：看视频 领SVIP 尊享（共 3 条）"""
    if not cfg.ENABLE_SVIP_VIDEOS:
        return
    log("=== [2/3] 检查「看视频 领SVIP 尊享」===")
    dismiss_common_popups(in_player=False)
    if not ensure_task_center():
        log("未能进入任务中心，跳过「看视频 领SVIP 尊享」")
        return

    for round_idx in range(1, 7):
        if reached_ad_limit():
            log("已达到本次试跑广告上限 ({})，停止 SVIP 任务".format(cfg.MAX_ADS_PER_RUN))
            return

        if not ensure_task_center():
            return
        dismiss_common_popups(in_player=False)

        if not find_node_text("领SVIP"):
            scroll_task_page("up")
            if not find_node_text("领SVIP"):
                scroll_task_page("down")

        if find_node_text(r"今日已看\s*3\s*/\s*3") or _svip_cards_all_claimed():
            log("「看视频 领SVIP 尊享」今日已完成 (3/3)，跳过")
            if round_idx == 1:
                STATS["svip_already_done"] = True
            STATS["svip_done"] = True
            return

        svip_header = find_node_text("领SVIP")
        header_y = node_center(svip_header)[1] if svip_header and node_center(svip_header) else ry(0.30)
        btns = find_all_nodes_text("^看视频$")
        target = None
        for b in btns:
            pos = node_center(b)
            if pos and header_y < pos[1] < header_y + ry(0.22):
                target = b
                break

        if not target:
            prog = find_node_text(r"今日已看\s*\d+\s*/\s*3")
            prog_txt = str(getattr(prog, "text", "") or "") if prog else ""
            if prog_txt and not re.search(r"3\s*/\s*3", prog_txt):
                log("SVIP 显示「{}」但未找到「看视频」按钮，不判定完成，稍后重试".format(prog_txt))
                scroll_task_page("up")
                sleep_s(1.0)
                continue
            if not find_node_text("领SVIP"):
                log("未看到 SVIP 卡片，不判定完成，稍后重试")
                continue
            if _svip_cards_all_claimed():
                log("「看视频 领SVIP 尊享」3 张卡均已领取，今日已完成")
                if round_idx == 1:
                    STATS["svip_already_done"] = True
                STATS["svip_done"] = True
                return
            log("未找到可用的 SVIP「看视频」按钮，且未确认已全部领取，本轮不判定完成")
            return

        before_svip = _svip_progress()
        click_node(target, "SVIP看视频(第{}轮)".format(round_idx))
        ad_ok = watch_reward_ad("SVIP 广告 #{}".format(round_idx))
        if ad_ok:
            STATS["svip_watched"] += 1
        else:
            sleep_s(1.2)
            ensure_task_center()
            after_svip = _svip_progress()
            progressed = (
                before_svip is not None
                and after_svip is not None
                and before_svip[0] == after_svip[0]
                and after_svip[1] > before_svip[1]
            )
            if progressed:
                log("SVIP 插屏广告关闭后进度已推进 ({} -> {})，计入本轮完成".format(before_svip, after_svip), "COMPAT")
                STATS["svip_watched"] += 1
                STATS["interstitial_counted"] += 1
        pause = hz.sample_inter_ad_pause(
            getattr(cfg, "INTER_AD_PAUSE_MIN_SEC", 2.5),
            getattr(cfg, "INTER_AD_PAUSE_MAX_SEC", 6.2),
        ) if getattr(cfg, "ENABLE_HUMANIZE", True) else 2.0
        log("广告间自然冷却 {:.2f}s".format(pause), "PACE")
        sleep_exact(pause)

    if not STATS.get("svip_done") and ensure_task_center():
        if find_node_text(r"今日已看\s*3\s*/\s*3") or _svip_cards_all_claimed():
            STATS["svip_done"] = True



def _node_bounds(node):
    """返回控件 (left, top, right, bottom)，读不到返回 None"""
    if node is None:
        return None
    for attr in ("rect", "bounds"):
        r = getattr(node, attr, None)
        if r is None:
            continue
        if all(hasattr(r, k) for k in ("left", "top", "right", "bottom")):
            if r.right > r.left and r.bottom > r.top:
                return int(r.left), int(r.top), int(r.right), int(r.bottom)
        if isinstance(r, (list, tuple)) and len(r) == 4 and r[2] > r[0] and r[3] > r[1]:
            return int(r[0]), int(r[1]), int(r[2]), int(r[3])
    return None


def _svip_progress():
    """读取 SVIP 任务自身进度，返回 (来源, 数值)；读不到返回 None。
    优先用「今日已看 n/3」；否则数 SVIP 标题下方区域内的「已领取」卡片数。
    不统计屏幕上其它任务的「已领取」/「已完成」，避免把别的任务状态变化误当成 SVIP 进度推进。"""
    prog = find_node_text(r"今日已看\s*\d+\s*/\s*3")
    if prog is not None:
        m = re.search(r"今日已看\s*(\d+)\s*/\s*3", str(getattr(prog, "text", "") or ""))
        if m:
            return ("today", int(m.group(1)))
    header = find_node_text("领SVIP")
    hp = node_center(header) if header else None
    if not hp:
        return None
    claimed = 0
    for n in find_all_nodes_text("^已领取$"):
        p = node_center(n)
        if p and hp[1] < p[1] < hp[1] + ry(0.20):
            claimed += 1
    return ("claimed", claimed)


def _svip_cards_all_claimed():
    """SVIP 标题下方的 3 张奖励卡均为「已领取」时视为今日已完成"""
    header = find_node_text("领SVIP")
    hp = node_center(header) if header else None
    if not hp:
        return False
    claimed = 0
    for n in find_all_nodes_text("^已领取$"):
        p = node_center(n)
        if p and hp[1] < p[1] < hp[1] + ry(0.20):
            claimed += 1
    return claimed >= 3


def _coin_row_progress():
    """读取「看广告领金币」同一行的进度 (n/3)，返回 n；读不到返回 None（不拿其它任务的 x/3 比较）"""
    title = find_node_text("^看广告领金币$") or find_node_text("看广告领金币")
    tp = node_center(title) if title else None
    if not tp:
        return None
    tol = max(65, ry(0.06))
    best = None
    for n in find_all_nodes_text(r"\(?\s*\d+\s*/\s*3\s*\)?"):
        p = node_center(n)
        if not p or abs(p[1] - tp[1]) >= tol:
            continue
        m = re.search(r"(\d+)\s*/\s*3", str(getattr(n, "text", "") or ""))
        if m:
            val = int(m.group(1))
            if best is None or p[0] < best[0]:
                best = (p[0], val)
    return best[1] if best else None


def _coin_row_done():
    """「看广告领金币」同一行显示 (3/3) 或右侧为「已完成」/「已领取」"""
    title = find_node_text("^看广告领金币$") or find_node_text("看广告领金币")
    tp = node_center(title) if title else None
    if not tp:
        return False
    tol = max(65, ry(0.06))
    for n in find_all_nodes_text(r"\(?\s*3\s*/\s*3\s*\)?"):
        p = node_center(n)
        if p and abs(p[1] - tp[1]) < tol and p[0] < rx(0.65):
            return True
    for label in ("已完成", "已领取", "已发放"):
        for n in find_all_nodes_text("^" + label + "$"):
            p = node_center(n)
            if p and p[0] > rx(0.65) and abs(p[1] - tp[1]) < max(55, ry(0.055)):
                return True
    return False


def find_row_button_by_title(title_text, btn_text="去观看"):
    """
    在「日常任务」列表中，根据任务标题的 Y 坐标精确匹配同一行右侧按钮，
    严格避免误点排除任务（如「看广告补充投屏时长」「看广告解锁下载」「看视频领奖励」）。
    """
    title_node = find_node_text(title_text)
    if not title_node:
        return None
    t_pos = node_center(title_node)
    if not t_pos:
        return None
    ty = t_pos[1]
    btns = find_all_nodes_text("^{}$".format(btn_text))
    best = None
    best_dy = 9999
    for b in btns:
        b_pos = node_center(b)
        if not b_pos:
            continue
        dy = abs(b_pos[1] - ty)
        if dy < max(55, ry(0.055)) and b_pos[0] > rx(0.65) and dy < best_dy:
            best = b
            best_dy = dy
    return best


def do_coin_ads():
    """任务组 3：看广告领金币（共 3 条，每次 +200 金币）"""
    if not cfg.ENABLE_COIN_ADS:
        return
    log("=== [3/3] 检查「看广告领金币」===")
    dismiss_common_popups(in_player=False)
    if not ensure_task_center():
        log("未能进入任务中心，跳过「看广告领金币」")
        return

    for round_idx in range(1, 7):
        if reached_ad_limit():
            log("已达到本次试跑广告上限 ({})，停止金币广告任务".format(cfg.MAX_ADS_PER_RUN))
            return

        if not ensure_task_center():
            return
        dismiss_common_popups(in_player=False)

        if not find_node_text("看广告领金币"):
            scroll_task_page("down")
            if not find_node_text("看广告领金币"):
                scroll_task_page("up")

        if _coin_row_done():
            log("「看广告领金币」今日已完成 (3/3)，跳过")
            if round_idx == 1:
                STATS["coin_already_done"] = True
            STATS["coin_done"] = True
            return

        btn = find_row_button_by_title("看广告领金币", "去观看")
        if not find_node_text("看广告领金币"):
            log("未找到「看广告领金币」任务行，不判定完成")
            return

        if not btn:
            if _coin_row_done():
                log("「看广告领金币」今日已完成 (3/3)，跳过")
                if round_idx == 1:
                    STATS["coin_already_done"] = True
                STATS["coin_done"] = True
                return
            log("「看广告领金币」行可见但未找到「去观看」，且未显示完成状态，不判定完成")
            return

        title_node = find_node_text("看广告领金币")
        t_pos = node_center(title_node) if title_node else None
        if t_pos:
            for p_node in find_all_nodes_text(r"\(3/3\)"):
                p_pos = node_center(p_node)
                if p_pos and abs(p_pos[1] - t_pos[1]) < max(65, ry(0.06)):
                    log("「看广告领金币」已达成 (3/3)，完成！")
                    if round_idx == 1:
                        STATS["coin_already_done"] = True
                    STATS["coin_done"] = True
                    return

        before_coin_prog = _coin_row_progress()
        click_node(btn, "看广告领金币-去观看(第{}轮)".format(round_idx))
        ad_ok = watch_reward_ad("金币广告 #{}".format(round_idx))
        if ad_ok:
            STATS["coin_ads_watched"] += 1
        else:
            sleep_s(1.2)
            ensure_task_center()
            after_coin_prog = _coin_row_progress()
            progressed = (
                before_coin_prog is not None
                and after_coin_prog is not None
                and after_coin_prog > before_coin_prog
            )
            if progressed or (before_coin_prog is not None and before_coin_prog < 3 and _coin_row_done()):
                log("金币插屏广告关闭后进度已推进 ({} -> {})，计入本轮完成".format(before_coin_prog, after_coin_prog), "COMPAT")
                STATS["coin_ads_watched"] += 1
                STATS["interstitial_counted"] += 1
        if getattr(cfg, "ENABLE_HUMANIZE", True) and hz.should_do_micro_browse(getattr(cfg, "MICRO_BROWSE_PROB", 0.22)):
            log("执行一次自然微浏览（轻滑任务页）", "PACE")
            human_swipe(rx(0.5), ry(0.64), rx(0.5), ry(0.50), 380, "微浏览-下")
            sleep_s(0.9)
            human_swipe(rx(0.5), ry(0.50), rx(0.5), ry(0.64), 380, "微浏览-回")
        pause = hz.sample_inter_ad_pause(
            getattr(cfg, "INTER_AD_PAUSE_MIN_SEC", 2.5),
            getattr(cfg, "INTER_AD_PAUSE_MAX_SEC", 6.2),
        ) if getattr(cfg, "ENABLE_HUMANIZE", True) else 2.0
        log("广告间自然冷却 {:.2f}s".format(pause), "PACE")
        sleep_exact(pause)

    if not STATS.get("coin_done") and ensure_task_center():
        if _coin_row_done():
            STATS["coin_done"] = True



# ============== 可选任务：看视频领奖励（+60 金币，累计观看 60 分钟） ==============

def _cfg(name, default):
    return getattr(cfg, name, default)


def press_back():
    """返回上一页：优先 AScript 返回键，失败则点页面左上角「返回」控件"""
    for fn in (
        lambda: action.Key.back(),
        lambda: action.back(),
    ):
        try:
            fn()
            return True
        except Exception:
            continue
    back = find_node_desc("^返回$")
    if back:
        return click_node(back, "返回")
    human_click_point(rx(0.067), ry(0.069), "播放页返回")
    return True


def _node_desc(node):
    for attr in ("desc", "contentDescription", "content_desc"):
        v = getattr(node, attr, None)
        if v:
            return str(v)
    return ""


def _all_nodes():
    for mode in (0, 2):
        try:
            nodes = Selector(mode).find_all(300)
            if nodes:
                return list(nodes)
        except Exception:
            continue
    return []


def scroll_task_to_top():
    for _ in range(3):
        if find_node_text("^我的金币$") or find_node_desc("我的金币.*"):
            return True
        scroll_task_page("up")
    return bool(find_node_text("^我的金币$"))


def read_coin_balance():
    """回到任务中心顶部读取「我的金币」余额，读不到返回 None"""
    try:
        if not ensure_task_center():
            return None
        scroll_task_to_top()
        for n in _all_nodes():
            for txt in (str(getattr(n, "text", "") or ""), _node_desc(n)):
                m = re.search(r"我的金币\s*(\d+)", txt)
                if m:
                    return int(m.group(1))
        label = find_node_text("^我的金币$")
        lp = node_center(label) if label else None
        if lp:
            best = None
            for n in find_all_nodes_text(r"^\d+$"):
                p = node_center(n)
                if p and lp[1] < p[1] < lp[1] + ry(0.08) and abs(p[0] - lp[0]) < rx(0.25):
                    best = int(str(getattr(n, "text", "0")).strip())
                    break
            if best is not None:
                return best
        items = ocr_all(rect=[0, 0, SCREEN_W, ry(0.30)])
        for it in items:
            t = str(it.get("text", "")).strip()
            if re.fullmatch(r"\d{1,7}", t) and int(it.get("center_y", 0)) > ry(0.15):
                return int(t)
    except Exception as e:
        log("读取金币余额失败: {}".format(e))
    return None


def locate_watch_reward_card(max_scroll=4):
    """在任务中心找到「看视频领奖励」卡片，返回标题节点"""
    if not ensure_task_center():
        return None
    for i in range(max_scroll + 1):
        node = find_node_text("^看视频领奖励$")
        if node and node_center(node):
            p = node_center(node)
            if ry(0.12) < p[1] < ry(0.90):
                return node
        scroll_task_page("down")
    return find_node_text("^看视频领奖励$")


WATCH_REWARD_DONE_BUTTONS = ("已发放", "已完成", "已领取", "已完成领取")
WATCH_REWARD_BUTTONS = ("已发放", "已完成", "已领取", "已完成领取", "领取", "去观看")


def read_watch_reward_state():
    """
    读取「看视频领奖励」卡片状态：
    返回 dict(watched, target, button, button_node)；button 为 去观看/领取/已发放/已完成/已领取/""。
    满 60 分钟后奖励会自动发放，右侧按钮显示「已发放」。
    右侧按钮只在本卡片自身的纵向范围内查找（标题行到「今日已观看」行），
    避免串到上一行「看广告解锁下载」的「去观看」。
    """
    state = {"watched": None, "target": int(_cfg("WATCH_REWARD_TARGET_MINUTES", 60)), "button": "", "button_node": None}
    title = locate_watch_reward_card()
    if not title:
        log("未找到「看视频领奖励」卡片")
        return state
    tp = node_center(title)
    ty = tp[1] if tp else ry(0.82)
    tb = _node_bounds(title)
    title_top = tb[1] if tb else ty - max(15, ry(0.012))
    title_bottom = tb[3] if tb else ty + max(15, ry(0.012))

    prog_re = re.compile(r"今日已观看\s*(\d+)\s*/\s*(\d+)")
    prog_bounds = None
    prog_y = None
    near = max(90, ry(0.075))
    for n in _all_nodes():
        txt = str(getattr(n, "text", "") or "")
        m = prog_re.search(txt)
        if m:
            p = node_center(n)
            if p is None or (title_top - near * 0.3 <= p[1] <= title_bottom + near * 1.2):
                state["watched"] = int(m.group(1))
                state["target"] = int(m.group(2))
                prog_bounds = _node_bounds(n)
                prog_y = p[1] if p else None
                break
    if state["watched"] is None:
        for it in ocr_all():
            m = prog_re.search(str(it.get("text", ""))) or re.search(r"已观看\s*(\d+)\s*/\s*(\d+)", str(it.get("text", "")))
            if m:
                state["watched"] = int(m.group(1))
                state["target"] = int(m.group(2))
                break

    # 本卡片纵向范围：从标题顶部略向上，到「今日已观看」行底部略向下；
    # 找不到进度行时，按标题向下约一行副标题的高度估算。
    pad = max(10, ry(0.010))
    band_top = title_top - pad
    if prog_bounds:
        band_bottom = max(prog_bounds[3], title_bottom) + pad
    elif prog_y is not None and prog_y > ty:
        band_bottom = prog_y + max(16, ry(0.014)) + pad
    else:
        band_bottom = title_bottom + max(46, ry(0.040))

    def _in_card(bp):
        return bp and bp[0] > rx(0.65) and band_top <= bp[1] <= band_bottom

    best_dy = 9999
    for label in WATCH_REWARD_BUTTONS:
        for b in find_all_nodes_text("^" + label + "$"):
            bp = node_center(b)
            if not _in_card(bp):
                continue
            dy = abs(bp[1] - ty)
            if dy < best_dy:
                best_dy = dy
                state["button"] = label
                state["button_node"] = b
    if not state["button"]:
        items = ocr_all(rect=[rx(0.65), max(0, int(band_top)), SCREEN_W, min(SCREEN_H, int(band_bottom))])
        for label in WATCH_REWARD_BUTTONS:
            it = ocr_match(items, "^" + label + "$")
            if it:
                state["button"] = label
                break
    log("「看视频领奖励」状态: 今日已观看 {} / {} 分钟，按钮 [{}]".format(
        state["watched"], state["target"], state["button"] or "未识别"))
    return state


def _watch_reward_is_done(state):
    return state.get("button") in WATCH_REWARD_DONE_BUTTONS


def _watch_reward_full(state):
    w, t = state.get("watched"), state.get("target")
    return w is not None and t is not None and w >= t


def _record_watch_reward(state, suffix=""):
    if state.get("watched") is not None:
        STATS["watch_reward"] = "{}/{} 分钟".format(state["watched"], state["target"])
    if suffix:
        STATS["watch_reward"] = str(STATS.get("watch_reward", "")) + "（" + suffix + "）"


def claim_watch_reward(state):
    """进度已满时点击「领取」，并处理领取后的奖励弹窗"""
    btn = state.get("button_node")
    if btn is not None:
        click_node(btn, "看视频领奖励-领取")
    elif state.get("button") == "领取":
        title = find_node_text("^看视频领奖励$")
        tp = node_center(title) if title else None
        human_click_point(rx(0.823), tp[1] if tp else ry(0.83), "看番去观看兜底")
        log("点击「领取」兜底坐标")
    else:
        return False
    sleep_s(3.0)
    dismiss_home_or_checkin_popup()
    if find_node_text("恭喜获得金币"):
        dismiss_home_or_checkin_popup()
    return True


def is_on_player_page():
    return bool(find_node_text("^选集$")) and get_foreground_pkg() == cfg.APP_PKG


def goto_home_tab():
    dismiss_common_popups(in_player=False)
    tab = find_node_text("^首页$")
    p = node_center(tab) if tab else None
    if p and p[1] > ry(0.88):
        human_click_point(p[0], p[1] - max(15, ry(0.011)), "底部首页Tab")
    else:
        human_click_point(rx(0.125), ry(0.966), "底部首页Tab兜底")
    log("点击底部「首页」Tab")
    sleep_s(2.5)


def open_hot_rank_first():
    """在首页「热播榜」点击第一名，进入番剧播放页"""
    for attempt in range(5):
        if get_foreground_pkg() != cfg.APP_PKG:
            bring_anime_to_front(3.0)
            continue
        if is_on_player_page():
            return True
        if dismiss_common_popups(in_player=False):
            continue
        header = find_node_text("^热播榜$")
        hp = node_center(header) if header else None
        if not hp:
            # 可能还停在播放页以外的页面，或首页被滚动
            if find_node_text("^首页$"):
                goto_home_tab()
            else:
                press_back()
                sleep_s(2.0)
            continue
        target = None
        for n in find_all_nodes_text("^1$"):
            p = node_center(n)
            if p and hp[1] < p[1] < hp[1] + ry(0.12) and p[0] < rx(0.30):
                target = p
                break
        if target:
            cx, cy = target[0] + rx(0.07), target[1] + ry(0.10)
        else:
            cx, cy = hp[0] + rx(0.07), hp[1] + ry(0.16)
        log("点击首页「热播榜」第一名: ({}, {})".format(cx, cy))
        human_click_point(cx, cy, "控件中心")
        sleep_s(5.0)
        for _ in range(4):
            if is_on_player_page():
                title = find_node_text("^选集$")
                log("已进入热播榜第一名播放页")
                return True
            sleep_s(1.5)
    return is_on_player_page()


def _player_region_node_desc(pattern):
    rx_pat = re.compile(pattern)
    for n in _all_nodes():
        d = _node_desc(n)
        if d and rx_pat.search(d):
            p = node_center(n)
            if p and p[1] < ry(0.36):
                return n
    return None


def ensure_playback(paused_rounds):
    """
    播放页保活：处理暂停、找片源/加载失败、播前贴片、下一集提示等。
    返回更新后的 paused_rounds。
    """
    # 1. 加载失败 / 重试
    retry = find_node_text("重试|重新加载|点击刷新|刷新重试|重新获取")
    if retry:
        click_node(retry, "播放加载失败-重试")
        sleep_s(4.0)
        return 0

    # 2. 播完提示「下一集」「继续播放」
    nxt = find_node_text("^下一集$|^播放下一集$|^继续播放$")
    if nxt:
        p = node_center(nxt)
        if p and p[1] < ry(0.40):
            click_node(nxt, "播放下一集")
            sleep_s(4.0)
            return 0

    # 3. 播前贴片广告：只点「跳过」
    skip = find_node_text(r"跳过广告|^跳过$|跳过\s*\d+|\d+\s*秒后可跳过")
    if skip:
        p = node_center(skip)
        if p and p[1] < ry(0.36):
            click_node(skip, "跳过播前贴片")
            sleep_s(2.0)
            return 0

    # 4. 中央大播放按钮 = 当前暂停
    play = _player_region_node_desc("^播放$")
    if play:
        paused_rounds += 1
        click_node(play, "播放页已暂停，点击继续播放")
        sleep_s(3.0)
        if paused_rounds >= 3:
            # 多次点击仍暂停：可能本集已播完且未自动切集，尝试点选集列表中的下一集
            log("连续 {} 次检测到暂停，尝试切换到下一集".format(paused_rounds))
            switch_to_next_episode()
            paused_rounds = 0
        return paused_rounds

    # 5. 仍在找片源则耐心等待
    if find_node_text("正在为你找片源|加载中|视频加载中"):
        log("播放页正在加载片源，等待...")
        sleep_s(3.0)
    return 0


def switch_to_next_episode():
    """在「选集」横向列表中点击当前集右侧的下一集；失败则重新进入热播榜第一名"""
    episodes = []
    label = find_node_text("^选集$")
    lp = node_center(label) if label else None
    if lp:
        for n in find_all_nodes_text(r"^\d+$"):
            p = node_center(n)
            if p and lp[1] < p[1] < lp[1] + ry(0.12):
                episodes.append((p[0], str(getattr(n, "text", "")).strip(), n))
    episodes.sort(key=lambda e: e[0])
    if len(episodes) >= 2:
        # 无法可靠判断高亮集数时，优先点击列表第二格（通常为当前集的下一集）
        _, txt, node = episodes[1]
        click_node(node, "选集-第{}集".format(txt))
        sleep_s(5.0)
        play = _player_region_node_desc("^播放$")
        if play:
            click_node(play, "切集后继续播放")
            sleep_s(3.0)
        return True
    log("未能切换下一集，返回首页重新进入热播榜第一名")
    press_back()
    sleep_s(2.5)
    return open_hot_rank_first()


def watch_playback_for(seconds):
    """挂机观看指定秒数，期间定期保活；不会死循环阻塞"""
    poll = max(15, int(_cfg("WATCH_REWARD_POLL_SEC", 60)))
    end_ts = time.time() + seconds
    paused_rounds = 0
    off_player_rounds = 0
    last_report = 0
    log("开始挂机观看，计划 {:.1f} 分钟".format(seconds / 60.0))
    while time.time() < end_ts:
        if dismiss_common_popups(in_player=True):
            # 关掉遮挡弹窗后立刻复查并确保恢复播放
            if is_on_player_page():
                paused_rounds = ensure_playback(paused_rounds)
            continue
        pkg = get_foreground_pkg()
        if pkg == cfg.MIUI_SEC_PKG:
            handle_miui_permission_dialog(allow=False)
            continue
        if pkg and pkg != cfg.APP_PKG and pkg != cfg.ASCRIPT_PKG:
            log("播放期间跳出到 [{}]，拉回动漫共和国".format(pkg))
            bring_anime_to_front(3.0)
            continue
        if not is_on_player_page():
            off_player_rounds += 1
            log("当前不在播放页（第 {} 次），尝试回到热播榜第一名".format(off_player_rounds))
            if find_node_text("^热播榜$") or off_player_rounds >= 2:
                open_hot_rank_first()
            else:
                sleep_s(3.0)
            continue
        off_player_rounds = 0
        if dismiss_common_popups(in_player=True):
            paused_rounds = ensure_playback(paused_rounds)
            continue
        paused_rounds = ensure_playback(paused_rounds)

        if time.time() - last_report >= 300:
            last_report = time.time()
            log("挂机观看中，剩余约 {:.1f} 分钟".format(max(0, end_ts - time.time()) / 60.0))
        remaining = max(1.0, end_ts - time.time())
        base_wait = min(poll, remaining)
        if getattr(cfg, "ENABLE_HUMANIZE", True) and base_wait >= 15:
            wait_sec = hz.sample_delay(base_wait, jitter_ratio=0.18, min_sec=10.0, max_sec=remaining + 2.0)
        else:
            wait_sec = base_wait
        if (
            getattr(cfg, "ENABLE_HUMANIZE", True)
            and remaining > 30
            and hz.should_do_micro_browse(getattr(cfg, "WATCH_MICRO_BROWSE_PROB", 0.20))
        ):
            log("看番挂机期间执行一次下方区域自然微滑动", "PACE")
            human_swipe(rx(0.5), ry(0.78), rx(0.5), ry(0.64), 400, "看番微浏览-下")
            sleep_s(1.2)
            human_swipe(rx(0.5), ry(0.64), rx(0.5), ry(0.78), 400, "看番微浏览-回")
        sleep_exact(wait_sec)
    log("本段挂机观看结束")


def leave_player_to_task_center():
    for _ in range(4):
        if is_on_task_center():
            return True
        if is_on_player_page():
            back = find_node_desc("^返回$")
            if back:
                click_node(back, "播放页-返回")
            else:
                press_back()
            sleep_s(2.5)
            continue
        if ensure_task_center():
            return True
    return ensure_task_center()


def do_watch_reward_60min():
    """
    可选任务：看视频领奖励（累计观看 60 分钟 +60 金币）。
    每次进入首页「热播榜」第一名播放；分段挂机后回任务中心核验进度，
    未满则按剩余分钟补播，直到 60/60 且奖励已发放（按钮「已发放」，满额自动发放）
    或已领取（或显示已完成/已领取）。
    """
    if not _cfg("ENABLE_WATCH_REWARD_60MIN", False):
        log("「看视频领奖励（60 分钟）」开关未开启，跳过")
        STATS["watch_reward"] = "未开启"
        return False
    target_default = int(_cfg("WATCH_REWARD_TARGET_MINUTES", 60))
    log("=== [4/4] 检查「看视频领奖励」（累计 {} 分钟）===".format(target_default))
    max_rounds = int(_cfg("WATCH_REWARD_MAX_ROUNDS", 8))
    start = time.time()
    hard_limit = start + (target_default + 40) * 60
    full_checks = 0

    for rnd in range(1, max_rounds + 1):
        if time.time() > hard_limit:
            log("「看视频领奖励」超过总时长上限，停止")
            break
        state = read_watch_reward_state()
        watched, target, button = state["watched"], state["target"], state["button"]
        if watched is not None:
            STATS["watch_reward"] = "{}/{} 分钟".format(watched, target)

        if _watch_reward_is_done(state):
            log("「看视频领奖励」按钮为「{}」，今日奖励已发放，任务完成".format(button))
            _record_watch_reward(state, button)
            if STATS["watch_segments"] == 0 and rnd == 1:
                STATS["watch_already_done"] = True
            STATS["watch_done"] = True
            return True

        if button == "领取":
            claim_watch_reward(state)
            sleep_s(2.0)
            again = read_watch_reward_state()
            if again["watched"] is not None:
                STATS["watch_reward"] = "{}/{} 分钟".format(again["watched"], again["target"])
            if _watch_reward_is_done(again) or (again["button"] != "领取" and _watch_reward_full(again)):
                log("「看视频领奖励」奖励已领取")
                _record_watch_reward(again, again["button"] if _watch_reward_is_done(again) else "已领取")
                STATS["watch_done"] = True
                return True
            log("点击领取后仍显示「领取」，稍后重试")
            continue

        if _watch_reward_full(state):
            # 进度已满：奖励通常自动发放为「已发放」。短暂等待复核一次，仍满则直接判定完成，不死等多轮。
            full_checks += 1
            if full_checks >= 2 or button != "去观看":
                log("「看视频领奖励」进度已满 {}/{} 且无「领取」按钮，判定今日奖励已发放".format(watched, target))
                _record_watch_reward(state, "已发放")
                if STATS["watch_segments"] == 0:
                    STATS["watch_already_done"] = True
                STATS["watch_done"] = True
                return True
            log("进度已满但按钮为 [{}]，短暂等待后复核".format(button or "未识别"))
            sleep_s(3.0)
            continue

        if watched is None:
            log("未能解析观看进度，按剩余 {} 分钟估算".format(target_default))
            remaining = target_default
        else:
            remaining = max(0, target - watched)

        log("第 {} 轮：还需观看约 {} 分钟，前往热播榜第一名".format(rnd, remaining))
        # 从卡片「去观看」进入（会跳到首页热播榜）；找不到按钮则直接回首页
        if state["button_node"] is not None and button == "去观看":
            click_node(state["button_node"], "看视频领奖励-去观看")
            sleep_s(4.0)
        else:
            goto_home_tab()
        if not open_hot_rank_first():
            log("未能进入热播榜第一名播放页，稍后重试")
            leave_player_to_task_center()
            continue

        # 若进入后处于暂停，先开始播放
        ensure_playback(0)
        # 剩余分钟 + 2 分钟缓冲（覆盖缓冲、切集耗时）；至少播 1.5 分钟
        seconds = max(90, remaining * 60 + 120)
        seconds = min(seconds, max(60, hard_limit - time.time()))
        STATS["watch_segments"] += 1
        watch_playback_for(seconds)
        leave_player_to_task_center()

    state = read_watch_reward_state()
    if state["watched"] is not None:
        STATS["watch_reward"] = "{}/{} 分钟".format(state["watched"], state["target"])
    if state["button"] == "领取":
        claim_watch_reward(state)
        state = read_watch_reward_state()
    if _watch_reward_is_done(state) or (_watch_reward_full(state) and state["button"] != "领取"):
        _record_watch_reward(state, state["button"] if _watch_reward_is_done(state) else "已发放")
        STATS["watch_done"] = True
        return True
    log("「看视频领奖励」结束时仍未确认领取: {}".format(STATS["watch_reward"]))
    return False


def send_tg_notify(text):
    """可选 Telegram 通知：标准库 urllib 发送，失败只记日志不影响主流程"""
    if not _cfg("ENABLE_TG_NOTIFY", False):
        return False
    token = str(_cfg("TG_BOT_TOKEN", "") or "").strip()
    chat_id = str(_cfg("TG_CHAT_ID", "") or "").strip()
    if not token or not chat_id:
        log("TG 通知已开启，但 TG_BOT_TOKEN / TG_CHAT_ID 为空，跳过发送")
        return False
    base = str(_cfg("TG_API_BASE", "https://api.telegram.org") or "https://api.telegram.org").rstrip("/")
    import urllib.request
    import urllib.parse
    import urllib.error
    url = "{}/bot{}/sendMessage".format(base, token)
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode("utf-8")
    last_err = ""
    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(url, data=data, method="POST")
            with urllib.request.urlopen(req, timeout=20) as resp:
                ok = 200 <= int(resp.getcode()) < 300
            log("TG 通知发送{}".format("成功" if ok else "失败"))
            return ok
        except urllib.error.HTTPError as e:
            last_err = "HTTPError {}".format(e.code)
        except Exception as e:
            # 异常信息里可能带 URL（含 token），只记录异常类型
            reason = getattr(e, "reason", None)
            last_err = type(e).__name__ + ("/" + type(reason).__name__ if reason is not None else "")
        if attempt < 3:
            log("TG 通知第 {} 次发送失败（{}），稍后重试".format(attempt, last_err))
            sleep_s(3.0)
    log("TG 通知发送失败: {}".format(last_err))
    return False


def _all_enabled_tasks_already_done():
    """本次没有看任何广告、没有补播，且所有已开启的目标任务在进入时当天就已完成"""
    if STATS.get("ads_watched", 0) or STATS.get("watch_segments", 0):
        return False
    checks = []
    if cfg.ENABLE_CHECKIN:
        checks.append(bool(STATS.get("checkin_already_done")))
    if cfg.ENABLE_SVIP_VIDEOS:
        checks.append(bool(STATS.get("svip_already_done")))
    if cfg.ENABLE_COIN_ADS:
        checks.append(bool(STATS.get("coin_already_done")))
    if _cfg("ENABLE_WATCH_REWARD_60MIN", False):
        checks.append(bool(STATS.get("watch_already_done")))
    return bool(checks) and all(checks)


def build_summary(elapsed_sec, coins):
    mins, secs = divmod(int(elapsed_sec), 60)
    already = _all_enabled_tasks_already_done()
    if already:
        header = "今日目标任务均已完成，脚本已自动停止（无需重复执行）"
    else:
        header = "动漫共和国每日任务执行完成汇总"
    lines = [header, "时间: {}".format(time.strftime("%Y-%m-%d %H:%M"))]

    if cfg.ENABLE_CHECKIN:
        if STATS.get("checkin_already_done") and STATS.get("checkin_double_done"):
            lines.append("签到: 已完成")
            lines.append("签到翻倍: 已完成")
        else:
            lines.append("签到: {}".format("已完成" if STATS.get("checkin_done") else "未确认"))
            lines.append("签到翻倍: {}".format("已完成" if STATS.get("checkin_double_done") else "未确认"))

    if cfg.ENABLE_SVIP_VIDEOS:
        n = int(STATS.get("svip_watched", 0))
        if STATS.get("svip_already_done"):
            svip = "已完成 (3/3)"
        elif STATS.get("svip_done"):
            svip = "本轮 +{} (今日已完成 3/3)".format(n)
        else:
            svip = "本轮 +{} (今日未确认完成)".format(n)
        lines.append("看视频领SVIP: " + svip)

    if cfg.ENABLE_COIN_ADS:
        n = int(STATS.get("coin_ads_watched", 0))
        if STATS.get("coin_already_done"):
            coin = "已完成 (3/3)"
        elif STATS.get("coin_done"):
            coin = "本轮 +{} (今日已完成 3/3)".format(n)
        else:
            coin = "本轮 +{} (今日未确认完成)".format(n)
        lines.append("看广告领金币: " + coin)

    if _cfg("ENABLE_WATCH_REWARD_60MIN", False):
        lines.append("看番60分钟: {}".format(STATS.get("watch_reward", "未确认")))

    lines.append("当前金币: {}".format(coins if coins is not None else "未读取"))
    lines.append("耗时: {}".format("{}分{}秒".format(mins, secs) if mins else "{}秒".format(secs)))
    lines.append("v2指标: 点击={} 滑动={} 跳转恢复={} 卡死恢复={} 弹窗={} 图标关={} 插屏计次={}".format(
        STATS["human_clicks"],
        STATS["human_swipes"],
        STATS["redirects_recovered"],
        STATS["stalls_recovered"],
        STATS["popups_dismissed"],
        STATS["icon_closes"],
        STATS["interstitial_counted"],
    ))
    return "\n".join(lines)


def main():
    global SCREEN_W, SCREEN_H
    try:
        with open(LOG_FILE, "w", encoding="utf-8") as f:
            f.write("=== START {} ===\n".format(time.strftime("%Y-%m-%d %H:%M:%S")))
    except Exception:
        pass
    log("脚本入口已启动，正在初始化屏幕与 OCR...")
    SCREEN_W, SCREEN_H = get_screen_size()
    log("屏幕尺寸: {}x{}".format(SCREEN_W, SCREEN_H))
    try:
        Ocr.set_engine(cfg.OCR_ENGINE)
        log("OCR 引擎已设置: {}".format(cfg.OCR_ENGINE))
    except Exception as e:
        log("设置 OCR 引擎失败（使用默认引擎）: {}".format(e))
    log("启动动漫共和国每日任务脚本 | 屏幕: {}x{} | 广告上限: {}".format(
        SCREEN_W, SCREEN_H, cfg.MAX_ADS_PER_RUN or "不限"
    ))
    log("排除任务（不做）: {}".format(", ".join(cfg.EXCLUDED_TASKS)))

    # 若启动时已经停在激励广告/提前领奖弹窗上，先把当前广告处理完，避免卡在广告页进不了任务中心
    priv_boot, _ = find_first_node_by_ids(PRIVILEGE_CANCEL_IDS + COUNTDOWN_IDS)
    try:
        boot_items = ocr_all()
    except Exception:
        boot_items = []
    if (
        priv_boot is not None
        or ocr_match(boot_items, r"[提堤]前领[奖獎]|继续领[奖獎]|观看\s*\d+\s*秒广告|奖励将于\s*\d+|点击跳转拿奖励|点击下载拿奖励|残忍离开")
    ) and not ocr_match(boot_items, r"日常任务"):
        log("启动时检测到未完成的激励广告页面，先继续处理当前广告")
        watch_reward_ad("启动时广告")

    if not ensure_task_center():
        log("错误：无法进入动漫共和国「任务中心」，结束运行")
        return

    # 启动防缓存：即使已经停在任务中心，也切一次底部导航再切回，拿当天最新状态
    refresh_task_center_by_tabs()

    run_start = time.time()
    task_order = hz.plan_task_order(
        cfg.ENABLE_CHECKIN,
        cfg.ENABLE_SVIP_VIDEOS,
        cfg.ENABLE_COIN_ADS,
        randomize=getattr(cfg, "ENABLE_TASK_ORDER_RANDOMIZE", True),
    )
    STATS["task_order"] = list(task_order)
    log("本轮任务执行顺序: {}".format(" -> ".join(task_order) or "无"), "PACE")
    _task_dispatch = {
        "checkin": do_daily_checkin,
        "svip": do_svip_videos,
        "coin": do_coin_ads,
    }
    for _tname in task_order:
        _task_dispatch[_tname]()

    if getattr(cfg, "ENABLE_WATCH_REWARD_60MIN", False):
        try:
            do_watch_reward_60min()
        except Exception:
            log("「看视频领奖励」执行异常:\n" + traceback.format_exc())
            STATS["watch_reward"] = str(STATS.get("watch_reward", "")) + "（异常中断）"
    else:
        log("「看视频领奖励（60 分钟）」开关未开启，跳过")

    # 补跑兜底：若前面签到/翻倍/SVIP/金币广告有未确认完成项（例如启动切 Tab 异常），
    # 在看番结束任务中心恢复可用后再补跑一轮
    need_checkin = cfg.ENABLE_CHECKIN and not (STATS.get("checkin_done") and STATS.get("checkin_double_done"))
    need_svip = cfg.ENABLE_SVIP_VIDEOS and not STATS.get("svip_done")
    need_coin = cfg.ENABLE_COIN_ADS and not STATS.get("coin_done")
    if (need_checkin or need_svip or need_coin) and not reached_ad_limit():
        missing = []
        if need_checkin:
            missing.append("签到/翻倍")
        if need_svip:
            missing.append("SVIP")
        if need_coin:
            missing.append("金币广告")
        log("=== [补跑] 检测到未确认完成任务 [{}]，重新进入任务中心补跑 ===".format(", ".join(missing)))
        if not ensure_task_center():
            cold_restart_anime_app("补跑前未能进入任务中心")
            ensure_task_center(max_retry=8)
        if need_checkin:
            do_daily_checkin()
        if need_svip:
            do_svip_videos()
        if need_coin:
            do_coin_ads()

    coins = None
    try:
        coins = read_coin_balance()
    except Exception as e:
        log("读取金币余额异常: {}".format(e))
    summary = build_summary(time.time() - run_start, coins)
    log("全部目标任务执行完毕！统计: {}".format(STATS))
    for line in summary.split("\n"):
        log(line)
    send_tg_notify(summary)


def _run_safe():
    try:
        main()
    except Exception:
        log("未捕获异常:\n" + traceback.format_exc())
    finally:
        # 正常结束、全部已完成自动停止或异常结束，都在 TG 通知之后退出并清理动漫共和国
        try:
            exit_and_clear_anime_background()
        except Exception:
            log("退出清理异常（忽略）:\n" + traceback.format_exc())


if os.environ.get("ANIME_REP_V2_NO_AUTORUN") != "1":
    _run_safe()
