"""Automated action execution and queue control driven by Power.log and Win32 input."""
from __future__ import annotations

import threading
import time
from contextlib import nullcontext

if __package__:
    from .hs_layout import HearthstoneLayout
    from .power_log_parser import OLD_GOD_ABILITY_ALIASES
    from .win_input import InputDriverError, UserInterruptError
else:
    from hs_layout import HearthstoneLayout
    from power_log_parser import OLD_GOD_ABILITY_ALIASES
    from win_input import InputDriverError, UserInterruptError


DEFAULT_AUTOMATION_CONFIG = {
    "enabled": False,
    "auto_queue": False,
    "dry_run": False,
    "require_foreground": True,
    "auto_focus_window": False,
    "pause_on_user_move": True,
    "user_interrupt_px": 120,
    "move_duration": 0.16,
    "drag_duration": 0.22,
    "action_delay": 0.25,
    "confirm_timeout": 2.5,
    "max_retries": 3,
    "mulligan_delay": None,
    "turn_start_delay": 2.2,
    "action_settle_delay": 0.65,
    "choice_settle_delay": None,
    "menu_click_cooldown": 3.5,
    "auto_queue_deck_slot": None,
    "window_titles": ["Hearthstone", "炉石传说"],
    "layout_overrides": {},
}


def normalize_automation_config(raw: dict | None) -> dict:
    """Merge user automation settings onto DEFAULT_AUTOMATION_CONFIG safely."""
    cfg = dict(DEFAULT_AUTOMATION_CONFIG)
    if isinstance(raw, dict):
        for key, value in raw.items():
            cfg[key] = value
    titles = cfg.get("window_titles")
    if isinstance(titles, str):
        cfg["window_titles"] = [titles]
    elif not isinstance(titles, list) or not titles:
        cfg["window_titles"] = list(DEFAULT_AUTOMATION_CONFIG["window_titles"])
    if not isinstance(cfg.get("layout_overrides"), dict):
        cfg["layout_overrides"] = {}
    cfg["enabled"] = bool(cfg.get("enabled", False))
    cfg["auto_queue"] = bool(cfg.get("auto_queue", False))
    cfg["dry_run"] = bool(cfg.get("dry_run", False))
    cfg["require_foreground"] = bool(cfg.get("require_foreground", True))
    cfg["auto_focus_window"] = bool(cfg.get("auto_focus_window", False))
    cfg["pause_on_user_move"] = bool(cfg.get("pause_on_user_move", True))
    cfg["user_interrupt_px"] = max(0, int(cfg.get("user_interrupt_px", 120)))
    cfg["move_duration"] = max(0.0, float(cfg.get("move_duration", 0.16)))
    cfg["drag_duration"] = max(0.0, float(cfg.get("drag_duration", 0.22)))
    cfg["action_delay"] = max(0.0, float(cfg.get("action_delay", 0.25)))
    cfg["confirm_timeout"] = max(0.1, float(cfg.get("confirm_timeout", 2.5)))
    cfg["max_retries"] = max(1, int(cfg.get("max_retries", 3)))
    cfg["turn_start_delay"] = max(0.0, float(cfg.get("turn_start_delay", 2.2)))
    cfg["action_settle_delay"] = max(0.0, float(cfg.get("action_settle_delay", 0.65)))
    cfg["menu_click_cooldown"] = max(0.5, float(cfg.get("menu_click_cooldown", 3.5)))
    return cfg


