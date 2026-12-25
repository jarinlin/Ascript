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

LOG_FILE = "/storage/emulated/0/airscript/model/anime_republic/run.log"
from ascript.android import action, system
from ascript.android.node import Selector
from ascript.android.screen import Ocr

try:
    from . import config as cfg
except Exception:
    import config as cfg


# 运行统计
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


def log(msg):
    ts = time.strftime("%H:%M:%S")
    line = "[AnimeRep {}] {}".format(ts, msg)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def sleep_s(sec):
    time.sleep(sec)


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
    pos = node_center(node)
    if pos:
        log("点击控件 {}: ({}, {})".format(label or getattr(node, "text", ""), pos[0], pos[1]))
        action.click(pos[0], pos[1])
        return True
    try:
        node.click()
        log("点击控件(node.click) {}".format(label))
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
    cx, cy = int(item["center_x"]), int(item["center_y"])
    log("点击 OCR [{}]: ({}, {})".format(label or item.get("text", ""), cx, cy))
    action.click(cx, cy)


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


def is_on_task_center():
    """判断是否在动漫共和国「任务中心」主页面（排除半透明奖励弹窗遮挡）"""
    if get_foreground_pkg() != cfg.APP_PKG:
        return False
    if find_node_text("恭喜获得金币") or find_node_text("视频加载中") or find_node_text("看视频再领"):
        return False
    if find_node_text("日常任务") or find_node_text("任务中心") or find_node_text("看视频 领SVIP"):
        return True
    return False


def dismiss_home_or_checkin_popup():
    """关闭首页/任务页可能弹出的非目标弹窗（如签到完成/恭喜获得金币弹窗）"""
    if find_node_text("今日已签到") or find_node_text("每日签到领金币") or find_node_text("恭喜获得金币"):
        close_btn = find_node_desc("关闭") or find_node_text("^[xX×✕]$")
        if close_btn:
            click_node(close_btn, "关闭签到/奖励弹窗")
            sleep_s(1.5)
            return True
        if find_node_text("恭喜获得金币"):
            log("未找到关闭控件，点击恭喜获得金币弹窗底部 X 兜底坐标")
            action.click(rx(0.50), ry(0.775))
            sleep_s(1.5)
            return True
    return False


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
                action.click(pos[0], pos[1] - max(15, ry(0.011)))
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
        action.click(rx(0.625), ry(0.966))
        sleep_s(2.5)

    return is_on_task_center()


