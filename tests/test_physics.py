import unittest

from duxing_pcb import physics


class CurrentTests(unittest.TestCase):
    def test_ipc2221_100mil_external(self):
        amps = physics.trace_current(100, 1.0, 10.0)
        self.assertGreater(amps, 4.0)
        self.assertLess(amps, 5.5)

    def test_internal_is_half_of_external(self):
        ext = physics.trace_current(50, 1.0, 10.0, internal=False)
        inn = physics.trace_current(50, 1.0, 10.0, internal=True)
        self.assertAlmostEqual(inn / ext, 0.5, places=6)

    def test_delta_t_is_inverse_of_current(self):
        amps = physics.trace_current(40, 1.0, 20.0)
        dt = physics.trace_delta_t(amps, 40, 1.0)
        self.assertAlmostEqual(dt, 20.0, places=3)

    def test_double_width_allows_more_current(self):
        self.assertGreater(physics.trace_current(80, 1.0, 10.0),
                           physics.trace_current(40, 1.0, 10.0))


class ThermalTests(unittest.TestCase):
    def test_junction_temp_linear(self):
        self.assertAlmostEqual(physics.junction_temp(1.0, 50, 25), 75.0)

    def test_junction_temp_rejects_bad_theta(self):
        with self.assertRaises(physics.PhysicsError):
            physics.junction_temp(1.0, 0, 25)


class IrDropTests(unittest.TestCase):
    def test_ir_drop_grows_with_length(self):
        a = physics.ir_drop(2, 10, 20)
        b = physics.ir_drop(2, 20, 20)
        self.assertAlmostEqual(b / a, 2.0, places=6)

    def test_width_for_current_matches_kicad_tools_golden(self):
        # kicad-tools (MIT) golden values: 15 A / 2 oz / 10 C
        self.assertAlmostEqual(physics.width_for_current(15, 2, 10, internal=False), 6.29, places=1)
        self.assertAlmostEqual(physics.width_for_current(15, 2, 10, internal=True), 16.37, places=1)

    def test_margin_shape(self):
        m = physics.check_margin(90, 100, "tj")
        self.assertTrue(m["ok"])
        m2 = physics.check_margin(120, 100, "tj")
        self.assertFalse(m2["ok"])


if __name__ == "__main__":
    unittest.main()