class ActionExecutor:
    """Translates high-level HearthPilot decisions into mouse clicks and drags."""

    def __init__(self, driver, config: dict, sleep_fn=time.sleep, tracker_lock=None):
        self.driver = driver
        self.config = config
        self._sleep = sleep_fn
        self._tracker_lock = tracker_lock

    def _interrupt_px(self) -> int:
        if self.config.get("pause_on_user_move", True):
            return max(0, int(self.config.get("user_interrupt_px", 120)))
        return 0

    def _move_dur(self) -> float:
        return max(0.0, float(self.config.get("move_duration", 0.16)))

    def _drag_dur(self) -> float:
        return max(0.0, float(self.config.get("drag_duration", 0.22)))

    def _click(self, x: int, y: int, cancel_check=None, duration: float | None = None) -> None:
        self.driver.click(
            x,
            y,
            button="left",
            duration=self._move_dur() if duration is None else duration,
            cancel_check=cancel_check,
            interrupt_px=self._interrupt_px(),
        )

    def _drag(self, x1: int, y1: int, x2: int, y2: int, cancel_check=None) -> None:
        self.driver.drag(
            x1,
            y1,
            x2,
            y2,
            move_duration=self._move_dur(),
            drag_duration=self._drag_dur(),
            cancel_check=cancel_check,
            interrupt_px=self._interrupt_px(),
        )

    def cancel_interaction(self, layout: HearthstoneLayout, cancel_check=None) -> None:
        x, y = layout.safe_cancel_point()
        self.driver.right_click(
            x,
            y,
            duration=min(0.12, self._move_dur()),
            cancel_check=cancel_check,
            interrupt_px=self._interrupt_px(),
        )

    def _with_tracker_lock(self):
        return self._tracker_lock if self._tracker_lock is not None else nullcontext()

    def execute_mulligan(
        self,
        layout: HearthstoneLayout,
        request: dict,
        response: dict,
        cancel_check=None,
        *,
        skip_card_toggles: bool = False,
    ) -> str:
        offered = request.get("offered") or []
        offered_ids = [card.get("entityId") for card in offered]
        total = len(offered_ids)
        replace_ids = []
        for entry in response.get("replace") or []:
            eid = entry.get("entityId", entry.get("EntityId"))
            if eid is not None:
                replace_ids.append(eid)

        toggled = 0
        if not skip_card_toggles and total > 0:
            for eid in replace_ids:
                if eid in offered_ids:
                    idx = offered_ids.index(eid)
                    x, y = layout.mulligan_card(idx, total)
                    self._click(x, y, cancel_check=cancel_check)
                    toggled += 1
                    self._sleep(0.24)

        cx, cy = layout.mulligan_confirm()
        self._click(cx, cy, cancel_check=cancel_check)
        return f"换牌确认（替换 {toggled} 张）"

    def execute_choice(
        self,
        layout: HearthstoneLayout,
        tracker,
        request: dict,
        response: dict,
        cancel_check=None,
        *,
        snapshot: dict | None = None,
    ) -> str:
        options = response.get("options") or []
        if not options:
            raise InputDriverError("选择响应中缺少可选项")
        chosen = next((opt for opt in options if opt.get("recommended")), options[0])
        chosen_eid = chosen.get("entityId")
        chosen_cid = chosen.get("cardId", "")
        choice_type = (request.get("choiceType") or "GENERAL").upper()

        if choice_type == "TARGET":
            snap = snapshot
            if snap is None and tracker is not None:
                with self._with_tracker_lock():
                    snap = tracker.build_advise_request()
            pt = layout.resolve_entity_point(chosen_eid, snap or {})
            if pt is None:
                raise InputDriverError(f"无法定位目标实体 {chosen_eid}")
            self._click(pt[0], pt[1], cancel_check=cancel_check)
            return f"目标选择 {chosen_cid or chosen_eid}"

        choice_options = request.get("choiceOptions") or []
        total = len(choice_options)
        if total == 0:
            raise InputDriverError("发现请求中缺少选项列表")
        idx = next((i for i, opt in enumerate(choice_options) if opt.get("entityId") == chosen_eid), None)
        if idx is None and chosen_cid:
            idx = next((i for i, opt in enumerate(choice_options) if opt.get("cardId") == chosen_cid), None)
        if idx is None:
            idx = 0
        x, y = layout.choice_option(idx, total)
        self._click(x, y, cancel_check=cancel_check)
        return f"选择 {chosen_cid or f'选项#{idx + 1}'}"

    def _resolve_point_or_fail(self, layout: HearthstoneLayout, entity_id: int, snapshot: dict, role: str) -> tuple[int, int]:
        pt = layout.resolve_entity_point(entity_id, snapshot)
        if pt is None:
            raise InputDriverError(f"无法定位{role}实体 {entity_id}")
        return pt

    def execute_step(
        self,
        layout: HearthstoneLayout,
        tracker,
        snapshot: dict,
        step: dict,
        cancel_check=None,
    ) -> str:
        kind = step.get("type", "")
        source_id = int(step.get("sourceEntityId") or 0)
        target_id = int(step.get("targetEntityId") or 0)

        if kind == "END_TURN":
            x, y = layout.end_turn()
            self._click(x, y, cancel_check=cancel_check)
            return "结束回合"

        if kind == "HERO_POWER":
            hx, hy = layout.own_hero_power()
            self._click(hx, hy, cancel_check=cancel_check)
            if target_id > 0:
                self._sleep(0.22)
                tx, ty = self._resolve_point_or_fail(layout, target_id, snapshot, "技能目标")
                self._click(tx, ty, cancel_check=cancel_check)
            return "英雄技能"

        if kind in ("MINION_ATTACK", "HERO_ATTACK"):
            if kind == "HERO_ATTACK":
                sx, sy = layout.own_hero()
            else:
                sx, sy = self._resolve_point_or_fail(layout, source_id, snapshot, "攻击随从")
            tx, ty = self._resolve_point_or_fail(layout, target_id, snapshot, "攻击目标")
            self._drag(sx, sy, tx, ty, cancel_check=cancel_check)
            return "英雄攻击" if kind == "HERO_ATTACK" else "随从攻击"

        if kind in ("TRADE_CARD", "PREPARE_CARD"):
            sx, sy = self._resolve_point_or_fail(layout, source_id, snapshot, "手牌")
            dx, dy = layout.own_deck()
            self._drag(sx, sy, dx, dy, cancel_check=cancel_check)
            return "交易手牌" if kind == "TRADE_CARD" else "预备手牌"

        if kind == "ACTIVATE_LOCATION":
            sx, sy = self._resolve_point_or_fail(layout, source_id, snapshot, "地标")
            self._click(sx, sy, cancel_check=cancel_check)
            if target_id > 0:
                self._sleep(0.25)
                tx, ty = self._resolve_point_or_fail(layout, target_id, snapshot, "地标目标")
                self._click(tx, ty, cancel_check=cancel_check)
            return "激活地标"

        if kind == "ACTIVATE_OLD_GOD":
            return self._execute_old_god(layout, tracker, snapshot, step, source_id, target_id, cancel_check)

        if kind == "PLAY_CARD":
            return self._execute_play_card(layout, snapshot, step, source_id, target_id, cancel_check)

        raise InputDriverError(f"不支持的动作类型：{kind}")

    def _execute_play_card(
        self,
        layout: HearthstoneLayout,
        snapshot: dict,
        step: dict,
        source_id: int,
        target_id: int,
        cancel_check,
    ) -> str:
        hand = snapshot.get("ownHand") or []
        card_idx = next((i for i, card in enumerate(hand) if card.get("entityId") == source_id), None)
        if card_idx is None:
            raise InputDriverError(f"手牌中未找到实体 {source_id}")
        card_dto = hand[card_idx]
        card_type = (card_dto.get("cardType") or "").upper()
        src_x, src_y = layout.hand_card(card_idx, len(hand))
        pos = int(step.get("position", -1) if step.get("position") is not None else -1)
        choose_one = int(step.get("chooseOne") or 0)
        is_board_card = card_type in ("MINION", "LOCATION") or (not card_type and pos >= 0)

        if is_board_card:
            board_count = len(snapshot.get("ownBoard") or [])
            dst_x, dst_y = layout.board_drop_slot(pos, board_count)
            self._drag(src_x, src_y, dst_x, dst_y, cancel_check=cancel_check)
            if choose_one in (1, 2):
                self._sleep(0.45)
                cx, cy = layout.choice_option(choose_one - 1, 2)
                self._click(cx, cy, cancel_check=cancel_check)
            if target_id > 0:
                self._sleep(0.32)
                tx, ty = self._resolve_point_or_fail(layout, target_id, snapshot, "战吼目标")
                self._click(tx, ty, cancel_check=cancel_check)
            return f"打出随从/地标 {card_dto.get('cardId', '')}"

        if choose_one in (1, 2):
            bx, by = layout.board_center()
            self._drag(src_x, src_y, bx, by, cancel_check=cancel_check)
            self._sleep(0.45)
            cx, cy = layout.choice_option(choose_one - 1, 2)
            self._click(cx, cy, cancel_check=cancel_check)
            if target_id > 0:
                self._sleep(0.35)
                tx, ty = self._resolve_point_or_fail(layout, target_id, snapshot, "抉择目标")
                self._click(tx, ty, cancel_check=cancel_check)
            return f"抉择法术 {card_dto.get('cardId', '')}"

        if target_id > 0:
            tx, ty = self._resolve_point_or_fail(layout, target_id, snapshot, "法术目标")
            self._drag(src_x, src_y, tx, ty, cancel_check=cancel_check)
            return f"指向打出 {card_dto.get('cardId', '')}"

        bx, by = layout.board_center()
        self._drag(src_x, src_y, bx, by, cancel_check=cancel_check)
        return f"打出 {card_dto.get('cardId', '')}"

    def _execute_old_god(
        self,
        layout: HearthstoneLayout,
        tracker,
        snapshot: dict,
        step: dict,
        source_id: int,
        target_id: int,
        cancel_check,
    ) -> str:
        own_board = snapshot.get("ownBoard") or []
        board_entry = next((m for m in own_board if m.get("entityId") == source_id), None)
        sx, sy = self._resolve_point_or_fail(layout, source_id, snapshot, "古神")
        self._click(sx, sy, cancel_check=cancel_check)
        self._sleep(0.45)

        ability = step.get("ability") or ""
        alias = OLD_GOD_ABILITY_ALIASES.get(ability, "")
        desired = tuple(c for c in (ability, alias) if c)

        choice_idx = None
        choice_total = 0
        sub_opts = None
        pending = None
        if tracker is not None:
            with self._with_tracker_lock():
                pending = dict(tracker.pending_choice) if tracker.pending_choice else None
                sub_opts = dict(tracker.sub_options.get(source_id) or {})

        if pending and pending.get("type") == "GENERAL" and pending.get("entities"):
            entities = pending["entities"]
            choice_total = len(entities)
            choice_idx = next((i for i, (_eid, cid) in enumerate(entities) if cid in desired), None)

        if choice_idx is None and board_entry is not None:
            abilities = board_entry.get("oldGodAbilities") or []
            if abilities:
                choice_total = len(abilities)
                choice_idx = next((i for i, cid in enumerate(abilities) if cid in desired), None)

        if choice_idx is None and sub_opts:
            ordered = [sub_opts[idx] for idx in sorted(sub_opts)]
            choice_total = len(ordered)
            choice_idx = next((i for i, (cid, _err, _tgts) in enumerate(ordered) if cid in desired), None)

        if choice_idx is None or choice_total <= 0:
            raise InputDriverError(f"无法定位古神能力 {ability or source_id}")

        ax, ay = layout.choice_option(choice_idx, choice_total)
        self._click(ax, ay, cancel_check=cancel_check)

        if target_id > 0:
            self._sleep(0.35)
            fresh_snap = snapshot
            if tracker is not None:
                with self._with_tracker_lock():
                    if tracker.in_game:
                        fresh_snap = tracker.build_advise_request()
            pt = layout.resolve_entity_point(target_id, fresh_snap) or layout.resolve_entity_point(target_id, snapshot)
            if pt is None:
                raise InputDriverError(f"无法定位古神目标 {target_id}")
            self._click(pt[0], pt[1], cancel_check=cancel_check)
        return f"激活古神 {ability}"


