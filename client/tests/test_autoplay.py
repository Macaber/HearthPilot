import ctypes
import tempfile
import unittest
from pathlib import Path
from threading import Lock
from unittest.mock import Mock, patch

from client import overlay
from client.autoplay import ActionExecutor, AutoPlayController, normalize_automation_config
from client.hs_layout import ClientRect, HearthstoneLayout
from client.menu_tracker import MenuLogTracker
from client.power_log_parser import PowerLogTracker
from client.profiles import resolve_profile_config
from client.win_input import (
    INPUT,
    DryRunInputDriver,
    UserInterruptError,
    WindowInfo,
    interpolate_path,
    normalize_virtual_coords,
)


def _make_live_tracker():
    tracker = PowerLogTracker()
    power = [
        "CREATE_GAME",
        "GameEntity EntityID=1",
        "tag=STEP value=MAIN_ACTION",
        "tag=TURN value=4",
        "Player EntityID=2 PlayerID=1 GameAccountId=[hi=0 lo=0]",
        "tag=HERO_ENTITY value=20",
        "tag=CURRENT_PLAYER value=1",
        "tag=RESOURCES value=8",
        "Player EntityID=3 PlayerID=2 GameAccountId=[hi=0 lo=0]",
        "tag=HERO_ENTITY value=21",
        "FULL_ENTITY - Creating ID=20 CardID=HERO_01",
        "tag=CONTROLLER value=1",
        "tag=ZONE value=PLAY",
        "tag=CARDTYPE value=HERO",
        "FULL_ENTITY - Creating ID=21 CardID=HERO_08",
        "tag=CONTROLLER value=2",
        "tag=ZONE value=PLAY",
        "tag=CARDTYPE value=HERO",
        "FULL_ENTITY - Creating ID=22 CardID=CS2_102",
        "tag=CONTROLLER value=1",
        "tag=ZONE value=PLAY",
        "tag=CARDTYPE value=HERO_POWER",
        "tag=COST value=2",
        "FULL_ENTITY - Creating ID=31 CardID=CS2_182",
        "tag=CONTROLLER value=1",
        "tag=ZONE value=HAND",
        "tag=CARDTYPE value=MINION",
        "tag=ZONE_POSITION value=1",
        "tag=COST value=4",
        "FULL_ENTITY - Creating ID=32 CardID=CORE_EX1_606",
        "tag=CONTROLLER value=1",
        "tag=ZONE value=HAND",
        "tag=CARDTYPE value=SPELL",
        "tag=ZONE_POSITION value=2",
        "tag=COST value=2",
        "FULL_ENTITY - Creating ID=41 CardID=CS2_182",
        "tag=CONTROLLER value=1",
        "tag=ZONE value=PLAY",
        "tag=CARDTYPE value=MINION",
        "tag=ZONE_POSITION value=1",
        "tag=ATK value=4",
        "tag=HEALTH value=5",
        "FULL_ENTITY - Creating ID=51 CardID=CS2_182",
        "tag=CONTROLLER value=2",
        "tag=ZONE value=PLAY",
        "tag=CARDTYPE value=MINION",
        "tag=ZONE_POSITION value=1",
        "tag=ATK value=3",
        "tag=HEALTH value=3",
    ]
    for body in power:
        tracker.feed_line(f"GameState.DebugPrintPower() - {body}")
    options = "GameState.DebugPrintOptions() - "
    for body in (
        "id=10",
        "option 0 type=END_TURN mainEntity= error=INVALID errorParam=",
        "option 1 type=POWER mainEntity=[id=22] error=NONE errorParam=",
        "option 2 type=POWER mainEntity=[id=31] error=NONE errorParam=",
        "option 3 type=POWER mainEntity=[id=32] error=NONE errorParam=",
        "option 4 type=POWER mainEntity=[id=41] error=NONE errorParam=",
        "  target 0 entity=[id=21] error=NONE errorParam=",
        "  target 1 entity=[id=51] error=NONE errorParam=",
    ):
        tracker.feed_line(options + body)
    tracker.player_names.update(Local=1, Enemy=2)
    return tracker


