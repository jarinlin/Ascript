# -*- coding: utf-8 -*-
r"""
anime-republic-v2 本地单元测试与 Mock AScript API 冒烟测试。
运行方式：
  python -m unittest discover -s K:\desk\Ascript-repo\anime-republic-v2\tests -v
"""

import importlib
import os
import random
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import compat
import config as cfg
import humanize as hz


class _FakeRect:
    def __init__(self, left, top, right, bottom):
        self.left = left
        self.top = top
        self.right = right
        self.bottom = bottom

    def centerX(self):
        return (self.left + self.right) // 2

    def centerY(self):
        return (self.top + self.bottom) // 2


class _FakeNode:
    def __init__(self, bounds, text="", desc="", rid="", cls="android.widget.ImageView", clickable=True):
        self.rect = _FakeRect(*bounds)
        self.text = text
        self.desc = desc
        self.id = rid
        self.className = cls
        self.clickable = clickable
        self.clicked_via_node = False

    def click(self):
        self.clicked_via_node = True


class TestHumanize(unittest.TestCase):
    def test_sample_point_in_bounds_margin_and_variance(self):
        rng = random.Random(42)
        bounds = (100, 200, 300, 280)
        pts = [hz.sample_point_in_bounds(bounds, margin_ratio=0.18, screen_w=720, screen_h=1280, rng=rng) for _ in range(120)]
        self.assertEqual(len(pts), 120)
        # Must stay inside inner margin and screen
        for x, y in pts:
            self.assertGreaterEqual(x, 100 + int(200 * 0.18) - 1)
            self.assertLessEqual(x, 300 - int(200 * 0.18) + 1)
            self.assertGreaterEqual(y, 200 + int(80 * 0.18) - 1)
            self.assertLessEqual(y, 280 - int(80 * 0.18) + 1)
        # Must NOT hammer exact pixel center every time
        unique_pts = set(pts)
        self.assertGreater(len(unique_pts), 25)
        self.assertLess(pts.count((200, 240)), 20)

    def test_sample_point_tiny_and_invalid_bounds(self):
        rng = random.Random(7)
        self.assertIsNone(hz.sample_point_in_bounds((50, 50, 50, 60)))
        x, y = hz.sample_point_in_bounds((10, 10, 16, 16), screen_w=720, screen_h=1280, rng=rng)
        self.assertTrue(10 <= x <= 16 and 10 <= y <= 16)

    def test_jitter_point_clamps_to_screen(self):
        rng = random.Random(99)
        for _ in range(50):
            x, y = hz.jitter_point(0, 0, 10, 10, screen_w=720, screen_h=1280, rng=rng)
            self.assertGreaterEqual(x, 1)
            self.assertGreaterEqual(y, 1)
            x2, y2 = hz.jitter_point(720, 1280, 10, 10, screen_w=720, screen_h=1280, rng=rng)
            self.assertLessEqual(x2, 718)
            self.assertLessEqual(y2, 1278)

    def test_delays_and_backoff(self):
        rng = random.Random(123)
        durs = [hz.sample_press_duration_ms(38, 118, rng=rng) for _ in range(50)]
        self.assertTrue(all(38 <= d <= 118 for d in durs))
        self.assertGreater(len(set(durs)), 10)

        post_d = [hz.sample_post_reward_delay(0.9, 2.6, rng=rng) for _ in range(40)]
        self.assertTrue(all(0.9 <= d <= 2.6 for d in post_d))

        inter_d = [hz.sample_inter_ad_pause(2.5, 6.2, rng=rng) for _ in range(40)]
        self.assertTrue(all(2.5 <= d <= 6.2 for d in inter_d))

        b1 = hz.sample_backoff_delay(1, base_sec=1.5, factor=1.7, max_sec=18.0, rng=random.Random(1))
        b3 = hz.sample_backoff_delay(3, base_sec=1.5, factor=1.7, max_sec=18.0, rng=random.Random(1))
        b8 = hz.sample_backoff_delay(8, base_sec=1.5, factor=1.7, max_sec=18.0, rng=random.Random(1))
        self.assertLess(b1, b3)
        self.assertLessEqual(b8, 18.0)

    def test_build_human_swipe(self):
        rng = random.Random(55)
        swipes = [hz.build_human_swipe(360, 1024, 360, 410, 420, 320, 620, 0.045, 720, 1280, rng=rng) for _ in range(30)]
        for x1, y1, x2, y2, dur in swipes:
            self.assertTrue(5 <= x1 <= 714 and 5 <= x2 <= 714)
            self.assertTrue(5 <= y1 <= 1274 and 5 <= y2 <= 1274)
            self.assertTrue(320 <= dur <= 620)
            self.assertGreater(y1, y2)
        # Should have natural variance in x1/x2/dur
        self.assertGreater(len(set(s[0] for s in swipes)), 10)
        self.assertGreater(len(set(s[4] for s in swipes)), 10)

    def test_plan_task_order(self):
        seen = set()
        for seed in range(30):
            order = hz.plan_task_order(True, True, True, randomize=True, rng=random.Random(seed))
            self.assertEqual(order[0], "checkin")
            self.assertEqual(set(order), {"checkin", "svip", "coin"})
            seen.add(tuple(order))
        self.assertEqual(len(seen), 2)