class AutoPlayController:
    """Coordinates PowerLogTracker state, animation gates, retries, and Win32 execution."""

    def __init__(
        self,
        *,
        tracker,
        menu_tracker,
        tracker_lock,
        config: dict,
        driver,
        on_status=None,
        on_state_change=None,
        on_trace=None,
        request_re_advise=None,
        get_profile_deck_name=None,
        now_fn=time.monotonic,
        sleep_fn=time.sleep,
    ):
        self.tracker = tracker
        self.menu_tracker = menu_tracker
        self.tracker_lock = tracker_lock
        self.config = normalize_automation_config(config)
        self.driver = driver
        self._on_status = on_status
        self._on_state_change = on_state_change
        self._on_trace = on_trace
        self._request_re_advise = request_re_advise
        self._get_profile_deck_name = get_profile_deck_name
        self._now = now_fn
        self._sleep = sleep_fn
        self.executor = ActionExecutor(self.driver, self.config, sleep_fn=self._sleep, tracker_lock=self.tracker_lock)

        self._state_lock = threading.Lock()
        self._wakeup = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False
        self._generation = 0

        self.autoplay_enabled = bool(self.config["enabled"])
        self.auto_queue_enabled = bool(self.config["auto_queue"])
        self.dry_run = bool(self.config["dry_run"])

        self._pending = None
        self._completed_key = None
        self._retries: dict[tuple, int] = {}
        self._mismatches: dict[tuple, int] = {}
        self._last_menu_click_at = 0.0
        self._tournament_attempts = 0
        self._deck_selected_scene_at = None
        self._last_status = ""

    def set_tracker(self, tracker, menu_tracker=None) -> None:
        self.tracker = tracker
        if menu_tracker is not None:
            self.menu_tracker = menu_tracker

    def set_driver(self, driver) -> None:
        self.driver = driver
        self.executor.driver = driver

    def start(self) -> None:
        with self._state_lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._state_lock:
            self._running = False
            self._generation += 1
            thread = self._thread
            self._thread = None
        self._wakeup.set()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def set_autoplay(self, enabled: bool) -> None:
        enabled = bool(enabled)
        with self._state_lock:
            changed = self.autoplay_enabled != enabled
            self.autoplay_enabled = enabled
            self.config["enabled"] = enabled
            if not enabled:
                self._generation += 1
            else:
                self._retries.clear()
                self._mismatches.clear()
        if changed:
            self._emit_trace("autoplay_on" if enabled else "autoplay_off")
        self._emit_status(
            "自动打牌：运行中" if enabled else ("自动续局：等待对局结束" if self.auto_queue_enabled else "自动操作：已关闭（F10 开关 / F11 续局）")
        )
        self._emit_state_change()
        self._wakeup.set()

    def set_auto_queue(self, enabled: bool) -> None:
        enabled = bool(enabled)
        with self._state_lock:
            changed = self.auto_queue_enabled != enabled
            self.auto_queue_enabled = enabled
            self.config["auto_queue"] = enabled
            if enabled:
                self._tournament_attempts = 0
                self._deck_selected_scene_at = None
        if changed:
            self._emit_trace("auto_queue_on" if enabled else "auto_queue_off")
        if not self.autoplay_enabled:
            self._emit_status(
                "自动续局：已开启（等待菜单/对局结束）" if enabled else "自动操作：已关闭（F10 开关 / F11 续局）"
            )
        self._emit_state_change()
        self._wakeup.set()

    def set_dry_run(self, enabled: bool) -> None:
        enabled = bool(enabled)
        with self._state_lock:
            self.dry_run = enabled
            self.config["dry_run"] = enabled
        self._emit_status("演练模式：已开启（仅记录坐标，不真实点击）" if enabled else "演练模式：已关闭")
        self._emit_state_change()
        self._wakeup.set()

    def on_decision(
        self,
        seq: int,
        request: dict,
        response: dict,
        *,
        state_sig=None,
        choice_id=None,
        match_gen=None,
    ) -> None:
        if not response or not response.get("ok"):
            return
        req_type = request.get("type")
        if req_type not in ("mulligan", "choose", "advise"):
            return
        key = (match_gen, req_type, seq, choice_id)
        with self._state_lock:
            self._pending = {
                "key": key,
                "seq": seq,
                "type": req_type,
                "request": request,
                "response": response,
                "state_sig": state_sig,
                "choice_id": choice_id,
                "match_gen": match_gen,
            }
            self._retries.pop(key, None)
            self._mismatches.pop(key, None)
        self._wakeup.set()

    def on_reset(self, reason: str = "") -> None:
        with self._state_lock:
            self._pending = None
            self._completed_key = None
            self._retries.clear()
            self._mismatches.clear()
            self._generation += 1
            if reason in ("game_over", "session_changed"):
                self._tournament_attempts = 0
                self._deck_selected_scene_at = None
        self._wakeup.set()

    def _emit_status(self, text: str) -> None:
        if text == self._last_status:
            return
        self._last_status = text
        if self._on_status is not None:
            self._on_status(text)

    def _emit_state_change(self) -> None:
        if self._on_state_change is not None:
            self._on_state_change(self.autoplay_enabled, self.auto_queue_enabled, self.dry_run)

    def _emit_trace(self, event: str) -> None:
        if self._on_trace is not None:
            self._on_trace(event)

    def _loop(self) -> None:
        while True:
            with self._state_lock:
                if not self._running:
                    return
                active = self.autoplay_enabled or self.auto_queue_enabled
            if not active:
                self._wakeup.wait(timeout=0.5)
                self._wakeup.clear()
                continue
            try:
                result = self.step_once()
            except Exception:
                self._emit_trace("autoplay_error")
                self._emit_status("自动操作异常，等待重试")
                result = "error"
            wait_s = 0.08 if result in ("waiting_animation", "retrying") else 0.15
            self._wakeup.wait(timeout=wait_s)
            self._wakeup.clear()

    def _acquire_window(self):
        win = self.driver.find_window(self.config.get("window_titles"))
        if win is None or win.is_minimized or not win.rect.valid:
            self._emit_status("等待炉石窗口…")
            return None, "no_window"
        if self.config.get("require_foreground", True) and not win.is_foreground:
            if self.config.get("auto_focus_window", False):
                self.driver.focus_window(win.hwnd)
                self._sleep(0.12)
                win = self.driver.find_window(self.config.get("window_titles"))
                if win is None or win.is_minimized or not win.rect.valid:
                    self._emit_status("等待炉石窗口…")
                    return None, "no_window"
            if not win.is_foreground:
                self._emit_status("等待炉石窗口置顶…")
                return None, "not_foreground"
        return win, "ok"

    def step_once(self) -> str:
        with self._state_lock:
            autoplay = self.autoplay_enabled
            auto_queue = self.auto_queue_enabled
            pending = dict(self._pending) if self._pending is not None else None
            completed_key = self._completed_key
            start_gen = self._generation

        if not autoplay and not auto_queue:
            return "idle"

        with self.tracker_lock:
            in_game = bool(self.tracker.in_game)
            match_gen = self.tracker.match_generation
            scene = self.menu_tracker.scene
            scene_changed_at = self.menu_tracker.scene_changed_at
            is_queuing = self.menu_tracker.is_queuing
            deck_names = self.menu_tracker.deck_names("STANDARD")

        if not in_game:
            if auto_queue:
                return self._tick_auto_queue(scene, scene_changed_at, is_queuing, deck_names)
            return "waiting_match"

        if not autoplay:
            return "waiting_turn"

        if pending is None:
            return "waiting_decision"
        if pending["match_gen"] is not None and pending["match_gen"] != match_gen:
            return "waiting_decision"
        key = pending["key"]
        if key == completed_key:
            return "waiting_next_decision"

        win, win_state = self._acquire_window()
        if win is None:
            return win_state
        layout = HearthstoneLayout(win.rect, overrides=self.config.get("layout_overrides"))

        action_plan = None
        baseline = None
        re_advise_needed = False
        pause_msg = None
        now = self._now()

        with self.tracker_lock:
            if not self.tracker.in_game or self.tracker.match_generation != match_gen:
                return "waiting_match"
            req = pending["request"]
            resp = pending["response"]
            req_type = pending["type"]
            choice_id = pending["choice_id"]

            if req_type == "mulligan":
                if (not self.tracker.mulligan_offer or self.tracker.mulligan_kept is not None
                        or not self.tracker._mulligan_input()
                        or (choice_id is not None and self.tracker.mulligan_offer[0] != choice_id)):
                    return "stale"
                wait = self.tracker.mulligan_wait_remaining(now, override_delay=self.config.get("mulligan_delay"))
                if wait is None or wait > 0:
                    self._emit_status("等待留牌动画…")
                    return "waiting_animation"
                retry_count = self._retries.get(key, 0)
                baseline = (
                    self.tracker.input_serial,
                    self.tracker.options_id,
                    self.tracker.confirmed_choice,
                    self.tracker.mulligan_kept,
                )
                action_plan = ("mulligan", req, resp, retry_count > 0)

            elif req_type == "choose":
                choice = self.tracker.pending_choice
                if not choice or (choice_id is not None and choice["id"] != choice_id):
                    return "stale"
                if choice.get("type") == "GENERAL" and not choice.get("discover_layout", True):
                    self._emit_status("非标准发现界面，等待手动选择")
                    return "manual_choice"
                wait = self.tracker.choice_wait_remaining(now, settle_delay=self.config.get("choice_settle_delay"))
                if not self.tracker.client_animations_idle() or wait > 0:
                    self._emit_status("等待发现/目标动画…")
                    return "waiting_animation"
                snap = self.tracker.build_advise_request() if req.get("choiceType") == "TARGET" else None
                baseline = (
                    self.tracker.input_serial,
                    self.tracker.options_id,
                    self.tracker.confirmed_choice,
                    self.tracker.mulligan_kept,
                )
                action_plan = ("choose", req, resp, snap)

            else:  # advise
                if (not self.tracker.is_our_main_turn() or self.tracker.block_depth > 0
                        or not self.tracker.client_animations_idle() or self.tracker.options_id is None):
                    return "waiting_animation"
                if pending["state_sig"] is not None and self.tracker.state_signature() != pending["state_sig"]:
                    with self._state_lock:
                        if self._pending and self._pending["key"] == key:
                            self._pending = None
                    return "stale"
                turn_wait = self.tracker.turn_start_wait_remaining(
                    now, settle_delay=self.config.get("turn_start_delay", 2.2)
                )
                act_wait = self.tracker.action_animation_wait_remaining(
                    now, settle_delay=self.config.get("action_settle_delay", 0.65)
                )
                if turn_wait is None or turn_wait > 0 or act_wait is None or act_wait > 0:
                    self._emit_status("等待动画结算…")
                    return "waiting_animation"

                step = self._select_legal_step(resp)
                if step is None:
                    mismatches = self._mismatches.get(key, 0) + 1
                    self._mismatches[key] = mismatches
                    if mismatches <= 2 and self._request_re_advise is not None:
                        with self._state_lock:
                            if self._pending and self._pending["key"] == key:
                                self._pending = None
                        re_advise_needed = True
                    else:
                        pause_msg = "推荐动作与客户端可用选项不一致，已暂停"
                else:
                    snap = self.tracker.build_advise_request()
                    baseline = (
                        self.tracker.input_serial,
                        self.tracker.options_id,
                        self.tracker.confirmed_choice,
                        self.tracker.mulligan_kept,
                    )
                    action_plan = ("advise", snap, step)

        if re_advise_needed:
            self._emit_status("选项变化，重新请求建议…")
            self._request_re_advise()
            return "re_advising"

        if pause_msg is not None:
            self._pause_with_error(pause_msg, trace="autoplay_error")
            return "mismatch_paused"

        def is_cancelled() -> bool:
            with self._state_lock:
                return (not self.autoplay_enabled) or (self._generation != start_gen)

        try:
            kind = action_plan[0]
            if kind == "mulligan":
                desc = self.executor.execute_mulligan(
                    layout, action_plan[1], action_plan[2], cancel_check=is_cancelled, skip_card_toggles=action_plan[3]
                )
            elif kind == "choose":
                desc = self.executor.execute_choice(
                    layout, self.tracker, action_plan[1], action_plan[2], cancel_check=is_cancelled, snapshot=action_plan[3]
                )
            else:
                desc = self.executor.execute_step(
                    layout, self.tracker, action_plan[1], action_plan[2], cancel_check=is_cancelled
                )
            self._emit_status(f"已执行：{desc}")
        except UserInterruptError:
            self._pause_with_error("检测到手动移动鼠标，已暂停（F10 恢复）", trace="autoplay_user_interrupt")
            return "user_interrupted"
        except InputDriverError as exc:
            self._pause_with_error(str(exc), trace="autoplay_error")
            return "driver_error"

        if self._wait_for_confirmation(req_type, match_gen, choice_id, baseline, start_gen):
            with self._state_lock:
                self._completed_key = key
                self._retries.pop(key, None)
            self._emit_trace("autoplay_action")
            delay = self.config.get("action_delay", 0.25)
            if delay > 0:
                self._sleep(delay)
            return "executed"

        if is_cancelled():
            return "cancelled"

        try:
            self.executor.cancel_interaction(layout, cancel_check=is_cancelled)
        except UserInterruptError:
            self._pause_with_error("检测到手动移动鼠标，已暂停（F10 恢复）", trace="autoplay_user_interrupt")
            return "user_interrupted"
        except InputDriverError:
            pass

        with self._state_lock:
            retries = self._retries.get(key, 0) + 1
            self._retries[key] = retries
            max_retries = int(self.config.get("max_retries", 3))

        if retries >= max_retries:
            self._pause_with_error("操作未生效，已暂停（请检查窗口/坐标）", trace="autoplay_error")
            return "failed"

        self._emit_status(f"操作未确认，准备重试 ({retries}/{max_retries})…")
        return "retrying"

    def _select_legal_step(self, response: dict) -> dict | None:
        candidates = []
        line = response.get("line") or []
        if line:
            candidates.append(line[0])
        for entry in response.get("candidates") or []:
            step = entry.get("step") if isinstance(entry, dict) else None
            if step and step not in candidates:
                candidates.append(step)
        for step in candidates:
            if self.tracker.allows_advice(step):
                return step
        return None

    def _wait_for_confirmation(self, req_type: str, match_gen: int, choice_id, baseline: tuple, start_gen: int) -> bool:
        if self.dry_run:
            return True
        prev_serial, prev_options_id, _prev_confirmed, _prev_kept = baseline
        deadline = self._now() + float(self.config.get("confirm_timeout", 2.5))
        while True:
            with self._state_lock:
                if not self.autoplay_enabled or self._generation != start_gen:
                    return False
            with self.tracker_lock:
                if not self.tracker.in_game or self.tracker.match_generation != match_gen:
                    return True
                if req_type == "mulligan":
                    if (
                        self.tracker.mulligan_kept is not None
                        or (choice_id is not None and self.tracker.confirmed_choice == choice_id)
                        or self.tracker.input_serial > prev_serial
                        or not self.tracker._mulligan_input()
                    ):
                        return True
                elif req_type == "choose":
                    if (
                        (choice_id is not None and self.tracker.confirmed_choice == choice_id)
                        or self.tracker.pending_choice is None
                        or (choice_id is not None and self.tracker.pending_choice["id"] != choice_id)
                        or self.tracker.input_serial > prev_serial
                    ):
                        return True
                else:
                    if (
                        self.tracker.input_serial > prev_serial
                        or self.tracker.block_depth > 0
                        or self.tracker.options_id != prev_options_id
                        or not self.tracker.is_our_main_turn()
                        or self.tracker.pending_choice is not None
                    ):
                        return True
            if self._now() >= deadline:
                return False
            self._sleep(0.05)

    def _pause_with_error(self, message: str, *, trace: str) -> None:
        with self._state_lock:
            self.autoplay_enabled = False
            self.config["enabled"] = False
            self._generation += 1
        self._emit_trace(trace)
        self._emit_status(message)
        self._emit_state_change()

    def _tick_auto_queue(self, scene: str, scene_changed_at: float, is_queuing: bool, deck_names: list[str]) -> str:
        if scene == "TOURNAMENT" and is_queuing:
            self._emit_status("自动续局：正在匹配对手…")
            return "queuing"

        now = self._now()
        cooldown = float(self.config.get("menu_click_cooldown", 3.5))
        if now - self._last_menu_click_at < cooldown:
            return "cooldown"

        win, win_state = self._acquire_window()
        if win is None:
            return win_state
        layout = HearthstoneLayout(win.rect, overrides=self.config.get("layout_overrides"))

        def is_cancelled() -> bool:
            with self._state_lock:
                return not self.auto_queue_enabled

        if scene == "GAMEPLAY":
            x, y = layout.menu_dismiss_point()
            status = "自动续局：点击跳过结算画面"
        elif scene == "HUB":
            x, y = layout.menu_hub_play()
            status = "自动续局：进入对战模式"
        elif scene == "TOURNAMENT":
            if scene_changed_at and now - scene_changed_at < 2.0:
                self._emit_status("自动续局：等待对战界面稳定…")
                return "waiting_menu"
            deck_slot = self._resolve_deck_slot(deck_names)
            if deck_slot is not None and self._deck_selected_scene_at != scene_changed_at:
                sx, sy = layout.menu_deck_slot(deck_slot)
                try:
                    self.driver.click(
                        sx,
                        sy,
                        duration=self.config.get("move_duration", 0.16),
                        cancel_check=is_cancelled,
                        interrupt_px=self.config.get("user_interrupt_px", 120) if self.config.get("pause_on_user_move", True) else 0,
                    )
                    self._deck_selected_scene_at = scene_changed_at
                    self._last_menu_click_at = self._now()
                    self._emit_status(f"自动续局：选择套牌槽位 {deck_slot}")
                    return "deck_selected"
                except UserInterruptError:
                    self._pause_auto_queue("检测到手动移动鼠标，已暂停续局", trace="autoplay_user_interrupt")
                    return "user_interrupted"
                except InputDriverError as exc:
                    self._pause_auto_queue(str(exc), trace="autoplay_error")
                    return "driver_error"

            self._tournament_attempts += 1
            if self._tournament_attempts >= 2 and self._tournament_attempts % 2 == 0:
                x, y = layout.menu_dismiss_point()
                status = "自动续局：清理菜单弹窗"
            else:
                x, y = layout.menu_tournament_play()
                status = "自动续局：点击开始匹配"
        else:
            self._emit_status(f"自动续局：等待进入主菜单（当前 {scene or '未知'}）")
            return "waiting_menu"

        try:
            self.driver.click(
                x,
                y,
                duration=self.config.get("move_duration", 0.16),
                cancel_check=is_cancelled,
                interrupt_px=self.config.get("user_interrupt_px", 120) if self.config.get("pause_on_user_move", True) else 0,
            )
            self._last_menu_click_at = self._now()
            self._emit_status(status)
            return "menu_clicked"
        except UserInterruptError:
            self._pause_auto_queue("检测到手动移动鼠标，已暂停续局", trace="autoplay_user_interrupt")
            return "user_interrupted"
        except InputDriverError as exc:
            self._pause_auto_queue(str(exc), trace="autoplay_error")
            return "driver_error"

    def _resolve_deck_slot(self, deck_names: list[str]) -> int | None:
        slot_cfg = self.config.get("auto_queue_deck_slot")
        if slot_cfg is None or slot_cfg == "":
            return None
        if isinstance(slot_cfg, int) and 1 <= slot_cfg <= 9:
            return slot_cfg
        if isinstance(slot_cfg, str):
            val = slot_cfg.strip().lower()
            if val.isdigit() and 1 <= int(val) <= 9:
                return int(val)
            if val == "auto" and self._get_profile_deck_name is not None and deck_names:
                target = (self._get_profile_deck_name() or "").strip()
                if target in deck_names:
                    idx = deck_names.index(target) + 1
                    if 1 <= idx <= 9:
                        return idx
        return None

    def _pause_auto_queue(self, message: str, *, trace: str) -> None:
        with self._state_lock:
            self.auto_queue_enabled = False
            self.config["auto_queue"] = False
        self._emit_trace(trace)
        self._emit_status(message)
        self._emit_state_change()
