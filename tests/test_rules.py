import unittest

from duxing_pcb import rules


class CatalogTests(unittest.TestCase):
    def test_catalog_loads_and_validates(self):
        data = rules.load_catalog()
        self.assertGreaterEqual(len(data), 30)
        self.assertTrue(all(r["id"] for r in data))

    def test_duplicate_id_is_rejected(self):
        bad = [{"id": "X", "area": "a", "title": "t", "check": "code", "status": "todo", "source": "s"},
               {"id": "X", "area": "a", "title": "t", "check": "code", "status": "todo", "source": "s"}]
        with self.assertRaises(rules.RuleError):
            rules.validate(bad)

    def test_done_but_not_code_is_rejected(self):
        bad = [{"id": "Y", "area": "a", "title": "t", "check": "human", "status": "done", "source": "s"}]
        with self.assertRaises(rules.RuleError):
            rules.validate(bad)

    def test_enforceable_only_returns_done(self):
        self.assertTrue(all(r["status"] == "done" for r in rules.enforceable()))
        self.assertTrue(all(r["status"] != "done" for r in rules.not_enforced()))


class NetNameTests(unittest.TestCase):
    def test_power_rails_pass(self):
        for n in ["+5V", "+3V3", "GND", "VBUS", "VBAT"]:
            self.assertTrue(rules.check_net_name(n)["ok"], n)

    def test_lowercase_signal_fails(self):
        self.assertFalse(rules.check_net_name("uart_tx")["ok"])

    def test_upper_snake_passes(self):
        self.assertTrue(rules.check_net_name("UART_TX")["ok"])
        self.assertTrue(rules.check_net_name("RESET_N")["ok"])


class RefdesTests(unittest.TestCase):
    def test_mcu_band(self):
        self.assertTrue(rules.check_refdes("U101")["ok"])

    def test_unknown_band_fails(self):
        self.assertFalse(rules.check_refdes("Q999")["ok"])

    def test_bad_format_fails(self):
        self.assertFalse(rules.check_refdes("u10")["ok"])


if __name__ == "__main__":
    unittest.main()
