"""Aspect-ratio-invariant 2D layout mapping for Hearthstone's client area."""
from __future__ import annotations

from dataclasses import dataclass

# Normalized 4:3 anchors (verified at 1920x1080 where origin_x=240, play_w=1440, play_h=1080).
DEFAULT_ANCHORS: dict[str, tuple[float, float]] = {
    "own_hero": (0.500, 0.782),
    "enemy_hero": (0.500, 0.194),
    "own_hero_power": (0.632, 0.782),
    "end_turn": (0.917, 0.458),
    "own_deck": (0.955, 0.602),
    "board_center": (0.500, 0.500),
    "safe_cancel": (0.120, 0.500),
    "mulligan_confirm": (0.500, 0.782),
    "menu_hub_play": (0.500, 0.320),
    "menu_tournament_play": (0.816, 0.801),
    "menu_dismiss": (0.120, 0.500),
}

# Hand fan geometry indexed by card count (center_u, span_u).
_HAND_FAN_TABLE: dict[int, tuple[float, float]] = {
    1: (0.480, 0.000),
    2: (0.480, 0.098),
    3: (0.478, 0.194),
    4: (0.475, 0.285),
    5: (0.472, 0.340),
    6: (0.470, 0.385),
    7: (0.468, 0.420),
    8: (0.466, 0.448),
    9: (0.465, 0.468),
    10: (0.464, 0.482),
    11: (0.463, 0.494),
}

_HAND_BASE_V = 0.942
_HAND_ARC_V = 0.022
_BOARD_OWN_V = 0.560
_BOARD_ENEMY_V = 0.389
_BOARD_STEP_U = 0.096
_MULLIGAN_V = 0.477
_CHOICE_V = 0.463


@dataclass(frozen=True)
class ClientRect:
    """Screen-space rectangle for the Hearthstone window's client area."""

    left: int
    top: int
    width: int
    height: int

    @property
    def valid(self) -> bool:
        return self.width > 0 and self.height > 0

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x < self.left + self.width and self.top <= y < self.top + self.height