class HearthstoneLayoutTests(unittest.TestCase):
    def test_aspect_ratio_projection_and_roundtrip(self):
        cases = [
            (ClientRect(0, 0, 1920, 1080), 240.0, 0.0, 1440.0, 1080.0),
            (ClientRect(0, 0, 2560, 1600), 213.3333, 0.0, 2133.3333, 1600.0),
            (ClientRect(0, 0, 1600, 1200), 0.0, 0.0, 1600.0, 1200.0),
            (ClientRect(0, 0, 3440, 1440), 760.0, 0.0, 1920.0, 1440.0),
            (ClientRect(100, 50, 1280, 720), 260.0, 50.0, 960.0, 720.0),
        ]
        for rect, ox, oy, pw, ph in cases:
            with self.subTest(rect=rect):
                layout = HearthstoneLayout(rect)
                self.assertAlmostEqual(ox, layout.origin_x, places=2)
                self.assertAlmostEqual(oy, layout.origin_y, places=2)
                self.assertAlmostEqual(pw, layout.play_w, places=2)
                self.assertAlmostEqual(ph, layout.play_h, places=2)
                pt = layout.own_hero()
                self.assertTrue(rect.contains(*pt))
                u, v = layout.from_screen(*pt)
                self.assertAlmostEqual(0.500, u, places=2)
                self.assertAlmostEqual(0.782, v, places=2)

    def test_narrow_window_uses_vertical_letterbox(self):
        layout = HearthstoneLayout(ClientRect(0, 0, 800, 900))
        self.assertAlmostEqual(800.0, layout.play_w)
        self.assertAlmostEqual(600.0, layout.play_h)
        self.assertAlmostEqual(0.0, layout.origin_x)
        self.assertAlmostEqual(150.0, layout.origin_y)

    def test_hand_fan_board_slots_mulligan_and_choices_are_monotonic(self):
        layout = HearthstoneLayout(ClientRect(0, 0, 1920, 1080))
        for count in range(1, 13):
            pts = [layout.hand_card(i, count) for i in range(count)]
            xs = [p[0] for p in pts]
            self.assertEqual(xs, sorted(xs))
            self.assertEqual(len(set(xs)), count)

        for count in range(1, 8):
            slots = [layout.board_drop_slot(pos, count) for pos in range(count + 1)]
            xs = [p[0] for p in slots]
            self.assertEqual(xs, sorted(xs))
            self.assertEqual(len(set(xs)), count + 1)
        self.assertEqual(layout.board_drop_slot(-1, 3), layout.board_drop_slot(3, 3))

        for count in (3, 4):
            mpts = [layout.mulligan_card(i, count) for i in range(count)]
            self.assertEqual([p[0] for p in mpts], sorted(p[0] for p in mpts))

        for count in (2, 3, 4, 5):
            cpts = [layout.choice_option(i, count) for i in range(count)]
            self.assertEqual([p[0] for p in cpts], sorted(p[0] for p in cpts))

    def test_layout_overrides_and_entity_resolution(self):
        layout = HearthstoneLayout(
            ClientRect(0, 0, 1920, 1080),
            overrides={"offset_x": 10, "offset_y": -5, "end_turn": [0.900, 0.500]},
        )
        self.assertEqual((240 + round(0.9 * 1440) + 10, round(0.5 * 1080) - 5), layout.end_turn())

        tracker = _make_live_tracker()
        snap = tracker.build_advise_request()
        self.assertEqual(layout.own_hero(), layout.resolve_entity_point(20, snap))
        self.assertEqual(layout.enemy_hero(), layout.resolve_entity_point(21, snap))
        self.assertEqual(layout.own_hero_power(), layout.resolve_entity_point(22, snap))
        self.assertEqual(layout.hand_card(0, 2), layout.resolve_entity_point(31, snap))
        self.assertEqual(layout.own_minion(0, 1), layout.resolve_entity_point(41, snap))
        self.assertEqual(layout.enemy_minion(0, 1), layout.resolve_entity_point(51, snap))
        self.assertIsNone(layout.resolve_entity_point(9999, snap))


