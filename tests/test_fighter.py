#!/usr/bin/env python3
"""Automated unit & rendering tests for Termux Fighter."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fighter as fg  # noqa: E402


class MockCursesWindow:
    """Minimal curses window mock capturing drawn text and checking bounds."""

    def __init__(self, height: int, width: int) -> None:
        self.height = height
        self.width = width
        self.grid = [[" " for _ in range(width)] for _ in range(height)]
        self.refreshed = False

    def getmaxyx(self):
        return (self.height, self.width)

    def erase(self) -> None:
        self.grid = [[" " for _ in range(self.width)] for _ in range(self.height)]

    def addstr(self, y: int, x: int, text: str, attr: int = 0) -> None:
        if y < 0 or y >= self.height or x < 0 or x >= self.width:
            raise fg.curses.error(f"Out of bounds write at ({y}, {x})")
        for i, ch in enumerate(text):
            cx = x + i
            if cx >= self.width:
                raise fg.curses.error(f"Line overflow at ({y}, {cx})")
            if y == self.height - 1 and cx == self.width - 1:
                raise fg.curses.error("Bottom-right corner write")
            self.grid[y][cx] = ch

    def refresh(self) -> None:
        self.refreshed = True

    def row_text(self, y: int) -> str:
        return "".join(self.grid[y])

    def full_text(self) -> str:
        return "\n".join(self.row_text(y) for y in range(self.height))


def advance_past_intro(engine: fg.GameEngine) -> None:
    for _ in range(120):
        if engine.round_phase == fg.RoundPhase.FIGHTING:
            return
        engine.step(fg.FRAME_DT)
    raise AssertionError("Engine did not exit INTRO phase")


class TestSprites(unittest.TestCase):
    def test_all_roster_and_states_render_consistent_width(self) -> None:
        for spec in fg.ROSTER:
            for facing in (1, -1):
                for state in fg.State:
                    f = fg.Fighter(idx=0, spec=spec, x=30.0, facing=facing, state=state)
                    f.state_time = 0.09
                    lines, pivot = fg.build_sprite(f, tick=4)
                    self.assertEqual(len(lines), fg.SPRITE_HEIGHT)
                    widths = {len(ln) for ln in lines}
                    self.assertEqual(len(widths), 1, f"{spec.name}/{state} inconsistent widths")
                    w = next(iter(widths))
                    self.assertTrue(0 <= pivot < w, f"Invalid pivot {pivot} for width {w}")

    def test_mirror_line_swaps_directional_glyphs(self) -> None:
        self.assertEqual(fg.mirror_line("/|\\(o)[<]>"), "<[>](o)/|\\")
        self.assertEqual(fg.mirror_line("))==>"), "<==((")


class TestCombatMechanics(unittest.TestCase):
    def test_movement_and_wall_clamping(self) -> None:
        engine = fg.GameEngine()
        advance_past_intro(engine)
        p1 = engine.fighters[0]
        start_x = p1.x
        for _ in range(10):
            p1.inp.left_timer = fg.DIR_HOLD_DURATION
            engine.step(fg.FRAME_DT)
        self.assertLess(p1.x, start_x)
        # Slam into left wall
        for _ in range(60):
            p1.inp.left_timer = fg.DIR_HOLD_DURATION
            engine.step(fg.FRAME_DT)
        self.assertGreaterEqual(p1.x, fg.FIGHTER_HALF_WIDTH + 0.99)

    def test_jump_and_gravity_landing(self) -> None:
        engine = fg.GameEngine(mode=fg.GameMode.VS_PLAYER)
        advance_past_intro(engine)
        p1 = engine.fighters[0]
        p1.inp.jump_pressed = True
        engine.step(fg.FRAME_DT)
        self.assertTrue(p1.airborne)
        peak_y = p1.y
        for _ in range(45):
            engine.step(fg.FRAME_DT)
            peak_y = max(peak_y, p1.y)
        self.assertGreater(peak_y, 2.5)
        self.assertFalse(p1.airborne)
        self.assertEqual(p1.y, fg.FLOOR_Y)

    def test_melee_punch_hits_and_builds_meter(self) -> None:
        engine = fg.GameEngine(mode=fg.GameMode.VS_PLAYER)
        advance_past_intro(engine)
        p1, p2 = engine.fighters[0], engine.fighters[1]
        p1.x = 28.0
        p2.x = 34.0
        hp_before = p2.hp
        meter_before = p1.meter

        p1.inp.punch_pressed = True
        for _ in range(15):
            engine.step(fg.FRAME_DT)

        self.assertLess(p2.hp, hp_before)
        self.assertGreater(p1.meter, meter_before)
        self.assertGreater(p1.combo_count, 0)

    def test_block_reduces_damage(self) -> None:
        e_unblock = fg.GameEngine(mode=fg.GameMode.VS_PLAYER)
        advance_past_intro(e_unblock)
        e_unblock.fighters[0].x = 28.0
        e_unblock.fighters[1].x = 34.5
        e_unblock.fighters[0].inp.kick_pressed = True
        for _ in range(20):
            e_unblock.step(fg.FRAME_DT)
        dmg_unblocked = e_unblock.fighters[1].spec.max_hp - e_unblock.fighters[1].hp

        e_block = fg.GameEngine(mode=fg.GameMode.VS_PLAYER)
        advance_past_intro(e_block)
        e_block.fighters[0].x = 28.0
        e_block.fighters[1].x = 34.5
        e_block.fighters[0].inp.kick_pressed = True
        for _ in range(20):
            e_block.fighters[1].inp.block_timer = fg.BLOCK_HOLD_DURATION
            e_block.step(fg.FRAME_DT)
        dmg_blocked = e_block.fighters[1].spec.max_hp - e_block.fighters[1].hp

        self.assertGreater(dmg_unblocked, 5.0)
        self.assertGreater(dmg_blocked, 0.0)
        self.assertLess(dmg_blocked, dmg_unblocked * 0.5)

    def test_special_spawns_projectile_and_clash(self) -> None:
        engine = fg.GameEngine(mode=fg.GameMode.VS_PLAYER)
        advance_past_intro(engine)
        p1, p2 = engine.fighters[0], engine.fighters[1]
        p1.x = 12.0
        p2.x = 50.0
        p1.meter = 100.0
        p2.meter = 100.0
        p1.inp.special_pressed = True
        p2.inp.special_pressed = True

        saw_proj = False
        saw_clash = False
        for _ in range(45):
            engine.step(fg.FRAME_DT)
            if len(engine.projectiles) >= 2:
                saw_proj = True
            if any(fl.text == "CLASH!" for fl in engine.floats):
                saw_clash = True

        self.assertTrue(saw_proj)
        self.assertTrue(saw_clash)
        self.assertGreaterEqual(p1.meter, 50.0)
        self.assertLess(p1.meter, 56.0)

    def test_ko_and_best_of_three_match_completion(self) -> None:
        engine = fg.GameEngine(mode=fg.GameMode.VS_PLAYER)
        advance_past_intro(engine)
        p1, p2 = engine.fighters[0], engine.fighters[1]

        # Win round 1
        p2.hp = 1.0
        p1.x = 28.0
        p2.x = 34.0
        p1.inp.punch_pressed = True
        for _ in range(120):
            engine.step(fg.FRAME_DT)
            if engine.round_num == 2:
                break
        self.assertEqual(p1.rounds_won, 1)
        self.assertEqual(engine.round_num, 2)

        # Win round 2 -> Match over
        advance_past_intro(engine)
        p2.hp = 1.0
        p1.x = 28.0
        p2.x = 34.0
        p1.inp.punch_pressed = True
        outcome = None
        for _ in range(150):
            res = engine.step(fg.FRAME_DT)
            if res is not None:
                outcome = res
                break
        self.assertEqual(outcome, fg.Screen.MATCH_OVER)
        self.assertEqual(engine.match_winner, 0)

        # Reset match restores clean state
        engine.reset_match()
        self.assertEqual(engine.round_num, 1)
        self.assertIsNone(engine.match_winner)
        self.assertEqual(p1.rounds_won, 0)
        self.assertEqual(p2.rounds_won, 0)

    def test_ai_vs_ai_completes_without_error(self) -> None:
        for diff in fg.Difficulty:
            engine = fg.GameEngine(p1_idx=0, p2_idx=2, mode=fg.GameMode.VS_AI, difficulty=diff)
            p1_ai = fg.AIController(diff)
            outcome = None
            for _ in range(30 * 180):  # up to 3 simulated minutes
                if engine.round_phase == fg.RoundPhase.FIGHTING:
                    p1_ai.update(engine.fighters[0], engine.fighters[1], engine.projectiles, fg.FRAME_DT)
                res = engine.step(fg.FRAME_DT)
                if res == fg.Screen.MATCH_OVER:
                    outcome = res
                    break
            self.assertEqual(outcome, fg.Screen.MATCH_OVER, f"AI match did not finish on {diff}")


class TestRenderingAndInput(unittest.TestCase):
    def test_render_all_screens_and_sizes(self) -> None:
        renderer = fg.Renderer(has_colors=False)
        engine = fg.GameEngine()
        advance_past_intro(engine)
        engine.fighters[0].combo_count = 3
        engine.fighters[0].meter = 80.0
        engine.spawn_sparks(30.0, 3.0, 6)
        engine.add_float(30.0, 5.0, "3 HIT!")

        # Too small screen shows graceful warning
        tiny = MockCursesWindow(12, 40)
        renderer.render_title(tiny, 0, fg.GameMode.VS_AI, fg.Difficulty.NORMAL, 0)
        self.assertIn("too small", tiny.full_text().lower())

        for h, w in ((19, 64), (24, 80), (36, 120)):
            win = MockCursesWindow(h, w)
            renderer.render_title(win, 0, fg.GameMode.VS_AI, fg.Difficulty.NORMAL, 4)
            self.assertIn("TERMUX" if "TERMUX" in win.full_text() else "FIGHTER", win.full_text().replace(" ", ""))

            for stage_i in range(len(fg.STAGES)):
                engine.stage_idx = stage_i
                renderer.render_select(
                    win, 0, 1, stage_i, fg.GameMode.VS_AI, fg.Difficulty.HARD, False, 4
                )
                self.assertIn("KAI", win.full_text())
                self.assertIn(fg.STAGES[stage_i], win.full_text())

                renderer.render_fight(win, engine)
                self.assertIn("KAI", win.full_text())
                self.assertIn("SORA", win.full_text())
                self.assertIn("SP*", win.full_text())

            engine.match_winner = 0
            renderer.render_match_over(win, engine, 0, 4)
            self.assertIn("CHAMPION", win.full_text())
            self.assertIn("REMATCH", win.full_text())

    def test_route_fight_key_modes(self) -> None:
        e1 = fg.GameEngine(mode=fg.GameMode.VS_AI)
        fg.route_fight_key(ord("j"), e1)
        self.assertTrue(e1.fighters[0].inp.punch_pressed)
        fg.route_fight_key(fg.curses.KEY_RIGHT, e1)
        self.assertTrue(e1.fighters[0].inp.right)

        e2 = fg.GameEngine(mode=fg.GameMode.VS_PLAYER)
        fg.route_fight_key(ord("f"), e2)
        fg.route_fight_key(ord("j"), e2)
        self.assertTrue(e2.fighters[0].inp.punch_pressed)
        self.assertTrue(e2.fighters[1].inp.punch_pressed)

        fg.route_fight_key(ord("p"), e2)
        self.assertTrue(e2.paused)
        self.assertEqual(fg.route_fight_key(ord("q"), e2), "quit")


if __name__ == "__main__":
    unittest.main(verbosity=2)
