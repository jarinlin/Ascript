# -*- coding: utf-8 -*-
"""
防检测与拟人化交互引擎（仅使用 Python 标准库，兼容 AScript 内置 Python 运行时）。
负责：
  - 控件边界内截断高斯/三角分布随机落点（带安全内边距，避免反复点击正中心像素）
  - 坐标安全抖动与屏幕边界钳制
  - 自然按压时长、反应延时、倒计时后缓冲、广告间冷却、指数抖动退避
  - 拟人化滑动轨迹参数（起终点偏移、轻微横向漂移、速度变化）
  - 安全任务顺序随机化与偶发微浏览决策
"""

import random


def clamp(val, low, high):
    if low > high:
        low, high = high, low
    if val < low:
        return low
    if val > high:
        return high
    return val


def _truncated_gauss(mu, sigma, low, high, rng=None):
    """在 [low, high] 内采样截断高斯分布，落点更贴近真人手指习惯"""
    r = rng if rng is not None else random
    if low >= high:
        return float(low)
    if sigma <= 0:
        return float((low + high) / 2.0)
    for _ in range(8):
        v = r.gauss(mu, sigma)
        if low <= v <= high:
            return v
    return r.triangular(low, high, mu)


def sample_point_in_bounds(
    bounds,
    margin_ratio=0.18,
    screen_w=1220,
    screen_h=2712,
    rng=None,
):
    """
    在控件边界 (left, top, right, bottom) 内采样一个安全拟人化落点。
    - 对较大控件保留 margin_ratio 内边距并使用截断高斯分布（略偏中心但不钉死正中心）
    - 对极小控件（宽或高 <= 10px）退化为 1~2px 微抖动并钳制在边界与屏幕内
    """
    r = rng if rng is not None else random
    left, top, right, bottom = [int(v) for v in bounds]
    if right <= left or bottom <= top:
        return None

    w = right - left
    h = bottom - top
    cx = (left + right) / 2.0
    cy = (top + bottom) / 2.0

    margin = clamp(float(margin_ratio), 0.0, 0.42)
    if w >= 12:
        pad_x = max(2.0, w * margin)
        lo_x = left + pad_x
        hi_x = right - pad_x
        if lo_x >= hi_x:
            lo_x, hi_x = float(left + 1), float(right - 1)
        sigma_x = max(1.0, (hi_x - lo_x) / 4.2)
        px = _truncated_gauss(cx, sigma_x, lo_x, hi_x, rng=r)
    else:
        px = r.uniform(left, right)

    if h >= 12:
        pad_y = max(2.0, h * margin)
        lo_y = top + pad_y
        hi_y = bottom - pad_y
        if lo_y >= hi_y:
            lo_y, hi_y = float(top + 1), float(bottom - 1)
        sigma_y = max(1.0, (hi_y - lo_y) / 4.2)
        py = _truncated_gauss(cy, sigma_y, lo_y, hi_y, rng=r)
    else:
        py = r.uniform(top, bottom)

    x = int(round(clamp(px, 1, max(1, screen_w - 2))))
    y = int(round(clamp(py, 1, max(1, screen_h - 2))))
    return x, y


def jitter_point(
    x,
    y,
    max_offset_x=6,
    max_offset_y=6,
    screen_w=1220,
    screen_h=2712,
    rng=None,
):
    """围绕给定坐标做小范围三角分布抖动，并钳制在屏幕范围内"""
    r = rng if rng is not None else random
    ox = r.triangular(-abs(max_offset_x), abs(max_offset_x), 0.0) if max_offset_x > 0 else 0.0
    oy = r.triangular(-abs(max_offset_y), abs(max_offset_y), 0.0) if max_offset_y > 0 else 0.0
    nx = int(round(clamp(x + ox, 1, max(1, screen_w - 2))))
    ny = int(round(clamp(y + oy, 1, max(1, screen_h - 2))))
    return nx, ny


def sample_press_duration_ms(min_ms=38, max_ms=118, rng=None):
    """模拟真人手指轻触按压时长（毫秒），偏向 55~85ms"""
    r = rng if rng is not None else random
    lo = max(15, int(min_ms))
    hi = max(lo, int(max_ms))
    mode = lo + (hi - lo) * 0.42
    return int(round(r.triangular(lo, hi, mode)))


def sample_delay(base_sec, jitter_ratio=0.25, min_sec=0.12, max_sec=None, rng=None):
    """在基准延时附近做自然随机抖动"""
    r = rng if rng is not None else random
    base = float(base_sec)
    if base <= 0:
        return 0.0
    jr = clamp(float(jitter_ratio), 0.0, 0.8)
    lo = max(float(min_sec), base * (1.0 - jr))
    hi = base * (1.0 + jr)
    if max_sec is not None:
        hi = min(hi, float(max_sec))
        lo = min(lo, hi)
    return round(r.triangular(lo, hi, clamp(base, lo, hi)), 3)


