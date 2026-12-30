"""Desktop checks for the archived Stage 01 build. No Pico required."""
import importlib.util
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

FIRMWARE = Path(__file__).resolve().parents[1] / "firmware"


def load(name):
    spec = importlib.util.spec_from_file_location(name, FIRMWARE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Clock:
    now = 0

    def ticks_ms(self):
        return self.now

    def sleep_ms(self, ms):
        self.now += ms

    @staticmethod
    def ticks_add(a, b):
        return a + b

    @staticmethod
    def ticks_diff(a, b):
        return a - b


class Stage01(unittest.TestCase):
    def setUp(self):
        modules = {name: MagicMock() for name in ("machine", "ssd1306", "urandom")}
        modules["time"] = Clock()
        with patch.dict(sys.modules, modules):
            sys.modules["morse"] = load("morse")
            sys.modules["messages"] = load("messages")
            self.app = load("main")
        self.output = io.StringIO()
        self.enterContext(redirect_stdout(self.output))

    def test_morse(self):
        m = self.app.morse
        self.assertEqual(m.encode("SOS"), "... --- ...")
        self.assertEqual(len(m.MORSE_TABLE), 36)
        for letter, code in m.MORSE_TABLE.items():
            self.assertEqual(m.decode_symbol(code), letter)
        self.assertEqual(m.decode_symbol("......"), "?")

    def test_home(self):
        gps = self.app.gps
        self.assertFalse(gps.has_home())
        self.app.urandom.getrandbits.side_effect = [0, 65535]
        fix = gps.get_live_fix()
        self.assertEqual(fix, (6.9171, 79.8712))
        gps.save_home(*fix)
        self.assertEqual(gps.get_home(), fix)
        self.assertFalse(self.app.MockGPS().has_home())

    def test_predefined(self):
        self.app.urandom.getrandbits.return_value = 0
        for action in ("select", "transmit"):
            with patch.object(self.app, "wait_menu_event", side_effect=["down", action]):
                self.app.menu_predefined()
        self.assertEqual(self.output.getvalue().splitlines(),
                         ["[TX] TYPE:PRE|ID:MSG02|MSG:Need Water"] * 2)

    def test_delivery_boundary(self):
        self.app.urandom.getrandbits.side_effect = [216, 217]
        self.assertTrue(self.app.send_over_radio("test"))
        self.assertFalse(self.app.send_over_radio("test"))

    def test_sos_screen_is_unconditional(self):
        for value in (216, 217):
            self.app.urandom.getrandbits.return_value = value
            with patch.object(self.app, "message_flash") as flash:
                self.app.trigger_sos()
                flash.assert_called_once_with("SOS SENT", 1000)
        self.assertEqual(self.output.getvalue().splitlines(),
                         ["[TX] TYPE:SOS|MSG:EMERGENCY"] * 2)


if __name__ == "__main__":
    unittest.main()
