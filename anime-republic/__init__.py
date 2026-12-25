# -*- coding: utf-8 -*-
"""
动漫共和国 每日任务自动化脚本（Android AScript）
适用设备：Android（已实测 Redmi 24090RA29C / Android 16 / 1220x2712）
自动化范围：
  1. 每日签到 + 签到后「看视频再领」翻倍广告
  2. 看视频 领SVIP 尊享（3/3）
  3. 看广告领金币（3/3）
明确不做：看视频领奖励、看广告补充投屏/视频时长、看广告解锁下载。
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
}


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
                return int(r.centerX()), int(r.centerY())
            if all(hasattr(r, k) for k in ("left", "top", "right", "bottom")):
                return int((r.left + r.right) / 2), int((r.top + r.bottom) / 2)
            if isinstance(r, (list, tuple)) and len(r) == 4:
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


def get_foreground_pkg():
    """获取当前前台应用包名（忽略 AScript 悬浮窗、系统状态栏、MIUI 底部手势条）"""
    ignore = {cfg.ASCRIPT_PKG, "com.android.systemui"}
    # 优先用 mode=2（过滤系统控件）并检查主内容区域节点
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
                # 忽略 MIUI 底部手势横条（通常在 y > 0.95*H 且高度 < 120px）
                if pkg == "com.miui.home" and r is not None:
                    top = getattr(r, "top", 0)
                    bottom = getattr(r, "bottom", 0)
                    if top > int(SCREEN_H * 0.92) and (bottom - top) < 150:
                        continue
                counts[pkg] = counts.get(pkg, 0) + 1
            if counts:
                # 若动漫共和国在主屏有节点且 MIUI 权限弹窗未出现，优先返回非 launcher 包名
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
        # OCR 兜底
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
        # 兜底：恭喜获得金币弹窗底部居中圆圈 X（约 0.50, 0.775）
        if find_node_text("恭喜获得金币"):
            log("未找到关闭控件，点击恭喜获得金币弹窗底部 X 兜底坐标")
            action.click(rx(0.50), ry(0.775))
            sleep_s(1.5)
            return True
    return False


def ensure_task_center(max_retry=6):
    """确保打开动漫共和国并切到「任务」Tab"""
    for i in range(max_retry):
        pkg = get_foreground_pkg()
        if pkg != cfg.APP_PKG:
            if pkg == cfg.MIUI_SEC_PKG:
                handle_miui_permission_dialog(allow=False)
            bring_anime_to_front(3.0)
            continue

        if is_on_task_center():
            return True

        # 如果停留在签到/恭喜获得金币弹窗上，先检查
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

        # 首页或其他 Tab：点击底部「任务」Tab
        tab = find_node_text("^任务$")
        if tab:
            pos = node_center(tab)
            if pos and pos[1] > ry(0.88):
                action.click(pos[0], pos[1] - 30)
                log("点击底部「任务」Tab: ({}, {})".format(pos[0], pos[1] - 30))
                sleep_s(2.5)
                continue

        # 可能在开屏广告中，检查右上角跳过
        top_ocr = ocr_all(rect=[0, 0, SCREEN_W, ry(0.18)])
        skip_it = ocr_match(top_ocr, r"跳过|关闭")
        if skip_it:
            click_ocr(skip_it, "开屏跳过")
            sleep_s(2.0)
            continue

        # 兜底点击底部「任务」相对位置 (763/1220, 2620/2712)
        log("未直接识别到任务页，尝试点击底部任务 Tab 兜底坐标")
        action.click(rx(0.625), ry(0.966))
        sleep_s(2.5)

    return is_on_task_center()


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


def watch_reward_ad(tag="广告"):
    """
    通用多形态激励视频广告状态机：
    - 兼容快手激励视频（KsRewardVideoActivity）及常见聚合广告形态
    - 支持「看X秒可直接拿奖励 / 点击跳转拿奖励」主动跳转并停留满时长
    - 支持 MIUI 权限弹窗（ConfirmStartActivity）自动点「本次允许」
    - 支持多级第三方 App 跳转（美团/大众点评/抖音/淘宝等），不盲按返回键，
      停留满时长后直接 system.open(APP_PKG) 拉回动漫共和国
    - 支持纯倒计时 + 结束自动跳转第三方 App + 落地页关闭（跳过 / 关闭× / 右上角×）
    - 支持二次挽留弹窗（继续观看 / 坚持退出）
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

    sleep_s(3.5)  # 等待广告加载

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

        # 2. 如果已跳出到第三方 App（美团、大众点评、淘宝、抖音、浏览器等，含多级跳转）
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
                log("{} 多次重试仍无法加载广告（可能被代理/广告拦截规则拦截），跳过本条".format(tag))
                return False
            elif ad_entered:
                log("{} 已回到恭喜获得金币弹窗（耗时 {:.1f}s）".format(tag, elapsed_now))
                STATS["ads_watched"] += 1
                return True

        # 4. 在广告页内：使用 OCR 识别全部文字（解决视频播放中 uiautomator 无法 idle 的问题）
        items = ocr_all()
        all_txt = " | ".join(str(x.get("text", "")) for x in items[:20])
        if all_txt:
            log("广告页 OCR: {}".format(all_txt[:140]))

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

        # 4a. 检测是否已获得奖励
        if ocr_match(items, r"已完成任务|恭喜获得奖励|已获得奖励|已成功领取|奖励已发放|奖励已领取|任务完成"):
            if not reward_earned:
                log("检测到奖励已达成！")
                reward_earned = True

        # 4b. 检测二次挽留弹窗
        if ocr_match(items, r"放弃奖励|残忍离开|坚持退出|确认关闭|继续观看"):
            if not reward_earned:
                cont = ocr_match(items, r"继续观看|继续领取|再看")
                if cont:
                    click_ocr(cont, "挽留弹窗-继续观看")
                    sleep_s(2.0)
                    continue
            else:
                leave = ocr_match(items, r"坚持退出|残忍离开|放弃|确认关闭|关闭")
                if leave:
                    click_ocr(leave, "挽留弹窗-退出")
                    sleep_s(2.0)
                    continue

        # 4c. 奖励未达成时：检测「必须点击跳转拿奖励」提示（如快手「看10秒可直接拿奖励 / 点击跳转拿奖励」）
        if not reward_earned and jump_done_count < 2:
            jump_btn = ocr_match(
                items,
                r"点击.{0,4}拿奖励|点击.{0,4}领奖励|点击跳转|点击体验|去体验|立即体验|点击前往",
                min_y=ry(0.25),
                max_y=ry(0.85),
            )
            if jump_btn:
                jump_stay_sec = parse_required_seconds(items)
                intentional_jump = True
                log("识别到需点击跳转广告，要求停留 {}s，主动点击跳转".format(jump_stay_sec))
                click_ocr(jump_btn, "点击跳转拿奖励")
                sleep_s(3.0)
                continue

        # 4d. 奖励已达成，或进入落地卡片页（有「查看详情」「立即打开」「点击跳转继续体验」）：尝试关闭广告
        is_landing_card = bool(
            ocr_match(items, r"点击跳转继续体验|返回看视频")
            or (ocr_match(items, r"查看详情") and ocr_match(items, r"立即打开"))
        )
        if reward_earned or is_landing_card:
            # 优先点右上角「跳过」（兼容 OCR 把「看10秒可直接拿奖励 跳过」合并成一个框的情况）
            skip_btn = ocr_match(items, r"跳过$", max_y=top_bar_max_y)
            if skip_btn:
                txt = str(skip_btn.get("text", "")).strip()
                if len(txt) <= 3:
                    click_ocr(skip_btn, "广告顶栏-跳过")
                else:
                    sx, sy = rx(0.889), int(skip_btn.get("center_y", ry(0.074)))
                    log("顶栏「跳过」文字被合并 [{}]，点击右侧跳过区: ({}, {})".format(txt, sx, sy))
                    action.click(sx, sy)
                sleep_s(2.5)
                continue

            # 其次点左上角「关闭」
            close_txt = ocr_match(items, r"关闭", max_y=top_bar_max_y)
            if close_txt:
                click_ocr(close_txt, "广告顶栏-关闭")
                sleep_s(2.5)
                continue

            # 其次点顶栏右侧 X / ×
            x_btn = ocr_match(items, r"^[xX×✕✖]$", max_y=top_bar_max_y)
            if x_btn:
                click_ocr(x_btn, "广告顶栏-X")
                sleep_s(2.5)
                continue

            # 兜底：实测快手落地页右上角 × 位于 (1120, 265) / (0.918, 0.098)，顶栏跳过位于 (1085, 200) / (0.889, 0.074)
            log("奖励已达成但未 OCR 到关闭文字，点击右上角关闭兜底坐标")
            action.click(rx(0.918), ry(0.098))
            sleep_s(2.0)
            if not is_on_task_center() and not find_node_text("每日签到领金币"):
                action.click(rx(0.889), ry(0.074))
                sleep_s(2.0)
            continue

        # 4e. 仍在倒计时播放中：观察左上角纯倒计时或等待
        if time.time() - start_ts > 35:
            # 超过 35 秒仍未出现完成提示，尝试检测顶栏是否有可关闭的「跳过」/「关闭」
            skip_btn = ocr_match(items, r"跳过|关闭", max_y=top_bar_max_y)
            if skip_btn:
                txt = str(skip_btn.get("text", "")).strip()
                log("播放超35秒，尝试点击顶栏 [{}]".format(txt))
                if "跳过" in txt and len(txt) > 3:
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