class TestCompat(unittest.TestCase):
    def test_classify_external_pkg(self):
        fn = lambda p: compat.classify_external_pkg(p, cfg.APP_PKG, cfg.ASCRIPT_PKG, cfg.MIUI_SEC_PKG)
        self.assertEqual(fn(cfg.APP_PKG), "self")
        self.assertEqual(fn(cfg.ASCRIPT_PKG), "ascript")
        self.assertEqual(fn(cfg.MIUI_SEC_PKG), "miui_perm")
        self.assertEqual(fn("com.google.android.packageinstaller"), "installer")
        self.assertEqual(fn("com.xiaomi.market"), "app_store")
        self.assertEqual(fn("com.android.chrome"), "browser")
        self.assertEqual(fn("com.sankuai.meituan"), "third_party")
        self.assertEqual(fn(""), "unknown")

    def test_corner_icon_close_candidates(self):
        nodes = [
            # Decoy shade must be rejected
            _FakeNode((630, 50, 690, 110), rid="com.app:id/tobid_interstitial_skip_shade"),
            # Mute button must be rejected
            _FakeNode((30, 50, 80, 100), rid="com.app:id/ad_mute_iv"),
            # Countdown button must be rejected
            _FakeNode((620, 50, 690, 100), text="15s", rid="com.app:id/timer_tv"),
            # Valid top-right icon close
            _FakeNode((640, 55, 695, 110), rid="com.app:id/unknown_close_iv"),
            # Valid top-left icon close
            _FakeNode((24, 55, 76, 107), desc="关闭"),
            # Oversized banner in middle must be rejected
            _FakeNode((50, 400, 670, 900), rid="com.app:id/banner_iv"),
        ]
        cands = compat.find_corner_icon_close_candidates(nodes, 720, 1280)
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0][2], "top_right")
        self.assertEqual(cands[1][2], "top_left")

    def test_fallback_close_tracker(self):
        tr = compat.FallbackCloseTracker()
        zones = [tr.next_zone(720, 1280) for _ in range(4)]
        names = [z[0] for z in zones]
        self.assertIn("top_right_inner", names)
        self.assertIn("top_left_bar", names)
        for _, x, y in zones:
            self.assertTrue(0 < x < 720 and 0 < y < 250)

    def test_stall_detector(self):
        sd = compat.StallDetector(cd_stall_sec=8.0, screen_stall_sec=14.0)
        sd.reset(100.0)
        self.assertEqual(sd.update(101.0, 20, [{"text": "20s"}])[0], None)
        self.assertEqual(sd.update(105.0, 20, [{"text": "20s"}])[0], None)
        kind, dt = sd.update(110.0, 20, [{"text": "20s"}])
        self.assertEqual(kind, "countdown_frozen")
        self.assertGreaterEqual(dt, 8.0)

        # Black screen detection
        sd.reset(200.0)
        self.assertEqual(sd.update(201.0, None, [])[0], None)
        kind2, dt2 = sd.update(216.0, None, [])
        self.assertEqual(kind2, "black_screen")
        self.assertGreaterEqual(dt2, 14.0)

        # Static playable screen detection
        sd.reset(300.0)
        self.assertEqual(sd.update(301.0, None, [{"text": "点击继续"}])[0], None)
        kind3, _ = sd.update(316.0, None, [{"text": "点击继续"}])
        self.assertEqual(kind3, "static_screen")