class WinInputTests(unittest.TestCase):
    def test_input_struct_size_matches_win32_abi(self):
        expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(expected, ctypes.sizeof(INPUT))

    def test_normalize_virtual_coords_handles_negative_multimonitor(self):
        tl = normalize_virtual_coords(-1920, -1080, -1920, -1080, 3840, 2160)
        self.assertTrue(0 <= tl[0] <= 20 and 0 <= tl[1] <= 25)
        br = normalize_virtual_coords(1919, 1079, -1920, -1080, 3840, 2160)
        self.assertTrue(65515 <= br[0] <= 65535 and 65510 <= br[1] <= 65535)
        nx, ny = normalize_virtual_coords(0, 0, -1920, 0, 3840, 1080)
        self.assertGreater(nx, 32000)
        self.assertLess(nx, 34000)
        self.assertLess(ny, 100)

    def test_interpolate_path_reaches_exact_target_and_dry_run_records(self):
        path = interpolate_path(100, 200, 900, 600, 12)
        self.assertEqual(12, len(path))
        self.assertEqual((900, 600), path[-1])

        driver = DryRunInputDriver()
        driver.click(300, 400)
        driver.drag(100, 200, 500, 600)
        self.assertEqual([("click", "left", 300, 400), ("drag", 100, 200, 500, 600)], driver.actions)