def parse_required_seconds(items):
    """从广告文案（如「看10秒可直接拿奖励」「浏览15秒」「体验8秒」）解析需要停留的秒数"""
    for it in items:
        txt = str(it.get("text", ""))
        m = re.search(r"(?:看|浏览|体验|停留|试玩)s*(d+)s*秒", txt)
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
        m = re.search(r"(d+)s*[sS秒]", ntxt) or re.search(r"(d+)", ntxt)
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
            r"观看s*(d+)s*秒",
            r"奖励将于s*(d+)s*[sS秒]",
            r"(d+)s*[sS秒](?:后可领|可领|后|跳过)",
            r"(?:跳过|再看)s*(d+)",
            r"^(d{1,2})s*[sS秒]?$",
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

    # 倒计时停滞监控状态
    last_cd_val = None
    last_cd_change_ts = time.time()
    stall_recover_count = 0

    sleep_s(3.5)

    while time.time() - start_ts < cfg.AD_MAX_TIMEOUT_SEC:
        pkg = get_foreground_pkg()

        # 1. 处理 MIUI「启动应用」权限拦截弹窗
        if pkg == cfg.MIUI_SEC_PKG or find_node_text("启动应用"):
            allow_jump = intentional_jump or (not reward_earned)
            log("检测到 MIUI 启动应用弹窗，allow={}".format(allow_jump))
            handle_miui_permission_dialog(allow=allow_jump)
            if allow_jump:
                outside_start_ts = time.time()
            continue

        # 2. 如果已跳出到第三方 App（美团、大众点评、淘宝、抖音、浏览器、应用商店等，含多级跳转）
        if pkg and pkg != cfg.APP_PKG and pkg != cfg.ASCRIPT_PKG:
            ad_entered = True
            if outside_start_ts is None:
                outside_start_ts = time.time()
                last_outside_pkg = pkg
                stay_need = jump_stay_sec if intentional_jump else cfg.AUTO_JUMP_STAY_SEC
                log("已跳转至第三方 App [{}]，计划停留 {}s（主动跳转={}）".format(pkg, stay_need, intentional_jump))
            elif pkg != last_outside_pkg:
                log("检测到多级跳转: {} -> {}".format(last_outside_pkg, pkg))
                last_outside_pkg = pkg

            stay_need = jump_stay_sec if intentional_jump else cfg.AUTO_JUMP_STAY_SEC
            elapsed_out = time.time() - outside_start_ts
            if elapsed_out >= stay_need:
                log("第三方 App 停留 {:.1f}s 达标，直接拉回动漫共和国".format(elapsed_out))
                bring_anime_to_front(2.5)
                outside_start_ts = None
                last_outside_pkg = ""
                if intentional_jump:
                    jump_done_count += 1
                    intentional_jump = False
                continue

            sleep_s(1.5)
            continue
        else:
            outside_start_ts = None

        # 3. 检查是否已经回到动漫共和国任务中心（或签到弹窗）
        elapsed_now = time.time() - start_ts
        if is_on_task_center() or find_node_text("每日签到领金币"):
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
                log("{} 广告加载未触发，重试点击「看视频再领」(第{}次)".format(tag, reload_clicks))
                click_node(btn_retry, "重试-看视频再领")
                sleep_s(3.5)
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
            last_cd_change_ts = time.time()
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
                log("检测到奖励已达成！")
                reward_earned = True

        # 4a2. 宿主自带顶栏「已获得奖励 · 关闭 ×」直接点即可安全关闭
        if reward_earned:
            host_done_btn = ocr_match(items, r"已获得奖励.{0,4}关闭", max_y=top_bar_max_y)
            if host_done_btn:
                click_ocr(host_done_btn, "宿主悬浮条-已获得奖励关闭")
                sleep_s(2.5)
                continue

        # 4b0. 倍孜 / ASNP「提前领奖 / 获取加速机会」弹窗 OCR 兜底（防止原生 ID 未取到时卡死）
        is_privilege_popup = bool(
            ocr_match(items, r"[提堤]前领[奖獎]|继续领[奖獎]|机会只有一次|抓住机会.{0,4}领取奖励|获取加速机会|点击进入浏览s*d+s*秒")
        )
        if not reward_earned and is_privilege_popup:
            # 优先点弹窗底部的「残忍离开」关闭提前领奖弹窗，安全恢复主视频倒计时（不跳出不卡 WebView）
            cancel_priv = ocr_match(items, r"残忍离开|暂不需要|放弃加速|关闭弹窗")
            if cancel_priv:
                log("OCR 识别到提前领奖遮罩弹窗，点击「{}」关闭遮罩并恢复正常倒计时".format(cancel_priv.get("text", "")))
                click_ocr(cancel_priv, "OCR-取消提前领奖弹窗")
                last_cd_change_ts = time.time()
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
                r"点击.{0,4}拿奖励|点击.{0,4}领奖励|点击浏览s*d+s*秒|点击继续浏览s*d+s*秒|点击可获得奖励|点击广告领取奖励|需要浏览页面才能领取奖励",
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
                still_counting = (not reward_earned) and bool(re.search(r"d+s*[sS秒]", ntxt))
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
                    action.click(sx, sy)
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

            # 5) 兜底：右上角 × 与 顶栏右侧跳过区，以及应用内落地页返回按钮
            land_btn, land_id = find_first_node_by_ids(INAPP_LANDING_CLOSE_IDS)
            if land_btn is not None:
                click_node(land_btn, "落地页关闭-" + land_id)
                sleep_s(2.0)
                continue

            log("奖励已达成但未识别到关闭按钮，点击右上角关闭兜底坐标")
            action.click(rx(0.918), ry(0.098))
            sleep_s(2.0)
            if not is_on_task_center() and not find_node_text("每日签到领金币"):
                action.click(rx(0.889), ry(0.074))
                sleep_s(2.0)
            continue

        # 4e. 通用倒计时停滞检测（防任意未知 SDK 中途弹窗把倒计时冻住）
        cur_cd = extract_countdown_sec(items, top_bar_max_y)
        now_ts = time.time()
        if cur_cd is not None:
            if cur_cd != last_cd_val:
                last_cd_val = cur_cd
                last_cd_change_ts = now_ts
            elif now_ts - last_cd_change_ts >= 8.0 and stall_recover_count < 4:
                stall_recover_count += 1
                log("检测到倒计时停滞在 {}s 已达 {:.1f}s（第{}次恢复），自动排查遮罩弹窗...".format(
                    cur_cd, now_ts - last_cd_change_ts, stall_recover_count
                ))
                last_cd_change_ts = now_ts
                # 优先检查继续/取消/关闭遮罩类按钮，其次检查互动按钮
                recover_btn = (
                    ocr_match(items, r"继续观看|留下看看|继续体验|暂不|取消|知道了|我知道了")
                    or ocr_match(items, r"残忍离开", min_y=ry(0.55))
                    or ocr_match(items, r"点击跳转|点击浏览|点击下载|去看看|立即查看", min_y=ry(0.35), max_y=ry(0.85))
                )
                if recover_btn:
                    click_ocr(recover_btn, "倒计时停滞恢复")
                    sleep_s(2.5)
                    continue
        else:
            # 顶栏已无倒计时数字
            last_cd_val = None

        # 4f. 超时兜底：仅当超过 45 秒，或超过 35 秒且顶栏已无倒计时数字时，才尝试点击顶栏跳过/关闭
        elapsed_play = time.time() - start_ts
        if elapsed_play > 45 or (elapsed_play > 35 and cur_cd is None):
            close_node, close_id = find_first_node_by_ids(AD_CLOSE_IDS)
            if close_node is not None:
                ntxt = str(getattr(close_node, "text", "") or "")
                if not re.search(r"d+s*[sS秒]", ntxt) or elapsed_play > 55:
                    log("播放超 {:.0f}s，尝试点击原生关闭 [{}]".format(elapsed_play, close_id))
                    click_node(close_node, "超时原生关闭-" + close_id)
                    sleep_s(2.5)
                    continue
            skip_btn = ocr_match(items, r"跳过|关闭", max_y=top_bar_max_y)
            if skip_btn:
                txt = str(skip_btn.get("text", "")).strip()
                log("播放超 {:.0f}s 且无倒计时，尝试点击顶栏 [{}]".format(elapsed_play, txt))
                if "跳过" in txt and len(txt) > 4:
                    action.click(rx(0.889), int(skip_btn.get("center_y", ry(0.074))))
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
        action.slide(rx(0.5), ry(0.80), rx(0.5), ry(0.32), 400)
    else:
        action.slide(rx(0.5), ry(0.32), rx(0.5), ry(0.80), 400)
    sleep_s(1.5)


