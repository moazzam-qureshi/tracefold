"""Exercise the complete product path, not just the saved function."""

import json
import subprocess
import unittest
from pathlib import Path


class TestWalkthrough(unittest.TestCase):
    def test_from_observations(self):
        root = Path(__file__).resolve().parents[2]
        run = subprocess.run(
            ["sh", "demo.sh", "--json"], capture_output=True, text=True, cwd=root, timeout=150
        )
        self.assertEqual(run.returncode, 0, run.stderr[-1000:])
        self.assertIn('"pairs"', run.stdout)
        result = json.loads(run.stdout)
        self.assertEqual(len(result["pairs"]), 2)
        self.assertNotEqual(
            result["pairs"][0]["direct"]["answer"], result["pairs"][1]["direct"]["answer"]
        )
        for pair in result["pairs"]:
            a, b = pair["direct"], pair["saved"]
            self.assertEqual(a["prompt"], b["prompt"])
            self.assertEqual(a["answer"], b["answer"])
            self.assertEqual(a["reads"], b["reads"])
            self.assertEqual(len(a["reads"]), 4)
            self.assertEqual(len(a["turns"]), 5)
            self.assertEqual(len(b["turns"]), 2)
            self.assertEqual(b["turns"][0]["name"], result["tool"]["name"])
        self.assertEqual(len(result["narrow"]["reads"]), 1)


if __name__ == "__main__":
    unittest.main()