class ActionExecutorTests(unittest.TestCase):
    def setUp(self):
        self.driver = DryRunInputDriver()
        self.layout = HearthstoneLayout(ClientRect(0, 0, 1920, 1080))
        self.cfg = normalize_automation_config({"dry_run": True})
        self.sleeps = []
        self.executor = ActionExecutor(self.driver, self.cfg, sleep_fn=self.sleeps.append)
        self.tracker = _make_live_tracker()
        self.snap = self.tracker.build_advise_request()

    def test_end_turn_and_hero_power(self):
        self.executor.execute_step(self.layout, self.tracker, self.snap, {"type": "END_TURN"})
        self.executor.execute_step(self.layout, self.tracker, self.snap, {"type": "HERO_POWER", "sourceEntityId": 22})
        self.executor.execute_step(
            self.layout, self.tracker, self.snap, {"type": "HERO_POWER", "sourceEntityId": 22, "targetEntityId": 51}
        )
        self.assertEqual(
            [
                ("click", "left", *self.layout.end_turn()),
                ("click", "left", *self.layout.own_hero_power()),
                ("click", "left", *self.layout.own_hero_power()),
                ("click", "left", *self.layout.enemy_minion(0, 1)),
            ],
            self.driver.actions,
        )

    def test_attacks_trade_prepare_and_location(self):
        self.executor.execute_step(
            self.layout, self.tracker, self.snap, {"type": "MINION_ATTACK", "sourceEntityId": 41, "targetEntityId": 51}
        )
        self.executor.execute_step(
            self.layout, self.tracker, self.snap, {"type": "HERO_ATTACK", "sourceEntityId": 20, "targetEntityId": 21}
        )
        self.executor.execute_step(self.layout, self.tracker, self.snap, {"type": "TRADE_CARD", "sourceEntityId": 32})
        self.executor.execute_step(self.layout, self.tracker, self.snap, {"type": "PREPARE_CARD", "sourceEntityId": 31})
        self.executor.execute_step(
            self.layout, self.tracker, self.snap, {"type": "ACTIVATE_LOCATION", "sourceEntityId": 41, "targetEntityId": 51}
        )
        self.assertEqual(
            [
                ("drag", *self.layout.own_minion(0, 1), *self.layout.enemy_minion(0, 1)),
                ("drag", *self.layout.own_hero(), *self.layout.enemy_hero()),
                ("drag", *self.layout.hand_card(1, 2), *self.layout.own_deck()),
                ("drag", *self.layout.hand_card(0, 2), *self.layout.own_deck()),
                ("click", "left", *self.layout.own_minion(0, 1)),
                ("click", "left", *self.layout.enemy_minion(0, 1)),
            ],
            self.driver.actions,
        )

    def test_play_card_variants(self):
        # Minion placement at pos=0 with battlecry target
        self.executor.execute_step(
            self.layout,
            self.tracker,
            self.snap,
            {"type": "PLAY_CARD", "sourceEntityId": 31, "position": 0, "targetEntityId": 51},
        )
        # Untargeted spell
        self.executor.execute_step(
            self.layout, self.tracker, self.snap, {"type": "PLAY_CARD", "sourceEntityId": 32}
        )
        # Targeted spell
        self.executor.execute_step(
            self.layout, self.tracker, self.snap, {"type": "PLAY_CARD", "sourceEntityId": 32, "targetEntityId": 21}
        )
        # ChooseOne spell with target
        self.executor.execute_step(
            self.layout,
            self.tracker,
            self.snap,
            {"type": "PLAY_CARD", "sourceEntityId": 32, "chooseOne": 2, "targetEntityId": 51},
        )
        self.assertEqual(
            [
                ("drag", *self.layout.hand_card(0, 2), *self.layout.board_drop_slot(0, 1)),
                ("click", "left", *self.layout.enemy_minion(0, 1)),
                ("drag", *self.layout.hand_card(1, 2), *self.layout.board_center()),
                ("drag", *self.layout.hand_card(1, 2), *self.layout.enemy_hero()),
                ("drag", *self.layout.hand_card(1, 2), *self.layout.board_center()),
                ("click", "left", *self.layout.choice_option(1, 2)),
                ("click", "left", *self.layout.enemy_minion(0, 1)),
            ],
            self.driver.actions,
        )

    def test_activate_old_god_with_alias_and_target(self):
        snap = {
            **self.snap,
            "ownBoard": [
                {
                    "entityId": 91,
                    "cardId": "BE_013",
                    "oldGodAbilities": ["BE_013t1", "BE_013t2", "BE_013t3", "BE_013t4"],
                }
            ],
        }
        self.executor.execute_step(
            self.layout,
            self.tracker,
            snap,
            {"type": "ACTIVATE_OLD_GOD", "sourceEntityId": 91, "ability": "BE_013t6", "targetEntityId": 51},
        )
        self.assertEqual(
            [
                ("click", "left", *self.layout.own_minion(0, 1)),
                ("click", "left", *self.layout.choice_option(2, 4)),
                ("click", "left", *self.layout.enemy_minion(0, 1)),
            ],
            self.driver.actions,
        )

    def test_mulligan_and_choices(self):
        mull_req = {
            "type": "mulligan",
            "offered": [
                {"entityId": 101, "cardId": "A", "cost": 1},
                {"entityId": 102, "cardId": "B", "cost": 7},
                {"entityId": 103, "cardId": "C", "cost": 8},
            ],
        }
        mull_resp = {
            "ok": True,
            "type": "mulligan",
            "keep": [{"entityId": 101}],
            "replace": [{"entityId": 102}, {"EntityId": 103}],
        }
        self.executor.execute_mulligan(self.layout, mull_req, mull_resp)
        self.executor.execute_mulligan(self.layout, mull_req, mull_resp, skip_card_toggles=True)
        self.assertEqual(
            [
                ("click", "left", *self.layout.mulligan_card(1, 3)),
                ("click", "left", *self.layout.mulligan_card(2, 3)),
                ("click", "left", *self.layout.mulligan_confirm()),
                ("click", "left", *self.layout.mulligan_confirm()),
            ],
            self.driver.actions,
        )

        self.driver.actions.clear()
        choose_req = {
            "type": "choose",
            "choiceType": "GENERAL",
            "choiceOptions": [{"entityId": 71, "cardId": "X"}, {"entityId": 72, "cardId": "Y"}],
        }
        choose_resp = {"ok": True, "type": "choose", "options": [{"entityId": 72, "cardId": "Y", "recommended": True}]}
        self.executor.execute_choice(self.layout, self.tracker, choose_req, choose_resp)

        target_req = {
            "type": "choose",
            "choiceType": "TARGET",
            "choiceOptions": [{"entityId": 51, "cardId": "CS2_182"}],
        }
        target_resp = {"ok": True, "type": "choose", "options": [{"entityId": 51, "cardId": "CS2_182"}]}
        self.executor.execute_choice(self.layout, self.tracker, target_req, target_resp, snapshot=self.snap)
        self.assertEqual(
            [
                ("click", "left", *self.layout.choice_option(1, 2)),
                ("click", "left", *self.layout.enemy_minion(0, 1)),
            ],
            self.driver.actions,
        )


