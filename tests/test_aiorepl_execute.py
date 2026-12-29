"""test_aiorepl_execute.py - Unit tests for how the asyncio REPL runs pasted code.

Code with a top-level await has to run inside an async function, which makes its
definitions local. "await " in a nested async def, a comment or a string doesn't
need that, and the definitions have to stay global -- issue #473.
"""

import sys
import unittest

sys.path.insert(0, "../internal_filesystem/lib")

import asyncio


class _IdleReader:
    async def read_char(self):
        while True:
            await asyncio.sleep_ms(10)


async def _answer():
    await asyncio.sleep_ms(1)
    return 42


class TestExecute(unittest.TestCase):

    def _execute(self, code, g=None):
        import aiorepl

        g = {"answer": _answer} if g is None else g
        return asyncio.run(aiorepl.execute(code, g, _IdleReader())), g

    def test_nested_async_def_stays_global(self):
        _, g = self._execute(
            "import asyncio\nasync def _run():\n    await asyncio.sleep_ms(1)\n    return 7\n"
        )
        self.assertTrue("_run" in g)
        self.assertEqual(asyncio.run(g["_run"]()), 7)

    def test_await_in_comment_stays_global(self):
        _, g = self._execute("# we await the result\nx = 1\ny = 2\n")
        self.assertEqual((g.get("x"), g.get("y")), (1, 2))

    def test_await_in_string_stays_global(self):
        _, g = self._execute("a = 'await me'\nb = 2\n")
        self.assertEqual((g.get("a"), g.get("b")), ("await me", 2))

    def test_top_level_await_returns_value(self):
        result, _ = self._execute("await answer()")
        self.assertEqual(result, 42)

    def test_top_level_await_assignment_is_global(self):
        _, g = self._execute("x = await answer()")
        self.assertEqual(g.get("x"), 42)


if __name__ == "__main__":
    unittest.main()
