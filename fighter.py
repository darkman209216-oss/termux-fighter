#!/usr/bin/env python3
"""
TERMUX FIGHTER - A zero-dependency terminal fighting game for Termux & Linux.

Runs natively in Termux with Python 3 stdlib (curses).
Supports Player vs AI (Easy / Normal / Hard) and local 2-Player mode.

Usage:
    python3 fighter.py
"""

from __future__ import annotations

import curses
import locale
import math
import os
import random
import sys
import time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Constants & Configuration
# ---------------------------------------------------------------------------

TARGET_FPS = 30
FRAME_DT = 1.0 / TARGET_FPS

ARENA_WIDTH = 62
MIN_TERM_COLS = 64
MIN_TERM_ROWS = 19

FLOOR_Y = 0.0
GRAVITY = 48.0  # units / s^2
JUMP_VEL = 18.5  # units / s (peak height ~3.5 rows)
MAX_ROUNDS_TO_WIN = 2
ROUND_TIME_SECONDS = 60.0
MAX_METER = 100.0
SPECIAL_COST = 50.0
FIGHTER_HALF_WIDTH = 2.6
SPRITE_HEIGHT = 5

# Because terminal curses lacks key-up events, directional presses decay after
# a short hold window so movement and blocking feel smooth on keyboards & touch.
DIR_HOLD_DURATION = 0.17
CROUCH_HOLD_DURATION = 0.22
BLOCK_HOLD_DURATION = 0.28


# ---------------------------------------------------------------------------
# Glyph Set (Unicode with automatic ASCII fallback)
# ---------------------------------------------------------------------------


def _supports_utf8() -> bool:
    enc = (locale.getpreferredencoding(False) or "").lower()
    if "utf" in enc:
        return True
    lang = (os.environ.get("LANG", "") + os.environ.get("LC_ALL", "")).lower()
    return "utf" in lang


USE_UNICODE = _supports_utf8()

GLYPHS = {
    "tl": "╔" if USE_UNICODE else "+",
    "tr": "╗" if USE_UNICODE else "+",
    "bl": "╚" if USE_UNICODE else "+",
    "br": "╝" if USE_UNICODE else "+",
    "h": "═" if USE_UNICODE else "=",
    "v": "║" if USE_UNICODE else "|",
    "stl": "┌" if USE_UNICODE else "+",
    "str": "┐" if USE_UNICODE else "+",
    "sbl": "└" if USE_UNICODE else "+",
    "sbr": "┘" if USE_UNICODE else "+",
    "sh": "─" if USE_UNICODE else "-",
    "sv": "│" if USE_UNICODE else "|",
    "full": "█" if USE_UNICODE else "#",
    "shade": "▓" if USE_UNICODE else "=",
    "light": "░" if USE_UNICODE else ".",
    "orb_on": "●" if USE_UNICODE else "*",
    "orb_off": "○" if USE_UNICODE else "o",
    "floor_top": "▔" if USE_UNICODE else "=",
    "floor_mid": "─" if USE_UNICODE else "-",
}


# ---------------------------------------------------------------------------
# Color Pair IDs
# ---------------------------------------------------------------------------

CP_DEFAULT = 0
CP_P1 = 1
CP_P2 = 2
CP_HP_GREEN = 3
CP_HP_YELLOW = 4
CP_HP_RED = 5
CP_HP_TRAIL = 6
CP_METER = 7
CP_METER_READY = 8
CP_TITLE = 9
CP_MUTED = 10
CP_STAGE = 11
CP_STAGE_ACCENT = 12
CP_SPARK = 13
CP_GOLD = 14
CP_PROJ_P1 = 15
CP_PROJ_P2 = 16
CP_HIT = 17
CP_UI_BG = 18


def init_colors() -> bool:
    if not curses.has_colors():
        return False
    curses.start_color()
    try:
        curses.use_default_colors()
        bg = -1
    except curses.error:
        bg = curses.COLOR_BLACK

    def pair(pid: int, fg: int, pbg: int = bg) -> None:
        try:
            curses.init_pair(pid, fg, pbg)
        except curses.error:
            pass

    pair(CP_P1, curses.COLOR_CYAN)
    pair(CP_P2, curses.COLOR_RED)
    pair(CP_HP_GREEN, curses.COLOR_GREEN)
    pair(CP_HP_YELLOW, curses.COLOR_YELLOW)
    pair(CP_HP_RED, curses.COLOR_RED)
    pair(CP_HP_TRAIL, curses.COLOR_WHITE)
    pair(CP_METER, curses.COLOR_BLUE)
    pair(CP_METER_READY, curses.COLOR_CYAN)
    pair(CP_TITLE, curses.COLOR_YELLOW)
    pair(CP_MUTED, curses.COLOR_WHITE)
    pair(CP_STAGE, curses.COLOR_BLUE)
    pair(CP_STAGE_ACCENT, curses.COLOR_YELLOW)
    pair(CP_SPARK, curses.COLOR_YELLOW)
    pair(CP_GOLD, curses.COLOR_YELLOW)
    pair(CP_PROJ_P1, curses.COLOR_CYAN)
    pair(CP_PROJ_P2, curses.COLOR_MAGENTA)
    pair(CP_HIT, curses.COLOR_WHITE, curses.COLOR_RED)
    pair(CP_UI_BG, curses.COLOR_BLACK, curses.COLOR_YELLOW)
    return True


# ---------------------------------------------------------------------------
# Enums & Data Definitions
# ---------------------------------------------------------------------------


class Screen(Enum):
    TITLE = auto()
    SELECT = auto()
    FIGHT = auto()
    MATCH_OVER = auto()


class GameMode(Enum):
    VS_AI = "1P vs AI"
    VS_PLAYER = "2P LOCAL"


class Difficulty(Enum):
    EASY = "EASY"
    NORMAL = "NORMAL"
    HARD = "HARD"


class State(Enum):
    IDLE = auto()
    WALK = auto()
    CROUCH = auto()
    JUMP = auto()
    DASH = auto()
    BLOCK = auto()
    PUNCH = auto()
    KICK = auto()
    LOW_KICK = auto()
    AIR_KICK = auto()
    SPECIAL = auto()
    HITSTUN = auto()
    KO = auto()
    VICTORY = auto()


class RoundPhase(Enum):
    INTRO = auto()
    FIGHTING = auto()
    KO_SLOWMO = auto()
    ROUND_END = auto()


@dataclass(frozen=True)
class MoveSpec:
    name: str
    startup: float
    active: float
    recovery: float
    damage: float
    range_x: float
    hit_low: bool = False
    hit_high: bool = False
    knockback: float = 10.0
    hitstun: float = 0.24
    hitstop: float = 0.06
    meter_gain: float = 12.0
    chip_ratio: float = 0.20
    spawns_projectile: bool = False

    @property
    def total(self) -> float:
        return self.startup + self.active + self.recovery


@dataclass(frozen=True)
class FighterSpec:
    id: str
    name: str
    title: str
    max_hp: float
    speed: float
    dash_speed: float
    power: float
    proj_name: str
    proj_glyph_r: str
    proj_glyph_l: str
    proj_speed: float
    proj_damage: float
    head: str
    torso: str
    accent: str
    tagline: str


ROSTER: Tuple[FighterSpec, ...] = (
    FighterSpec(
        id="kai",
        name="KAI",
        title="DOJO MASTER",
        max_hp=100.0,
        speed=22.0,
        dash_speed=46.0,
        power=1.0,
        proj_name="HADOU WAVE",
        proj_glyph_r="))==>",
        proj_glyph_l="<==((",
        proj_speed=36.0,
        proj_damage=16.0,
        head="~(o)",
        torso="|#|",
        accent="HEADBAND",
        tagline="Balanced striker with crisp combos & energy wave.",
    ),
    FighterSpec(
        id="sora",
        name="SORA",
        title="SHADOW NINJA",
        max_hp=88.0,
        speed=28.0,
        dash_speed=56.0,
        power=0.92,
        proj_name="KUNAI STORM",
        proj_glyph_r="*>-*>",
        proj_glyph_l="<*-<*",
        proj_speed=48.0,
        proj_damage=13.0,
        head="=(^)",
        torso="|x|",
        accent="SCARF",
        tagline="Blazing speed, fast dash & rapid twin shurikens.",
    ),
    FighterSpec(
        id="iron",
        name="IRON",
        title="TITAN BRAWLER",
        max_hp=120.0,
        speed=17.5,
        dash_speed=36.0,
        power=1.22,
        proj_name="SHOCKWAVE",
        proj_glyph_r="[[#]]>",
        proj_glyph_l="<[[#]]",
        proj_speed=28.0,
        proj_damage=20.0,
        head="[=o]",
        torso="[#]",
        accent="ARMOR",
        tagline="Heavy armor, crushing kicks & seismic shockwave.",
    ),
)

MOVES: Dict[State, MoveSpec] = {
    State.PUNCH: MoveSpec(
        name="PUNCH",
        startup=0.07,
        active=0.11,
        recovery=0.12,
        damage=7.0,
        range_x=7.2,
        knockback=6.5,
        hitstun=0.20,
        hitstop=0.05,
        meter_gain=10.0,
    ),
    State.KICK: MoveSpec(
        name="KICK",
        startup=0.12,
        active=0.13,
        recovery=0.20,
        damage=12.0,
        range_x=8.8,
        knockback=11.5,
        hitstun=0.30,
        hitstop=0.08,
        meter_gain=15.0,
    ),
    State.LOW_KICK: MoveSpec(
        name="SWEEP",
        startup=0.10,
        active=0.13,
        recovery=0.18,
        damage=9.0,
        range_x=8.5,
        hit_low=True,
        knockback=9.5,
        hitstun=0.28,
        hitstop=0.06,
        meter_gain=12.0,
    ),
    State.AIR_KICK: MoveSpec(
        name="AIR KICK",
        startup=0.06,
        active=0.26,
        recovery=0.10,
        damage=10.5,
        range_x=8.0,
        hit_high=True,
        knockback=9.0,
        hitstun=0.26,
        hitstop=0.07,
        meter_gain=13.0,
    ),
    State.SPECIAL: MoveSpec(
        name="SPECIAL",
        startup=0.15,
        active=0.10,
        recovery=0.24,
        damage=0.0,
        range_x=0.0,
        knockback=14.0,
        hitstun=0.34,
        hitstop=0.09,
        meter_gain=0.0,
        spawns_projectile=True,
    ),
}

