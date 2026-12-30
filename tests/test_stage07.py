"""Desktop checks for the archived Stage 07 build. No Pico required."""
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
        for name in ("survey", "morse", "messages", "gps_driver", "lora_driver"):
            sys.modules[name] = load(name)
        return load("main")


class Stage07(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.app = boot()
        self.spi = self.app._lora_spi
        self.uart = self.app._gps_uart
        self.uart.any.return_value = 0

    def test_radio_presence(self):
        with patch.object(self.app.lora, "_read", return_value=0x12):
            self.assertTrue(self.app._check_lora())
        self.assertTrue(self.app._lora_ready)
        with patch.object(self.app.lora, "_read", return_value=0):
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
        self.assertEqual(self.app.acquire_gps_fix_interactive(), (7.5, 80.25, None))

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
        with patch.object(self.app, "wait_for_event", side_effect=["select", "back"]), \
                patch.object(self.app, "acquire_gps_fix_interactive", return_value=(7.5, 80.25, None)), \
                patch.object(self.app, "send_over_radio") as send:
            self.app.menu_location()
            send.assert_called_once_with("TYPE:GPS|LAT:7.50000|LON:80.25000")
        self.app.oled.text.assert_any_call("Sent GPS loc:", 0, 24)
        self.app.oled.text.assert_any_call("7.50000,80.25000", 0, 34)

    def test_save_display(self):
        with patch.object(self.app, "wait_menu_event", side_effect=["select", "back"]), \
                patch.object(self.app, "acquire_gps_fix_interactive", return_value=(7.5, 80.25, None)):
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

    def test_void_sentence_invalidates_fix(self):
        self.uart.any.return_value = 1
        self.uart.read.side_effect = [b"$GPRMC,000000,A,0730.000,N,08015.000,E\n",
                                      b"$GPRMC,000001,V,,,,\n"]
        first = self.app.gps.get_live_fix()
        self.assertEqual(first, (7.5, 80.25))
        self.app.gps.poll()
        self.assertEqual(self.app.gps.get_cached_fix(), (None, None))
        self.uart.any.return_value = 0
        self.app.gps.poll()
        self.assertEqual(self.app.gps.get_cached_fix(), (None, None))

    def test_receive_flags(self):
        radio = self.app.lora
        radio.rx.value.return_value = 1
        with patch.object(radio, "_get_irq_flags", side_effect=[0x60, 0x08, 0x40]), \
                patch.object(radio, "_read_payload", return_value=b"ok") as read:
            self.assertIsNone(radio.poll_receive())
            self.assertIsNone(radio.poll_receive())
            self.assertEqual(radio.poll_receive(), b"ok")
            read.assert_called_once()

    def test_driver_tx_timeout_and_success(self):
        radio = self.app.lora
        with patch.object(radio, "_read", return_value=0) as read:
            self.assertFalse(radio.send("x", timeout_ms=10))
            read.side_effect = [0, 8]
            self.assertTrue(radio.send("x", timeout_ms=10))

    def test_tx_failure_restores_receive(self):
        self.app._lora_ready = True
        with patch.object(self.app.lora, "send", side_effect=[False, OSError()]), \
                patch.object(self.app.lora, "recv") as listen, \
                patch.object(self.app, "wait_for_ack") as wait:
            for _ in range(2):
                self.assertFalse(self.app.send_over_radio("test"))
            self.assertEqual(listen.call_count, 2)
            wait.assert_not_called()

    def link(self, drop_reply=False):
        a, b = self.app, boot()
        b.NODE_ID = "NODE2"
        replies = []
        for node in (a, b):
            node._lora_ready = True
            node.poll_events = lambda: []
            node.lora = MagicMock()

        def deliver(text):
            b.handle_incoming_packet(text.encode())
            return True

        def reply(text):
            if not drop_reply:
                replies.append(text.encode())
            return True

        a.lora.send.side_effect = deliver
        b.lora.send.side_effect = reply
        a.lora.poll_receive.side_effect = lambda: replies.pop(0) if replies else None
        return b

    def test_two_node_exchange(self):
        peer = self.link()
        self.assertTrue(self.app.send_over_radio("TYPE:TXT|MSG:OK"))
        peer.lora.send.assert_called_once_with("ACK:1|FROM:NODE2")
        self.assertEqual(peer._message_history[0]["from"], "NODE1")
        self.assertEqual(self.app._message_history, [])
        self.assertEqual(self.app._ack_seen, set())

    def test_preset_identifier(self):
        peer = self.link()
        ok = self.app.send_over_radio("TYPE:PRE|ID:MSG02|MSG:Need Water")
        self.assertEqual(ok, True)
        peer.lora.send.assert_called_once_with("ACK:1|FROM:NODE2")

    def test_lost_reply(self):
        peer = self.link(drop_reply=True)
        self.assertFalse(self.app.send_over_radio("TYPE:TXT|MSG:OK"))
        self.assertEqual(len(peer._message_history), 1)
        self.assertGreaterEqual(self.app.time.now, 6000)

    def test_unmatched_ack_and_wrap(self):
        a = self.app
        a.handle_incoming_packet(b"ACK:invalid|FROM:NODE2")
        self.assertEqual(a._ack_seen, set())
        a.handle_incoming_packet(b"ACK:0|FROM:NODE2")
        a._msg_seq = 9999
        self.assertIn(a.next_msg_id(), a._ack_seen)

    def test_history_eviction_and_pending_queue(self):
        a = self.app
        for n in range(11):
            a.handle_incoming_packet(f"FROM:NODE2|TYPE:TXT|MSG:{n}".encode())
        self.assertEqual(len(a._message_history), 10)
        self.assertEqual(len(a._pending_incoming), 11)
        self.assertTrue(a._message_history[0]["text"].endswith("MSG:1"))

    def test_sos_timeout_feedback(self):
        with patch.object(self.app, "message_flash") as flash, \
                patch.object(self.app, "beep_error") as error:
            self.app.trigger_sos()
            flash.assert_called_once_with(["No ACK Received", "Not Confirmed"], 1500)
            self.assertEqual(error.call_count, 1)

    def test_morse(self):
        m = self.app.morse
        self.assertEqual(m.encode("SOS"), "... --- ...")
        self.assertEqual(len(m.MORSE_TABLE), 36)
        for letter, code in m.MORSE_TABLE.items():
            self.assertEqual(m.decode_symbol(code), letter)
        self.assertEqual(m.decode_symbol("......"), "?")

    def test_display_startup_delay(self):
        self.assertEqual(self.app.time.now, 400)
        self.assertEqual(self.app.SSD1306_I2C.call_count, 1)

    def test_display_recovers_on_sixth_attempt(self):
        app = boot(5)
        self.assertEqual(app.SSD1306_I2C.call_count, 6)
        self.assertEqual(app.time.now, 400 + 5 * 200)
        app.PWM.return_value.deinit.assert_not_called()

    def test_display_recovers_after_two_alerts(self):
        app = boot(7)
        self.assertEqual(app.SSD1306_I2C.call_count, 8)
        self.assertEqual(app.time.now, 400 + 6 * 200 + 2 * 850)
        self.assertEqual(app._fail_buzzer.freq.call_count, 2)
        app._fail_buzzer.freq.assert_called_with(300)
        app._fail_buzzer.deinit.assert_called_once_with()


    def test_opening_inbox_marks_read(self):
        a = self.app
        a.handle_incoming_packet(b"FROM:NODE2|TYPE:TXT|MSG:OK")
        self.assertFalse(a._message_history[0]["read"])
        with patch.object(a, "wait_menu_event", side_effect=["select", "back", "back"]):
            a.menu_inbox()
        self.assertTrue(a._message_history[0]["read"])

    def test_sos_summary_and_send_notice(self):
        a = self.app
        self.assertEqual(a._summarize_incoming({"type": "SOS", "text": "TYPE:SOS"}), ["Emergency"])
        with patch.object(a, "message_flash") as flash:
            a.flash_send_result(False, ["Sent"])
            flash.assert_called_once_with(["No ACK Received", "Not Confirmed"], 1500)

    def test_receive_during_popup(self):
        a = self.app
        a._lora_ready = True
        a.lora = MagicMock()
        a.lora.poll_receive.return_value = b"FROM:NODE2|MID:7|TYPE:TXT|MSG:OK"
        for kind in ("SOS", "TXT"):
            with patch.object(a, "poll_events", return_value=["transmit"]):
                a.show_incoming_message({"type": kind, "from": "NODE2", "text": "MSG:Hi"})
            a.lora.send.assert_called_once_with("ACK:7|FROM:NODE1")
            a.lora.send.reset_mock()


    def rotate(self, states):
        a = self.app
        a._enc_last_state = 0
        a.encoder_clk = MagicMock()
        a.encoder_dt = MagicMock()
        for state in states:
            a.encoder_clk.value.return_value = state >> 1
            a.encoder_dt.value.return_value = state & 1
            a._encoder_isr(None)
        return a.poll_events()

    def test_rotation_both_directions(self):
        self.assertEqual(self.rotate([2, 3]), ["up"])
        self.assertEqual(self.rotate([1, 3]), ["down"])

    def test_rotation_reversal_and_invalid_jump(self):
        self.assertEqual(self.rotate([2, 0, 3, 0]), [])
        self.assertEqual(self.app._enc_accum, 0)

    def test_inverted_encoder(self):
        self.app.ENCODER_DIRECTION_INVERTED = True
        self.assertEqual(self.rotate([2, 3]), ["down"])

    def test_sos_wakes_and_triggers(self):
        a = self.app
        with patch.object(a, "poll_events", return_value=["sos"]), \
                patch.object(a, "trigger_sos") as sos:
            a.enter_sleep_mode()
            sos.assert_called_once()
            a.oled.poweron.assert_called()

    def test_morse_release_threshold(self):
        a = self.app
        button = a.BUTTONS["morse"] = MagicMock()
        for duration, event in [(1499, "morse_short"), (1500, "morse_long")]:
            button.value.return_value = 0
            self.assertEqual(a.poll_events(), [])
            a.time.sleep_ms(duration)
            button.value.return_value = 1
            self.assertEqual(a.poll_events(), [event])

    def test_blind_morse_compose_and_send(self):
        a = self.app
        with patch.object(a, "wait_menu_event", side_effect=["up", "down", "select", "transmit", "morse_long"]), \
                patch.object(a, "send_over_radio") as send:
            a.blind_morse_mode()
            send.assert_called_once_with("TYPE:MOR|MSG:A")

    def test_morse_from_idle(self):
        a = self.app
        with patch.object(a, "poll_events", return_value=["morse_long"]), \
                patch.object(a, "blind_morse_mode") as mode:
            a.enter_sleep_mode()
            mode.assert_called_once()

    def test_shared_wait_enters_and_exits_morse_once(self):
        a = self.app
        self.uart.any.return_value = 0
        with patch.object(a, "poll_events", side_effect=[["morse_long"], ["morse_long"]]), \
                patch.object(a, "_blind_morse_loop", wraps=a._blind_morse_loop) as loop:
            self.assertEqual(a.wait_for_event(), "redraw")
            loop.assert_called_once()
            self.assertFalse(a._in_blind_morse)

    def test_morse_guard_cleared_after_timeout(self):
        a = self.app
        with patch.object(a, "wait_menu_event", side_effect=a.GoHome):
            with self.assertRaises(a.GoHome):
                a.blind_morse_mode()
        self.assertFalse(a._in_blind_morse)

    def test_shared_wait_sos_priority(self):
        a = self.app
        self.uart.any.return_value = 0
        with patch.object(a, "poll_events", return_value=["morse_long", "sos"]), \
                patch.object(a, "blind_morse_mode") as mode:
            self.assertEqual(a.wait_for_event(), "sos")
            mode.assert_not_called()

    def test_custom_punctuation(self):
        self.assertTrue(set("+-/:?!").issubset(self.app.CHARSET))

    def test_custom_backspace_feedback(self):
        a = self.app
        with patch.object(a, "wait_menu_event", side_effect=["select", "back", "back"]), \
                patch.object(a, "beep_delete") as deleted:
            a.menu_custom_compose()
            deleted.assert_called_once()

    def test_local_sos_dismissal(self):
        a = self.app
        self.uart.any.return_value = 0
        with patch.object(a, "poll_events", return_value=["transmit"]), \
                patch.object(a, "render_text_screen") as screen, \
                patch.object(a, "message_flash") as flash:
            a.show_incoming_message({"type": "SOS", "from": "NODE2", "text": "MSG:EMERGENCY"})
            self.assertEqual(screen.call_args.args[1], "SEND=dismiss")
            flash.assert_called_once_with("SOS Dismissed", delay_ms=3000)

    def test_outgoing_sos_success_and_centering(self):
        a = self.app
        with patch.object(a, "send_over_radio", return_value=True), \
                patch.object(a, "message_flash") as flash:
            a.trigger_sos()
            a.oled.text.assert_any_call("!!! SOS !!!", 20, 10)
            flash.assert_called_once_with(["SOS SENT"], 1000)

    def test_centered_text_left_boundary(self):
        a = self.app
        text = "A" * 18
        a.render_text_screen([(text, "center"), "NEXT"])
        a.oled.text.assert_any_call(text, 0, 0)
        a.oled.text.assert_any_call("NEXT", 0, 10)

    def test_gps_search_spacing(self):
        a = self.app
        with patch.object(a, "wait_for_event", return_value="back"):
            self.assertIsNone(a.acquire_gps_fix_interactive())
        a.oled.text.assert_any_call("SOS still works", 0, 40)

    def test_settings_round_trip(self):
        a = self.app
        a._settings.update(brightness=90, encoder_inverted=True)
        self.assertTrue(a._save_settings())
        self.assertEqual(a._load_settings(), a._settings)
        self.assertFalse(Path("device_settings.json.tmp").exists())

    def test_settings_recovery(self):
        a = self.app
        Path(a.SETTINGS_FILE).write_text("{")
        self.assertEqual(a._load_settings(), a.DEFAULT_SETTINGS)
        Path(a.SETTINGS_FILE).write_text('{"brightness": 40}')
        self.assertEqual(a._load_settings(), dict(a.DEFAULT_SETTINGS, brightness=40))

    def test_clear_one_and_all(self):
        gps = self.app.gps
        for slot in self.app.SLOT_NAMES:
            gps.save_location(slot, 1, 2)
        self.assertTrue(gps.clear_location("Home1"))
        reader = self.app.GPSReader(self.uart)
        self.assertFalse(reader.has_location("Home1"))
        self.assertTrue(reader.has_location("Home2"))
        self.assertTrue(reader.clear_locations())
        self.assertEqual(self.app.GPSReader(self.uart).locations, {})

    def test_satellites_without_fix(self):
        gps = self.app.gps
        gps._parse_gpgsv(b"$GPGSV,3,1,12,01")
        self.assertEqual(gps.get_satellite_count(), 12)
        self.assertFalse(gps.has_fix())

    def test_fix_age_and_date_rollover(self):
        gps = self.app.gps
        gps._parse_gprmc(b"$GPRMC,200000,A,0730.000,N,08015.000,E,0,0,311225")
        self.assertEqual(gps.get_cached_fix_time(), "01/01 01:30 LKT")
        self.app.time.sleep_ms(9999)
        self.assertTrue(gps.has_fix())
        self.app.time.sleep_ms(1)
        self.assertFalse(gps.has_fix())

    def test_snr_register_and_signed_conversion(self):
        with patch.object(self.app.lora, "_read", return_value=248) as read:
            self.assertEqual(self.app.lora.get_snr(), -2)
            read.assert_called_once_with(0x19)

    def test_empty_send_stays_in_blind_mode(self):
        a = self.app
        with patch.object(a, "wait_menu_event", side_effect=["transmit", "morse_long"]) as events:
            a.blind_morse_mode()
            self.assertEqual(events.call_count, 2)

    def test_cancel_requests_sleep(self):
        a = self.app
        with patch.object(a, "wait_for_event", return_value="back"):
            self.assertIsNone(a.acquire_gps_fix_interactive())
        self.assertTrue(a.gps.asleep)
        self.assertEqual(self.uart.write.call_count, 2)
        self.assertEqual(self.uart.write.call_args_list[0].args[0], bytes([255, 255]))

    def test_capture_before_sleep(self):
        a = self.app
        a.gps._parse_gprmc(b"$GPRMC,200000,A,0730.000,N,08015.000,E,0,0,311225")
        self.assertEqual(a.acquire_gps_fix_interactive(), (7.5, 80.25, "01/01 01:30 LKT"))
        self.assertFalse(a.gps.has_fix())

    def test_pending_uart_diagnostic(self):
        self.app.gps.sleep()
        self.uart.any.return_value = 1
        self.app.gps.poll()
        self.assertIn("data pending while asleep", self.output.getvalue())
        self.uart.read.assert_not_called()

    def test_channel_and_packet_levels(self):
        a = self.app
        a._lora_ready = True
        a._last_rssi, a._last_snr = -91, -2
        with patch.object(a.lora, "_read", side_effect=[54, 60]) as read:
            self.assertEqual(a._device_info_lines()[-3:], ["RSSI: -91 dBm", "SNR: -2.0 dB", "Noise: -110 dBm"])
            self.assertEqual(a._device_info_lines()[-1], "Noise: -104 dBm")
            read.assert_called_with(0x1B)

    def test_survey_packet_routing(self):
        a = self.app
        packet = a.survey.build_probe("NODE2", 42, 3, 20, 5).encode()
        a.handle_incoming_packet(packet)
        self.assertEqual(a._survey_q, [])
        a._survey_active = True
        a._rx_rssi_raw, a._rx_snr_raw = 60, 248
        a.handle_incoming_packet(packet)
        fields, rssi, snr, _ = a._survey_take("SVY")
        self.assertEqual((fields["S"], fields["Q"], rssi, snr), ("42", "3", 60, 248))
        self.assertEqual(a._message_history, [])
        self.assertEqual(a._pending_incoming, [])

    def test_survey_defaults_and_cycle(self):
        a = self.app
        a._settings.update(survey_loc=100, survey_n=10)
        self.assertEqual(a._survey_cfg(), (1, 50))
        for count in (100, 20, 50):
            a._survey_cycle_count()
            self.assertEqual(a._load_settings()["survey_n"], count)

    def test_cancel_before_transmission(self):
        a = self.app
        a._lora_ready = True
        with patch.object(a, "wait_menu_event", return_value="back"), patch.object(a.lora, "send") as send:
            a.survey_run("T")
            send.assert_not_called()
        self.assertEqual(a._settings["survey_run"], 0)
        self.assertFalse(Path(a.SURVEY_FILE).exists())

    def test_survey_exception_restores_radio(self):
        a = self.app
        a._lora_ready = True
        with patch.object(a.survey, "run_rx", side_effect=OSError), patch.object(a.lora, "recv") as recv:
            a.survey_run("R")
            recv.assert_called_once()
        self.assertFalse(a._survey_active)

    def test_stopped_receiver_writes_metadata(self):
        a = self.app
        a._lora_ready = True
        with patch.object(a, "wait_for_event", return_value="back"), patch.object(a, "_survey_finish_screen"):
            a.survey_run("R")
        log = Path(a.SURVEY_FILE).read_text()
        self.assertIn("fw=" + a.FW_TAG, log)
        self.assertIn("done=0", log)
        self.assertIn("role=R", log)
        self.assertFalse(a._survey_active)

    def test_low_flash_preserves_serial_output(self):
        a = self.app
        with patch("os.statvfs", return_value=(512, 0, 0, 1)):
            saved = a._survey_save("T", {"stats": {}, "done": False, "rows": []}, 7, 2, 20, 3000)
        self.assertFalse(saved)
        self.assertFalse(Path(a.SURVEY_FILE).exists())
        self.assertIn("run=7", self.output.getvalue())


if __name__ == "__main__":
    unittest.main()