def do_daily_checkin():
    """任务组 1：每日签到 + 签到后「看视频再领」翻倍广告"""
    if not cfg.ENABLE_CHECKIN:
        return
    log("=== [1/3] 检查每日签到与签到翻倍 ===")
    if not ensure_task_center():
        log("未能进入任务中心，跳过签到")
        return

    # 先确保日常任务区可见
    if not find_node_text("每日签到"):
        scroll_task_page("down")

    # 检查是否已完全签到（卡片为「已签」且日常任务按钮为「已签到」）
    btn_signed = find_node_text("^已签到$")
    btn_double_card = find_node_text("^翻倍$")
    btn_signin = find_node_text("^签到$")

    if btn_signed and not btn_double_card:
        log("今日已完成签到及翻倍，跳过")
        STATS["checkin_done"] = True
        STATS["checkin_double_done"] = True
        return

    # 点击「签到」或「翻倍」打开签到弹窗
    if btn_signin:
        click_node(btn_signin, "日常任务-签到")
        sleep_s(2.5)
    elif btn_double_card:
        click_node(btn_double_card, "签到卡片-翻倍")
        sleep_s(2.5)
    else:
        # 尝试点击顶部「今天」卡片
        today_node = find_node_text("^今天$")
        if today_node:
            click_node(today_node, "签到卡片-今天")
            sleep_s(2.5)

    # 若当前已经打开「恭喜获得金币 / 看视频再领」弹窗，直接继续翻倍广告
    if find_node_text("恭喜获得金币") and find_node_text("看视频再领"):
        STATS["checkin_done"] = True
    else:
        # 在签到弹窗内：先点「立即签到」
        btn_now = find_node_text("立即签到")
        if btn_now:
            click_node(btn_now, "弹窗-立即签到")
            STATS["checkin_done"] = True
            sleep_s(3.0)

    # 签到后检测「看视频再领 XX 金币」
    btn_video_again = find_node_text("看视频再领")
    if btn_video_again and not reached_ad_limit():
        click_node(btn_video_again, "弹窗-看视频再领")
        if watch_reward_ad("签到翻倍广告"):
            STATS["checkin_double_done"] = True
        sleep_s(2.0)

    # 关闭签到弹窗
    dismiss_home_or_checkin_popup()