def _calendar_shows_today_signed():
    """任务中心顶部签到日历：出现「已连签 N 天」且「第N天」下方标记为「已签」，说明今天已签到"""
    streak = None
    for n in find_all_nodes_text("已连签"):
        mm = re.search(r"已连签\s*(\d+)\s*天", str(getattr(n, "text", "") or ""))
        if mm:
            streak = int(mm.group(1))
            break
    if not streak:
        return False
    day = find_node_text("^第{}天$".format(streak))
    dp = node_center(day) if day else None
    if not dp:
        return False
    for n in find_all_nodes_text("^已签$"):
        pos = node_center(n)
        if pos and abs(pos[0] - dp[0]) <= rx(0.08) and pos[1] > dp[1]:
            return True
    return False


def _mark_checkin_already_done(reason):
    log("今日已完成签到及翻倍（{}），跳过".format(reason))
    STATS["checkin_done"] = True
    STATS["checkin_double_done"] = True
    STATS["checkin_already_done"] = True


def do_daily_checkin():
    """任务组 1：每日签到 + 签到后「看视频再领」翻倍广告"""
    if not cfg.ENABLE_CHECKIN:
        return
    log("=== [1/3] 检查每日签到与签到翻倍 ===")
    dismiss_common_popups(in_player=False)
    if not ensure_task_center():
        log("未能进入任务中心，跳过签到")
        return

    # 日常任务区「每日签到」卡片右侧按钮为「已签到」=> 签到与翻倍均已完成
    btn_signed = find_node_text("^已签到$")
    btn_double_card = find_node_text("^翻倍$")
    btn_signin = find_node_text("^签到$")

    if btn_signed and not btn_double_card:
        _mark_checkin_already_done("日常任务卡片「已签到」")
        return

    # 停在顶部时只能看到签到日历，看不到日常任务卡片的「已签到」按钮；
    # 先用顶部日历判断，再向下滚动到日常任务区核对卡片按钮状态
    if not btn_double_card and not btn_signin:
        calendar_signed = _calendar_shows_today_signed()
        if calendar_signed or not find_node_text("每日签到领金币"):
            scroll_task_page("down")
            btn_signed = find_node_text("^已签到$")
            btn_double_card = find_node_text("^翻倍$")
            btn_signin = find_node_text("^签到$")
            if btn_signed and not btn_double_card:
                _mark_checkin_already_done("日常任务卡片「已签到」")
                return
        if calendar_signed and not btn_double_card and not btn_signin:
            _mark_checkin_already_done("顶部签到日历显示今日已签")
            return
        if not btn_signed and not btn_double_card and not btn_signin and not find_node_text("每日签到"):
            scroll_task_page("up")
            if _calendar_shows_today_signed():
                _mark_checkin_already_done("顶部签到日历显示今日已签")
                return
            btn_double_card = find_node_text("^翻倍$")
            btn_signin = find_node_text("^签到$")

    if btn_signin:
        click_node(btn_signin, "日常任务-签到")
        sleep_s(2.5)
    elif btn_double_card:
        click_node(btn_double_card, "签到卡片-翻倍")
        sleep_s(2.5)
    else:
        today_node = find_node_text("^今天$")
        if today_node:
            click_node(today_node, "签到卡片-今天")
            sleep_s(2.5)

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
        click_node(btn_video_again, "弹窗-看视频再领")
        if watch_reward_ad("签到翻倍广告"):
            STATS["checkin_double_done"] = True
        sleep_s(2.0)

    dismiss_home_or_checkin_popup()