class HearthstoneLayout:
    """Maps normalized 4:3 Hearthstone coordinates to physical screen pixels."""

    def __init__(self, rect: ClientRect, overrides: dict | None = None):
        if not rect.valid:
            raise ValueError(f"Invalid ClientRect: {rect}")
        self.rect = rect
        self.overrides = dict(overrides or {})
        w = float(rect.width)
        h = float(rect.height)
        if w >= h * (4.0 / 3.0):
            self.play_h = h
            self.play_w = h * (4.0 / 3.0)
        else:
            self.play_w = w
            self.play_h = w * 0.75
        self.origin_x = rect.left + (w - self.play_w) / 2.0
        self.origin_y = rect.top + (h - self.play_h) / 2.0
        self.offset_x = float(self.overrides.get("offset_x", 0.0) or 0.0)
        self.offset_y = float(self.overrides.get("offset_y", 0.0) or 0.0)

    def to_screen(self, u: float, v: float) -> tuple[int, int]:
        x = self.origin_x + float(u) * self.play_w + self.offset_x
        y = self.origin_y + float(v) * self.play_h + self.offset_y
        return int(round(x)), int(round(y))

    def from_screen(self, x: int, y: int) -> tuple[float, float]:
        u = (float(x) - self.offset_x - self.origin_x) / self.play_w
        v = (float(y) - self.offset_y - self.origin_y) / self.play_h
        return u, v

    def _anchor(self, name: str, default_u: float | None = None, default_v: float | None = None) -> tuple[float, float]:
        if default_u is None or default_v is None:
            default_u, default_v = DEFAULT_ANCHORS[name]
        custom = self.overrides.get(name)
        if isinstance(custom, (list, tuple)) and len(custom) == 2:
            try:
                return float(custom[0]), float(custom[1])
            except (TypeError, ValueError):
                pass
        return default_u, default_v

    def own_hero(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("own_hero"))

    def enemy_hero(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("enemy_hero"))

    def own_hero_power(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("own_hero_power"))

    def end_turn(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("end_turn"))

    def own_deck(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("own_deck"))

    def board_center(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("board_center"))

    def safe_cancel_point(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("safe_cancel"))

    def mulligan_confirm(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("mulligan_confirm"))

    def menu_hub_play(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("menu_hub_play"))

    def menu_tournament_play(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("menu_tournament_play"))

    def menu_dismiss_point(self) -> tuple[int, int]:
        return self.to_screen(*self._anchor("menu_dismiss"))

    def hand_card(self, index: int, count: int) -> tuple[int, int]:
        if count <= 0:
            raise ValueError("hand count must be >= 1")
        idx = max(0, min(index, count - 1))
        center, span = _HAND_FAN_TABLE.get(count, _HAND_FAN_TABLE[11])
        if count == 1:
            return self.to_screen(center, _HAND_BASE_V)
        t = (idx / (count - 1)) * 2.0 - 1.0
        u = center + (span / 2.0) * t
        v = _HAND_BASE_V + _HAND_ARC_V * (t * t)
        return self.to_screen(u, v)

    def own_minion(self, index: int, count: int) -> tuple[int, int]:
        if count <= 0:
            raise ValueError("board count must be >= 1")
        idx = max(0, min(index, count - 1))
        u = 0.500 + (idx - (count - 1) / 2.0) * _BOARD_STEP_U
        return self.to_screen(u, _BOARD_OWN_V)

    def enemy_minion(self, index: int, count: int) -> tuple[int, int]:
        if count <= 0:
            raise ValueError("board count must be >= 1")
        idx = max(0, min(index, count - 1))
        u = 0.500 + (idx - (count - 1) / 2.0) * _BOARD_STEP_U
        return self.to_screen(u, _BOARD_ENEMY_V)

    def board_drop_slot(self, position: int, count: int) -> tuple[int, int]:
        if count <= 0:
            return self.to_screen(0.500, _BOARD_OWN_V)
        pos = count if position < 0 else max(0, min(position, count))
        u = 0.500 + (pos - count / 2.0) * _BOARD_STEP_U
        if pos == 0:
            u -= 0.030
        elif pos == count:
            u += 0.030
        return self.to_screen(u, _BOARD_OWN_V)

    def mulligan_card(self, index: int, count: int) -> tuple[int, int]:
        if count <= 0:
            raise ValueError("mulligan count must be >= 1")
        idx = max(0, min(index, count - 1))
        if count == 3:
            u = (0.267, 0.500, 0.733)[idx]
        elif count == 4:
            u = (0.212, 0.404, 0.596, 0.788)[idx]
        elif count == 1:
            u = 0.500
        else:
            u = 0.220 + (0.780 - 0.220) * (idx / (count - 1))
        return self.to_screen(u, _MULLIGAN_V)

    def choice_option(self, index: int, count: int) -> tuple[int, int]:
        if count <= 0:
            raise ValueError("choice count must be >= 1")
        idx = max(0, min(index, count - 1))
        if count == 1:
            u = 0.500
        elif count == 2:
            u = (0.361, 0.639)[idx]
        elif count == 3:
            u = (0.278, 0.500, 0.722)[idx]
        elif count == 4:
            u = (0.215, 0.405, 0.595, 0.785)[idx]
        else:
            u = 0.180 + (0.820 - 0.180) * (idx / (count - 1))
        return self.to_screen(u, _CHOICE_V)

    def menu_deck_slot(self, slot: int) -> tuple[int, int]:
        if not 1 <= slot <= 9:
            raise ValueError("menu deck slot must be between 1 and 9")
        col = (slot - 1) % 3
        row = (slot - 1) // 3
        u = (0.235, 0.415, 0.595)[col]
        v = (0.275, 0.490, 0.705)[row]
        return self.to_screen(u, v)

    def resolve_entity_point(self, entity_id: int, snapshot: dict) -> tuple[int, int] | None:
        if not entity_id:
            return None
        own_hero = snapshot.get("ownHero") or {}
        if own_hero.get("entityId") == entity_id:
            return self.own_hero()
        if own_hero.get("heroPowerEntityId") == entity_id:
            return self.own_hero_power()
        enemy_hero = snapshot.get("enemyHero") or {}
        if enemy_hero.get("entityId") == entity_id:
            return self.enemy_hero()
        own_board = snapshot.get("ownBoard") or []
        for idx, minion in enumerate(own_board):
            if minion.get("entityId") == entity_id:
                return self.own_minion(idx, len(own_board))
        enemy_board = snapshot.get("enemyBoard") or []
        for idx, minion in enumerate(enemy_board):
            if minion.get("entityId") == entity_id:
                return self.enemy_minion(idx, len(enemy_board))
        own_hand = snapshot.get("ownHand") or []
        for idx, card in enumerate(own_hand):
            if card.get("entityId") == entity_id:
                return self.hand_card(idx, len(own_hand))
        return None