STAGES: Tuple[str, ...] = ("DOJO", "ROOFTOP", "CYBER")

ATTACK_STATES = {
    State.PUNCH,
    State.KICK,
    State.LOW_KICK,
    State.AIR_KICK,
    State.SPECIAL,
}


# ---------------------------------------------------------------------------
# Sprite Helpers (5-row expressive martial artists with mirror anchoring)
# ---------------------------------------------------------------------------

_MIRROR_MAP = str.maketrans(
    {
        "/": "\\",
        "\\": "/",
        "(": ")",
        ")": "(",
        "[": "]",
        "]": "[",
        "<": ">",
        ">": "<",
        "{": "}",
        "}": "{",
    }
)


def mirror_line(text: str) -> str:
    return text[::-1].translate(_MIRROR_MAP)


def build_sprite(fighter: "Fighter", tick: int) -> Tuple[List[str], int]:
    """
    Returns (lines, pivot_col) for the fighter facing right.
    If fighter.facing == -1, lines are mirrored and pivot_col adjusted so
    body position stays rock-steady when flipping direction or extending limbs.
    """
    h = fighter.spec.head
    t = fighter.spec.torso
    st = fighter.state
    st_t = fighter.state_time
    phase = int(tick // 4) % 2
    mv = MOVES.get(st)

    if st == State.IDLE:
        bob = 0 if (tick // 8) % 2 == 0 else 1
        lines = [
            f" {h}  ",
            f"  /|\\{'_' if bob else ' '}",
            f"  {t}  ",
            "  / \\  ",
            " _/ \\_ ",
        ]
        pivot = 3
    elif st == State.WALK:
        if phase == 0:
            lines = [
                f" {h}  ",
                "  /|\\_ ",
                f"  {t}  ",
                "  /|   ",
                " _/ \\_ ",
            ]
        else:
            lines = [
                f" {h}  ",
                "  /|\\  ",
                f"  {t}  ",
                "  / \\  ",
                " _/ |_ ",
            ]
        pivot = 3
    elif st == State.DASH:
        lines = [
            f"  {h} ",
            " ==/|\\>",
            f"  {t}  ",
            "  / /  ",
            " _/ _/ ",
        ]
        pivot = 4
    elif st == State.CROUCH:
        lines = [
            "       ",
            "       ",
            f" {h}  ",
            f" _{t}_ ",
            " _/ \\_ ",
        ]
        pivot = 3
    elif st == State.BLOCK:
        lines = [
            f" {h}] ",
            "  /|]] ",
            f"  {t}  ",
            "  / \\  ",
            " _/ \\_ ",
        ]
        pivot = 3
    elif st == State.JUMP:
        lines = [
            f" {h}  ",
            " \\_|\\_ ",
            f"  {t}  ",
            "  / \\  ",
            "  ^ ^  ",
        ]
        pivot = 3
    elif st == State.PUNCH:
        if mv and st_t < mv.startup:
            lines = [
                f" {h}    ",
                " _/|     ",
                f"  {t}    ",
                "  / \\    ",
                " _/ \\_   ",
            ]
        elif mv and st_t < mv.startup + mv.active:
            lines = [
                f" {h}    ",
                "  /|====O",
                f"  {t}    ",
                "  / \\    ",
                " _/ \\_   ",
            ]
        else:
            lines = [
                f" {h}    ",
                "  /|==o  ",
                f"  {t}    ",
                "  / \\    ",
                " _/ \\_   ",
            ]
        pivot = 3
    elif st == State.KICK:
        if mv and st_t < mv.startup:
            lines = [
                f" {h}    ",
                " _/|\\    ",
                f"  {t}    ",
                "  /|     ",
                " _/      ",
            ]
        elif mv and st_t < mv.startup + mv.active:
            lines = [
                f" {h}    ",
                " _/|\\    ",
                f"  {t}___ ",
                "  /   ##>",
                " _/      ",
            ]
        else:
            lines = [
                f" {h}    ",
                "  /|\\    ",
                f"  {t}_   ",
                "  /  \\   ",
                " _/  |_  ",
            ]
        pivot = 3
    elif st == State.LOW_KICK:
        if mv and st_t < mv.startup + mv.active:
            lines = [
                "         ",
                "         ",
                f" {h}    ",
                f" _{t}    ",
                " _/ ====>",
            ]
        else:
            lines = [
                "         ",
                "         ",
                f" {h}    ",
                f" _{t}_   ",
                " _/ \\_   ",
            ]
        pivot = 3
    elif st == State.AIR_KICK:
        lines = [
            f" {h}   ",
            " \\_|\\   ",
            f"  {t}_  ",
            "  /  ##>",
            "        ",
        ]
        pivot = 3
    elif st == State.SPECIAL:
        if mv and st_t < mv.startup:
            lines = [
                f" {h}   ",
                " *=|\\   ",
                f"  {t}   ",
                "  / \\   ",
                " _/ \\_  ",
            ]
        else:
            lines = [
                f" {h}    ",
                "  /|>>>* ",
                f"  {t}    ",
                "  / \\    ",
                " _/ \\_   ",
            ]
        pivot = 3
    elif st == State.HITSTUN:
        lines = [
            " (x)~  ",
            "  \\|/  ",
            f"  {t}  ",
            "  / \\  ",
            " _/ \\_ ",
        ]
        pivot = 3
    elif st == State.KO:
        lines = [
            "         ",
            "         ",
            "         ",
            "         ",
            "(x)==|>_ ",
        ]
        pivot = 4
    elif st == State.VICTORY:
        pump = "\\" if phase == 0 else "|"
        pump_r = "/" if phase == 0 else "|"
        lines = [
            f"  {pump}o{pump_r}  ",
            "   |   ",
            f"  {t}  ",
            "  / \\  ",
            " _/ \\_ ",
        ]
        pivot = 3
    else:
        lines = [
            f" {h}  ",
            "  /|\\  ",
            f"  {t}  ",
            "  / \\  ",
            " _/ \\_ ",
        ]
        pivot = 3

    # Ensure every line in the sprite has equal width before mirroring.
    width = max(len(ln) for ln in lines)
    padded = [ln.ljust(width) for ln in lines]

    if fighter.facing == -1:
        mirrored = [mirror_line(ln) for ln in padded]
        new_pivot = width - 1 - pivot
        return mirrored, new_pivot
    return padded, pivot


# ---------------------------------------------------------------------------
# Runtime Entities
# ---------------------------------------------------------------------------


@dataclass
class Projectile:
    owner_idx: int
    x: float
    y: float
    vx: float
    damage: float
    glyph: str
    alive: bool = True
    color_pair: int = CP_PROJ_P1


@dataclass
class Particle:
    x: float
    y: float
    vx: float
    vy: float
    char: str
    life: float
    max_life: float
    color_pair: int = CP_SPARK


@dataclass
class FloatingText:
    x: float
    y: float
    text: str
    life: float
    max_life: float
    color_pair: int = CP_GOLD


@dataclass
class InputState:
    left_timer: float = 0.0
    right_timer: float = 0.0
    crouch_timer: float = 0.0
    block_timer: float = 0.0
    jump_pressed: bool = False
    punch_pressed: bool = False
    kick_pressed: bool = False
    special_pressed: bool = False
    dash_pressed: bool = False

    def decay(self, dt: float) -> None:
        self.left_timer = max(0.0, self.left_timer - dt)
        self.right_timer = max(0.0, self.right_timer - dt)
        self.crouch_timer = max(0.0, self.crouch_timer - dt)
        self.block_timer = max(0.0, self.block_timer - dt)

    def clear_triggers(self) -> None:
        self.jump_pressed = False
        self.punch_pressed = False
        self.kick_pressed = False
        self.special_pressed = False
        self.dash_pressed = False

    @property
    def left(self) -> bool:
        return self.left_timer > 0.0

    @property
    def right(self) -> bool:
        return self.right_timer > 0.0

    @property
    def crouch(self) -> bool:
        return self.crouch_timer > 0.0

    @property
    def block(self) -> bool:
        return self.block_timer > 0.0


@dataclass
class Fighter:
    idx: int
    spec: FighterSpec
    x: float
    y: float = FLOOR_Y
    vx: float = 0.0
    vy: float = 0.0
    facing: int = 1
    hp: float = 100.0
    hp_trail: float = 100.0
    meter: float = 25.0
    state: State = State.IDLE
    state_time: float = 0.0
    move_hit_done: bool = False
    dash_cooldown: float = 0.0
    hit_flash: float = 0.0
    rounds_won: int = 0
    combo_count: int = 0
    combo_timer: float = 0.0
    color_pair: int = CP_P1
    total_damage_dealt: float = 0.0
    max_combo: int = 0
    inp: InputState = field(default_factory=InputState)

    def reset_for_round(self, start_x: float, facing: int) -> None:
        self.x = start_x
        self.y = FLOOR_Y
        self.vx = 0.0
        self.vy = 0.0
        self.facing = facing
        self.hp = self.spec.max_hp
        self.hp_trail = self.spec.max_hp
        self.meter = min(MAX_METER, max(25.0, self.meter * 0.5 + 20.0))
        self.state = State.IDLE
        self.state_time = 0.0
        self.move_hit_done = False
        self.dash_cooldown = 0.0
        self.hit_flash = 0.0
        self.combo_count = 0
        self.combo_timer = 0.0
        self.inp = InputState()

    def set_state(self, new_state: State) -> None:
        if self.state != new_state:
            self.state = new_state
            self.state_time = 0.0
            self.move_hit_done = False
        else:
            # Allow restarting an attack only when explicitly requested
            if new_state in ATTACK_STATES:
                self.state_time = 0.0
                self.move_hit_done = False

    @property
    def airborne(self) -> bool:
        return self.y > FLOOR_Y + 0.02 or self.vy > 0.0

    @property
    def is_attacking(self) -> bool:
        return self.state in ATTACK_STATES

    @property
    def is_busy(self) -> bool:
        return self.state in ATTACK_STATES or self.state in {
            State.HITSTUN,
            State.DASH,
            State.KO,
            State.VICTORY,
        }


# ---------------------------------------------------------------------------
# AI Controller
# ---------------------------------------------------------------------------


class AIController:
    def __init__(self, difficulty: Difficulty = Difficulty.NORMAL) -> None:
        self.difficulty = difficulty
        self.decision_timer = 0.0
        self.desired_dir = 0  # -1, 0, +1
        self.want_block = False
        self.want_crouch = False

    def reset(self) -> None:
        self.decision_timer = 0.0
        self.desired_dir = 0
        self.want_block = False
        self.want_crouch = False

    def update(
        self,
        ai: Fighter,
        opp: Fighter,
        projectiles: List[Projectile],
        dt: float,
    ) -> None:
        inp = ai.inp
        inp.clear_triggers()

        if self.difficulty == Difficulty.EASY:
            think_interval = 0.28
            aggr = 0.35
            block_chance = 0.22
            special_chance = 0.20
            jump_chance = 0.08
        elif self.difficulty == Difficulty.NORMAL:
            think_interval = 0.16
            aggr = 0.62
            block_chance = 0.45
            special_chance = 0.38
            jump_chance = 0.14
        else:
            think_interval = 0.09
            aggr = 0.85
            block_chance = 0.68
            special_chance = 0.56
            jump_chance = 0.20

        dist = abs(opp.x - ai.x)
        toward = 1 if opp.x > ai.x else -1

        # React to incoming projectiles
        incoming_proj = any(
            p.alive
            and p.owner_idx != ai.idx
            and (p.x - ai.x) * p.vx < 0
            and abs(p.x - ai.x) < 15.0
            for p in projectiles
        )

        self.decision_timer -= dt
        if self.decision_timer <= 0.0:
            self.decision_timer = think_interval * random.uniform(0.75, 1.25)
            self.want_block = False
            self.want_crouch = False
            self.desired_dir = 0

            if incoming_proj:
                roll = random.random()
                if roll < block_chance * 0.65 and not ai.airborne:
                    inp.jump_pressed = True
                elif roll < block_chance + 0.2:
                    self.want_block = True
            elif opp.is_attacking and dist < 11.0 and random.random() < block_chance:
                self.want_block = True
                self.desired_dir = -toward
            elif dist > 16.0:
                if ai.meter >= SPECIAL_COST and random.random() < special_chance:
                    inp.special_pressed = True
                elif random.random() < aggr:
                    self.desired_dir = toward
                    if ai.dash_cooldown <= 0.0 and random.random() < 0.28:
                        inp.dash_pressed = True
                    elif random.random() < jump_chance:
                        inp.jump_pressed = True
                else:
                    self.desired_dir = -toward if random.random() < 0.25 else 0
            elif dist > 8.6:
                if ai.meter >= SPECIAL_COST and random.random() < special_chance * 0.7:
                    inp.special_pressed = True
                elif random.random() < aggr:
                    self.desired_dir = toward
                    if random.random() < jump_chance:
                        inp.jump_pressed = True
                else:
                    self.desired_dir = -toward
            else:
                # Close combat!
                roll = random.random()
                if roll < aggr * 0.42:
                    inp.punch_pressed = True
                elif roll < aggr * 0.76:
                    if random.random() < 0.35:
                        self.want_crouch = True
                    inp.kick_pressed = True
                elif ai.meter >= SPECIAL_COST and roll < aggr * 0.90:
                    inp.special_pressed = True
                elif roll < 0.94:
                    self.want_block = True
                else:
                    self.desired_dir = -toward

        if self.desired_dir < 0:
            inp.left_timer = 0.12
        elif self.desired_dir > 0:
            inp.right_timer = 0.12
        if self.want_block:
            inp.block_timer = 0.20
        if self.want_crouch:
            inp.crouch_timer = 0.16


# ---------------------------------------------------------------------------
# Core Game Engine (Headless-friendly & fully testable)
# ---------------------------------------------------------------------------


class GameEngine:
    def __init__(
        self,
        p1_idx: int = 0,
        p2_idx: int = 1,
        mode: GameMode = GameMode.VS_AI,
        difficulty: Difficulty = Difficulty.NORMAL,
        stage_idx: int = 0,
    ) -> None:
        self.mode = mode
        self.difficulty = difficulty
        self.stage_idx = stage_idx % len(STAGES)
        self.ai = AIController(difficulty)
        self.fighters: List[Fighter] = [
            Fighter(idx=0, spec=ROSTER[p1_idx], x=16.0, facing=1, color_pair=CP_P1),
            Fighter(
                idx=1,
                spec=ROSTER[p2_idx],
                x=ARENA_WIDTH - 16.0,
                facing=-1,
                color_pair=CP_P2,
            ),
        ]
        self.projectiles: List[Projectile] = []
        self.particles: List[Particle] = []
        self.floats: List[FloatingText] = []

        self.round_num = 1
        self.round_phase = RoundPhase.INTRO
        self.phase_timer = 1.8
        self.round_timer = ROUND_TIME_SECONDS
        self.hitstop_timer = 0.0
        self.shake_timer = 0.0
        self.shake_mag = 0
        self.tick = 0
        self.paused = False
        self.banner_text = "ROUND 1"
        self.banner_sub = ""
        self.match_winner: Optional[int] = None
        self.reset_round()

    def reset_match(self) -> None:
        self.round_num = 1
        self.match_winner = None
        for f in self.fighters:
            f.rounds_won = 0
            f.total_damage_dealt = 0.0
            f.max_combo = 0
            f.meter = 25.0
        self.reset_round()

    def reset_round(self) -> None:
        self.fighters[0].reset_for_round(16.0, 1)
        self.fighters[1].reset_for_round(ARENA_WIDTH - 16.0, -1)
        self.projectiles.clear()
        self.particles.clear()
        self.floats.clear()
        self.ai.reset()
        self.round_timer = ROUND_TIME_SECONDS
        self.round_phase = RoundPhase.INTRO
        self.phase_timer = 1.8
        self.hitstop_timer = 0.0
        self.shake_timer = 0.0
        self.banner_text = f"ROUND {self.round_num}"
        self.banner_sub = "GET READY"

    def spawn_sparks(
        self, x: float, y: float, count: int = 7, color_pair: int = CP_SPARK
    ) -> None:
        chars = ["*", "+", "x", ".", "o"]
        for _ in range(count):
            ang = random.uniform(0.0, math.tau)
            spd = random.uniform(8.0, 26.0)
            life = random.uniform(0.18, 0.42)
            self.particles.append(
                Particle(
                    x=x,
                    y=y,
                    vx=math.cos(ang) * spd,
                    vy=math.sin(ang) * spd * 0.55 + 4.0,
                    char=random.choice(chars),
                    life=life,
                    max_life=life,
                    color_pair=color_pair,
                )
            )

    def spawn_dust(self, x: float, count: int = 3) -> None:
        for _ in range(count):
            life = random.uniform(0.18, 0.34)
            self.particles.append(
                Particle(
                    x=x + random.uniform(-1.5, 1.5),
                    y=0.2,
                    vx=random.uniform(-6.0, 6.0),
                    vy=random.uniform(2.0, 5.5),
                    char=random.choice([".", ",", "'"]),
                    life=life,
                    max_life=life,
                    color_pair=CP_MUTED,
                )
            )

    def add_float(
        self, x: float, y: float, text: str, color_pair: int = CP_GOLD, life: float = 0.65
    ) -> None:
        self.floats.append(
            FloatingText(x=x, y=y, text=text, life=life, max_life=life, color_pair=color_pair)
        )

    def trigger_shake(self, duration: float = 0.14, mag: int = 1) -> None:
        self.shake_timer = max(self.shake_timer, duration)
        self.shake_mag = max(self.shake_mag, mag)

    def step(self, dt: float) -> Optional[Screen]:
        """Advances simulation by dt seconds. Returns Screen.MATCH_OVER if match ended."""
        if self.paused:
            return None

        self.tick += 1

        # Update timers & juice effects even during hitstop
        if self.shake_timer > 0.0:
            self.shake_timer = max(0.0, self.shake_timer - dt)
        self._update_particles(dt)
        self._update_floats(dt)

        if self.hitstop_timer > 0.0:
            self.hitstop_timer = max(0.0, self.hitstop_timer - dt)
            return None

        # Round phase machine
        if self.round_phase == RoundPhase.INTRO:
            self.phase_timer -= dt
            if self.phase_timer < 0.75:
                self.banner_text = "FIGHT!"
                self.banner_sub = ""
            if self.phase_timer <= 0.0:
                self.round_phase = RoundPhase.FIGHTING
                self.banner_text = ""
                self.banner_sub = ""
            for f in self.fighters:
                f.inp.clear_triggers()
            return None

        if self.round_phase == RoundPhase.KO_SLOWMO:
            self.phase_timer -= dt
            slow_dt = dt * 0.25
            for f in self.fighters:
                self._update_physics(f, slow_dt)
            if self.phase_timer <= 0.0:
                self._finalize_round()
            return None

        if self.round_phase == RoundPhase.ROUND_END:
            self.phase_timer -= dt
            for f in self.fighters:
                f.state_time += dt
                self._update_physics(f, dt)
            if self.phase_timer <= 0.0:
                if self.match_winner is not None:
                    return Screen.MATCH_OVER
                self.round_num += 1
                self.reset_round()
            return None

        # --- Active Fighting Phase ---
        self.round_timer = max(0.0, self.round_timer - dt)
        if self.mode == GameMode.VS_AI:
            self.ai.update(self.fighters[1], self.fighters[0], self.projectiles, dt)

        p1, p2 = self.fighters[0], self.fighters[1]
        self._update_fighter(p1, p2, dt)
        self._update_fighter(p2, p1, dt)

        # Prevent fighters from walking completely through each other on the ground
        self._resolve_pushbox(p1, p2)

        # Update projectiles & check melee / projectile hits
        self._update_projectiles(dt)
        self._check_melee_hit(p1, p2)
        self._check_melee_hit(p2, p1)

        # Clear one-shot input triggers and decay hold timers
        for f in self.fighters:
            f.inp.clear_triggers()
            f.inp.decay(dt)

        # Check KO / Timeout
        if p1.hp <= 0.0 or p2.hp <= 0.0:
            self._enter_ko()
        elif self.round_timer <= 0.0:
            self._enter_timeout()

        return None

    def _update_fighter(self, f: Fighter, opp: Fighter, dt: float) -> None:
        f.state_time += dt
        f.dash_cooldown = max(0.0, f.dash_cooldown - dt)
        f.hit_flash = max(0.0, f.hit_flash - dt)
        f.meter = min(MAX_METER, f.meter + 3.0 * dt)

        # Smooth trailing damage bar
        if f.hp_trail > f.hp:
            f.hp_trail = max(f.hp, f.hp_trail - 28.0 * dt)
        else:
            f.hp_trail = f.hp

        # Combo timer reset
        if f.combo_timer > 0.0:
            f.combo_timer -= dt
            if f.combo_timer <= 0.0:
                f.combo_count = 0

        # Auto-face opponent when idle/walking/crouching/blocking
        if not f.is_busy and not f.airborne:
            f.facing = 1 if opp.x >= f.x else -1

        inp = f.inp

        if f.state == State.HITSTUN:
            if f.state_time >= getattr(f, "_hitstun_dur", 0.25):
                f.set_state(State.JUMP if f.airborne else State.IDLE)
            self._update_physics(f, dt)
            return

        if f.state == State.DASH:
            if f.state_time >= 0.16:
                f.vx = 0.0
                f.set_state(State.IDLE)
            self._update_physics(f, dt)
            return

        if f.is_attacking:
            mv = MOVES[f.state]
            if mv.spawns_projectile and not f.move_hit_done and f.state_time >= mv.startup:
                f.move_hit_done = True
                self._spawn_projectile(f)
            if f.state_time >= mv.total:
                f.set_state(State.JUMP if f.airborne else State.IDLE)
            elif f.state == State.AIR_KICK and not f.airborne:
                f.set_state(State.IDLE)
            self._update_physics(f, dt)
            return

        # Free states: respond to player / AI inputs
        if inp.special_pressed and f.meter >= SPECIAL_COST and not f.airborne:
            f.meter -= SPECIAL_COST
            f.vx = 0.0
            f.facing = 1 if opp.x >= f.x else -1
            f.set_state(State.SPECIAL)
            self.add_float(f.x, f.y + 5.8, f.spec.proj_name + "!", f.color_pair, 0.7)
            self.spawn_sparks(f.x + f.facing * 2.5, f.y + 3.0, 5, f.color_pair)
        elif inp.punch_pressed:
            f.vx *= 0.2
            f.set_state(State.AIR_KICK if f.airborne else State.PUNCH)
        elif inp.kick_pressed:
            f.vx *= 0.2
            if f.airborne:
                f.set_state(State.AIR_KICK)
            elif inp.crouch:
                f.set_state(State.LOW_KICK)
            else:
                f.set_state(State.KICK)
        elif inp.dash_pressed and not f.airborne and f.dash_cooldown <= 0.0:
            dir_sign = f.facing
            if inp.left and not inp.right:
                dir_sign = -1
            elif inp.right and not inp.left:
                dir_sign = 1
            f.vx = dir_sign * f.spec.dash_speed
            f.dash_cooldown = 0.65
            f.set_state(State.DASH)
            self.spawn_dust(f.x, 5)
        elif inp.jump_pressed and not f.airborne:
            f.vy = JUMP_VEL
            if inp.left and not inp.right:
                f.vx = -f.spec.speed * 0.85
            elif inp.right and not inp.left:
                f.vx = f.spec.speed * 0.85
            f.set_state(State.JUMP)
            self.spawn_dust(f.x, 4)
        elif f.airborne:
            # Slight air control
            if inp.left and not inp.right:
                f.vx = -f.spec.speed * 0.72
            elif inp.right and not inp.left:
                f.vx = f.spec.speed * 0.72
            f.set_state(State.JUMP)
        elif inp.block:
            f.vx = 0.0
            f.set_state(State.BLOCK)
        elif inp.crouch:
            f.vx = 0.0
            f.set_state(State.CROUCH)
        elif inp.left and not inp.right:
            f.vx = -f.spec.speed
            f.set_state(State.WALK)
        elif inp.right and not inp.left:
            f.vx = f.spec.speed
            f.set_state(State.WALK)
        else:
            f.vx = 0.0
            f.set_state(State.IDLE)

        self._update_physics(f, dt)

    def _update_physics(self, f: Fighter, dt: float) -> None:
        was_air = f.airborne
        f.x += f.vx * dt
        # Horizontal friction when in hitstun or attacking on ground
        if f.state == State.HITSTUN or (f.is_attacking and not f.airborne):
            f.vx *= max(0.0, 1.0 - 7.5 * dt)

        if f.airborne or f.vy != 0.0:
            f.y += f.vy * dt
            f.vy -= GRAVITY * dt
            if f.y <= FLOOR_Y:
                f.y = FLOOR_Y
                f.vy = 0.0
                if was_air:
                    self.spawn_dust(f.x, 3)
                    if f.state in {State.JUMP, State.AIR_KICK}:
                        f.set_state(State.IDLE)

        # Arena walls
        min_x = FIGHTER_HALF_WIDTH + 1.0
        max_x = ARENA_WIDTH - FIGHTER_HALF_WIDTH - 1.0
        if f.x < min_x:
            f.x = min_x
            if f.vx < 0:
                f.vx = 0.0
        elif f.x > max_x:
            f.x = max_x
            if f.vx > 0:
                f.vx = 0.0

    def _resolve_pushbox(self, a: Fighter, b: Fighter) -> None:
        if abs(a.y - b.y) > 2.8:
            return
        min_dist = FIGHTER_HALF_WIDTH * 1.95
        dx = b.x - a.x
        if abs(dx) < min_dist:
            push = (min_dist - abs(dx)) * 0.5
            if dx >= 0:
                a.x -= push
                b.x += push
            else:
                a.x += push
                b.x -= push
            for f in (a, b):
                f.x = max(
                    FIGHTER_HALF_WIDTH + 1.0,
                    min(ARENA_WIDTH - FIGHTER_HALF_WIDTH - 1.0, f.x),
                )

    def _spawn_projectile(self, f: Fighter) -> None:
        glyph = f.spec.proj_glyph_r if f.facing == 1 else f.spec.proj_glyph_l
        self.projectiles.append(
            Projectile(
                owner_idx=f.idx,
                x=f.x + f.facing * 4.5,
                y=f.y + 2.5,
                vx=f.facing * f.spec.proj_speed,
                damage=f.spec.proj_damage,
                glyph=glyph,
                color_pair=CP_PROJ_P1 if f.idx == 0 else CP_PROJ_P2,
            )
        )

    def _is_blocking(self, defender: Fighter, attacker_x: float) -> bool:
        if defender.airborne or defender.state in {State.HITSTUN, State.KO, State.DASH}:
            return False
        if defender.is_attacking:
            return False
        if defender.state == State.BLOCK or defender.inp.block:
            return True
        # Classic fighting-game "hold back to block"
        holding_away = (
            (attacker_x > defender.x and defender.inp.left)
            or (attacker_x < defender.x and defender.inp.right)
        )
        return holding_away

    def _apply_hit(
        self,
        attacker: Fighter,
        defender: Fighter,
        base_damage: float,
        knockback: float,
        hitstun: float,
        hitstop: float,
        chip_ratio: float = 0.20,
        meter_gain: float = 10.0,
        is_projectile: bool = False,
        hit_low: bool = False,
        hit_high: bool = False,
    ) -> None:
        direction = 1 if defender.x >= attacker.x else -1
        if is_projectile:
            direction = 1 if defender.x >= attacker.x else -1

        blocked = self._is_blocking(defender, attacker.x)
        # Low kick beats standing block slightly (guard break bonus if not crouching)
        if blocked and hit_low and not defender.inp.crouch:
            chip_ratio = 0.45
        if blocked and hit_high and defender.inp.crouch:
            blocked = False

        hit_y = defender.y + (1.2 if hit_low else 2.8)
        hit_x = (attacker.x + defender.x) * 0.5 if not is_projectile else defender.x

        if blocked:
            dmg = max(1.0, base_damage * chip_ratio)
            defender.hp = max(0.0, defender.hp - dmg)
            defender.vx = direction * knockback * 0.55
            defender.meter = min(MAX_METER, defender.meter + meter_gain * 0.6)
            attacker.meter = min(MAX_METER, attacker.meter + meter_gain * 0.4)
            defender.hit_flash = 0.08
            self.hitstop_timer = max(self.hitstop_timer, hitstop * 0.6)
            self.spawn_sparks(hit_x, hit_y, 4, CP_MUTED)
            self.add_float(defender.x, defender.y + 5.5, "BLOCK!", CP_MUTED, 0.45)
        else:
            counter = defender.is_attacking and defender.state_time < 0.14
            attacker.combo_count += 1
            attacker.combo_timer = 1.15
            attacker.max_combo = max(attacker.max_combo, attacker.combo_count)

            # Combo scaling keeps combos rewarding without instant 1-touch KOs
            scale = max(0.55, 1.0 - (attacker.combo_count - 1) * 0.10)
            dmg = base_damage * scale * (1.2 if counter else 1.0)
            defender.hp = max(0.0, defender.hp - dmg)
            attacker.total_damage_dealt += dmg
            defender.vx = direction * knockback
            if hit_high and not defender.airborne:
                defender.vy = 6.5
            defender.hit_flash = 0.14
            defender.set_state(State.HITSTUN)
            defender._hitstun_dur = hitstun  # type: ignore[attr-defined]

            attacker.meter = min(MAX_METER, attacker.meter + meter_gain)
            defender.meter = min(MAX_METER, defender.meter + meter_gain * 0.55)

            self.hitstop_timer = max(self.hitstop_timer, hitstop)
            if dmg >= 11.0 or counter:
                self.trigger_shake(0.16, 1)
            self.spawn_sparks(hit_x, hit_y, 8 if dmg >= 11.0 else 5, CP_SPARK)

            if counter:
                self.add_float(defender.x, defender.y + 6.2, "COUNTER!", CP_GOLD, 0.7)
            elif attacker.combo_count >= 2:
                self.add_float(
                    attacker.x,
                    attacker.y + 6.1,
                    f"{attacker.combo_count} HIT!",
                    CP_GOLD,
                    0.75,
                )
            else:
                self.add_float(
                    defender.x,
                    defender.y + 5.6,
                    f"-{int(round(dmg))}",
                    CP_HP_RED,
                    0.5,
                )

    def _check_melee_hit(self, atk: Fighter, dfd: Fighter) -> None:
        if not atk.is_attacking or atk.move_hit_done:
            return
        mv = MOVES[atk.state]
        if mv.spawns_projectile:
            return
        if not (mv.startup <= atk.state_time <= mv.startup + mv.active):
            return

        dx = (dfd.x - atk.x) * atk.facing
        dy = abs(dfd.y - atk.y)
        if -1.0 <= dx <= mv.range_x and dy <= (4.2 if mv.hit_high else 3.2):
            atk.move_hit_done = True
            self._apply_hit(
                attacker=atk,
                defender=dfd,
                base_damage=mv.damage * atk.spec.power,
                knockback=mv.knockback,
                hitstun=mv.hitstun,
                hitstop=mv.hitstop,
                chip_ratio=mv.chip_ratio,
                meter_gain=mv.meter_gain,
                hit_low=mv.hit_low,
                hit_high=mv.hit_high,
            )

    def _update_projectiles(self, dt: float) -> None:
        for p in self.projectiles:
            if not p.alive:
                continue
            p.x += p.vx * dt
            if p.x < 1.0 or p.x > ARENA_WIDTH - 1.0:
                p.alive = False
                self.spawn_sparks(p.x, p.y, 4, p.color_pair)
                continue

        # Projectile vs projectile clash!
        n = len(self.projectiles)
        for i in range(n):
            a = self.projectiles[i]
            if not a.alive:
                continue
            for j in range(i + 1, n):
                b = self.projectiles[j]
                if not b.alive or a.owner_idx == b.owner_idx:
                    continue
                if abs(a.x - b.x) < 4.0:
                    a.alive = False
                    b.alive = False
                    mx = (a.x + b.x) * 0.5
                    self.spawn_sparks(mx, a.y, 12, CP_GOLD)
                    self.add_float(mx, a.y + 2.5, "CLASH!", CP_GOLD, 0.7)
                    self.trigger_shake(0.18, 1)

        # Projectile vs fighter
        for p in self.projectiles:
            if not p.alive:
                continue
            atk = self.fighters[p.owner_idx]
            dfd = self.fighters[1 - p.owner_idx]
            if abs(p.x - dfd.x) < 3.6 and abs(p.y - (dfd.y + 2.2)) < 2.6:
                p.alive = False
                self._apply_hit(
                    attacker=atk,
                    defender=dfd,
                    base_damage=p.damage,
                    knockback=14.0,
                    hitstun=0.34,
                    hitstop=0.09,
                    chip_ratio=0.25,
                    meter_gain=8.0,
                    is_projectile=True,
                )

        self.projectiles = [p for p in self.projectiles if p.alive]

    def _enter_ko(self) -> None:
        self.round_phase = RoundPhase.KO_SLOWMO
        self.phase_timer = 1.25
        self.trigger_shake(0.35, 2)
        p1, p2 = self.fighters[0], self.fighters[1]
        if p1.hp <= 0.0 and p2.hp <= 0.0:
            self.banner_text = "DOUBLE K.O.!"
            self.banner_sub = ""
            p1.set_state(State.KO)
            p2.set_state(State.KO)
            self.spawn_sparks((p1.x + p2.x) * 0.5, 2.5, 16, CP_GOLD)
        else:
            loser = p1 if p1.hp <= 0.0 else p2
            winner = p2 if p1.hp <= 0.0 else p1
            loser.set_state(State.KO)
            winner.set_state(State.VICTORY)
            self.spawn_sparks(loser.x, loser.y + 2.5, 18, CP_GOLD)
            if winner.hp >= winner.spec.max_hp - 0.1:
                self.banner_text = "PERFECT K.O.!"
            else:
                self.banner_text = "K.O.!"
            self.banner_sub = f"{winner.spec.name} TAKES ROUND {self.round_num}"

    def _enter_timeout(self) -> None:
        self.round_phase = RoundPhase.KO_SLOWMO
        self.phase_timer = 1.0
        p1, p2 = self.fighters[0], self.fighters[1]
        self.banner_text = "TIME OVER!"
        if p1.hp > p2.hp:
            p1.set_state(State.VICTORY)
            self.banner_sub = f"{p1.spec.name} WINS BY DECISION"
        elif p2.hp > p1.hp:
            p2.set_state(State.VICTORY)
            self.banner_sub = f"{p2.spec.name} WINS BY DECISION"
        else:
            self.banner_sub = "DRAW ROUND!"

    def _finalize_round(self) -> None:
        p1, p2 = self.fighters[0], self.fighters[1]
        r1 = p1.hp / p1.spec.max_hp
        r2 = p2.hp / p2.spec.max_hp
        if r1 > r2:
            p1.rounds_won += 1
        elif r2 > r1:
            p2.rounds_won += 1

        if p1.rounds_won >= MAX_ROUNDS_TO_WIN:
            self.match_winner = 0
            self.banner_text = f"{p1.spec.name} WINS!"
            self.banner_sub = "MATCH COMPLETE"
        elif p2.rounds_won >= MAX_ROUNDS_TO_WIN:
            self.match_winner = 1
            self.banner_text = f"{p2.spec.name} WINS!"
            self.banner_sub = "MATCH COMPLETE"

        self.round_phase = RoundPhase.ROUND_END
        self.phase_timer = 1.45

    def _update_particles(self, dt: float) -> None:
        alive: List[Particle] = []
        for pt in self.particles:
            pt.life -= dt
            if pt.life <= 0.0:
                continue
            pt.x += pt.vx * dt
            pt.y += pt.vy * dt
            pt.vy -= 26.0 * dt
            if pt.y < 0.0:
                pt.y = 0.0
                pt.vy *= -0.35
                pt.vx *= 0.6
            alive.append(pt)
        self.particles = alive

    def _update_floats(self, dt: float) -> None:
        alive: List[FloatingText] = []
        for fl in self.floats:
            fl.life -= dt
            if fl.life <= 0.0:
                continue
            fl.y += 2.6 * dt
            alive.append(fl)
        self.floats = alive


# ---------------------------------------------------------------------------
# Safe Curses Drawing Helpers
# ---------------------------------------------------------------------------


def safe_addstr(
    win: "curses.window", y: int, x: int, text: str, attr: int = 0
) -> None:
    try:
        max_y, max_x = win.getmaxyx()
    except curses.error:
        return
    if y < 0 or y >= max_y or x >= max_x:
        return
    if x < 0:
        text = text[-x:]
        x = 0
    if not text:
        return
    limit = max_x - x
    if y == max_y - 1:
        limit -= 1  # Avoid curses error when writing bottom-right corner
    if limit <= 0:
        return
    try:
        win.addstr(y, x, text[:limit], attr)
    except curses.error:
        pass


def draw_box(
    win: "curses.window",
    y: int,
    x: int,
    h: int,
    w: int,
    attr: int = 0,
    double: bool = False,
) -> None:
    tl = GLYPHS["tl" if double else "stl"]
    tr = GLYPHS["tr" if double else "str"]
    bl = GLYPHS["bl" if double else "sbl"]
    br = GLYPHS["br" if double else "sbr"]
    ch = GLYPHS["h" if double else "sh"]
    cv = GLYPHS["v" if double else "sv"]

    safe_addstr(win, y, x, tl + ch * max(0, w - 2) + tr, attr)
    for row in range(y + 1, y + h - 1):
        safe_addstr(win, row, x, cv, attr)
        safe_addstr(win, row, x + w - 1, cv, attr)
    safe_addstr(win, y + h - 1, x, bl + ch * max(0, w - 2) + br, attr)


def center_text(win: "curses.window", y: int, text: str, attr: int = 0) -> None:
    _, max_x = win.getmaxyx()
    x = max(0, (max_x - len(text)) // 2)
    safe_addstr(win, y, x, text, attr)


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------


TITLE_ART = [
    " _____ _____ ____  __  __ _   ___  __",
    "|_   _| ____|  _ \\|  \\/  | | | \\ \\/ /",
    "  | | |  _| | |_) | |\\/| | | | |\\  / ",
    "  | | | |___|  _ <| |  | | |_| |/  \\ ",
    "  |_| |_____|_| \\_\\_|  |_|\\___//_/\\_\\",
    "   F  I  G  H  T  E  R    A  R  E  N  A",
]


class Renderer:
    def __init__(self, has_colors: bool) -> None:
        self.has_colors = has_colors

    def cp(self, pair_id: int, bold: bool = False, dim: bool = False) -> int:
        attr = curses.color_pair(pair_id) if self.has_colors else 0
        if bold:
            attr |= curses.A_BOLD
        if dim:
            attr |= curses.A_DIM
        return attr

    def check_size(self, win: "curses.window") -> bool:
        h, w = win.getmaxyx()
        if w < MIN_TERM_COLS or h < MIN_TERM_ROWS:
            win.erase()
            cy = h // 2
            center_text(win, cy - 2, "TERMUX FIGHTER", self.cp(CP_TITLE, bold=True))
            center_text(
                win,
                cy,
                f"Screen too small ({w}x{h})",
                self.cp(CP_HP_RED, bold=True),
            )
            center_text(
                win,
                cy + 1,
                f"Need at least {MIN_TERM_COLS}x{MIN_TERM_ROWS}",
                self.cp(CP_MUTED),
            )
            center_text(
                win,
                cy + 2,
                "Rotate phone or pinch-zoom out!",
                self.cp(CP_GOLD),
            )
            win.refresh()
            return False
        return True

    def render_title(
        self,
        win: "curses.window",
        menu_idx: int,
        mode: GameMode,
        difficulty: Difficulty,
        tick: int,
    ) -> None:
        if not self.check_size(win):
            return
        win.erase()
        h, w = win.getmaxyx()
        top = max(1, (h - 19) // 2)

        for i, line in enumerate(TITLE_ART):
            color = CP_TITLE if i < 5 else CP_P1
            center_text(win, top + i, line, self.cp(color, bold=True))

        # Mini animated idle fighters facing off on the title screen
        preview_y = top + 7
        f_left = Fighter(idx=0, spec=ROSTER[0], x=0, facing=1)
        f_right = Fighter(idx=1, spec=ROSTER[1], x=0, facing=-1)
        sp_l, _ = build_sprite(f_left, tick)
        sp_r, _ = build_sprite(f_right, tick + 5)
        mid = w // 2
        for r in range(SPRITE_HEIGHT):
            safe_addstr(win, preview_y + r, mid - 17, sp_l[r], self.cp(CP_P1, bold=True))
            safe_addstr(win, preview_y + r, mid + 10, sp_r[r], self.cp(CP_P2, bold=True))
        pulse = "VS" if (tick // 8) % 2 == 0 else "> VS <"
        center_text(win, preview_y + 2, pulse, self.cp(CP_GOLD, bold=True))
        center_text(win, preview_y + 5, GLYPHS["sh"] * 42, self.cp(CP_STAGE))

        options = [
            "PLAY  -  1P VS AI",
            "PLAY  -  2P LOCAL",
            f"AI DIFFICULTY: < {difficulty.value} >",
            "QUIT",
        ]
        oy = top + 13
        for idx, opt in enumerate(options):
            selected = idx == menu_idx
            prefix = ">> " if selected else "   "
            suffix = " <<" if selected else "   "
            attr = self.cp(CP_GOLD, bold=True) if selected else self.cp(CP_MUTED)
            center_text(win, oy + idx, prefix + opt + suffix, attr)

        center_text(
            win,
            h - 1,
            "W/S or Arrows: Navigate | Enter/Space: Select | Q: Quit",
            self.cp(CP_MUTED, dim=True),
        )
        win.refresh()

    def render_select(
        self,
        win: "curses.window",
        p1_idx: int,
        p2_idx: int,
        stage_idx: int,
        mode: GameMode,
        difficulty: Difficulty,
        picking_stage: bool,
        tick: int,
    ) -> None:
        if not self.check_size(win):
            return
        win.erase()
        h, w = win.getmaxyx()
        top = max(0, (h - 19) // 2)

        header = f"SELECT FIGHTERS  [{mode.value}"
        if mode == GameMode.VS_AI:
            header += f" / {difficulty.value}"
        header += "]"
        center_text(win, top, header, self.cp(CP_TITLE, bold=True))

        # Draw 3 fighter cards
        card_w = 19
        gap = 2
        total_w = card_w * 3 + gap * 2
        start_x = max(1, (w - total_w) // 2)
        card_y = top + 1

        for i, spec in enumerate(ROSTER):
            cx = start_x + i * (card_w + gap)
            is_p1 = i == p1_idx
            is_p2 = i == p2_idx
            border_cp = (
                CP_GOLD
                if (is_p1 and is_p2)
                else CP_P1
                if is_p1
                else CP_P2
                if is_p2
                else CP_MUTED
            )
            draw_box(
                win, card_y, cx, 11, card_w, self.cp(border_cp, bold=(is_p1 or is_p2)), double=(is_p1 or is_p2)
            )
            safe_addstr(win, card_y + 1, cx + 2, f"{spec.name}", self.cp(CP_TITLE, bold=True))
            safe_addstr(win, card_y + 2, cx + 2, spec.title[: card_w - 4], self.cp(CP_MUTED, dim=True))

            # Preview sprite
            preview = Fighter(idx=0, spec=spec, x=0, facing=1)
            sp, _ = build_sprite(preview, tick)
            for r in range(SPRITE_HEIGHT):
                safe_addstr(
                    win,
                    card_y + 3 + r,
                    cx + 5,
                    sp[r],
                    self.cp(CP_P1 if is_p1 else CP_P2 if is_p2 else CP_MUTED, bold=True),
                )

            hp_bars = max(1, min(6, int(round(spec.max_hp / 20.0))))
            spd_bars = max(1, min(5, int(round((spec.speed - 10.0) / 3.8))))
            safe_addstr(
                win,
                card_y + 8,
                cx + 2,
                f"HP{'#' * hp_bars:<6} SP{'#' * spd_bars:<5}",
                self.cp(CP_HP_GREEN),
            )
            tag = ""
            if is_p1 and is_p2:
                tag = "[P1 + P2]"
            elif is_p1:
                tag = "[  P1  ]"
            elif is_p2:
                tag = "[  P2  ]"
            if tag:
                safe_addstr(
                    win,
                    card_y + 9,
                    cx + (card_w - len(tag)) // 2,
                    tag,
                    self.cp(border_cp, bold=True),
                )

        # Selected fighter details
        s1 = ROSTER[p1_idx]
        s2 = ROSTER[p2_idx]
        info_y = card_y + 12
        center_text(
            win,
            info_y,
            f"P1 {s1.name}: {s1.proj_name}  |  P2 {s2.name}: {s2.proj_name}",
            self.cp(CP_GOLD),
        )
        stage_str = f"STAGE: < {STAGES[stage_idx]} >"
        center_text(
            win,
            info_y + 1,
            stage_str,
            self.cp(CP_TITLE if picking_stage else CP_STAGE_ACCENT, bold=True),
        )

        # Compact control hint
        if mode == GameMode.VS_AI:
            center_text(
                win,
                h - 2,
                "A/D: P1 | J/K: Opponent | W/S: Stage | Enter: FIGHT!",
                self.cp(CP_MUTED),
            )
        else:
            center_text(
                win,
                h - 2,
                "A/D: P1 | Left/Right: P2 | W/S: Stage | Enter: FIGHT!",
                self.cp(CP_MUTED),
            )
        center_text(win, h - 1, "Esc: Back to Menu", self.cp(CP_MUTED, dim=True))
        win.refresh()

    def render_fight(self, win: "curses.window", engine: GameEngine) -> None:
        if not self.check_size(win):
            return
        win.erase()
        h, w = win.getmaxyx()

        # Screen shake offset
        sx, sy = 0, 0
        if engine.shake_timer > 0.0:
            sx = random.randint(-engine.shake_mag, engine.shake_mag)
            sy = random.randint(0, 1) if engine.shake_mag > 1 else 0

        ox = max(0, (w - ARENA_WIDTH) // 2) + sx
        arena_h = 11
        # Keep HUD at top + controls footer at bottom
        top_hud_y = max(0, (h - (arena_h + 7)) // 2)
        floor_screen_y = top_hud_y + 4 + arena_h + sy

        self._draw_hud(win, engine, top_hud_y, ox)
        self._draw_stage(win, engine, top_hud_y + 4, floor_screen_y, ox)

        # Draw projectiles
        for p in engine.projectiles:
            px = ox + int(round(p.x)) - len(p.glyph) // 2
            py = floor_screen_y - 1 - int(round(p.y))
            safe_addstr(win, py, px, p.glyph, self.cp(p.color_pair, bold=True))

        # Draw fighters (attacker on top when overlapping)
        order = sorted(engine.fighters, key=lambda f: 1 if f.is_attacking else 0)
        for f in order:
            self._draw_fighter(win, f, ox, floor_screen_y, engine.tick)

        # Draw particles
        for pt in engine.particles:
            px = ox + int(round(pt.x))
            py = floor_screen_y - 1 - int(round(pt.y))
            safe_addstr(win, py, px, pt.char, self.cp(pt.color_pair, bold=True))

        # Draw floating callouts
        for fl in engine.floats:
            fx = ox + int(round(fl.x)) - len(fl.text) // 2
            fy = floor_screen_y - 1 - int(round(fl.y))
            safe_addstr(win, fy, fx, fl.text, self.cp(fl.color_pair, bold=True))

        # Center banner (ROUND 1 / FIGHT! / K.O.!)
        if engine.banner_text:
            by = floor_screen_y - 8
            box_w = max(24, len(engine.banner_text) + 8)
            bx = ox + (ARENA_WIDTH - box_w) // 2
            draw_box(win, by - 1, bx, 3 if not engine.banner_sub else 4, box_w, self.cp(CP_GOLD, bold=True), double=True)
            safe_addstr(
                win,
                by,
                bx + (box_w - len(engine.banner_text)) // 2,
                engine.banner_text,
                self.cp(CP_TITLE, bold=True),
            )
            if engine.banner_sub:
                safe_addstr(
                    win,
                    by + 1,
                    bx + (box_w - len(engine.banner_sub)) // 2,
                    engine.banner_sub,
                    self.cp(CP_MUTED, bold=True),
                )

        # Pause overlay
        if engine.paused:
            by = floor_screen_y - 8
            bx = ox + (ARENA_WIDTH - 28) // 2
            draw_box(win, by - 1, bx, 5, 28, self.cp(CP_TITLE, bold=True), double=True)
            safe_addstr(win, by, bx + 10, "PAUSED", self.cp(CP_TITLE, bold=True))
            safe_addstr(win, by + 1, bx + 4, "P: Resume   R: Restart", self.cp(CP_MUTED))
            safe_addstr(win, by + 2, bx + 4, "M/Esc: Menu   Q: Quit", self.cp(CP_MUTED))

        # Footer controls legend (compact for Termux 64-col screens)
        if engine.mode == GameMode.VS_AI:
            legend = "A/D Move W Jump S Duck J Pun K Kck L Spec I Blk U Dash"
        else:
            legend = "P1: WASD FGH E Q  |  P2: Arrows JKL I U  |  P: Pause"
        center_text(win, h - 1, legend, self.cp(CP_MUTED, dim=True))
        win.refresh()

    def _draw_hud(
        self, win: "curses.window", engine: GameEngine, y: int, ox: int
    ) -> None:
        p1, p2 = engine.fighters[0], engine.fighters[1]
        bar_w = 24
        center_x = ox + ARENA_WIDTH // 2

        # Names & round win orbs
        p1_orbs = " ".join(
            GLYPHS["orb_on"] if i < p1.rounds_won else GLYPHS["orb_off"]
            for i in range(MAX_ROUNDS_TO_WIN)
        )
        p2_orbs = " ".join(
            GLYPHS["orb_on"] if i < p2.rounds_won else GLYPHS["orb_off"]
            for i in range(MAX_ROUNDS_TO_WIN)
        )
        safe_addstr(win, y, ox + 2, f"{p1.spec.name}  ", self.cp(CP_P1, bold=True))
        safe_addstr(win, y, ox + 2 + len(p1.spec.name) + 2, p1_orbs, self.cp(CP_GOLD, bold=True))

        p2_label = f"{p2_orbs}  {p2.spec.name}"
        safe_addstr(
            win,
            y,
            ox + ARENA_WIDTH - 2 - len(p2_label),
            p2_orbs,
            self.cp(CP_GOLD, bold=True),
        )
        safe_addstr(
            win,
            y,
            ox + ARENA_WIDTH - 2 - len(p2.spec.name),
            p2.spec.name,
            self.cp(CP_P2, bold=True),
        )

        # Round timer
        t_int = int(math.ceil(engine.round_timer))
        t_str = f"[{t_int:02d}]"
        t_cp = CP_HP_RED if t_int <= 10 else CP_TITLE
        safe_addstr(win, y, center_x - 2, t_str, self.cp(t_cp, bold=True))
        safe_addstr(win, y + 1, center_x - 2, f"R{engine.round_num:d}  ", self.cp(CP_MUTED, bold=True))

        # Health bars (P1 drains toward center, P2 drains toward center)
        self._draw_hp_bar(win, y + 1, ox + 2, bar_w, p1, align_right=True)
        self._draw_hp_bar(win, y + 1, ox + ARENA_WIDTH - 2 - bar_w, bar_w, p2, align_right=False)

        # Special meters
        self._draw_meter_bar(win, y + 2, ox + 2, 18, p1, align_right=False)
        self._draw_meter_bar(win, y + 2, ox + ARENA_WIDTH - 2 - 18, 18, p2, align_right=True)

        # Combo counter badges
        if p1.combo_count >= 2:
            safe_addstr(win, y + 3, ox + 2, f"COMBO x{p1.combo_count}!", self.cp(CP_GOLD, bold=True))
        if p2.combo_count >= 2:
            txt = f"COMBO x{p2.combo_count}!"
            safe_addstr(win, y + 3, ox + ARENA_WIDTH - 2 - len(txt), txt, self.cp(CP_GOLD, bold=True))

    def _draw_hp_bar(
        self,
        win: "curses.window",
        y: int,
        x: int,
        width: int,
        f: Fighter,
        align_right: bool,
    ) -> None:
        ratio = max(0.0, min(1.0, f.hp / f.spec.max_hp))
        trail_ratio = max(ratio, min(1.0, f.hp_trail / f.spec.max_hp))
        filled = int(round(ratio * width))
        trail = int(round(trail_ratio * width))

        if ratio > 0.5:
            cp = CP_HP_GREEN
        elif ratio > 0.25:
            cp = CP_HP_YELLOW
        else:
            cp = CP_HP_RED

        for i in range(width):
            pos = (width - 1 - i) if align_right else i
            if i < filled:
                safe_addstr(win, y, x + pos, GLYPHS["full"], self.cp(cp, bold=True))
            elif i < trail:
                safe_addstr(win, y, x + pos, GLYPHS["shade"], self.cp(CP_HP_TRAIL, bold=True))
            else:
                safe_addstr(win, y, x + pos, GLYPHS["light"], self.cp(CP_MUTED, dim=True))

    def _draw_meter_bar(
        self,
        win: "curses.window",
        y: int,
        x: int,
        width: int,
        f: Fighter,
        align_right: bool,
    ) -> None:
        filled = int(round((f.meter / MAX_METER) * width))
        ready = f.meter >= SPECIAL_COST
        cp = CP_METER_READY if ready else CP_METER
        label = "SP*" if ready else "SP "
        if not align_right:
            safe_addstr(win, y, x, label, self.cp(cp, bold=ready))
            bx = x + 3
            for i in range(width - 3):
                ch = GLYPHS["full"] if i < int(filled * (width - 3) / width) else GLYPHS["sh"]
                safe_addstr(win, y, bx + i, ch, self.cp(cp, bold=ready))
        else:
            bx = x
            for i in range(width - 3):
                rev = width - 4 - i
                ch = GLYPHS["full"] if rev < int(filled * (width - 3) / width) else GLYPHS["sh"]
                safe_addstr(win, y, bx + i, ch, self.cp(cp, bold=ready))
            safe_addstr(win, y, x + width - 3, label, self.cp(cp, bold=ready))

    def _draw_stage(
        self,
        win: "curses.window",
        engine: GameEngine,
        top_y: int,
        floor_y: int,
        ox: int,
    ) -> None:
        stage = STAGES[engine.stage_idx]
        if stage == "DOJO":
            # Pillars & swaying paper lanterns
            for px in (4, 18, 42, 56):
                for ry in range(top_y + 1, floor_y):
                    safe_addstr(win, ry, ox + px, GLYPHS["sv"], self.cp(CP_STAGE, dim=True))
            lantern = "(*)" if (engine.tick // 10) % 2 == 0 else "(o)"
            for lx in (11, 30, 49):
                safe_addstr(win, top_y + 1, ox + lx, lantern, self.cp(CP_STAGE_ACCENT, bold=True))
            safe_addstr(win, top_y, ox + 2, GLYPHS["sh"] * (ARENA_WIDTH - 4), self.cp(CP_STAGE, dim=True))
        elif stage == "ROOFTOP":
            # Crescent moon & city skyline
            safe_addstr(win, top_y + 1, ox + 46, ".-.", self.cp(CP_GOLD, bold=True))
            safe_addstr(win, top_y + 2, ox + 45, "(   )", self.cp(CP_GOLD, bold=True))
            safe_addstr(win, top_y + 3, ox + 46, "`-'", self.cp(CP_GOLD, bold=True))
            for sx, sy in ((8, 1), (15, 2), (24, 1), (34, 2), (55, 1)):
                star = "." if (engine.tick // 12 + sx) % 2 == 0 else "+"
                safe_addstr(win, top_y + sy, ox + sx, star, self.cp(CP_MUTED, dim=True))
            skyline = "  _    __     _  _      ___   _    __    _     __  _     "
            safe_addstr(win, floor_y - 3, ox + 2, skyline[: ARENA_WIDTH - 4], self.cp(CP_STAGE, dim=True))
            sky_mid = " | |__|  |  _| || |_   |   |_| |  |  |__| |_  |  || |    "
            safe_addstr(win, floor_y - 2, ox + 2, sky_mid[: ARENA_WIDTH - 4], self.cp(CP_STAGE, dim=True))
        else:
            # CYBER neon grid horizon
            for sx in (6, 22, 38, 54):
                safe_addstr(win, top_y + 1, ox + sx, "/\\", self.cp(CP_PROJ_P2, dim=True))
            horizon = "-=" * ((ARENA_WIDTH - 4) // 2)
            safe_addstr(win, floor_y - 3, ox + 2, horizon, self.cp(CP_P1, dim=True))
            for gx in range(4, ARENA_WIDTH - 4, 8):
                safe_addstr(win, floor_y - 2, ox + gx, "/", self.cp(CP_P1, dim=True))

        # Arena side boundaries & floor
        for ry in range(top_y, floor_y):
            safe_addstr(win, ry, ox, GLYPHS["sv"], self.cp(CP_STAGE, dim=True))
            safe_addstr(win, ry, ox + ARENA_WIDTH - 1, GLYPHS["sv"], self.cp(CP_STAGE, dim=True))

        safe_addstr(
            win, floor_y, ox, GLYPHS["floor_top"] * ARENA_WIDTH, self.cp(CP_STAGE_ACCENT, bold=True)
        )
        safe_addstr(
            win,
            floor_y + 1,
            ox,
            GLYPHS["floor_mid"] * ARENA_WIDTH,
            self.cp(CP_STAGE, dim=True),
        )

    def _draw_fighter(
        self,
        win: "curses.window",
        f: Fighter,
        ox: int,
        floor_y: int,
        tick: int,
    ) -> None:
        lines, pivot = build_sprite(f, tick)
        draw_x = ox + int(round(f.x)) - pivot
        draw_y = floor_y - SPRITE_HEIGHT - int(round(f.y))

        # Shadow directly underneath on the ground when jumping
        if f.airborne:
            sh_x = ox + int(round(f.x)) - 2
            safe_addstr(win, floor_y, sh_x, "=====", self.cp(CP_MUTED, dim=True))

        if f.hit_flash > 0.0 and (tick % 2 == 0):
            attr = self.cp(CP_HIT, bold=True)
        else:
            attr = self.cp(f.color_pair, bold=True)

        for r, line in enumerate(lines):
            if line.strip():
                safe_addstr(win, draw_y + r, draw_x, line, attr)

    def render_match_over(
        self, win: "curses.window", engine: GameEngine, menu_idx: int, tick: int
    ) -> None:
        if not self.check_size(win):
            return
        win.erase()
        h, w = win.getmaxyx()
        top = max(0, (h - 18) // 2)

        winner_idx = engine.match_winner if engine.match_winner is not None else 0
        winner = engine.fighters[winner_idx]
        loser = engine.fighters[1 - winner_idx]

        center_text(
            win,
            top,
            f"*** {winner.spec.name} IS THE CHAMPION! ***",
            self.cp(CP_TITLE, bold=True),
        )

        # Winning pose sprite
        victory_f = Fighter(
            idx=winner.idx,
            spec=winner.spec,
            x=0,
            facing=1,
            state=State.VICTORY,
            color_pair=winner.color_pair,
        )
        sp, _ = build_sprite(victory_f, tick)
        sx = (w - len(sp[0])) // 2
        for r, line in enumerate(sp):
            safe_addstr(win, top + 2 + r, sx, line, self.cp(winner.color_pair, bold=True))

        # Scoreboard box
        bw = 44
        bx = (w - bw) // 2
        draw_box(win, top + 8, bx, 5, bw, self.cp(CP_GOLD, bold=True), double=True)
        safe_addstr(
            win,
            top + 9,
            bx + 3,
            f"SCORE:  {engine.fighters[0].rounds_won} - {engine.fighters[1].rounds_won}",
            self.cp(CP_TITLE, bold=True),
        )
        safe_addstr(
            win,
            top + 10,
            bx + 3,
            f"{winner.spec.name}: {int(winner.total_damage_dealt)} DMG | MAX {winner.max_combo} HIT",
            self.cp(winner.color_pair),
        )
        safe_addstr(
            win,
            top + 11,
            bx + 3,
            f"{loser.spec.name}: {int(loser.total_damage_dealt)} DMG | MAX {loser.max_combo} HIT",
            self.cp(loser.color_pair),
        )

        opts = ["REMATCH", "CHANGE FIGHTERS", "MAIN MENU", "QUIT"]
        for i, opt in enumerate(opts):
            sel = i == menu_idx
            line = f">> {opt} <<" if sel else f"   {opt}   "
            center_text(
                win,
                top + 14 + i,
                line,
                self.cp(CP_GOLD, bold=True) if sel else self.cp(CP_MUTED),
            )
        win.refresh()


# ---------------------------------------------------------------------------
# Input Routing
# ---------------------------------------------------------------------------


def route_fight_key(key: int, engine: GameEngine) -> Optional[str]:
    """Routes a curses key code into fighter InputState buffers."""
    if key in (ord("p"), ord("P")):
        engine.paused = not engine.paused
        return None
    if engine.paused:
        if key in (ord("r"), ord("R")):
            engine.paused = False
            engine.reset_match()
        elif key in (ord("m"), ord("M"), 27):
            return "menu"
        elif key in (ord("q"), ord("Q")):
            return "quit"
        return None

    if key in (27, ord("m"), ord("M")):
        return "menu"

    p1 = engine.fighters[0].inp
    p2 = engine.fighters[1].inp
    ch = chr(key).lower() if 0 <= key < 128 else ""

    # --- Player 1 ---
    if ch == "a":
        p1.left_timer = DIR_HOLD_DURATION
    elif ch == "d":
        p1.right_timer = DIR_HOLD_DURATION
    elif ch == "w":
        p1.jump_pressed = True
    elif ch == "s":
        p1.crouch_timer = CROUCH_HOLD_DURATION
    elif ch == "f":
        p1.punch_pressed = True
    elif ch == "g":
        p1.kick_pressed = True
    elif ch == "h":
        p1.special_pressed = True
    elif ch == "e":
        p1.block_timer = BLOCK_HOLD_DURATION
    elif ch == "q":
        p1.dash_pressed = True

    if engine.mode == GameMode.VS_AI:
        # In 1P mode, mirror arrow keys + J/K/L/I/U + Space to Player 1 for maximum comfort!
        if key == curses.KEY_LEFT:
            p1.left_timer = DIR_HOLD_DURATION
        elif key == curses.KEY_RIGHT:
            p1.right_timer = DIR_HOLD_DURATION
        elif key in (curses.KEY_UP, ord(" ")):
            p1.jump_pressed = True
        elif key == curses.KEY_DOWN:
            p1.crouch_timer = CROUCH_HOLD_DURATION
        elif ch == "j":
            p1.punch_pressed = True
        elif ch == "k":
            p1.kick_pressed = True
        elif ch == "l":
            p1.special_pressed = True
        elif ch == "i":
            p1.block_timer = BLOCK_HOLD_DURATION
        elif ch == "u":
            p1.dash_pressed = True
    else:
        # --- Player 2 (Local 2P shared keyboard) ---
        if key == curses.KEY_LEFT:
            p2.left_timer = DIR_HOLD_DURATION
        elif key == curses.KEY_RIGHT:
            p2.right_timer = DIR_HOLD_DURATION
        elif key == curses.KEY_UP:
            p2.jump_pressed = True
        elif key == curses.KEY_DOWN:
            p2.crouch_timer = CROUCH_HOLD_DURATION
        elif ch == "j":
            p2.punch_pressed = True
        elif ch == "k":
            p2.kick_pressed = True
        elif ch == "l":
            p2.special_pressed = True
        elif ch == "i":
            p2.block_timer = BLOCK_HOLD_DURATION
        elif ch == "u":
            p2.dash_pressed = True

    return None


# ---------------------------------------------------------------------------
# Main Loop
# ---------------------------------------------------------------------------


def run_app(stdscr: "curses.window") -> None:
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    stdscr.nodelay(True)
    stdscr.keypad(True)
    stdscr.timeout(0)
    try:
        curses.set_escdelay(25)
    except (AttributeError, curses.error):
        pass

    has_colors = init_colors()
    renderer = Renderer(has_colors)

    screen = Screen.TITLE
    mode = GameMode.VS_AI
    diffs = list(Difficulty)
    diff_idx = 1  # NORMAL
    menu_idx = 0
    over_idx = 0
    p1_idx = 0
    p2_idx = 1
    stage_idx = 0
    tick = 0
    engine: Optional[GameEngine] = None

    next_frame = time.monotonic()

    while True:
        # Drain all queued key events for snappy responsiveness
        keys: List[int] = []
        while True:
            try:
                k = stdscr.getch()
            except curses.error:
                k = -1
            if k == -1:
                break
            keys.append(k)

        if screen == Screen.TITLE:
            for k in keys:
                ch = chr(k).lower() if 0 <= k < 128 else ""
                if k in (curses.KEY_UP,) or ch == "w":
                    menu_idx = (menu_idx - 1) % 4
                elif k in (curses.KEY_DOWN,) or ch == "s":
                    menu_idx = (menu_idx + 1) % 4
                elif k in (curses.KEY_LEFT,) or ch == "a":
                    if menu_idx == 2:
                        diff_idx = (diff_idx - 1) % len(diffs)
                elif k in (curses.KEY_RIGHT,) or ch == "d":
                    if menu_idx == 2:
                        diff_idx = (diff_idx + 1) % len(diffs)
                elif ch == "q":
                    return
                elif k in (10, 13, curses.KEY_ENTER, ord(" ")):
                    if menu_idx == 0:
                        mode = GameMode.VS_AI
                        screen = Screen.SELECT
                    elif menu_idx == 1:
                        mode = GameMode.VS_PLAYER
                        screen = Screen.SELECT
                    elif menu_idx == 2:
                        diff_idx = (diff_idx + 1) % len(diffs)
                    elif menu_idx == 3:
                        return
            renderer.render_title(stdscr, menu_idx, mode, diffs[diff_idx], tick)

        elif screen == Screen.SELECT:
            for k in keys:
                ch = chr(k).lower() if 0 <= k < 128 else ""
                if k == 27:
                    screen = Screen.TITLE
                    break
                elif ch == "a":
                    p1_idx = (p1_idx - 1) % len(ROSTER)
                elif ch == "d":
                    p1_idx = (p1_idx + 1) % len(ROSTER)
                elif k == curses.KEY_LEFT or ch == "j":
                    p2_idx = (p2_idx - 1) % len(ROSTER)
                elif k == curses.KEY_RIGHT or ch == "k":
                    p2_idx = (p2_idx + 1) % len(ROSTER)
                elif k == curses.KEY_UP or ch == "w":
                    stage_idx = (stage_idx + 1) % len(STAGES)
                elif k == curses.KEY_DOWN or ch == "s":
                    stage_idx = (stage_idx - 1) % len(STAGES)
                elif k in (10, 13, curses.KEY_ENTER, ord(" ")):
                    engine = GameEngine(
                        p1_idx=p1_idx,
                        p2_idx=p2_idx,
                        mode=mode,
                        difficulty=diffs[diff_idx],
                        stage_idx=stage_idx,
                    )
                    screen = Screen.FIGHT
                    break
            renderer.render_select(
                stdscr,
                p1_idx,
                p2_idx,
                stage_idx,
                mode,
                diffs[diff_idx],
                picking_stage=False,
                tick=tick,
            )

        elif screen == Screen.FIGHT:
            assert engine is not None
            action = None
            for k in keys:
                res = route_fight_key(k, engine)
                if res:
                    action = res
                    break
            if action == "quit":
                return
            if action == "menu":
                screen = Screen.TITLE
                continue

            outcome = engine.step(FRAME_DT)
            if outcome == Screen.MATCH_OVER:
                over_idx = 0
                screen = Screen.MATCH_OVER
            renderer.render_fight(stdscr, engine)

        elif screen == Screen.MATCH_OVER:
            assert engine is not None
            for k in keys:
                ch = chr(k).lower() if 0 <= k < 128 else ""
                if k == curses.KEY_UP or ch == "w":
                    over_idx = (over_idx - 1) % 4
                elif k == curses.KEY_DOWN or ch == "s":
                    over_idx = (over_idx + 1) % 4
                elif ch == "q":
                    return
                elif k in (10, 13, curses.KEY_ENTER, ord(" ")):
                    if over_idx == 0:
                        engine.reset_match()
                        screen = Screen.FIGHT
                    elif over_idx == 1:
                        screen = Screen.SELECT
                    elif over_idx == 2:
                        screen = Screen.TITLE
                    elif over_idx == 3:
                        return
                    break
            renderer.render_match_over(stdscr, engine, over_idx, tick)

        tick += 1
        next_frame += FRAME_DT
        sleep_time = next_frame - time.monotonic()
        if sleep_time > 0:
            time.sleep(sleep_time)
        else:
            next_frame = time.monotonic()


def main() -> int:
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    try:
        curses.wrapper(run_app)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