def do_svip_videos():
    """任务组 2：看视频 领SVIP 尊享（共 3 条）"""
    if not cfg.ENABLE_SVIP_VIDEOS:
        return
    log("=== [2/3] 检查「看视频 领SVIP 尊享」===")
    dismiss_common_popups(in_player=False)
    if not ensure_task_center():
        return

    for round_idx in range(1, 5):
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
            log("未找到可用的 SVIP「看视频」按钮（今日已全部领取）")
            if round_idx == 1:
                STATS["svip_already_done"] = True
            STATS["svip_done"] = True
            return

        click_node(target, "SVIP-看视频(第{}轮)".format(round_idx))
        if watch_reward_ad("SVIP 广告 #{}".format(round_idx)):
            STATS["svip_watched"] += 1
        sleep_s(2.0)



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
        return

    for round_idx in range(1, 5):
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
        if not btn:
            log("「看广告领金币」已无「去观看」按钮（今日已全部完成）")
            if round_idx == 1:
                STATS["coin_already_done"] = True
            STATS["coin_done"] = True
            return

        title_node = find_node_text("看广告领金币")
        t_pos = node_center(title_node) if title_node else None
        if t_pos:
            for p_node in find_all_nodes_text(r"\(3/3\)"):
                p_pos = node_center(p_node)
                if p_pos and abs(p_pos[1] - t_pos[1]) < max(65, ry(0.06)):
                    log("「看广告领金币」已达成 (3/3)，完成！")
                    return

        click_node(btn, "看广告领金币-去观看(第{}轮)".format(round_idx))
        if watch_reward_ad("金币广告 #{}".format(round_idx)):
            STATS["coin_ads_watched"] += 1
        sleep_s(2.0)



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
    action.click(rx(0.067), ry(0.069))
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
        action.click(rx(0.823), tp[1] if tp else ry(0.83))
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
        action.click(p[0], p[1] - max(15, ry(0.011)))
    else:
        action.click(rx(0.125), ry(0.966))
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
        action.click(cx, cy)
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
        sleep_s(min(poll, max(1, end_ts - time.time())))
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
        if STATS.get("checkin_already_done"):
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
        or ocr_match(boot_items, r"[提堤]前领[奖獎]|继续领[奖獎]|观看s*d+s*秒广告|奖励将于s*d+|点击跳转拿奖励|点击下载拿奖励|残忍离开")
    ) and not ocr_match(boot_items, r"日常任务"):
        log("启动时检测到未完成的激励广告页面，先继续处理当前广告")
        watch_reward_ad("启动时广告")

    if not ensure_task_center():
        log("错误：无法进入动漫共和国「任务中心」，结束运行")
        return

    run_start = time.time()
    do_daily_checkin()
    do_svip_videos()
    do_coin_ads()

    if getattr(cfg, "ENABLE_WATCH_REWARD_60MIN", False):
        try:
            do_watch_reward_60min()
        except Exception:
            log("「看视频领奖励」执行异常:\n" + traceback.format_exc())
            STATS["watch_reward"] = str(STATS.get("watch_reward", "")) + "（异常中断）"
    else:
        log("「看视频领奖励（60 分钟）」开关未开启，跳过")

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


_run_safe()