def do_svip_videos():
    """任务组 2：看视频 领SVIP 尊享（共 3 条）"""
    if not cfg.ENABLE_SVIP_VIDEOS:
        return
    log("=== [2/3] 检查「看视频 领SVIP 尊享」===")
    if not ensure_task_center():
        return

    for round_idx in range(1, 5):
        if reached_ad_limit():
            log("已达到本次试跑广告上限 ({})，停止 SVIP 任务".format(cfg.MAX_ADS_PER_RUN))
            return

        if not ensure_task_center():
            return
        dismiss_home_or_checkin_popup()

        # 若看不到 SVIP 模块，向上滑
        if not find_node_text("领SVIP"):
            scroll_task_page("up")
            if not find_node_text("领SVIP"):
                scroll_task_page("down")

        if find_node_text(r"今日已看\s*3/3"):
            log("「看视频 领SVIP 尊享」已达成 3/3，全部完成！")
            return

        # 在「看视频 领SVIP」卡片内找文字正好为「看视频」的按钮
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
            log("未找到可用的 SVIP「看视频」按钮（可能已全部领取）")
            return

        click_node(target, "SVIP-看视频(第{}轮)".format(round_idx))
        if watch_reward_ad("SVIP 广告 #{}".format(round_idx)):
            STATS["svip_watched"] += 1
        sleep_s(2.0)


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
        # 实测标题 Y 与同行业务按钮 Y 差约 30px，限制在 90px 以内确保绝不跨行
        if dy < max(55, ry(0.055)) and b_pos[0] > rx(0.65) and dy < best_dy:
            best = b
            best_dy = dy
    return best


def do_coin_ads():
    """任务组 3：看广告领金币（共 3 条，每次 +200 金币）"""
    if not cfg.ENABLE_COIN_ADS:
        return
    log("=== [3/3] 检查「看广告领金币」===")
    if not ensure_task_center():
        return

    for round_idx in range(1, 5):
        if reached_ad_limit():
            log("已达到本次试跑广告上限 ({})，停止金币广告任务".format(cfg.MAX_ADS_PER_RUN))
            return

        if not ensure_task_center():
            return
        dismiss_home_or_checkin_popup()

        # 确保「看广告领金币」在屏幕内
        if not find_node_text("看广告领金币"):
            scroll_task_page("down")
            if not find_node_text("看广告领金币"):
                scroll_task_page("up")

        # 检查是否已完成（右侧按钮不是「去观看」，或进度已 3/3）
        btn = find_row_button_by_title("看广告领金币", "去观看")
        if not btn:
            log("「看广告领金币」已无「去观看」按钮（已全部完成）")
            return

        # 额外确认同区域进度不是 (3/3)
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

    if not ensure_task_center():
        log("错误：无法进入动漫共和国「任务中心」，结束运行")
        return

    do_daily_checkin()
    do_svip_videos()
    do_coin_ads()

    log("全部目标任务执行完毕！统计: {}".format(STATS))


def _run_safe():
    try:
        main()
    except Exception:
        log("未捕获异常:\n" + traceback.format_exc())

_run_safe()
