"""Run from the checkout with python3 examples/shipped/test_shipped.py."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class DidItShip(unittest.TestCase):
    def test_public_refresh_is_explicit(self):
        run = subprocess.run(
            ["sh", "demo.sh", "shipped", "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=150,
        )
        self.assertEqual(run.returncode, 0, run.stderr[-1000:])
        self.assertIn("--refresh", run.stdout)
        self.assertIn("--qwen", run.stdout)
        self.assertIn("GitHub", run.stdout)

    def test_default_replays_recorded_reads_and_changes_verdict(self):
        run = subprocess.run(
            ["sh", "demo.sh"], cwd=ROOT, capture_output=True, text=True, timeout=150
        )
        self.assertEqual(run.returncode, 0, run.stderr[-1000:])
        self.assertIn("Recorded sources", run.stdout)
        self.assertIn("pypi_latest(uv) -> 0.14.0", run.stdout)
        self.assertIn("pull_request(astral-sh/uv, 24005) -> dbf288d", run.stdout)
        self.assertIn("tag_commit(astral-sh/uv, 0.14.0) -> 5fa93ac", run.stdout)
        self.assertIn("Codex → Qwen3-1.7B", run.stdout)
        self.assertIn('tag_commit(tag="24198")', run.stdout)
        self.assertIn("wrong verdict", run.stdout)
        self.assertIn("version only: web__pypi_latest", run.stdout)
        self.assertIn("Qwen chose compare_merged_pr_to_latest_pypi_release", run.stdout)
        self.assertIn("#24005: YES (uv 0.14.0, 17 ahead, 0 behind)", run.stdout)
        self.assertIn("Registered: compare_merged_pr_to_latest_pypi_release", run.stdout)
        self.assertIn("#24198: NO (uv 0.14.0, 0 ahead, 98 behind)", run.stdout)
        self.assertIn("1 saved call, 4 source reads", run.stdout)
        self.assertIn("785927d...5fa93ac", run.stdout)


if __name__ == "__main__":
    unittest.main()
