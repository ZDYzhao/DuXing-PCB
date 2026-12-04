import subprocess
import unittest

from duxing_pcb.check import check_doctor


def runner_missing(cmd):
    raise FileNotFoundError("no such binary")


def runner_bad_json(cmd):
    return subprocess.CompletedProcess(cmd, 0, "not json", "")


def runner_disconnected(cmd):
    body = '{"ok":true,"value":{"connected":false,"versionMatch":true,"bridgeVersion":"x"}}'
    return subprocess.CompletedProcess(cmd, 0, body, "")


class CheckTests(unittest.TestCase):
    def test_missing_cli_fails_with_fix(self):
        ok, detail = check_doctor(runner=runner_missing)
        self.assertFalse(ok)
        self.assertIn("fix:", detail)

    def test_unparsable_output_fails(self):
        ok, detail = check_doctor(runner=runner_bad_json)
        self.assertFalse(ok)
        self.assertIn("fix:", detail)

    def test_disconnected_bridge_fails(self):
        ok, detail = check_doctor(runner=runner_disconnected)
        self.assertFalse(ok)
        self.assertIn("activate", detail)


if __name__ == "__main__":
    unittest.main()