def sample_post_reward_delay(min_sec=0.9, max_sec=2.6, rng=None):
    """奖励达成 / 倒计时归零后的自然反应缓冲时间（秒）"""
    r = rng if rng is not None else random
    lo = max(0.2, float(min_sec))
    hi = max(lo, float(max_sec))
    mode = lo + (hi - lo) * 0.38
    return round(r.triangular(lo, hi, mode), 3)


def sample_inter_ad_pause(min_sec=2.5, max_sec=6.2, rng=None):
    """相邻两条广告之间的自然间隔时间（秒）"""
    r = rng if rng is not None else random
    lo = max(0.5, float(min_sec))
    hi = max(lo, float(max_sec))
    mode = lo + (hi - lo) * 0.45
    return round(r.triangular(lo, hi, mode), 3)


def sample_backoff_delay(attempt, base_sec=1.5, factor=1.7, max_sec=18.0, rng=None):
    """带随机抖动的指数退避延时，替代固定频率机械重试"""
    r = rng if rng is not None else random
    idx = max(0, int(attempt) - 1)
    raw = min(float(max_sec), float(base_sec) * (float(factor) ** idx))
    lo = raw * 0.78
    hi = min(float(max_sec), raw * 1.25)
    return round(r.uniform(lo, hi), 3)


def build_human_swipe(
    x1,
    y1,
    x2,
    y2,
    base_dur_ms=420,
    min_dur_ms=320,
    max_dur_ms=620,
    drift_ratio=0.045,
    screen_w=1220,
    screen_h=2712,
    rng=None,
):
    """
    构造拟人化滑动参数 (nx1, ny1, nx2, ny2, dur_ms)：
    - 起终点加入轻微随机偏移，避免每次都沿屏幕正中线笔直滑动
    - 竖直滑动时引入轻微自然横向偏移；横向滑动时引入轻微纵向偏移
    - 滑动时长随机变化
    """
    r = rng if rng is not None else random
    dx = abs(x2 - x1)
    dy = abs(y2 - y1)
    drift_x = max(8, int(screen_w * drift_ratio))
    drift_y = max(8, int(screen_h * (drift_ratio * 0.55)))

    if dy >= dx:
        # 竖直滑动：起点与终点有轻微不同步的横向偏移 + 纵向起止微调
        sx1 = x1 + r.uniform(-drift_x, drift_x)
        sx2 = sx1 + r.uniform(-drift_x * 0.75, drift_x * 0.75)
        sy1 = y1 + r.uniform(-drift_y * 0.6, drift_y * 0.6)
        sy2 = y2 + r.uniform(-drift_y * 0.6, drift_y * 0.6)
    else:
        # 横向滑动
        sx1 = x1 + r.uniform(-drift_x * 0.5, drift_x * 0.5)
        sx2 = x2 + r.uniform(-drift_x * 0.5, drift_x * 0.5)
        sy1 = y1 + r.uniform(-drift_y, drift_y)
        sy2 = sy1 + r.uniform(-drift_y * 0.65, drift_y * 0.65)

    nx1 = int(round(clamp(sx1, 5, max(5, screen_w - 6))))
    ny1 = int(round(clamp(sy1, 5, max(5, screen_h - 6))))
    nx2 = int(round(clamp(sx2, 5, max(5, screen_w - 6))))
    ny2 = int(round(clamp(sy2, 5, max(5, screen_h - 6))))

    lo_d = max(160, min(int(min_dur_ms), int(base_dur_ms)))
    hi_d = max(lo_d, max(int(max_dur_ms), int(base_dur_ms)))
    mode_d = clamp(float(base_dur_ms), float(lo_d), float(hi_d))
    dur_ms = int(round(r.triangular(lo_d, hi_d, mode_d)))
    return nx1, ny1, nx2, ny2, dur_ms


def plan_task_order(enable_checkin, enable_svip, enable_coin, randomize=True, rng=None):
    """
    安全任务顺序规划：
    - 签到优先执行（避免签到弹窗干扰后续任务）
    - SVIP 视频与金币广告在启用随机化时随机排序，降低固定流程指纹
    """
    r = rng if rng is not None else random
    order = []
    if enable_checkin:
        order.append("checkin")
    mid = []
    if enable_svip:
        mid.append("svip")
    if enable_coin:
        mid.append("coin")
    if randomize and len(mid) > 1:
        r.shuffle(mid)
    order.extend(mid)
    return order


def should_do_micro_browse(prob=0.22, rng=None):
    """按概率决定是否执行一次自然微浏览（轻微上下滚动）"""
    p = clamp(float(prob), 0.0, 1.0)
    if p <= 0.0:
        return False
    r = rng if rng is not None else random
    return r.random() < p
