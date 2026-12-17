import json
import subprocess
import unittest
from pathlib import Path

import app


ROOT = Path(__file__).resolve().parents[1]


class AppTests(unittest.TestCase):
    def test_normalize_messages(self) -> None:
        messages = app.normalize_messages([
            {"role": "user", "content": "Привет"},
            {"role": "assistant", "content": "Здравствуйте"},
        ])
        self.assertEqual(messages[0]["role"], "user")

    def test_rejects_invalid_role(self) -> None:
        with self.assertRaises(ValueError):
            app.normalize_messages([{"role": "tool", "content": "hello"}])

    def test_dangassist_system_prompt(self) -> None:
        prompt = app.build_system_prompt({
            "category": "marketplace",
            "guidance": "Учитывай товары и заказы.",
        })
        self.assertIn("DANGASSIST", prompt)
        self.assertIn("маркетплейса DANG", prompt)
        self.assertIn("умный поиск", prompt)
        self.assertIn("команды разработки DANG", prompt)
        self.assertIn("полный рабочий код", prompt)
        self.assertIn("не критикуй конкурентов", prompt)

    def test_cpp_engine_classification(self) -> None:
        executable = ROOT / "bin" / "marketplace_engine.exe"
        if not executable.exists():
            self.skipTest("C++ engine is not built")
        result = subprocess.run(
            [str(executable)],
            input="Напиши Python API",
            text=True,
            capture_output=True,
            check=True,
            encoding="utf-8",
        )
        data = json.loads(result.stdout)
        self.assertEqual(data["category"], "development")
        self.assertGreaterEqual(data["confidence"], 80)


if __name__ == "__main__":
    unittest.main()
