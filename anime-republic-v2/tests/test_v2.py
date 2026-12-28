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
