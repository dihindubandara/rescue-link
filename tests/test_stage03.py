"""Desktop checks for the archived Stage 03 build. No Pico required."""
import importlib.util
import io
import sys
import unittest
from tempfile import TemporaryDirectory
from contextlib import chdir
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


def boot(display_failures=0):
    modules = {name: MagicMock() for name in ("machine", "ssd1306", "urandom")}
    modules["time"] = Clock()
    display = modules["ssd1306"].SSD1306_I2C
    display.side_effect = [OSError("display unavailable")] * display_failures + [MagicMock()]
    with patch.dict(sys.modules, modules):
        for name in ("morse", "messages", "gps_driver", "lora_driver"):
            sys.modules[name] = load(name)
        return load("main")


class Stage03(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.app = boot()
        self.spi = self.app._lora_spi
        self.uart = self.app._gps_uart

    def test_radio_presence(self):
        self.spi.read.side_effect = [b"\x12", b"\x00"]
        self.assertTrue(self.app._check_lora())
        self.assertFalse(self.app._check_lora())

    def test_uart_activity_is_not_a_fix(self):
        self.uart.any.return_value = 0
        self.assertFalse(self.app._check_gps())
        self.uart.any.return_value = 1
        self.uart.read.return_value = b"$GPRMC,000000,V,,,,\r\n"
        self.assertTrue(self.app._check_gps())
        self.assertEqual(self.app.gps.get_live_fix(100), (None, None))

    def test_split_sentence_and_slot(self):
        self.uart.any.return_value = 1
        self.uart.read.side_effect = [b"$GPRMC,000000,A,0730.000,S,",
                                      b"08015.000,W,0,0,010100\r\n"]
        fix = self.app.gps.get_live_fix()
        self.assertEqual(fix, (-7.5, -80.25))
        self.assertTrue(self.app.gps.save_location("Home1", *fix))
        self.assertEqual(self.app.GPSReader(self.uart).get_location("Home1"), fix)

    def test_all_slots_and_overwrite(self):
        self.assertEqual(self.app.SLOT_NAMES, ("Home1", "Home2", "Emergency"))
        for i, name in enumerate(self.app.SLOT_NAMES):
            self.assertTrue(self.app.gps.save_location(name, i, -i))
        self.assertTrue(self.app.gps.save_location("Home2", 3, 4))
        reader = self.app.GPSReader(self.uart)
        self.assertEqual([reader.get_location(k) for k in self.app.SLOT_NAMES],
                         [(0, 0), (3, 4), (2, -2)])
        self.assertFalse(Path("saved_locations.json.tmp").exists())

    def test_invalid_json(self):
        Path("saved_locations.json").write_text("{")
        self.assertEqual(self.app.GPSReader(self.uart).locations, {})

    def test_failed_rename_keeps_new_value_only_in_memory(self):
        gps = self.app.gps
        self.assertTrue(gps.save_location("Home1", 1, 2))
        with patch("os.rename", side_effect=OSError("rename failed")):
            self.assertFalse(gps.save_location("Home1", 3, 4))
        self.assertEqual(gps.get_location("Home1"), (3, 4))
        self.assertEqual(self.app.GPSReader(self.uart).get_location("Home1"), (1, 2))

    def test_wait_polls_receiver(self):
        self.uart.any.return_value = 1
        self.uart.read.return_value = b"$GPRMC,000000,A,0730.000,N,08015.000,E\n"
        with patch.object(self.app, "poll_events", return_value=["select"]):
            self.assertEqual(self.app.wait_for_event(), "select")
        self.assertEqual(self.app.acquire_gps_fix_interactive(), (7.5, 80.25))

    def test_sleep_polls_receiver(self):
        with patch.object(self.app, "poll_events", side_effect=[[], ["back"]]), \
                patch.object(self.app.gps, "poll") as poll:
            self.app.enter_sleep_mode()
            poll.assert_called_once()

    def test_search_handles_sos_then_cancel(self):
        with patch.object(self.app, "wait_for_event", side_effect=[None, "sos", "back"]), \
                patch.object(self.app, "trigger_sos") as sos:
            self.assertIsNone(self.app.acquire_gps_fix_interactive())
            sos.assert_called_once()

    def test_empty_slot(self):
        with patch.object(self.app, "wait_menu_event", side_effect=["select", "back"]), \
                patch.object(self.app, "send_over_radio") as send:
            self.app.menu_send_saved_location()
            send.assert_not_called()

    def test_saved_payload(self):
        self.app.gps.save_location("Home2", -7.5, 80.25)
        with patch.object(self.app, "wait_menu_event", side_effect=["down", "transmit", "back"]), \
                patch.object(self.app, "send_over_radio") as send:
            self.app.menu_send_saved_location()
            send.assert_called_once_with("TYPE:LOC|SLOT:Home2|LAT:-7.50000|LON:80.25000")

    def test_live_payload_and_display(self):
        with patch.object(self.app, "wait_menu_event", side_effect=["select", "back"]), \
                patch.object(self.app, "acquire_gps_fix_interactive", return_value=(7.5, 80.25)), \
                patch.object(self.app, "send_over_radio") as send:
            self.app.menu_location()
            send.assert_called_once_with("TYPE:GPS|LAT:7.50000|LON:80.25000")
        self.app.oled.text.assert_any_call("Sent GPS loc:", 0, 24)
        self.app.oled.text.assert_any_call("7.50000,80.25000", 0, 34)

    def test_save_display(self):
        with patch.object(self.app, "wait_menu_event", side_effect=["select", "back"]), \
                patch.object(self.app, "acquire_gps_fix_interactive", return_value=(7.5, 80.25)):
            self.app.menu_save_location()
        self.app.oled.text.assert_any_call("Saved Home1:", 0, 24)
        self.app.oled.text.assert_any_call("7.5000,80.2500", 0, 34)

    def test_single_line_flash(self):
        self.app.message_flash("Save failed!")
        self.app.oled.text.assert_called_once_with("Save failed!", 0, 28)

    def test_long_coordinate_line_is_not_wrapped(self):
        coords = "-12.50000,-123.75000"
        self.app.message_flash(["Sent GPS loc:", coords])
        self.assertGreater(len(coords), 16)
        self.app.oled.text.assert_any_call(coords, 0, 34)
        self.assertEqual(self.app.oled.text.call_count, 2)

    def test_cached_fix_survives_void_sentence(self):
        self.uart.any.return_value = 1
        self.uart.read.side_effect = [b"$GPRMC,000000,A,0730.000,N,08015.000,E\n",
                                      b"$GPRMC,000001,V,,,,\n"]
        first = self.app.gps.get_live_fix()
        self.assertEqual(first, (7.5, 80.25))
        self.app.gps.poll()
        self.assertEqual(self.app.gps.get_cached_fix(), first)
        self.uart.any.return_value = 0
        self.app.gps.poll()
        self.assertEqual(self.app.gps.get_cached_fix(), first)

    def test_tx_timeout_skips_simulated_ack(self):
        self.spi.read.return_value = b"\x00"
        self.assertFalse(self.app.send_over_radio("test"))
        self.app.urandom.getrandbits.assert_not_called()

    def test_tx_exception(self):
        self.spi.write.side_effect = OSError("SPI unavailable")
        self.assertFalse(self.app.send_over_radio("test"))
        self.app.urandom.getrandbits.assert_not_called()

    def test_tx_done_then_simulated_ack(self):
        self.spi.read.return_value = b"\x08"
        self.app.urandom.getrandbits.side_effect = [216, 217]
        self.assertTrue(self.app.send_over_radio("test"))
        self.assertFalse(self.app.send_over_radio("test"))
        self.spi.write.assert_any_call(b"FROM:NODE1|test")

    def test_predefined(self):
        self.spi.read.return_value = b"\x08"
        self.app.urandom.getrandbits.return_value = 0
        for event in ("select", "transmit"):
            with patch.object(self.app, "wait_menu_event", side_effect=["down", event]):
                self.app.menu_predefined()
        self.assertEqual(self.output.getvalue().splitlines(),
                         ["[TX] FROM:NODE1|TYPE:PRE|ID:MSG02|MSG:Need Water"] * 2)

    def test_sos_after_timeout(self):
        self.spi.read.return_value = b"\x00"
        with patch.object(self.app, "message_flash") as flash:
            self.app.trigger_sos()
            flash.assert_called_once_with("SOS SENT", 1000)
        self.spi.write.assert_any_call(b"FROM:NODE1|TYPE:SOS|MSG:EMERGENCY")

    def test_morse(self):
        m = self.app.morse
        self.assertEqual(m.encode("SOS"), "... --- ...")
        self.assertEqual(len(m.MORSE_TABLE), 36)
        for letter, code in m.MORSE_TABLE.items():
            self.assertEqual(m.decode_symbol(code), letter)
        self.assertEqual(m.decode_symbol("......"), "?")

    def test_display_startup_delay(self):
        self.assertEqual(self.app.time.now, 415)  # 400 ms plus radio reset
        self.assertEqual(self.app.SSD1306_I2C.call_count, 1)

    def test_display_recovers_on_sixth_attempt(self):
        app = boot(5)
        self.assertEqual(app.SSD1306_I2C.call_count, 6)
        self.assertEqual(app.time.now, 415 + 5 * 200)
        app.PWM.return_value.deinit.assert_not_called()

    def test_display_recovers_after_two_alerts(self):
        app = boot(7)
        self.assertEqual(app.SSD1306_I2C.call_count, 8)
        self.assertEqual(app.time.now, 415 + 6 * 200 + 2 * 850)
        self.assertEqual(app._fail_buzzer.freq.call_count, 2)
        app._fail_buzzer.freq.assert_called_with(300)
        app._fail_buzzer.deinit.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