class TestInitSmokeWithMockAScript(unittest.TestCase):
    def test_import_and_interaction_wrappers(self):
        clicks = []
        slides = []

        # Build mock ascript.android.* modules
        ascript_mod = types.ModuleType("ascript")
        android_mod = types.ModuleType("ascript.android")
        action_mod = types.ModuleType("ascript.android.action")
        system_mod = types.ModuleType("ascript.android.system")
        node_mod = types.ModuleType("ascript.android.node")
        screen_mod = types.ModuleType("ascript.android.screen")

        def _mock_click(x, y, dur=None):
            clicks.append((x, y, dur))

        def _mock_slide(x1, y1, x2, y2, dur):
            slides.append((x1, y1, x2, y2, dur))

        action_mod.click = _mock_click
        action_mod.slide = _mock_slide
        action_mod.back = lambda: None
        action_mod.home = lambda: None
        action_mod.recents = lambda: None
        system_mod.open = lambda pkg: None
        system_mod.open_app_setting = lambda pkg: None
        system_mod.shell = lambda cmd: ""

        class _MockSelector:
            def __init__(self, *args, **kwargs): pass
            def text(self, *a): return self
            def desc(self, *a): return self
            def id(self, *a): return self
            def find(self): return None
            def find_all(self, *a): return []

        class _MockOcr:
            @staticmethod
            def set_engine(*a): pass
            @staticmethod
            def find_all(*a, **k): return []

        node_mod.Selector = _MockSelector
        screen_mod.Ocr = _MockOcr
        android_mod.action = action_mod
        android_mod.system = system_mod
        android_mod.node = node_mod
        android_mod.screen = screen_mod
        ascript_mod.android = android_mod

        saved = {}
        for k, v in {
            "ascript": ascript_mod,
            "ascript.android": android_mod,
            "ascript.android.action": action_mod,
            "ascript.android.system": system_mod,
            "ascript.android.node": node_mod,
            "ascript.android.screen": screen_mod,
        }.items():
            saved[k] = sys.modules.get(k)
            sys.modules[k] = v

        old_env = os.environ.get("ANIME_REP_V2_NO_AUTORUN")
        os.environ["ANIME_REP_V2_NO_AUTORUN"] = "1"
        try:
            spec = importlib.util.spec_from_file_location("anime_rep_v2_main", str(ROOT / "__init__.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod.SCREEN_W, mod.SCREEN_H = 720, 1280

            # Test click_node with 3-arg dur support
            n = _FakeNode((500, 820, 680, 900), text="去观看")
            self.assertTrue(mod.click_node(n, "test-btn"))
            self.assertEqual(len(clicks), 1)
            x, y, dur = clicks[0]
            self.assertTrue(500 <= x <= 680 and 820 <= y <= 900)
            self.assertTrue(cfg.PRESS_DUR_MIN_MS <= dur <= cfg.PRESS_DUR_MAX_MS)

            # Test 2-arg TypeError fallback
            two_arg_clicks = []
            action_mod.click = lambda x, y: two_arg_clicks.append((x, y))
            mod.human_click_point(360, 640, "two-arg-test")
            self.assertEqual(len(two_arg_clicks), 1)

            # Test human_swipe
            mod.human_swipe(360, 1000, 360, 400, 420, "test-swipe")
            self.assertEqual(len(slides), 1)
            self.assertTrue(cfg.SWIPE_DUR_MIN_MS <= slides[0][4] <= cfg.SWIPE_DUR_MAX_MS)

            # Test summary formatting includes v2 metrics
            summary = mod.build_summary(125, 3880)
            self.assertIn("v2指标:", summary)
            self.assertIn("3880", summary)
        finally:
            if old_env is None:
                os.environ.pop("ANIME_REP_V2_NO_AUTORUN", None)
            else:
                os.environ["ANIME_REP_V2_NO_AUTORUN"] = old_env
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v


if __name__ == "__main__":
    unittest.main()


class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class TestAuditFixes(unittest.TestCase):
    def test_stall_detector_tolerates_non_dict_ocr_items(self):
        sd = compat.StallDetector(cd_stall_sec=8.0, screen_stall_sec=14.0)
        sd.reset(0.0)
        items = [_Obj(text="广告"), "raw-string", None, {"text": "跳过"}]
        self.assertEqual(sd.update(1.0, None, items)[0], None)
        kind, _ = sd.update(16.0, None, items)
        self.assertEqual(kind, "static_screen")
        # 非 dict 项里的文字变化应被视为画面变化
        self.assertEqual(sd.update(17.0, None, [_Obj(text="点击继续")])[0], None)

    def test_download_cancel_in_ad_excludes_generic_close(self):
        rx_ad = compat.DOWNLOAD_CONFIRM_CANCEL_IN_AD_RE
        self.assertIsNone(rx_ad.match("关闭"))
        for t in ("取消", "暂不下载", "暂不安装", "拒绝", "不允许"):
            self.assertIsNotNone(rx_ad.match(t), t)
        src = (ROOT / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("compat.DOWNLOAD_CONFIRM_CANCEL_IN_AD_RE.pattern", src)
        self.assertNotIn("last_cd_change_ts", src)

    def test_pre_reward_static_stall_does_not_close_or_back(self):
        src = (ROOT / "__init__.py").read_text(encoding="utf-8")
        start = src.index("# black_screen / static_screen")
        end = src.index("# 4f.", start)
        block = src[start:end]
        self.assertNotIn("press_back()", block)
        self.assertNotIn("find_corner_icon_close_candidates", block)

    def test_runner_keeps_v1_cold_start_hide_and_local_config(self):
        ps = (ROOT / "run_daily_emu_v2.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("am force-stop $AppPackage", ps)
        self.assertIn("local_config.py", ps)
        self.assertIn("ERROR: 缺少 local_config.py", ps)
        # 触发前隐藏窗口（Hide-Mumu 调用出现在 PushOnly 判断之前）
        self.assertLess(ps.index("# 隐藏模拟器窗口"), ps.index("if ($PushOnly)"))
        raw = (ROOT / "run_daily_emu_v2.ps1").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))


class TestSimulatedAdLoop(unittest.TestCase):
    """用可控时钟 + 脚本化屏幕状态驱动 watch_reward_ad，覆盖未在真机走过的广告分支。"""

    def _load(self):
        ascript_mod = types.ModuleType("ascript")
        android_mod = types.ModuleType("ascript.android")
        action_mod = types.ModuleType("ascript.android.action")
        system_mod = types.ModuleType("ascript.android.system")
        node_mod = types.ModuleType("ascript.android.node")
        screen_mod = types.ModuleType("ascript.android.screen")
        self.clicks = []
        self.backs = []
        action_mod.click = lambda x, y, dur=None: self.clicks.append((x, y))
        action_mod.slide = lambda *a: None
        action_mod.back = lambda: self.backs.append("back")
        system_mod.open = lambda pkg: None
        system_mod.shell = lambda cmd: ""

        class _Sel:
            def __init__(self, *a, **k): pass
            def text(self, *a): return self
            def desc(self, *a): return self
            def id(self, *a): return self
            def find(self): return None
            def find_all(self, *a): return []

        class _Ocr:
            @staticmethod
            def set_engine(*a): pass
            @staticmethod
            def find_all(*a, **k): return []

        node_mod.Selector = _Sel
        screen_mod.Ocr = _Ocr
        android_mod.action = action_mod
        android_mod.system = system_mod
        android_mod.node = node_mod
        android_mod.screen = screen_mod
        saved = {k: sys.modules.get(k) for k in ("ascript", "ascript.android", "ascript.android.action", "ascript.android.system", "ascript.android.node", "ascript.android.screen")}
        sys.modules.update({"ascript": ascript_mod, "ascript.android": android_mod, "ascript.android.action": action_mod, "ascript.android.system": system_mod, "ascript.android.node": node_mod, "ascript.android.screen": screen_mod})
        old_env = os.environ.get("ANIME_REP_V2_NO_AUTORUN")
        os.environ["ANIME_REP_V2_NO_AUTORUN"] = "1"
        try:
            spec = importlib.util.spec_from_file_location("anime_rep_v2_sim", str(ROOT / "__init__.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            if old_env is None:
                os.environ.pop("ANIME_REP_V2_NO_AUTORUN", None)
            else:
                os.environ["ANIME_REP_V2_NO_AUTORUN"] = old_env
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
        mod.SCREEN_W, mod.SCREEN_H = 720, 1280
        mod.LOG_FILE = str(ROOT / "tests" / "_sim_run.log")
        clock = {"t": 1000.0}
        mod.time.time = lambda: clock["t"]
        mod.time.sleep = lambda s: clock.__setitem__("t", clock["t"] + max(0.0, float(s)))
        self.clock = clock
        return mod

    def _drive(self, mod, screen_fn):
        mod.ocr_all = lambda rect=None: screen_fn(self.clock["t"])
        mod.get_foreground_pkg = lambda: getattr(self, "pkg", cfg.APP_PKG)
        mod.is_on_task_center = lambda: False
        mod.find_node_text = lambda p: None
        mod.find_node_desc = lambda p: None
        mod.find_first_node_by_ids = lambda ids: (None, "")
        mod._close_ad_landing_page = lambda: False
        mod.is_interstitial_showing = lambda: False
        mod._all_nodes = lambda: getattr(self, "nodes", [])
        mod.bring_anime_to_front = lambda wait_sec=2.5: None
        mod.press_back = lambda: self.backs.append("back")

    def test_static_no_text_ad_before_reward_is_not_closed(self):
        mod = self._load()
        self.pkg = cfg.APP_PKG
        self.nodes = [_FakeNode((640, 40, 700, 100), rid="unknown_iv")]
        self._drive(mod, lambda t: [])
        ok = mod.watch_reward_ad("sim-black")
        self.assertFalse(ok)
        self.assertEqual(self.backs, [])
        self.assertEqual(self.clicks, [])
        self.assertGreaterEqual(mod.STATS["stalls_recovered"], 1)

    def test_reward_then_corner_icon_close(self):
        mod = self._load()
        self.pkg = cfg.APP_PKG
        self.nodes = [_FakeNode((640, 40, 700, 100), rid="unknown_close_iv")]
        self._drive(mod, lambda t: [{"text": "已获得奖励", "center_x": 300, "center_y": 600}])
        mod.watch_reward_ad("sim-reward")
        self.assertGreaterEqual(mod.STATS["icon_closes"], 1)
        self.assertTrue(self.clicks)
        for x, y in self.clicks:
            self.assertTrue(640 <= x <= 700 and 40 <= y <= 100, (x, y))

    def test_external_installer_redirect_is_cancelled_and_returned(self):
        mod = self._load()
        self.pkg = "com.android.packageinstaller"
        self._drive(mod, lambda t: [])
        brought = []
        mod.bring_anime_to_front = lambda wait_sec=2.5: brought.append(wait_sec)
        cancelled = []
        cancel_node = _FakeNode((200, 1100, 340, 1160), text="取消")
        mod.find_node_text = lambda p: cancel_node if p == "^取消$" else None
        orig_click = mod.click_node
        mod.click_node = lambda n, label="": cancelled.append(label) or True
        mod.watch_reward_ad("sim-installer")
        self.assertTrue(cancelled)
        self.assertTrue(brought)
        self.assertGreaterEqual(mod.STATS["redirects_recovered"], 1)

    def test_accidental_browser_redirect_short_stay(self):
        mod = self._load()
        self.pkg = "com.android.chrome"
        self._drive(mod, lambda t: [])
        brought_at = []
        mod.bring_anime_to_front = lambda wait_sec=2.5: brought_at.append(self.clock["t"])
        start = self.clock["t"]
        mod.watch_reward_ad("sim-browser")
        self.assertTrue(brought_at)
        self.assertLessEqual(brought_at[0] - start, 3.5 + 12.0)

    def test_coin_row_progress_reads_same_row_only(self):
        mod = self._load()
        title = _FakeNode((40, 900, 300, 950), text="看广告领金币")
        same_row = _FakeNode((300, 905, 360, 945), text="(1/3)")
        other_row = _FakeNode((300, 600, 360, 640), text="(0/3)")
        mod.find_node_text = lambda p: title if "看广告领金币" in p else None
        mod.find_all_nodes_text = lambda p: [other_row, same_row]
        self.assertEqual(mod._coin_row_progress(), 1)
        mod.find_node_text = lambda p: None
        self.assertIsNone(mod._coin_row_progress())

    def test_svip_progress_ignores_other_tasks_claimed_labels(self):
        mod = self._load()
        mod.SCREEN_W, mod.SCREEN_H = 720, 1280
        header = _FakeNode((40, 250, 300, 290), text="看视频 领SVIP 尊享")
        card1 = _FakeNode((60, 330, 140, 360), text="已领取")
        card2 = _FakeNode((260, 330, 340, 360), text="已领取")
        other_done = _FakeNode((600, 900, 690, 940), text="已完成")
        other_claimed = _FakeNode((600, 1000, 690, 1040), text="已领取")
        mod.find_node_text = lambda p: header if p == "领SVIP" else None
        mod.find_all_nodes_text = lambda p: [card1, card2, other_done, other_claimed] if p == "^已领取$" else []
        self.assertEqual(mod._svip_progress(), ("claimed", 2))
        # 「今日已看 n/3」存在时优先使用它
        today = _FakeNode((40, 300, 200, 330), text="今日已看 1/3")
        mod.find_node_text = lambda p: today if "今日已看" in p else (header if p == "领SVIP" else None)
        self.assertEqual(mod._svip_progress(), ("today", 1))
        mod.find_node_text = lambda p: None
        self.assertIsNone(mod._svip_progress())

    def test_svip_recount_uses_svip_only_progress(self):
        src = (ROOT / "__init__.py").read_text(encoding="utf-8")
        self.assertNotIn('len(find_all_nodes_text(r"^已领取$|^已完成$"))', src)
        start = src.index("def do_svip_videos():")
        end = src.index("def _node_bounds(", start)
        block = src[start:end]
        self.assertIn("before_svip = _svip_progress()", block)
        self.assertIn("after_svip = _svip_progress()", block)
        self.assertIn("ensure_task_center()", block[block.index("ad_ok = watch_reward_ad"):])
