import ast
from pathlib import Path
import unittest


LIB = Path(__file__).resolve().parents[1] / "internal_filesystem" / "lib"
DRIVER = LIB / "drivers" / "power" / "AXP2101.py"
INTERFACE = LIB / "drivers" / "power" / "I2CInterface.py"


def driver_names():
    names = set()
    for path in (INTERFACE, DRIVER):
        tree = ast.parse(path.read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        for node in cls.body:
            if isinstance(node, ast.FunctionDef):
                names.add(node.name)
            elif isinstance(node, ast.Assign):
                names.update(target.id for target in node.targets)
        for node in ast.walk(cls):
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
                names.add(node.attr)
    return names


def used_names(path, owners):
    names = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Attribute):
            owner = node.value
            if isinstance(owner, ast.Call):
                owner = owner.func
            owner = getattr(owner, "attr", getattr(owner, "id", None))
            if owner in owners:
                names.add(node.attr)
    return names


class AXP2101DriverTests(unittest.TestCase):
    def test_has_everything_the_boards_use(self):
        boards = [
            path for path in sorted((LIB / "mpos").rglob("*.py"))
            if "drivers.power.AXP2101" in path.read_text()
        ]
        self.assertGreaterEqual(len(boards), 2)
        for path in boards:
            with self.subTest(board=path.name):
                used = used_names(path, {"pmu", "AXP2101"})
                self.assertTrue(used)
                self.assertEqual(sorted(used - driver_names()), [])

    def test_has_everything_it_uses_itself(self):
        used = used_names(DRIVER, {"self", "super"}) - {"__class__", "__init__"}
        self.assertEqual(sorted(used - driver_names()), [])


if __name__ == "__main__":
    unittest.main()