class AutoPlayControllerTests(unittest.TestCase):
    def _make_controller(self, tracker=None, menu_tracker=None, driver=None, config=None, clock=None):
        tracker = tracker or _make_live_tracker()
        menu_tracker = menu_tracker or MenuLogTracker()
        driver = driver or DryRunInputDriver()
        clock = clock if clock is not None else [100.0]
        statuses = []
        traces = []

        def now_fn():
            return clock[0]

        def sleep_fn(dt):
            clock[0] += dt

        ctrl = AutoPlayController(
            tracker=tracker,
            menu_tracker=menu_tracker,
            tracker_lock=Lock(),
            config=config or {"enabled": True, "dry_run": False, "confirm_timeout": 0.25, "max_retries": 2},
            driver=driver,
            on_status=statuses.append,
            on_trace=traces.append,
            now_fn=now_fn,
            sleep_fn=sleep_fn,
        )
        return ctrl, tracker, menu_tracker, driver, clock, statuses, traces

    def test_animation_gates_and_candidate_fallback_execution(self):
        tracker = _make_live_tracker()
        tracker.feed_line("PowerTaskList.DebugPrintPower() - TAG_CHANGE Entity=GameEntity tag=TURN value=4")
        tracker.feed_line("PowerTaskList.DebugPrintPower() - TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION")
        clock = [100.0]
        ctrl, _, _, driver, _, _, traces = self._make_controller(tracker=tracker, clock=clock)

        req = tracker.build_advise_request()
        sig = tracker.state_signature()
        # First candidate (31) is illegal in options if we remove it; fallback (32) is legal!
        tracker.feed_line("GameState.DebugPrintOptions() - id=11")
        tracker.feed_line("GameState.DebugPrintOptions() - option 0 type=END_TURN mainEntity= error=INVALID")
        tracker.feed_line("GameState.DebugPrintOptions() - option 1 type=POWER mainEntity=[id=32] error=NONE")
        resp = {
            "ok": True,
            "type": "advise",
            "line": [{"type": "PLAY_CARD", "sourceEntityId": 31}],
            "candidates": [
                {"step": {"type": "PLAY_CARD", "sourceEntityId": 31}},
                {"step": {"type": "PLAY_CARD", "sourceEntityId": 32}},
            ],
        }
        ctrl.on_decision(1, req, resp, state_sig=sig, match_gen=tracker.match_generation)

        # Blocked by PowerTaskList turn-start animation until EndCurrentTaskList + 2.2s
        self.assertEqual("waiting_animation", ctrl.step_once())
        with patch("client.power_log_parser.time.monotonic", return_value=100.0):
            tracker.feed_line("PowerProcessor.EndCurrentTaskList() - m_currentTaskList=5")
        self.assertEqual("waiting_animation", ctrl.step_once())
        clock[0] = 102.3

        # Simulate confirmation happening asynchronously when click runs
        orig_drag = driver.drag

        def confirm_on_drag(*args, **kwargs):
            orig_drag(*args, **kwargs)
            tracker.feed_line("GameState.SendOption() - selectedOption=1 selectedTarget=0")

        driver.drag = confirm_on_drag
        self.assertEqual("executed", ctrl.step_once())
        self.assertEqual([("drag", *HearthstoneLayout(ClientRect(0, 0, 1920, 1080)).hand_card(1, 2),
                           *HearthstoneLayout(ClientRect(0, 0, 1920, 1080)).board_center())], driver.actions)
        self.assertIn("autoplay_action", traces)
        self.assertEqual("waiting_next_decision", ctrl.step_once())

    def test_timeout_cancels_and_pauses_after_max_retries(self):
        ctrl, tracker, _, driver, _, statuses, traces = self._make_controller()
        req = tracker.build_advise_request()
        sig = tracker.state_signature()
        resp = {"ok": True, "type": "advise", "line": [{"type": "END_TURN"}]}
        ctrl.on_decision(1, req, resp, state_sig=sig, match_gen=tracker.match_generation)

        self.assertEqual("retrying", ctrl.step_once())
        self.assertEqual("right", driver.actions[-1][1])
        self.assertTrue(ctrl.autoplay_enabled)

        self.assertEqual("failed", ctrl.step_once())
        self.assertFalse(ctrl.autoplay_enabled)
        self.assertIn("autoplay_error", traces)
        self.assertIn("操作未生效", statuses[-1])

    def test_user_interrupt_pauses_autoplay(self):
        ctrl, tracker, _, driver, _, statuses, traces = self._make_controller()
        driver.click = Mock(side_effect=UserInterruptError("user moved"))
        req = tracker.build_advise_request()
        ctrl.on_decision(
            1,
            req,
            {"ok": True, "type": "advise", "line": [{"type": "END_TURN"}]},
            state_sig=tracker.state_signature(),
            match_gen=tracker.match_generation,
        )
        self.assertEqual("user_interrupted", ctrl.step_once())
        self.assertFalse(ctrl.autoplay_enabled)
        self.assertIn("autoplay_user_interrupt", traces)
        self.assertIn("手动移动鼠标", statuses[-1])

    def test_foreground_gating_and_auto_queue_flow(self):
        bg_win = WindowInfo(hwnd=1, title="炉石传说", rect=ClientRect(0, 0, 1920, 1080), is_foreground=False, is_minimized=False)
        fg_win = WindowInfo(hwnd=1, title="炉石传说", rect=ClientRect(0, 0, 1920, 1080), is_foreground=True, is_minimized=False)
        driver = DryRunInputDriver(window=bg_win)
        tracker = PowerLogTracker()
        menu = MenuLogTracker()
        clock = [10.0]
        ctrl, _, _, _, _, _, _ = self._make_controller(
            tracker=tracker,
            menu_tracker=menu,
            driver=driver,
            config={"enabled": False, "auto_queue": True, "require_foreground": True, "auto_queue_deck_slot": "auto"},
            clock=clock,
        )
        ctrl._get_profile_deck_name = lambda: "防战"

        menu.feed_loading_screen_line("LoadingScreen.OnSceneLoaded() - prevMode=HUB currMode=GAMEPLAY", now=1.0)
        self.assertEqual("not_foreground", ctrl.step_once())

        driver._custom_window = fg_win
        self.assertEqual("menu_clicked", ctrl.step_once())
        layout = HearthstoneLayout(fg_win.rect)
        self.assertEqual(("click", "left", *layout.menu_dismiss_point()), driver.actions[-1])

        clock[0] = 20.0
        menu.feed_loading_screen_line("LoadingScreen.OnSceneLoaded() - prevMode=GAMEPLAY currMode=HUB", now=20.0)
        self.assertEqual("menu_clicked", ctrl.step_once())
        self.assertEqual(("click", "left", *layout.menu_hub_play()), driver.actions[-1])

        clock[0] = 25.0
        menu.feed_decks_line("### 克苏恩德")
        menu.feed_decks_line("AAEAAQAAAAA=")
        menu.feed_decks_line("标准模式")
        menu.feed_decks_line("### 防战")
        menu.feed_decks_line("AAECAQAAAAA=")
        menu.feed_decks_line("标准模式")
        menu.feed_loading_screen_line("LoadingScreen.OnSceneLoaded() - prevMode=HUB currMode=TOURNAMENT", now=25.0)
        self.assertEqual("waiting_menu", ctrl.step_once())

        clock[0] = 28.0
        self.assertEqual("deck_selected", ctrl.step_once())
        self.assertEqual(("click", "left", *layout.menu_deck_slot(2)), driver.actions[-1])

        clock[0] = 32.0
        self.assertEqual("menu_clicked", ctrl.step_once())
        self.assertEqual(("click", "left", *layout.menu_tournament_play()), driver.actions[-1])

        menu.feed_game_net_line("GameMgr.ChangeFindGameState() - state: BNET_QUEUE_UPDATED")
        self.assertEqual("queuing", ctrl.step_once())

    def test_profile_automation_merge_and_offline_replay_isolation(self):
        cfg = {
            "active_profile": "A",
            "automation": {"enabled": False, "confirm_timeout": 3.0, "layout_overrides": {"offset_x": 4}},
            "profiles": {
                "A": {"deck_name": "A", "model": "m.pt", "automation": {"auto_queue": True}},
            },
        }
        _, merged = resolve_profile_config(cfg, "A")
        self.assertTrue(merged["automation"]["auto_queue"])
        self.assertEqual(3.0, merged["automation"]["confirm_timeout"])
        self.assertEqual({"offset_x": 4}, merged["automation"]["layout_overrides"])

        app = overlay.AdvisorOverlayApp.__new__(overlay.AdvisorOverlayApp)
        app.tracker = _make_live_tracker()
        app.tracker_lock = Lock()
        app.request_lock = Lock()
        app.running = True
        app.req_seq = 5
        app.daemon = Mock()
        app.daemon.request.return_value = {"ok": True, "type": "advise", "line": [{"type": "END_TURN"}]}
        app.ui_queue = Mock()
        app.autoplay = Mock()
        app._advise_meta = Mock(return_value=None)
        app._run_request({"type": "advise", "turn": 4}, 5, app.daemon, is_replay=True)
        app.autoplay.on_decision.assert_not_called()


if __name__ == "__main__":
    unittest.main()
