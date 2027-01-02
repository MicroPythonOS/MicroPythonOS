#!/usr/bin/env python3
"""CPython tests for the pure Sorter level-generation logic.

The Sorter app is MicroPython/LVGL code, but its solver is pure Python. These
tests extract the solver functions from the app source so they can run without
booting MicroPythonOS. They pin the cooperative-yield behavior that keeps the
USB-CDC console responsive while a level is generated (#347).

Usage:
    python3 tests/cpython_sorter_generation.py
"""

import ast
import heapq
import os
import random
import unittest

REPO_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SORTER_PATH = os.path.join(
    REPO_ROOT, "internal_filesystem", "apps", "com.micropythonos.sorter", "sorter.py"
)

KEEP_FUNCTIONS = {
    "_is_solved",
    "_can_move",
    "_apply_move",
    "_top_run",
    "_make_lcg",
    "_shuffle_seeded",
    "_count_blocks",
    "_map_solution",
    "_solve_path",
    "_solve_path_iter",
    "_generate_level",
    "_generate_level_iter",
    "_level_params",
}


def load_solver():
    with open(SORTER_PATH) as handle:
        tree = ast.parse(handle.read())
    body = [
        node
        for node in tree.body
        if (isinstance(node, ast.FunctionDef) and node.name in KEEP_FUNCTIONS)
        or isinstance(node, ast.Assign)
    ]

    class FakeOS:
        @staticmethod
        def listdir(_path):
            return []

    namespace = {"random": random, "os": FakeOS, "heapq": heapq}
    exec(compile(ast.Module(body=body, type_ignores=[]), SORTER_PATH, "exec"), namespace)
    return namespace


class TestSorterGeneration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.solver = load_solver()

    def _rand_for_level(self, level=1):
        seed = 0
        for value in range(20):
            seed = (seed * 31 + value) & 0x7FFFFFFF
        return self.solver["_make_lcg"](seed + level * 10007)

    def test_generate_level_returns_a_solution(self):
        generate = self.solver["_generate_level"]
        params = self.solver["_level_params"]
        for level in (1, 3, 5):
            filled, capacity, extra = params(level)
            tubes, moves = generate(filled, capacity, extra, self._rand_for_level(level))
            self.assertEqual(len(tubes), filled + extra)
            self.assertTrue(moves, "level %s should have a solution" % level)

    def test_solve_path_iter_yields_while_searching(self):
        solve_iter = self.solver["_solve_path_iter"]
        found = []
        ticks = 0
        generator = solve_iter([[0, 1, 0], [1, 0, 1], [], []], 3, 1000,
                               out=found, yield_every=1)
        while True:
            try:
                next(generator)
            except StopIteration:
                break
            ticks += 1
        self.assertTrue(ticks > 0, "solver never yielded to the event loop")
        self.assertTrue(found and found[0], "solver did not record a path")

    def test_generate_level_iter_reports_progress_and_result(self):
        generate_iter = self.solver["_generate_level_iter"]
        params = self.solver["_level_params"]
        filled, capacity, extra = params(1)
        out = []
        attempts = []
        generator = generate_iter(filled, capacity, extra, self._rand_for_level(1), out=out)
        while True:
            try:
                tick = next(generator)
            except StopIteration:
                break
            if tick is not None:
                attempts.append(tick)
        self.assertEqual(attempts, [1])
        self.assertTrue(out and out[0][1], "generator did not record a solution")

    def test_sync_wrapper_still_matches_generator(self):
        generate = self.solver["_generate_level"]
        generate_iter = self.solver["_generate_level_iter"]
        params = self.solver["_level_params"]
        filled, capacity, extra = params(1)
        rand = self._rand_for_level(1)
        tubes, moves = generate(filled, capacity, extra, rand)
        out = []
        generator = generate_iter(filled, capacity, extra, self._rand_for_level(1), out=out)
        for _ in generator:
            pass
        self.assertEqual((tubes, moves), out[0])

    def test_generated_solution_solves_the_level(self):
        generate = self.solver["_generate_level"]
        params = self.solver["_level_params"]
        can_move = self.solver["_can_move"]
        apply_move = self.solver["_apply_move"]
        is_solved = self.solver["_is_solved"]
        for level in (1, 5, 11, 17, 20):
            filled, capacity, extra = params(level)
            tubes, moves = generate(filled, capacity, extra, self._rand_for_level(level))
            self.assertTrue(moves, "level %s should have a solution" % level)
            state = [list(t) for t in tubes]
            for src, tgt in moves:
                self.assertTrue(can_move(state[src], state[tgt], capacity))
                apply_move(state[src], state[tgt], capacity)
            self.assertTrue(is_solved(state), "solution should solve level %s" % level)

    def test_difficulty_ramps_gradually_to_level_20(self):
        params = self.solver["_level_params"]
        max_filled = self.solver["_MAX_FILLED"]
        max_capacity = self.solver["_MAX_CAPACITY"]
        previous = params(1)
        self.assertEqual(previous, (2, 3, 2))
        for level in range(2, 21):
            filled, capacity, extra = params(level)
            self.assertGreaterEqual(filled, previous[0])
            self.assertGreaterEqual(capacity, previous[1])
            self.assertEqual(extra, 2)
            self.assertLessEqual(filled, max_filled)
            self.assertLessEqual(capacity, max_capacity)
            self.assertLessEqual(filled + extra, 8)
            filled_jump = filled - previous[0]
            capacity_jump = capacity - previous[1]
            self.assertLessEqual(filled_jump, 1)
            self.assertLessEqual(capacity_jump, 1)
            self.assertLessEqual(filled_jump + capacity_jump, 1)
            previous = (filled, capacity, extra)
        self.assertEqual(params(20), (5, 4, 2))
        self.assertEqual(params(26), (6, 5, 2))


if __name__ == "__main__":
    unittest.main()
