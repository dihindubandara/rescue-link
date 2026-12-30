# main.py
# LoRa Emergency Communication Node - NODE 1
#
# Real SX1278 (LoRa) and NEO-6M (GPS) hardware wired in - see the HARDWARE
# section below for the driver setup, and lora_driver.py / gps_driver.py
# for the drivers themselves. lora_driver.SimpleLoRa is a real driver -
# frequency/bandwidth/spreading factor/coding rate/sync word are all
# genuinely configured, not the earlier Wokwi-simulation-matched
# placeholder. gps_driver.GPSReader does real NMEA parsing, so it needs
# no changes for real hardware vs simulation.
#
# CONTROL PHILOSOPHY (per project feedback):
#   - Rotary encoder click = SELECT  -> confirm/open/add-char/decode-symbol
#   - Dedicated SEND button = TRANSMIT -> the ONLY thing that puts a message
#     on the air. Kept as a single dedicated button on purpose so it stays
#     unambiguous and reachable under stress (emergency use case).
#   - Encoder rotation and the UP/DOWN buttons both generate the same
#     'up'/'down' events, so either control navigates/cycles identically.
#   - MORSE button: short press = quick Morse compose, long press
#     (>=1.5s) = toggle Blind Morse Mode (buzzer/LED only, no OLED needed).
#   - SOS button always wins - it preempts whatever screen is active.
#
# POWER / IDLE BEHAVIOUR:
#   - 3 minutes with no input on ANY screen -> jump back to the main menu.
#   - A further 30 seconds idle at the main menu -> OLED off, node goes into
#     a low-poll "waiting for a message" idle loop, woken by any input OR
#     an incoming LoRa message (gps.poll()/drain_lora_rx() both still run
#     while "asleep" - see enter_sleep_mode() below).
#   These numbers are intentionally long for real use. For fast testing,
#   temporarily shrink INACTIVITY_MENU_MS / INACTIVITY_SLEEP_MS.
#
# PANEL-REVIEW UI PASS (this revision):
#   - render_menu(): fixed a real overflow bug where 5+ item lists (e.g.
#     Inbox, Predefined Msg) drew a 5th row directly on top of the footer
#     row (both landed on y=56). Now windows to 4 visible rows and pages
#     instead of overwriting.
#   - Several footers were silently clipped because they exceeded the
#     ~16-char-per-row limit of the default font (e.g. "SEL=open  SOS=alert",
#     "SEL=decode SEND=tx"). Shortened to fit.
#   - New render_topic_screen() helper: underlined topic row + blank
#     spacer row, matching the visual language render_menu() already uses
#     for its title, applied to Custom Message / Morse Compose.
#   - New flash_send_result() helper: every send path now shows the same
#     unambiguous two-line "No Ack Received / Message Not Sent" screen on
#     failure instead of a truncated raw-payload string. Buzzer error tone
#     is unchanged (already fires inside send_over_radio()).
#   - Inbox message detail view: blank row after "From <node>", and SOS
#     entries now summarize as "Emergency" instead of leaking the raw
#     FROM:/MID: packet fields to the user.
#   - Blind Morse Mode: blank row added after the mode-name line.
#
# HARDWARE-TESTING FIX PASS (this revision):
#   - send_over_radio(): the failure beep (beep_error) was incorrectly
#     gated by `silent`, so SOS (sent with silent=True) got NO audible
#     failure cue on a no-ACK timeout - only the LED blinked. Failure
#     tone now always plays regardless of `silent`; only the redundant
#     transmit-start/success beeps stay silenced for SOS.
#   - menu_custom_compose(): added a confirm beep on character ACCEPT
#     (encoder SELECT), separate from the still-silent up/down cycling -
#     needed so entering a space (no visible glyph) gives positive
#     feedback that it registered.
#   - show_incoming_message() (both branches) and the Inbox detail view:
#     these loops can block for a long/unbounded time waiting for the
#     user to press SEND/BACK, but were never draining the LoRa RX queue
#     while doing so. Any packet arriving during that window got no
#     automatic ACK, causing genuine (not false) "No Ack Received" on
#     the sender - and, worse, could be silently overwritten in the
#     radio's single-packet RX buffer by a later packet before ever
#     being read. drain_lora_rx() (+ gps.poll() for consistency) now
#     runs on every tick of these loops. UI behaviour (SOS still needs a
#     deliberate SEND to dismiss) is unchanged - only the protocol-level
#     ACK is decoupled from it.

import time
import json
import os
import gc
from machine import Pin, I2C, PWM, SPI, UART
from ssd1306 import SSD1306_I2C
import morse
from messages import PREDEFINED_MESSAGES
from lora_driver import SimpleLoRa, LoRaError
from gps_driver import GPSReader, SLOT_NAMES
import survey

NODE_ID = "NODE1"   # change to "NODE2" etc. on the other node(s)
FIRMWARE_VERSION = "1.0"
LORA_FREQUENCY_MHZ = 434.0    # single source of truth - also used when
                              # constructing `lora` below, and shown on
                              # the Settings > Device Info screen, so the
                              # two can't silently drift out of sync.
                              # With the 125 kHz channel this occupies
                              # 433.9375-434.0625 MHz: inside the 433.05-434.79
                              # MHz allocation TRCSL quoted 23 dBm for. It is
                              # NOT entirely inside the narrower 434.040-434.790
                              # MHz non-specific-SRD band (10 mW), so keep to
                              # the LPWAN basis of the reply. Both nodes must
                              # use the same value or they will not hear each other.
# Conducted output power. Setting only (SX1278 PA_BOOST register), NOT a
# measured figure. TRCSL's written reply gives 23 dBm (200 mW) as the maximum
# transmit power for 433.05-434.79 MHz with no further approval needed. 17 dBm
# is the most this module can produce, so the EIRP is 17 dBm plus the antenna
# gain in dBi: about 19 dBm (79 mW) with the stock ~2 dBi whip. Keep the
# antenna gain at or below about 6 dBi, or lower the power, so that the EIRP
# stays at or below 23 dBm. LORA_TX_POWER_LIMIT_DBM is the hard ceiling the
# firmware will ever apply, so raising the power takes a deliberate second edit.
LORA_TX_POWER_DBM = 17
LORA_TX_POWER_LIMIT_DBM = 17
LORA_TX_DBM_EFFECTIVE = min(LORA_TX_POWER_DBM, LORA_TX_POWER_LIMIT_DBM)

# ---------------------------------------------------------------- SETTINGS PERSISTENCE
# Deliberately placed here, before the HARDWARE section below, rather than
# down with the rest of the Settings menu code (where it would otherwise
# belong) - brightness needs to be APPLIED at boot, immediately after the
# OLED itself initializes, not just be available once the user later opens
# the Settings menu. That means this has to be defined before that call
# site is reached. _apply_brightness() referencing the `oled` global is
# safe even though `oled` doesn't exist yet at this point in the file -
# Python only needs the global to exist by the time the function is
# actually CALLED, not by the time it's merely defined.

SETTINGS_FILE = "device_settings.json"
DEFAULT_SETTINGS = {"brightness": 255, "encoder_inverted": False,
                    "survey_loc": 1, "survey_n": 50, "survey_run": 0}

# 5 discrete steps rather than raw 0-255 - the floor is kept well above 0
# on purpose. A level dim enough to make the Settings menu ITSELF
# unreadable would strand the user with no way to even see which button
# raises it back up.
BRIGHTNESS_LEVELS = (40, 90, 140, 190, 255)


def _load_settings():
    """Read persisted settings from flash. Any problem (file doesn't
    exist yet, or got corrupted by a power loss mid-write) falls back to
    defaults rather than crashing - same defensive pattern already used
    for saved GPS locations in gps_driver.py. Missing keys in an older
    saved file are backfilled from DEFAULT_SETTINGS rather than failing,
    so adding a new setting later doesn't break existing saved files."""
    try:
        with open(SETTINGS_FILE, 'r') as f:
            data = json.load(f)
        if isinstance(data, dict):
            merged = dict(DEFAULT_SETTINGS)
            merged.update(data)
            return merged
    except (OSError, ValueError):
        pass
    return dict(DEFAULT_SETTINGS)


def _save_settings():
    """Write-through to flash using the same temp-file-then-rename
    pattern as gps_driver.py's _save_locations() - a power loss mid-write
    can never leave a half-written, corrupted settings file behind."""
    tmp_file = SETTINGS_FILE + ".tmp"
    try:
        with open(tmp_file, 'w') as f:
            json.dump(_settings, f)
        os.rename(tmp_file, SETTINGS_FILE)
        return True
    except OSError as e:
        print("[Settings] failed to persist:", e)
        return False


def _apply_brightness(value):
    """Sets OLED contrast via .contrast(0-255) - confirmed present in
    this project's actual ssd1306.py (writes SET_CONTRAST + the given
    byte over I2C). Still wrapped defensively: a bad value or an I2C
    hiccup here shouldn't be able to take down boot or the settings
    menu itself."""
    try:
        oled.contrast(value)
    except Exception as e:
        print("[Settings] oled.contrast() failed:", e)


_settings = _load_settings()

# ---------------------------------------------------------------- HARDWARE

# On a true cold boot (power bank / fresh USB plug-in, no debugger attached),
# main.py starts running within milliseconds of power arriving - often
# before the OLED's own power rail has fully stabilized. Talking to it too
# early throws an OSError that halts the whole script before anything is
# drawn. This short delay + retry loop is what makes standalone power-up
# reliable; it's invisible when testing from Thonny since the natural delay
# before you click Run already covers it.
time.sleep_ms(400)

i2c = I2C(0, scl=Pin(1), sda=Pin(0), freq=400000)

oled = None
for _attempt in range(6):
    try:
        oled = SSD1306_I2C(128, 64, i2c)
        break
    except OSError:
        time.sleep_ms(200)

if oled is None:
    # OLED genuinely unreachable (wiring fault, not just a timing race) -
    # signal it the only way still possible without a display: a distinct
    # LED+buzzer pattern, then keep retrying forever rather than silently
    # bricking. Real hardware fault, not expected in normal operation.
    _fail_buzzer = PWM(Pin(8))
    _fail_led = Pin(9, Pin.OUT)
    while oled is None:
        _fail_led.value(1)
        _fail_buzzer.freq(300)
        _fail_buzzer.duty_u16(25000)
        time.sleep_ms(150)
        _fail_buzzer.duty_u16(0)
        _fail_led.value(0)
        time.sleep_ms(700)
        try:
            oled = SSD1306_I2C(128, 64, i2c)
        except OSError:
            pass
    _fail_buzzer.deinit()

_apply_brightness(_settings['brightness'])   # restore persisted brightness immediately at boot

BUTTONS = {
    'up':    Pin(2, Pin.IN, Pin.PULL_UP),
    'down':  Pin(3, Pin.IN, Pin.PULL_UP),
    'back':  Pin(4, Pin.IN, Pin.PULL_UP),
    'send':  Pin(5, Pin.IN, Pin.PULL_UP),   # dedicated TRANSMIT button
    'sos':   Pin(6, Pin.IN, Pin.PULL_UP),
    'morse': Pin(7, Pin.IN, Pin.PULL_UP),
}

buzzer = PWM(Pin(8))
buzzer.duty_u16(0)

led_red = Pin(9, Pin.OUT)
led_green = Pin(10, Pin.OUT)

# ---------------------------------------------------------------- LoRa (SX1278) via SPI0
# SPI0 default alt-function pins on the Pico: SCK=GP18, MOSI=GP19, MISO=GP16.
# NSS/RESET/DIO0 are plain GPIO, chosen from what's left free - see the pin
# table. lora.begin() is called from the boot self-test (_check_lora), not
# here, so a missing/faulty radio shows the "LoRa ERROR" screen instead of
# crashing on power-up.

_lora_spi = SPI(0, baudrate=5_000_000, polarity=0, phase=0,
                 sck=Pin(18), mosi=Pin(19), miso=Pin(16))
_lora_cs = Pin(17, Pin.OUT, value=1)
_lora_reset = Pin(22, Pin.OUT, value=1)
_lora_dio0 = Pin(26, Pin.IN)
lora = SimpleLoRa(_lora_spi, _lora_cs, _lora_reset, _lora_dio0,
                   frequency=LORA_FREQUENCY_MHZ, tx_power=LORA_TX_DBM_EFFECTIVE,
                   sync_word=0x12)
# NOTE: frequency, sync_word, spreading_factor, bandwidth, coding_rate all
# default identically in lora_driver.py, and Node 2 runs an unmodified
# copy of this file (only NODE_ID differs) - so both nodes match
# automatically. If you ever override any of these here, override the
# SAME way on both nodes, or they won't be able to hear each other at all.

# ---------------------------------------------------------------- GPS (NEO-6M) via UART1
# UART1 TX=GP20 (Pico->GPS RX, unused by the module but wired for
# completeness), RX=GP21 (GPS TX->Pico, this is the one that matters -
# NMEA sentences arrive here).

_gps_uart = UART(1, baudrate=9600, tx=Pin(20), rx=Pin(21))
gps = GPSReader(_gps_uart)

# ---------------------------------------------------------------- ROTARY ENCODER (KY-040)
# CLK/DT give rotation, decoded via full quadrature (Gray-code) tracking
# on both pins - see the detailed comment above _QUAD_TABLE below for the
# mechanism. SW is the encoder's own push button = the dedicated SELECT
# input.

encoder_clk = Pin(11, Pin.IN, Pin.PULL_UP)
encoder_dt = Pin(12, Pin.IN, Pin.PULL_UP)
encoder_sw = Pin(13, Pin.IN, Pin.PULL_UP)

_rotation_queue = []

# Full-cycle Gray-code quadrature decode. This replaces the earlier
# single-edge (CLK-falling-only) + one-shot DT snapshot method, which
# proved unreliable on real hardware (erratic skips/reversals/misses) -
# any bounce on either line during the single sample instant produced a
# wrong read with no way to tell it apart from a genuine turn.
#
# Method: track CLK+DT together as one 2-bit state on EVERY edge of
# EITHER pin. _QUAD_TABLE maps (previous_state, new_state) -> {-1, 0, +1}.
# The table itself follows the standard 4-transition Gray-code cycle
# (00->01->11->10->00 or the reverse) - every entry NOT part of a valid
# single-step sequence is 0, so a bounce-induced "jump" between
# non-adjacent states contributes nothing rather than being misread as
# a step or a direction flip. _ENC_FULL_STEP below is how much of that
# cycle this specific encoder unit needs before a step is queued -
# empirically 2, not the textbook 4 (see its comment) - so partial/
# bounced sequences still self-cancel, just against a smaller target.
_QUAD_TABLE = (
     0, -1,  1,  0,
     1,  0,  0, -1,
    -1,  0,  0,  1,
     0,  1, -1,  0,
)
_ENC_FULL_STEP = 2  # was 4 - this encoder unit completes a detent in
                    # 2 valid Gray-code transitions, not 4. Confirmed
                    # empirically on real hardware (2-click-per-step
                    # behaviour with the old value of 4).

# If turning the knob clockwise moves the wrong direction on your wiring,
# this can be flipped in code, OR toggled at runtime from Settings >
# Encoder Direction - initialized here from the persisted setting so a
# reboot doesn't silently revert a user's chosen direction back to
# whatever's hardcoded. _encoder_isr() below reads this global fresh on
# every interrupt, so toggling it from the Settings menu takes effect
# immediately, no reboot needed.
ENCODER_DIRECTION_INVERTED = _settings['encoder_inverted']


def _read_encoder_state():
    return (encoder_clk.value() << 1) | encoder_dt.value()


_enc_last_state = _read_encoder_state()
_enc_accum = 0


def _encoder_isr(pin):
    global _enc_last_state, _enc_accum
    new_state = _read_encoder_state()
    _enc_accum += _QUAD_TABLE[(_enc_last_state << 2) | new_state]
    _enc_last_state = new_state

    if _enc_accum >= _ENC_FULL_STEP:
        _enc_accum = 0
        _rotation_queue.append('down' if ENCODER_DIRECTION_INVERTED else 'up')
    elif _enc_accum <= -_ENC_FULL_STEP:
        _enc_accum = 0
        _rotation_queue.append('up' if ENCODER_DIRECTION_INVERTED else 'down')


encoder_clk.irq(trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, handler=_encoder_isr)
encoder_dt.irq(trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, handler=_encoder_isr)

CHARSET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .+-/:?!"

# ---------------------------------------------------------------- TIMING CONSTANTS

MORSE_LONG_MS = 1500        # hold MORSE this long to toggle Blind Morse mode
INACTIVITY_MENU_MS = 180_000   # 3 min idle anywhere -> back to main menu
INACTIVITY_SLEEP_MS = 30_000   # 30s idle AT main menu -> OLED off / sleep
HEARTBEAT_MS = 5_000            # "ready" green heartbeat pulse interval


class GoHome(Exception):
    """Raised on a 3-minute inactivity timeout. Left uncaught by every
    submenu, it unwinds the whole call stack back to main()'s loop, which
    simply re-enters main_menu() - i.e. 'return to main menu' from any
    depth, with no need to plumb a return code through every screen."""
    pass


# ---------------------------------------------------------------- UNSENT DRAFTS
# If a 3-minute timeout fires WHILE composing (Custom Text / Morse / Blind
# Morse), the in-progress message is saved here instead of being thrown
# away - losing a half-typed emergency message to an idle timer would be
# a bad failure mode for this device. Cleared as soon as a draft is either
# transmitted or the user explicitly discards/finishes it.
_drafts = {}


def _prompt_resume(key, preview_text):
    """If a saved draft exists for `key`, ask whether to resume it.
    Returns the draft (and clears it from storage) if the user says yes,
    or None (also clearing it) if they say no / there was nothing saved."""
    if key not in _drafts:
        return None
    while True:
        render_text_screen(["Resume draft?", preview_text[-16:] if preview_text else "(empty)"], "SEL=yes BACK=no")
        ev = wait_for_event()
        if ev == 'select':
            return _drafts.pop(key)
        elif ev == 'back':
            _drafts.pop(key, None)
            return None
        elif ev == 'sos':
            trigger_sos()


# ---------------------------------------------------------------- BUZZER (one tone family per event)
# Every error case shares the SAME pitch (morse.ERROR_FREQ) so the user can
# recognise "something's wrong" by ear alone; only beep count/length differs.

def beep(freq, ms, duty=25000):
    buzzer.freq(freq)
    buzzer.duty_u16(duty)
    time.sleep_ms(ms)
    buzzer.duty_u16(0)


def beep_dot():
    beep(morse.DOT_FREQ, morse.DOT_MS)


def beep_dash():
    beep(morse.DASH_FREQ, morse.DASH_MS)


def beep_delete():
    """Two short beeps - confirms a symbol/char was deleted."""
    beep(700, 60)
    time.sleep_ms(50)
    beep(700, 60)


def beep_select_ok():
    """Single short confirm - a symbol was decoded into a letter, or a
    char was accepted, via the encoder SELECT click. Deliberately a
    different pitch from beep_transmit_start()/beep_ack_success() so
    'letter decoded' never sounds like 'message sent'."""
    beep(morse.SELECT_FREQ, 90)


def beep_transmit_start():
    """Double confirmation beep - SEND pressed, message is going out."""
    beep(morse.CONFIRM_FREQ, 90)
    time.sleep_ms(60)
    beep(morse.CONFIRM_FREQ, 90)


def beep_error(times=3, ms=120):
    """Unified error tone. 3 short = invalid input, 3 long = ack timeout."""
    for _ in range(times):
        beep(morse.ERROR_FREQ, ms)
        time.sleep_ms(100)


def beep_ack_success():
    beep(morse.CONFIRM_FREQ, 500)


def beep_ready():
    """Confirms the device is ready to accept Morse input (sighted or
    blind) - required so a user relying only on the MORSE button after
    OLED damage still gets positive confirmation."""
    beep(morse.READY_FREQ, 150)
    time.sleep_ms(80)
    beep(morse.READY_FREQ, 150)


# ---------------------------------------------------------------- LEDs

def led_pulse(pin, ms=60):
    pin.value(1)
    time.sleep_ms(ms)
    pin.value(0)


def led_blink_for(pin, duration_ms=3000, interval_ms=300):
    end = time.ticks_add(time.ticks_ms(), duration_ms)
    while time.ticks_diff(end, time.ticks_ms()) > 0:
        pin.value(1)
        time.sleep_ms(interval_ms // 2)
        pin.value(0)
        time.sleep_ms(interval_ms // 2)


def led_heartbeat():
    """Green LED: slow pulse every HEARTBEAT_MS while idle = 'powered and ready'."""
    led_pulse(led_green, 60)


# ---------------------------------------------------------------- RADIO TRANSMIT + RECEIVE

_in_blind_morse = False    # guards against wait_for_event() re-entering blind_morse_mode()
                            # via its own internal "hold MORSE=exit" gesture - see both
                            # blind_morse_mode() and wait_for_event() for the full story.
_lora_ready = False       # set True by _check_lora() once begin() genuinely succeeds
_msg_seq = 0               # per-node outgoing message counter, used as the ACK-matching ID
_ack_seen = set()          # IDs of our own messages that a real ACK has arrived for
_pending_incoming = []     # messages received but not yet shown to the user
_message_history = []      # persistent log of received messages, most recent last
MAX_HISTORY = 10
_last_rssi = None   # signal quality of the most recently received packet
_last_snr = None    # (ANY type, including ACKs) - see handle_incoming_packet().
_rx_rssi_raw = None  # raw RegPktRssiValue / RegPktSnrValue bytes of the packet
_rx_snr_raw = None   # drain_lora_rx() last handed on (survey logs keep raw bytes)
_survey_active = False   # True only while a survey run is executing
_survey_q = []           # queued SVY/SVA packets: (tag, fields, rssi_raw, snr_raw, t_rx)
FW_TAG = "survey-3"      # written into every survey log so data can be tied to a build
                         # (survey-1: 433.0 MHz/17 dBm on 9 Dec, then 434.375 MHz/6 dBm;
                         #  survey-2: 434.375 MHz/17 dBm; survey-3: 434.000 MHz/17 dBm)
                     # Used by Settings > Device Info. Per-message RSSI is
                     # tracked separately in each history entry's own dict.


def next_msg_id():
    global _msg_seq
    _msg_seq = (_msg_seq + 1) % 10000
    return _msg_seq


def send_over_radio(payload, silent=False):
    """
    The ONLY place a message actually goes out over the air. Every
    payload is tagged with this node's ID and a unique message ID here
    (single point of change) - the ID is what a real ACK from the other
    node references, replacing the earlier random coin-flip.

    silent=True skips buzzer feedback only (used for SOS, which plays its
    own dedicated Morse pattern instead) - LED feedback still runs either way.

    Sequence: transmit -> switch back to listening -> wait (bounded) for a
    real ACK carrying our message ID. Only a genuine reply from the other
    node counts as success now.

    Returns True on a confirmed ACK, False otherwise. NOTE: both a local
    radio-level TX failure and a clean-send-but-no-ACK currently both
    return plain False - see the header comment / project notes for why
    that's a deliberate v1 simplification (both cases already trigger the
    same buzzer error tone and red LED) and how it could be split into
    distinct reason codes later if per-failure-type diagnostics become
    useful during range/reliability testing.
    """
    if not _lora_ready:
        # Failure tone is NOT gated by `silent` - a radio that isn't ready
        # must never fail without an audible cue, SOS included. `silent`
        # only ever suppresses the redundant transmit-start/success beeps
        # (SOS already announces itself via its own Morse pattern before
        # this point) - it was never meant to suppress failure feedback.
        beep_error(times=3, ms=400)
        led_blink_for(led_red, duration_ms=1500, interval_ms=300)
        return False

    msg_id = next_msg_id()
    # NOTE: reserved key is "MID" (Message ID), not "ID" - PREDEFINED_MESSAGES
    # entries embed their own "ID:MSG01"-style catalog field, and using the
    # same key name for both caused a real, deterministic bug: the parser
    # kept whichever "ID:" occurred LAST in the string, silently discarding
    # this protocol-level ID and breaking ACK matching for every predefined
    # message. MID is reserved specifically so no payload field can ever
    # collide with it again.
    full_payload = "FROM:%s|MID:%d|%s" % (NODE_ID, msg_id, payload)
    print("[TX] " + full_payload)

    if not silent:
        beep_transmit_start()
    led_green.value(1)          # solid green = transmitting
    try:
        tx_ok = lora.send(full_payload)
    except Exception as e:
        print("[LoRa] send failed:", e)
        tx_ok = False
    led_green.value(0)
    lora.recv()                 # always return to listening, sent or not

    if not tx_ok:
        # Real radio-level failure - the packet never actually left the
        # chip. Same as above: failure tone always plays, silent or not.
        beep_error(times=3, ms=400)
        led_blink_for(led_red, duration_ms=1500, interval_ms=300)
        return False

    acked = wait_for_ack(msg_id, timeout_ms=6000)
    if acked:
        if not silent:
            beep_ack_success()
        led_blink_for(led_green, duration_ms=1500, interval_ms=300)
    else:
        # Three LONG beeps = genuine ack timeout. Always audible - a
        # missed-SOS-with-no-audible-warning is the one failure mode this
        # device can least afford, so `silent` never suppresses this.
        beep_error(times=3, ms=400)
        led_blink_for(led_red, duration_ms=1500, interval_ms=300)
    return acked


def flash_send_result(acked, sent_lines, delay_ms=1200):
    """Single source of truth for what a completed send looks like on the
    OLED, used by every menu that transmits something. On success, shows
    the caller's own confirmation lines. On failure, always shows the
    same unambiguous two-line message rather than a truncated raw
    payload string - the buzzer error tone is already handled inside
    send_over_radio() itself, so nothing extra is needed here."""
    if acked:
        message_flash(sent_lines, delay_ms)
    else:
        message_flash(["No ACK Received", "Not Confirmed"], 1500)


def wait_for_ack(msg_id, timeout_ms=6000):
    """Blocks (briefly, bounded) waiting for a real ACK referencing
    msg_id. 6 seconds, not 3 - the receiving node can genuinely be
    mid-way through one of several blocking feedback calls elsewhere in
    this firmware (led_blink_for's 1.5s LED animation is the worst
    offender) when a message arrives, delaying when it actually gets
    around to draining/ACKing it. This budget absorbs that realistic
    worst case plus normal airtime, rather than reporting a false
    failure for a message that was genuinely received just slightly late.

    FIX (field testing): previously polled with a hand-rolled
    poll_events()+drain_lora_rx() pair, same gap as the other spots
    fixed alongside this one - a message arriving while waiting for
    YOUR OWN send's ack got correctly auto-ACKed, but was silently
    queued rather than shown. Routed through wait_for_event() instead
    (short tick, not the 3-minute GoHome variant - a bounded ack wait
    has nothing to do with menu inactivity) so it inherits the same
    drain/SOS/pending-incoming handling as every other screen, for free.
    If an incoming message interrupts here, dealing with it can eat into
    this budget - acceptable; the alternative is not showing it at all
    until this call returns."""
    start = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
        ev = wait_for_event(timeout_ms=100)
        if ev == 'sos':
            trigger_sos()
        if msg_id in _ack_seen:
            _ack_seen.discard(msg_id)
            return True
    return False


def drain_lora_rx():
    """Call every loop tick (already wired into wait_for_event(), same
    pattern as gps.poll()). Cheap when idle - poll_receive() itself does
    no SPI traffic unless DIO0 is actually high. RSSI/SNR are captured
    HERE, immediately after poll_receive() returns a payload - they're
    read-only diagnostic registers reflecting the just-completed RX, so
    reading them before handle_incoming_packet() does anything else
    (including sending an auto-ACK) is the safest point to grab them."""
    global _rx_rssi_raw, _rx_snr_raw
    if not _lora_ready:
        return
    raw = lora.poll_receive()
    if raw is not None:
        _rx_rssi_raw = lora.get_rssi_raw()
        _rx_snr_raw = lora.get_snr_raw()
        handle_incoming_packet(raw, lora.rssi_from_raw(_rx_rssi_raw),
                               lora.snr_from_raw(_rx_snr_raw))


def _parse_fields(text):
    fields = {}
    for part in text.split('|'):
        if ':' in part:
            k, v = part.split(':', 1)
            fields[k] = v
    return fields


def handle_incoming_packet(raw, rssi=None, snr=None):
    global _last_rssi, _last_snr
    try:
        text = raw.decode()
    except Exception as e:
        print("[RX] undecodable packet, %d bytes:" % len(raw), raw, "err:", e)
        return   # garbled/corrupt - already CRC-checked by the driver, but be defensive

    print("[RX] " + text)

    # Updated for EVERY successfully decoded packet, ACKs included - ACKs
    # are far more frequent than real messages, so they give a more
    # current picture of link quality for Device Info's "last signal"
    # reading than only counting actual messages would.
    _last_rssi = rssi
    _last_snr = snr

    if text.startswith("SVY|") or text.startswith("SVA|"):
        _survey_on_packet(text)     # survey probe/ACK: never an inbox message
        return

    if text.startswith("ACK:"):
        ack_id_str = text[4:].split('|', 1)[0]
        try:
            ack_id = int(ack_id_str)
            _ack_seen.add(ack_id)
            print("[RX] matched ACK for id=%d" % ack_id)
        except ValueError:
            print("[RX] ACK packet had unparseable id: %r" % ack_id_str)
        return

    fields = _parse_fields(text)
    from_node = fields.get('FROM', '?')
    msg_id = fields.get('MID')
    msg_type = fields.get('TYPE', '?')

    # Reply with a real ACK immediately, referencing the sender's own ID -
    # bypasses send_over_radio() directly (an ACK never needs its own ACK).
    if msg_id is not None and _lora_ready:
        ack_payload = "ACK:%s|FROM:%s" % (msg_id, NODE_ID)
        try:
            lora.send(ack_payload)
        except Exception as e:
            print("[LoRa] ack send failed:", e)
        lora.recv()   # back to listening

    entry = {
        'from': from_node, 'type': msg_type, 'text': text,
        'ts': time.ticks_ms(), 'read': False, 'rssi': rssi, 'snr': snr,
    }
    _pending_incoming.append(entry)
    _message_history.append(entry)
    if len(_message_history) > MAX_HISTORY:
        _message_history.pop(0)   # drop the oldest once the log is full


def _summarize_incoming(entry):
    # NOTE: RSSI/SNR were briefly shown per-message here (one line, RSSI
    # only) but removed per field-test feedback - on a device meant to
    # stay simple under stress, showing a raw dBm number on every single
    # received message added technical noise without real benefit to
    # most users. Both are still available for anyone who wants them,
    # just centralized in Settings > Device Info instead (see
    # _last_rssi/_last_snr) rather than repeated on every message.
    msg_type = entry['type']
    text = entry['text']
    fields = _parse_fields(text)
    if msg_type == 'PRE':
        lines = [fields.get('MSG', '?')[:16]]
    elif msg_type == 'TXT':
        lines = [fields.get('MSG', '?')[:16]]
    elif msg_type == 'MOR':
        lines = [fields.get('MSG', '?')[:16]]
    elif msg_type == 'SOS':
        # Previously fell through to the raw-text branch below, which
        # leaked internal protocol fields (FROM:/MID:) straight to the
        # user - the sender is already shown on the screen's own title
        # row ("From NODE1"), so repeating it here added nothing.
        lines = ["Emergency"]
    elif msg_type in ('GPS', 'HOME', 'LOC'):
        lines = ["Lat: " + fields.get('LAT', '?'), "Lon: " + fields.get('LON', '?')]
        # TIME is only ever sent by "Send Live GPS" - HOME/LOC (saved
        # locations) never carry it, so only add the row when it's
        # actually present rather than showing a blank/"?" third line
        # for every location message regardless of type.
        if 'TIME' in fields:
            # No "Time: " label here (unlike Lat:/Lon: above, which
            # genuinely need one) - the value itself is now up to 15
            # chars with the date prefix added, leaving zero room for
            # any label without overflowing the 16-char row limit. The
            # "dd/mm HH:MM LKT" pattern reads as a timestamp on its own.
            lines.append(fields['TIME'])
    else:
        lines = [text[:16]]

    return lines


def show_incoming_message(entry):
    """Interrupts whatever screen is active - same 'no blind spot'
    principle already used for SOS. The ACK has already been auto-sent
    by handle_incoming_packet() before this is even called."""
    from_node = entry['from']
    msg_type = entry['type']
    text = entry['text']

    if msg_type == 'SOS':
        # Incoming Emergency Alert - repeating beep + flashing red LED
        # UNTIL DISMISSED, per the original project spec (no timeout -
        # missing a real incoming emergency is far worse than requiring
        # a deliberate dismiss). SOS is still checked here too - an
        # incoming alert must never block YOUR OWN outgoing SOS.
        render_text_screen([(">> SOS ALERT <<", "center"), "From " + from_node], "SEND=dismiss")
        last_beep = time.ticks_ms() - 1000   # force an immediate first beep
        while True:
            evs = poll_events()
            # FIX (testing feedback): this loop can legitimately run for
            # an unbounded time - it has no timeout by design, since the
            # user must deliberately dismiss an incoming SOS. Previously
            # it never drained the radio while waiting, so any packet
            # arriving during that window got no automatic ACK sent back
            # - the sender genuinely timed out (correctly reporting "No
            # Ack Received"), and if a second packet arrived before this
            # one was drained, the SX1278's single-packet RX buffer
            # silently dropped the earlier one entirely. Draining here
            # keeps auto-ACKs flowing in real time without changing the
            # UI behaviour at all - the on-screen alert still needs a
            # deliberate SEND press to dismiss either way.
            drain_lora_rx()
            gps.poll()
            if 'sos' in evs:
                trigger_sos()
                render_text_screen([(">> SOS ALERT <<", "center"), "From " + from_node], "SEND=dismiss")
                last_beep = time.ticks_ms()
            elif 'transmit' in evs:
                break
            elif time.ticks_diff(time.ticks_ms(), last_beep) >= 600:
                # Beep/flash on its own ~600ms rhythm, but poll_events() is
                # still checked every ~20ms below regardless - previously
                # the beep+long-sleep pattern only checked for a button
                # once every ~600ms, so a quick tap could land entirely in
                # that gap and be missed, needing several presses to catch.
                led_red.value(1)
                beep(morse.ERROR_FREQ, 200)
                led_red.value(0)
                last_beep = time.ticks_ms()
            time.sleep_ms(20)
        # Renamed from "Acknowledged" - that word was already doing
        # double duty for the protocol-level ACK elsewhere in this
        # firmware (see send_over_radio()/wait_for_ack()), and reusing
        # it here for a manual UI dismiss risked being read as "the
        # automatic ACK just happened," when that ACK actually went out
        # much earlier, automatically, with no user action at all.
        message_flash("SOS Dismissed", delay_ms=3000)
        return

    # Regular incoming message - auto-dismisses after a while if nobody's
    # there to see it, so the device doesn't get stuck showing a stale
    # notification indefinitely if left unattended.
    INCOMING_MSG_TIMEOUT_MS = 15_000
    summary = _summarize_incoming(entry)
    # Blank row after the sender line, matching the spacing already used
    # in the Inbox detail view for the same content.
    render_text_screen(["Msg from " + from_node, ""] + summary, "SEND=dismiss")
    beep(morse.CONFIRM_FREQ, 150)
    led_pulse(led_green, 150)
    start = time.ticks_ms()
    while True:
        evs = poll_events()
        drain_lora_rx()   # same fix as the SOS branch above - keep auto-ACKing while this is on screen
        gps.poll()
        if 'sos' in evs:
            trigger_sos()
            render_text_screen(["Msg from " + from_node, ""] + summary, "SEND=dismiss")
            start = time.ticks_ms()   # give a fresh 15s to read it after handling SOS
        elif 'transmit' in evs:
            break
        elif time.ticks_diff(time.ticks_ms(), start) >= INCOMING_MSG_TIMEOUT_MS:
            break
        time.sleep_ms(20)


def menu_inbox():
    """Review past received messages - lets you see something after its
    15-second auto-display window (or a manual dismiss) has passed.
    Newest message shown at the top. Unread items (never individually
    opened here, regardless of whether the arrival popup was seen) are
    marked with a leading '*'."""
    if not _message_history:
        message_flash("Inbox empty")
        return
    idx = 0
    while True:
        ordered = list(reversed(_message_history))   # newest first
        if not ordered:
            # Reached if the LAST message was just deleted from the
            # detail view below - the original empty-check only runs
            # once, before this loop starts, so without this the next
            # UP/DOWN press would do `% 0` and crash.
            message_flash("Inbox empty")
            return
        now = time.ticks_ms()
        items = []
        for h in ordered:
            age_s = time.ticks_diff(now, h['ts']) // 1000
            age_str = ("%ds ago" % age_s) if age_s < 60 else ("%dm ago" % (age_s // 60))
            unread_mark = "*" if not h.get('read') else " "
            sos_mark = "!" if h['type'] == 'SOS' else " "
            items.append("%s%s%s %s" % (unread_mark, sos_mark, h['from'], age_str))
        # Shows current count against the cap so the user knows they're
        # near the limit - once full, the oldest entry is silently
        # dropped to make room for each new one (see MAX_HISTORY), which
        # is otherwise invisible from inside this screen.
        render_menu("Inbox (%d/%d)" % (len(ordered), MAX_HISTORY), items, idx, "SEL=view BACK")
        ev = wait_menu_event()
        if ev == 'up':
            idx = (idx - 1) % len(ordered)
        elif ev == 'down':
            idx = (idx + 1) % len(ordered)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev == 'select':
            entry = ordered[idx]
            entry['read'] = True   # mutates the same dict stored in _message_history
            summary = _summarize_incoming(entry)
            # Blank row after the "From <node>" line, message content
            # starts on row 3 - matches the spacing used elsewhere.
            render_text_screen(["From " + entry['from'], ""] + summary, "SEL=delete BACK")
            deleted = False
            while True:
                # FIX (field testing): previously hand-rolled this loop with
                # its own poll_events()/drain_lora_rx() - it correctly kept
                # ACKing incoming packets while viewing a message, but never
                # checked _pending_incoming, so a message that arrived HERE
                # was silently queued and only actually shown once the user
                # backed out to the Inbox list. Using wait_menu_event() (the
                # same helper every other screen already uses) fixes this
                # for free - it already shows a pending incoming message and
                # returns 'redraw' once dismissed, at which point this loop
                # just re-draws its own screen, i.e. "return to where you
                # were" rather than jumping anywhere else. Bonus: this also
                # gives this screen the same 3-minute inactivity timeout
                # every other screen has, which it was previously missing
                # entirely.
                ev2 = wait_menu_event()
                if ev2 == 'back':
                    break
                elif ev2 == 'sos':
                    trigger_sos()
                elif ev2 == 'select':
                    # Per feedback: per-message delete lives HERE, in the
                    # same screen where the user is already reading the
                    # message - bulk "clear everything" stays a separate,
                    # deliberate action under Settings > Clear Data.
                    render_text_screen(["Delete this", "message?"], "SEL=yes BACK=no")
                    confirm_ev = wait_for_event()
                    if confirm_ev == 'select':
                        for i, h in enumerate(_message_history):
                            if h is entry:
                                del _message_history[i]
                                break
                        # Also remove from _pending_incoming if it's still
                        # sitting there un-popped (e.g. deleted from Inbox
                        # before its own live popup ever fired) - otherwise
                        # a message the user just deleted could still pop
                        # up moments later as if it had just arrived.
                        for i, h in enumerate(_pending_incoming):
                            if h is entry:
                                del _pending_incoming[i]
                                break
                        message_flash(["Message", "Deleted"], 1200)
                        deleted = True
                        break
                    elif confirm_ev == 'sos':
                        trigger_sos()
                render_text_screen(["From " + entry['from'], ""] + summary, "SEL=delete BACK")
            if deleted:
                idx = 0   # list composition just changed - simplest safe
                           # reset rather than trying to preserve position


# ---------------------------------------------------------------- EVENT POLLING

_btn_prev = {name: False for name in BUTTONS}
_enc_sw_prev = False
_morse_press_start = 0


def poll_events():
    """Return button-release events for this tick.
    Names: up, down, back, sos, transmit, select, morse_short, morse_long
    """
    global _enc_sw_prev, _morse_press_start
    events = []
    now = time.ticks_ms()

    while _rotation_queue:
        events.append(_rotation_queue.pop(0))

    for name, pin in BUTTONS.items():
        pressed = not pin.value()
        was_pressed = _btn_prev[name]
        if name == 'morse':
            if pressed and not was_pressed:
                _morse_press_start = now
            if (not pressed) and was_pressed:
                duration = time.ticks_diff(now, _morse_press_start)
                events.append('morse_long' if duration >= MORSE_LONG_MS else 'morse_short')
        else:
            if (not pressed) and was_pressed:
                events.append('transmit' if name == 'send' else name)
        _btn_prev[name] = pressed

    # Encoder click = SELECT (simple edge, no long-press - not needed anymore)
    enc_pressed = not encoder_sw.value()
    if (not enc_pressed) and _enc_sw_prev:
        events.append('select')
    _enc_sw_prev = enc_pressed

    return events


def wait_for_event(timeout_ms=None):
    """Block until an event happens (or timeout_ms elapses -> returns None).
    Also drives the idle 'ready' heartbeat, continuously drains the GPS
    UART (a fix acquired while composing a message isn't lost), and
    continuously drains incoming LoRa packets - an incoming message
    interrupts whatever screen is active, same principle as SOS, but SOS
    itself always takes priority over showing an incoming message.

    Blind Morse Mode (MORSE held >=1.5s) is also intercepted here, for
    the same reason SOS is: it must be reachable from literally any
    screen, not just the main menu. The mode exists specifically for a
    damaged/unreadable display, and a user in that situation has no way
    to first navigate back out of whatever submenu they're in to reach
    the one place that used to offer it. Handled centrally here (instead
    of adding a case to every submenu) so every screen gets it for free.
    Guarded by _in_blind_morse so this doesn't recursively re-launch a
    nested session when blind_morse_mode() sees its OWN "hold MORSE
    again = exit" gesture."""
    start = time.ticks_ms()
    last_heartbeat = start
    while True:
        evs = poll_events()
        gps.poll()
        drain_lora_rx()
        if 'sos' in evs:
            return 'sos'
        if 'morse_long' in evs and not _in_blind_morse:
            blind_morse_mode()
            return 'redraw'
        if _pending_incoming:
            show_incoming_message(_pending_incoming.pop(0))
            return 'redraw'   # let the caller's own loop redraw its screen fresh,
                               # rather than looping here with a stale OLED frame
        if evs:
            return evs[0]
        now = time.ticks_ms()
        if timeout_ms is not None and time.ticks_diff(now, start) >= timeout_ms:
            return None
        if time.ticks_diff(now, last_heartbeat) >= HEARTBEAT_MS:
            led_heartbeat()
            last_heartbeat = now
        time.sleep_ms(15)


def wait_menu_event():
    """Shorthand used by every submenu: 3-minute timeout -> GoHome."""
    ev = wait_for_event(timeout_ms=INACTIVITY_MENU_MS)
    if ev is None:
        raise GoHome()
    return ev


# ---------------------------------------------------------------- OLED SCREENS

def render_menu(title, items, idx, footer=""):
    """Renders a titled, scrollable list with a fixed footer row.

    FIX (panel review): the old version sliced a 5-wide window
    (items[idx-2 : idx+3]) once idx reached 2+, which at 10px per row
    (y=16,26,36,46,56) landed a 5th content row directly on the footer's
    own y=56 row - garbling both. Now capped to a 4-row window
    (y=16..46), leaving y=56 exclusively for the footer, and the window
    slides (pages) to keep the selected item in view instead of growing
    past its bounds.
    """
    oled.fill(0)
    oled.text(title, 0, 0)
    oled.hline(0, 10, 128, 1)

    WINDOW = 4   # 4 item rows (y=16..46) + reserved footer row (y=56)
    if len(items) <= WINDOW:
        start_index = 0
    else:
        start_index = idx - 1
        start_index = max(0, min(start_index, len(items) - WINDOW))
    visible = items[start_index: start_index + WINDOW]

    y = 16
    for i, item in enumerate(visible):
        real_i = start_index + i
        prefix = ">" if real_i == idx else " "
        oled.text(prefix + item, 0, y)
        y += 10

    if footer:
        oled.text(footer, 0, 56)
    oled.show()


def render_text_screen(lines, footer=""):
    """Each entry in `lines` can be a plain string (left-aligned, the
    default) or a (text, "center") tuple to horizontally center that one
    line - e.g. for a banner line like "!!! SOS !!!" among otherwise
    left-aligned rows."""
    oled.fill(0)
    y = 0
    for line in lines:
        if isinstance(line, tuple):
            text, align = line
        else:
            text, align = line, "left"
        x = max(0, (128 - len(text) * 8) // 2) if align == "center" else 0
        oled.text(text, x, y)
        y += 10
    if footer:
        oled.text(footer, 0, 56)
    oled.show()


def render_topic_screen(topic, content_lines, footer=""):
    """Same visual pattern as render_menu()'s title: underlined topic
    row, one blank row of breathing room, then content, then the footer
    on its own fixed row. Used for the composer screens (Custom Message,
    Morse Compose) so they read consistently with the list menus instead
    of looking like a different UI (panel feedback)."""
    oled.fill(0)
    oled.text(topic, 0, 0)
    oled.hline(0, 10, 128, 1)
    y = 26   # row 0-9 = topic, row 10 = underline, row 16-25 = blank spacer
    for line in content_lines:
        oled.text(line, 0, y)
        y += 10
    if footer:
        oled.text(footer, 0, 56)
    oled.show()


def message_flash(text, delay_ms=1200):
    """text can be a single string (one centered-ish line) or a list of
    strings (stacked lines) - the OLED's default font only fits ~16
    characters per line before running off the right edge, so anything
    longer (like coordinate confirmations) should be passed as a list."""
    oled.fill(0)
    if isinstance(text, str):
        oled.text(text, 0, 28)
    else:
        y = 24
        for line in text:
            oled.text(line, 0, y)
            y += 10
    oled.show()
    time.sleep_ms(delay_ms)


# ---------------------------------------------------------------- SOS (usable from anywhere)

def trigger_sos():
    render_text_screen(["", ("!!! SOS !!!", "center"), "", "Transmitting", "emergency alert"])
    for symbol in morse.SOS_PATTERN:
        if symbol == '.':
            led_red.value(1)
            beep_dot()
            led_red.value(0)
        elif symbol == '-':
            led_red.value(1)
            beep_dash()
            led_red.value(0)
        else:
            time.sleep_ms(morse.DOT_MS)
        time.sleep_ms(80)
    payload = "TYPE:SOS|MSG:EMERGENCY"
    # SOS already has its own unmistakable buzzer pattern above, so the
    # generic transmit/ack beep is skipped here (silent=True) - the LED
    # ack feedback (success/fail) still plays.
    acked = send_over_radio(payload, silent=True)
    # Reuses the same shared flash_send_result() every other send path
    # already uses - previously SOS had its own one-off "SOS TX - no ACK"
    # wording here instead of the unified "No Ack Received / Message Not
    # Sent" screen, which was both less clear and inconsistent with the
    # rest of the firmware's failure messaging.
    flash_send_result(acked, ["SOS SENT"], delay_ms=1000)


# ---------------------------------------------------------------- MESSAGE MENU

def menu_predefined():
    idx = 0
    items = [text for (_id, text) in PREDEFINED_MESSAGES]
    while True:
        render_menu("Predefined Msg", items, idx, "SEL/SEND=go BACK")
        ev = wait_menu_event()
        if ev == 'up':
            idx = (idx - 1) % len(items)
        elif ev == 'down':
            idx = (idx + 1) % len(items)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev in ('select', 'transmit'):
            msg_id, text = PREDEFINED_MESSAGES[idx]
            payload = "TYPE:PRE|ID:%s|MSG:%s" % (msg_id, text)
            acked = send_over_radio(payload)
            flash_send_result(acked, ["Sent:", text[:16]])
            return


def menu_custom_compose():
    # Char CYCLING (up/down) stays silent, per earlier feedback - but
    # both char ACCEPT (select) and char DELETE (back) now get a beep,
    # matching Morse Compose's convention. Added per follow-up feedback:
    # a space character has no visible glyph on the OLED, so without
    # audio the user has no way to confirm select/back actually
    # registered rather than the press being missed. The actual SEND
    # plays the same transmit/ack tones as every other message type.
    resumed = _prompt_resume('custom', _drafts.get('custom', ""))
    buffer = resumed if resumed is not None else ""
    char_idx = 0
    try:
        while True:
            cur_char = CHARSET[char_idx]
            render_topic_screen(
                "Custom Message",
                [
                    buffer[-16:] if buffer else "(empty)",
                    "char: [" + cur_char + "]",
                ],
                "SEL=add SEND=tx",
            )
            ev = wait_menu_event()
            if ev == 'up':
                char_idx = (char_idx - 1) % len(CHARSET)
            elif ev == 'down':
                char_idx = (char_idx + 1) % len(CHARSET)
            elif ev == 'select':
                buffer += cur_char
                beep_select_ok()
            elif ev == 'transmit':
                if buffer.strip():
                    payload = "TYPE:TXT|MSG:%s" % buffer
                    # Typing stays silent (per earlier feedback), but the
                    # actual send now gets the same transmit/ack feedback
                    # as every other message type - not silenced anymore.
                    acked = send_over_radio(payload)
                    flash_send_result(acked, ["Sent:", buffer[:16]])
                _drafts.pop('custom', None)
                return
            elif ev == 'back':
                if buffer:
                    buffer = buffer[:-1]
                    beep_delete()   # same "something was removed" cue as Morse Compose
                else:
                    _drafts.pop('custom', None)
                    return
            elif ev == 'sos':
                trigger_sos()
    except GoHome:
        _drafts['custom'] = buffer
        raise


def menu_morse_compose():
    draft = _drafts.get('morse')
    preview = (draft[1] + " " + draft[0]) if draft else ""
    resumed = _prompt_resume('morse', preview)
    symbol_buf, message = resumed if resumed is not None else ("", "")
    try:
        while True:
            render_topic_screen(
                "Morse Compose",
                [
                    "Msg: " + (message[-16:] if message else "(empty)"),
                    "Sym: " + symbol_buf,
                ],
                "SEL=dec SEND=tx",
            )
            ev = wait_menu_event()
            if ev == 'up':
                symbol_buf += '.'
                beep_dot()
            elif ev == 'down':
                symbol_buf += '-'
                beep_dash()
            elif ev == 'select':
                if symbol_buf:
                    letter = morse.decode_symbol(symbol_buf)
                    if letter == '?':
                        beep_error(times=3, ms=120)   # 3 short = invalid code
                        render_text_screen(["Invalid code:", symbol_buf, "try again"])
                        time.sleep_ms(600)
                    else:
                        message += letter
                        beep_select_ok()
                    symbol_buf = ""
            elif ev == 'transmit':
                if message.strip():
                    payload = "TYPE:MOR|MSG:%s" % message
                    acked = send_over_radio(payload)
                    flash_send_result(acked, ["Sent:", message[:16]])
                _drafts.pop('morse', None)
                return
            elif ev == 'back':
                if symbol_buf:
                    symbol_buf = ""
                    beep_delete()
                elif message:
                    message = message[:-1]
                    beep_delete()
                else:
                    _drafts.pop('morse', None)
                    return
            elif ev == 'sos':
                trigger_sos()
    except GoHome:
        _drafts['morse'] = (symbol_buf, message)
        raise


def blind_morse_mode():
    """
    No OLED needed for real use - if the display is damaged, this mode
    is reachable purely via the MORSE button and confirmed purely by
    LED + buzzer. We still draw a status screen here so the Wokwi
    simulation shows what's happening; real blind use relies only on
    the audio/LED feedback below.

    UP     = dot   (short high beep, ~100ms)
    DOWN   = dash  (long low beep, ~300ms)
    SELECT (encoder click) = decode current symbol into a letter
    BACK   = delete last symbol/letter (two short beeps)
    SEND   = decode & transmit the whole message (double beep + solid
             green while transmitting, per project feedback) - stays
             in this mode afterward and does NOT exit, whether or not
             there was anything to send. See _blind_morse_loop() for why.
    Hold MORSE again = the ONLY way to exit this mode (confirmed via
             beep_ready() - the same cue used on entry, so the same
             sound means "mode transition happened" both ways)
    """
    global _in_blind_morse
    symbol_buf, message = "", ""
    render_text_screen(["BLIND MORSE MODE", "(buzzer only)", "", "Hold MORSE=exit"])
    # Confirm "ready to enter Morse" via LEDs + buzzer, since this is the
    # sole confirmation available if the OLED is the thing that's damaged.
    # No draft-save/resume here (unlike Custom Text / Morse Compose) - a
    # Blind Morse user already knows the code well enough to just retype
    # a message if a timeout discards it, so that extra complexity isn't
    # worth adding to the one mode meant to stay as simple as possible.
    led_pulse(led_green, 150)
    beep_ready()
    _in_blind_morse = True   # tell wait_for_event() not to auto-launch a NESTED blind
                              # mode session when it sees our own "hold MORSE=exit" event
    try:
        _blind_morse_loop(symbol_buf, message)
    finally:
        _in_blind_morse = False   # always clear, even if a 3-min GoHome fires mid-mode


def _blind_morse_loop(symbol_buf, message):
    while True:
        ev = wait_menu_event()
        if ev == 'up':
            symbol_buf += '.'
            beep_dot()
        elif ev == 'down':
            symbol_buf += '-'
            beep_dash()
        elif ev == 'select':
            if symbol_buf:
                letter = morse.decode_symbol(symbol_buf)
                if letter == '?':
                    beep_error(times=3, ms=120)
                    led_red.value(1)
                    time.sleep_ms(2000)
                    led_red.value(0)
                else:
                    message += letter
                    beep_select_ok()
                symbol_buf = ""
        elif ev == 'back':
            if symbol_buf:
                symbol_buf = ""
            elif message:
                message = message[:-1]
            beep_delete()
        elif ev == 'transmit':
            # FIX (safety, field feedback): SEND must NEVER exit this
            # mode, sent or not. Previously this returned unconditionally
            # here, so a user who pressed SEND before entering any morse
            # - or right after a successful send - was silently ejected,
            # with no audio cue distinguishing "message sent" from "you
            # just left blind mode." For someone relying on this mode
            # BECAUSE the screen is damaged, that's a real risk: they'd
            # have no way to know they're no longer here, and further
            # dot/dash presses would silently do something else entirely
            # (e.g. navigate whatever menu they've unknowingly landed
            # on). The hold-MORSE gesture below is now the ONLY exit.
            if message.strip():
                payload = "TYPE:MOR|MSG:%s" % message
                send_over_radio(payload)
                message = ""   # clear so a later SEND doesn't resend the
                                 # same old content - start fresh, same
                                 # mode, same session
            else:
                beep_error(times=1, ms=120)   # nothing to send - short cue, NOT an exit
        elif ev == 'morse_long':
            beep_ready()   # NOT beep_error() - a deliberate, successful
                             # exit isn't an error; reusing the entry cue
                             # keeps "mode transition" sounding consistent
            return
        elif ev == 'sos':
            trigger_sos()
        if ev in ('redraw', 'sos'):
            # Something else (an incoming message popup, or trigger_sos()'s
            # own full-screen takeover) just drew over this screen -
            # redraw our own status screen so it doesn't sit there
            # indefinitely. Purely cosmetic for a sighted user testing
            # with a working display; functionally irrelevant for actual
            # blind use, since nothing here depends on the OLED at all.
            render_text_screen(["BLIND MORSE MODE", "(buzzer only)", "", "Hold MORSE=exit"])


def menu_messages():
    idx = 0
    items = ["Predefined", "Custom Text", "Morse Code"]
    while True:
        render_menu("Message Menu", items, idx, "SEL=open BACK")
        ev = wait_menu_event()
        if ev == 'up':
            idx = (idx - 1) % len(items)
        elif ev == 'down':
            idx = (idx + 1) % len(items)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev == 'select':
            if idx == 0:
                menu_predefined()
            elif idx == 1:
                menu_custom_compose()
            elif idx == 2:
                menu_morse_compose()


# ---------------------------------------------------------------- LOCATION MENU

def acquire_gps_fix_interactive(action_label="Locating"):
    """
    Non-blocking GPS acquisition screen, used for BOTH 'Send Live GPS' and
    'Save Location'. This deliberately does NOT just block on a timeout -
    a real cold-start fix can take up to ~5 minutes, and this device's
    most critical function (SOS) must never have a blind spot that long,
    self-imposed or not. Every loop tick still runs through the normal
    wait_for_event() machinery, so SOS fires immediately if pressed, and
    BACK lets the user cancel the search entirely.

    Returns (lat, lon, fix_time) once a fix is found - fix_time is the
    "DD/MM HH:MM LKT" string from gps.get_cached_fix_time(), captured
    HERE and returned directly rather than left for the caller to fetch
    afterward. That matters now: the finally-block below puts the GPS
    back to sleep on the way out, which invalidates the cached fix
    (time included) as part of the same cleanup - a caller that tried
    to call get_cached_fix_time() itself after this function returns
    would always get None, silently losing the TIME field on every
    single "Send Live GPS" from here on. Returns None (not a tuple) if
    the user cancelled.

    PSM: wakes the GPS on entry and puts it back to sleep on every exit
    path (fix found, user cancelled, or anything else) via try/finally -
    GPS is only ever awake while one of these two flows is actually
    open, asleep everywhere else. One visible side effect worth knowing:
    Location[OK] on the Location menu will revert to Location[no fix]
    shortly after you leave here, even right after a successful send -
    that's intentional, not a bug. The fix genuinely stops being current
    the moment the module goes back to sleep, and letting a stale "OK"
    linger is exactly the bug an earlier field test already caught once
    (see has_fix()'s staleness handling in gps_driver.py). The send
    confirmation screen itself is the "yes, this worked" feedback; the
    menu title answers a different question - "is a fix current right
    now" - and once asleep, the honest answer is no.
    """
    gps.wake()
    try:
        start = time.ticks_ms()
        while True:
            if gps.has_fix():
                lat, lon = gps.get_cached_fix()
                fix_time = gps.get_cached_fix_time()   # captured NOW, before
                                                          # the finally block's
                                                          # sleep() invalidates it
                return lat, lon, fix_time
            elapsed_s = time.ticks_diff(time.ticks_ms(), start) // 1000
            sat_count = gps.get_satellite_count()
            render_text_screen(
                [
                    action_label + "...",
                    "%dm%02ds (~5min)" % (elapsed_s // 60, elapsed_s % 60),
                    "Sats in view: %d" % sat_count,
                    "",
                    "SOS still works",
                ],
                "BACK=cancel",
            )
            ev = wait_for_event(timeout_ms=1000)   # redraw ~every second either way
            if ev == 'sos':
                trigger_sos()
            elif ev == 'back':
                return None
            # any other event, or a plain timeout tick - just loop and redraw
    finally:
        gps.sleep()


def _slot_menu_items():
    return ["%s [%s]" % (name, "set" if gps.has_location(name) else "--") for name in SLOT_NAMES]


def menu_send_saved_location():
    idx = 0
    while True:
        render_menu("Send Saved Loc", _slot_menu_items(), idx, "SEL/SEND=go BACK")
        ev = wait_menu_event()
        if ev == 'up':
            idx = (idx - 1) % len(SLOT_NAMES)
        elif ev == 'down':
            idx = (idx + 1) % len(SLOT_NAMES)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev in ('select', 'transmit'):
            slot = SLOT_NAMES[idx]
            if not gps.has_location(slot):
                beep_error(times=3, ms=120)
                message_flash(slot + " is empty!")
                continue
            lat, lon = gps.get_location(slot)
            payload = "TYPE:LOC|SLOT:%s|LAT:%.5f|LON:%.5f" % (slot, lat, lon)
            acked = send_over_radio(payload)
            flash_send_result(acked, ["Sent:", slot])


def menu_save_location():
    idx = 0
    while True:
        render_menu("Save Location", _slot_menu_items(), idx, "SEL/SEND=go BACK")
        ev = wait_menu_event()
        if ev == 'up':
            idx = (idx - 1) % len(SLOT_NAMES)
        elif ev == 'down':
            idx = (idx + 1) % len(SLOT_NAMES)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev in ('select', 'transmit'):
            slot = SLOT_NAMES[idx]
            fix = acquire_gps_fix_interactive("Saving " + slot)
            if fix is None:
                continue   # user cancelled with BACK - stay on the slot list
            lat, lon, _fix_time = fix   # fix_time unused here - saved
                                          # locations don't currently
                                          # store a timestamp
            if gps.save_location(slot, lat, lon):
                message_flash(["Saved " + slot + ":", "%.4f,%.4f" % (lat, lon)])
            else:
                beep_error(times=3, ms=120)
                message_flash("Save failed!")


def menu_location():
    idx = 0
    items = ["Send Live GPS", "Send Saved Loc", "Save Location"]
    # FIX (field testing): this screen shows a LIVE hardware status
    # ("OK"/"no fix") in its own title, unlike other menus whose content
    # doesn't change while sitting idle. wait_menu_event() blocks
    # indefinitely until a real button/SOS/message event - so if the fix
    # goes stale while the user is just looking at this screen (not
    # pressing anything), the title kept showing the OLD status until
    # something happened to force a redraw. has_fix() itself was already
    # correct (proven by the very next screen, "Finding you", correctly
    # showing no fix) - only the DISPLAY wasn't proactively re-checking.
    # Fixed by polling every ~1s (same pattern acquire_gps_fix_interactive()
    # already uses) while still tracking real inactivity time separately,
    # so the normal 3-minute idle-to-home behaviour is unchanged - only
    # genuine button/SOS/message events reset that clock, not these
    # periodic redraw ticks.
    idle_start = time.ticks_ms()
    while True:
        gps_status = "OK" if gps.has_fix() else "no fix"
        # No space before "[" - "Location [no fix]" is 17 chars (one over
        # the 16-char row limit), which silently clipped the closing "]".
        # "Location[no fix]" is exactly 16.
        render_menu("Location[%s]" % gps_status, items, idx, "SEL/SEND=go BACK")
        ev = wait_for_event(timeout_ms=1000)
        if ev is None:
            if time.ticks_diff(time.ticks_ms(), idle_start) >= INACTIVITY_MENU_MS:
                raise GoHome()
            continue   # just a redraw tick - loop back, no real event happened
        idle_start = time.ticks_ms()   # a real event happened - reset the idle clock
        if ev == 'up':
            idx = (idx - 1) % len(items)
        elif ev == 'down':
            idx = (idx + 1) % len(items)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev in ('select', 'transmit'):
            if idx == 0:
                fix = acquire_gps_fix_interactive("Finding you")
                if fix is None:
                    continue   # cancelled with BACK
                # fix_time comes from the return tuple itself, captured
                # BEFORE acquire_gps_fix_interactive()'s own sleep()-on-exit
                # invalidated it - a separate gps.get_cached_fix_time()
                # call here (the old approach) would now always return
                # None, since by this point the GPS has already gone
                # back to sleep and cleared its cached fix. Send Live GPS
                # only, since that's the flow where "when was this
                # actually taken" is meaningful; Send Saved Loc's
                # coordinates don't currently carry a save-time to show.
                lat, lon, fix_time = fix
                payload = "TYPE:GPS|LAT:%.5f|LON:%.5f" % (lat, lon)
                sent_lines = ["Sent GPS loc:", "%.5f,%.5f" % (lat, lon)]
                if fix_time:
                    payload += "|TIME:%s" % fix_time
                    sent_lines.append(fix_time)
                acked = send_over_radio(payload)
                flash_send_result(acked, sent_lines, delay_ms=1800)
            elif idx == 1:
                menu_send_saved_location()
            elif idx == 2:
                menu_save_location()


# ---------------------------------------------------------------- SETTINGS MENU
# Config-only, by design - Predefined/Custom Messages and Inbox stay
# exactly where they are (under Send Message / on the main menu), not
# moved in here. Those are core, safety-critical functions for this
# device; adding a navigation layer in front of them would work against
# the same "reachable fast, under stress" reasoning used to justify SOS
# and Blind Morse being available from anywhere.

def menu_settings():
    idx = 0
    items = ["Brightness", "Encoder Dir", "Device Info", "Clear Data", "Survey"]
    while True:
        render_menu("Settings", items, idx, "SEL=open BACK")
        ev = wait_menu_event()
        if ev == 'up':
            idx = (idx - 1) % len(items)
        elif ev == 'down':
            idx = (idx + 1) % len(items)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev == 'select':
            if idx == 0:
                menu_brightness()
            elif idx == 1:
                menu_encoder_direction()
            elif idx == 2:
                menu_device_info()
            elif idx == 3:
                menu_clear_data()
            elif idx == 4:
                menu_survey()


def menu_brightness():
    """Live-preview: each UP/DOWN press applies the new level immediately
    so the user SEES the effect while adjusting, rather than guessing and
    confirming blind. Only persisted to flash on exit (BACK) - stepping
    through levels while deciding doesn't wear out flash with a write
    per keypress."""
    try:
        idx = BRIGHTNESS_LEVELS.index(_settings['brightness'])
    except ValueError:
        idx = len(BRIGHTNESS_LEVELS) - 1   # persisted value doesn't match a
                                             # known level (e.g. settings file
                                             # from an older version) - default
                                             # to brightest rather than guess
    while True:
        render_text_screen(
            ["Brightness", "", "Level %d of %d" % (idx + 1, len(BRIGHTNESS_LEVELS))],
            "UP/DN=adj BACK",
        )
        ev = wait_menu_event()
        if ev == 'up':
            idx = min(idx + 1, len(BRIGHTNESS_LEVELS) - 1)
            _apply_brightness(BRIGHTNESS_LEVELS[idx])
        elif ev == 'down':
            idx = max(idx - 1, 0)
            _apply_brightness(BRIGHTNESS_LEVELS[idx])
        elif ev == 'back':
            _settings['brightness'] = BRIGHTNESS_LEVELS[idx]
            _save_settings()
            return
        elif ev == 'sos':
            trigger_sos()


def menu_encoder_direction():
    global ENCODER_DIRECTION_INVERTED
    while True:
        state = "Inverted" if ENCODER_DIRECTION_INVERTED else "Normal"
        render_text_screen(
            ["Encoder Dir", "", "Now: " + state, "SEL=toggle"],
            "BACK=exit",
        )
        ev = wait_menu_event()
        if ev == 'select':
            ENCODER_DIRECTION_INVERTED = not ENCODER_DIRECTION_INVERTED
            _settings['encoder_inverted'] = ENCODER_DIRECTION_INVERTED
            _save_settings()
            beep_select_ok()
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()


def _device_info_lines():
    """Built fresh on every redraw so the Noise row is a live reading.
    RSSI/SNR are from the last packet received (any type, ACKs included);
    Noise is the channel level RIGHT NOW (SX1278 RegRssiValue) - with
    nobody transmitting nearby it's the noise/interference floor, which
    sets how weak a signal the receiver can still decode. A clean
    channel reads roughly -100 to -115 dBm; much higher means local
    interference or self-noise from nearby electronics is costing range."""
    rssi_str = ("%d dBm" % _last_rssi) if _last_rssi is not None else "--"
    snr_str = ("%.1f dB" % _last_snr) if _last_snr is not None else "--"
    noise_str = "--"
    if _lora_ready:
        try:
            noise_str = "%d dBm" % lora.get_channel_rssi()
        except Exception:
            pass
    return [
        "Node ID: " + NODE_ID,
        "%.3fMHz %ddBm" % (LORA_FREQUENCY_MHZ, LORA_TX_DBM_EFFECTIVE),
        "RSSI: " + rssi_str,
        "SNR: " + snr_str,
        "Noise: " + noise_str,
    ]


def menu_device_info():
    # render_text_screen used instead of render_topic_screen: this
    # screen is reachable only via Settings > Device Info, so the
    # explicit "Device Info" heading + blank-gap layout isn't essential
    # context, and dropping it leaves more row budget for the content.
    render_text_screen(_device_info_lines(), "BACK=exit")
    last_input = time.ticks_ms()
    while True:
        # Refreshes about once a second so the Noise row is live. Still
        # goes through wait_for_event() (draining, SOS, incoming-message
        # popups all handled there), but that call has no idle timeout of
        # its own, so the same 3-minute inactivity rule every other
        # screen has is applied by hand here.
        ev = wait_for_event(timeout_ms=1000)
        if ev == 'back':
            return
        if ev == 'sos':
            trigger_sos()
        if ev is None:
            if time.ticks_diff(time.ticks_ms(), last_input) >= INACTIVITY_MENU_MS:
                raise GoHome()
        else:
            last_input = time.ticks_ms()
        render_text_screen(_device_info_lines(), "BACK=exit")


# ---------------------------------------------------------------- SURVEY MODE
# Numbered-probe link survey (logic in survey.py, fully PC-tested). One node
# runs "Run TX", the other "Run RX"; both log every packet attempt to
# survey_log.csv with the raw RSSI/SNR registers, so a location where
# nothing gets through still produces data on both ends. Survey packets
# (SVY/SVA) never reach the inbox and never trigger the normal ACK. SOS and
# Blind Morse keep working during a run: wait_for_event() still intercepts
# them. NOTE: TX mode transmits a probe every few seconds - confirm the
# permitted power/duty cycle and site permission before running outdoors.

SURVEY_FILE = "survey_log.csv"
SURVEY_MIN_FREE_BYTES = 16 * 1024


def _survey_on_packet(text):
    """Called from handle_incoming_packet() for every SVY/SVA packet. Outside
    an active run they are simply ignored."""
    if not _survey_active:
        return
    parsed = survey.parse(text)
    if parsed is None:
        return
    _survey_q.append((parsed[0], parsed[1], _rx_rssi_raw, _rx_snr_raw,
                      time.ticks_ms()))
    if len(_survey_q) > 16:
        _survey_q.pop(0)


def _survey_take(tag):
    for i in range(len(_survey_q)):
        if _survey_q[i][0] == tag:
            t = _survey_q.pop(i)
            return (t[1], t[2], t[3], t[4])      # fields, rssi_raw, snr_raw, t_rx
    return None


class _SurveyIO:
    """Adapter between survey.py's run engines and this firmware."""

    def now(self):
        return time.ticks_ms()

    def diff(self, a, b):
        return time.ticks_diff(a, b)

    def service(self, ms):
        ev = wait_for_event(timeout_ms=ms)
        if ev == 'back':
            return survey.STOP
        if ev == 'sos':
            trigger_sos()
            return survey.REDRAW
        if ev == 'redraw':
            return survey.REDRAW
        return None

    def send(self, text):
        ok = True
        try:
            lora.send(text)
        except Exception as e:
            print("[SURVEY] send failed:", e)
            ok = False
        lora.recv()          # always return to listening
        return ok

    def idle_raw(self):
        try:
            return lora.get_channel_rssi_raw()
        except Exception:
            return None

    def take_probe(self):
        return _survey_take("SVY")

    def take_ack(self):
        return _survey_take("SVA")

    def progress(self, view):
        _survey_render(view)


def _survey_dbm(raw):
    return "--" if raw is None else "%d" % lora.rssi_from_raw(raw)


def _survey_render(v):
    idle = "Idle: %s dBm" % _survey_dbm(v['idle_raw'])
    if v['role'] == 'T':
        lines = ["SURVEY TX L%02d" % v['loc'],
                 "Sent %d/%d" % (v['sent'], v['n']),
                 "ACK %d Lost %d" % (v['acked'], v['sent'] - v['acked']),
                 "RSSI: %s dBm" % _survey_dbm(v['ack_rssi_raw']),
                 idle]
    else:
        n = v['n']
        snr = "--" if v['snr_raw'] is None else "%.1f" % lora.snr_from_raw(v['snr_raw'])
        lines = ["SURVEY RX L%02d" % v['loc'],
                 "Got %d/%s #%d" % (v['rx'], n if n > 0 else "?", v['seq']),
                 "RSSI: %s dBm" % _survey_dbm(v['rssi_raw']),
                 "SNR: %s dB" % snr,
                 idle]
    render_text_screen(lines, "BACK=stop")


def _survey_cfg():
    """Settings with sanity checks (a corrupted settings file must not be
    able to break a run)."""
    loc = _settings.get('survey_loc', 1)
    n = _settings.get('survey_n', 50)
    if not isinstance(loc, int) or loc < 1 or loc > 99:
        loc = 1
    if n not in survey.PROBE_COUNTS:
        n = 50
    return loc, n


def _survey_save(role, res, run, loc, n, period_ms):
    """One flash write per run. The same lines are echoed to the shell as a
    second copy. Returns True if the file write succeeded."""
    cfg = {}
    try:
        cfg = lora.get_config()
    except Exception as e:
        print("[SURVEY] config read failed:", e)
    lat = lon = gtime = ""
    try:
        if gps.has_fix():
            lat, lon = gps.get_cached_fix()
            gtime = (gps.get_cached_fix_time() or "").replace(" ", "_")
    except Exception:
        pass
    st = res['stats']
    pairs = [("run", run), ("node", NODE_ID), ("role", role), ("loc", loc),
             ("n", n), ("period_ms", period_ms), ("probe_len", survey.PROBE_LEN),
             ("done", 1 if res['done'] else 0), ("fw", FW_TAG),
             ("ver", FIRMWARE_VERSION)]
    for k in ('freq_mhz', 'bw_hz', 'sf', 'cr', 'tx_dbm', 'preamble'):
        pairs.append((k, cfg.get(k, "")))
    for k in ('sync', 'cfg1', 'cfg2', 'cfg3', 'pa', 'pa_dac', 'lna'):
        pairs.append((k, ("0x%02x" % cfg[k]) if k in cfg else ""))
    pairs += [("lat", lat), ("lon", lon), ("gps_time", gtime)]
    for k in sorted(st):
        if k != 'rssi_raws':
            pairs.append(("n_seen" if k == 'n' else k, "" if st[k] is None else st[k]))
    meta = survey.meta_line(pairs)

    ok = True
    try:
        sv = os.statvfs("/")
        if sv[0] * sv[3] < SURVEY_MIN_FREE_BYTES:
            raise OSError("flash nearly full")
        survey.append_run(SURVEY_FILE, meta, res['rows'])
    except Exception as e:
        print("[SURVEY] save failed:", e)
        ok = False
    print(survey.csv_header())
    print(meta)
    for r in res['rows']:
        print(survey.csv_line(r))
    return ok


def _survey_confirm_tx(loc, n, period_ms):
    while True:
        render_text_screen(["TX run L%02d" % loc, "%d probes" % n,
                            "1 per %d s" % (period_ms // 1000), "Radio will TX"],
                           "SEND=go BACK")
        ev = wait_menu_event()
        if ev == 'transmit':
            return True
        if ev == 'back':
            return False
        if ev == 'sos':
            trigger_sos()


def _survey_finish_screen(role, res, loc, n, run, saved):
    st = res['stats']
    state = "DONE" if res['done'] else "STOP"
    if role == 'T':
        pct = survey.pdr_percent(st['acked'], st['sent'])
        lines = ["TX %s L%02d" % (state, loc),
                 "Sent %d ACK %d" % (st['sent'], st['acked']),
                 "ACK rate %s%%" % ("--" if pct is None else pct)]
    else:
        pct = survey.pdr_percent(st['rx'], st['n'])
        med = st.get('rssi_med_raw')
        lines = ["RX %s L%02d" % (state, loc),
                 "Got %d/%s" % (st['rx'], st['n'] if st['n'] > 0 else "?"),
                 "PDR %s%%" % ("--" if pct is None else pct),
                 "Med RSSI: %s" % _survey_dbm(None if med is None else int(med))]
    lines.append("Saved: run %d" % run if saved else "SAVE FAILED")
    while True:
        render_text_screen(lines, "BACK=exit")
        ev = wait_menu_event()
        if ev in ('back', 'select'):
            return
        if ev == 'sos':
            trigger_sos()


def survey_run(role):
    global _survey_active
    if not _lora_ready:
        message_flash(["Radio not ready", "Cannot survey"], 1500)
        return
    loc, n = _survey_cfg()
    period = survey.PROBE_PERIOD_MS
    if role == 'T' and not _survey_confirm_tx(loc, n, period):
        return
    _settings['survey_run'] = _settings.get('survey_run', 0) + 1
    _save_settings()
    run = _settings['survey_run']
    del _survey_q[:]
    gc.collect()
    _survey_active = True
    res = None
    try:
        if role == 'T':
            res = survey.run_tx(_SurveyIO(), NODE_ID, run, loc, n, period)
        else:
            res = survey.run_rx(_SurveyIO(), NODE_ID, run, loc)
    except Exception as e:
        print("[SURVEY] run aborted:", e)
        message_flash(["Survey error", str(e)[:16]], 2000)
    finally:
        _survey_active = False
        try:
            lora.recv()
        except Exception:
            pass
    if res is None:
        return
    saved = _survey_save(role, res, run, loc, n, period)
    if saved:
        beep_ack_success()
    else:
        beep_error()
    _survey_finish_screen(role, res, loc, n, run, saved)


def _survey_edit_loc():
    loc, _ = _survey_cfg()
    while True:
        render_text_screen([("LOCATION ID", "center"), "", ("%02d" % loc, "center")],
                           "UP/DN=chg BACK")
        ev = wait_menu_event()
        if ev == 'up':
            loc = loc % 99 + 1
        elif ev == 'down':
            loc = (loc - 2) % 99 + 1
        elif ev == 'sos':
            trigger_sos()
        elif ev == 'back':
            _settings['survey_loc'] = loc
            _save_settings()
            return


def _survey_cycle_count():
    _, n = _survey_cfg()
    counts = survey.PROBE_COUNTS
    _settings['survey_n'] = counts[(counts.index(n) + 1) % len(counts)]
    _save_settings()


def _survey_log_menu():
    while True:
        try:
            size = os.stat(SURVEY_FILE)[6]
        except OSError:
            size = 0
        try:
            sv = os.statvfs("/")
            free = (sv[0] * sv[3]) // 1024
        except Exception:
            free = -1
        render_text_screen(["Survey log", "Size: %d B" % size, "Free: %d KB" % free],
                           "SEL=clear BACK")
        ev = wait_menu_event()
        if ev == 'back':
            return
        if ev == 'sos':
            trigger_sos()
        elif ev == 'select':
            render_text_screen(["Clear log?", "Cannot undo"], "SEND=yes BACK")
            while True:
                ev2 = wait_menu_event()
                if ev2 == 'transmit':
                    try:
                        os.remove(SURVEY_FILE)
                    except OSError:
                        pass
                    message_flash("Log cleared", 1000)
                    break
                if ev2 == 'back':
                    break
                if ev2 == 'sos':
                    trigger_sos()
                    render_text_screen(["Clear log?", "Cannot undo"], "SEND=yes BACK")


def menu_survey():
    idx = 0
    while True:
        loc, n = _survey_cfg()
        items = ["Run TX", "Run RX", "Loc ID: %02d" % loc, "Probes: %d" % n,
                 "Log / Clear"]
        render_menu("Survey", items, idx, "SEL=open BACK")
        ev = wait_menu_event()
        if ev == 'up':
            idx = (idx - 1) % len(items)
        elif ev == 'down':
            idx = (idx + 1) % len(items)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev == 'select':
            if idx == 0:
                survey_run('T')
            elif idx == 1:
                survey_run('R')
            elif idx == 2:
                _survey_edit_loc()
            elif idx == 3:
                _survey_cycle_count()
            elif idx == 4:
                _survey_log_menu()


def menu_clear_data():
    idx = 0
    items = ["Clear Locations", "Clear Msg Hist"]
    while True:
        render_menu("Clear Data", items, idx, "SEL=go BACK=exit")
        ev = wait_menu_event()
        if ev == 'up':
            idx = (idx - 1) % len(items)
        elif ev == 'down':
            idx = (idx + 1) % len(items)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev == 'select':
            if idx == 0:
                menu_clear_locations()
            elif idx == 1:
                _confirm_clear_history()


def menu_clear_locations():
    """Per-slot clear, with a "Clear All" entry at the end - per
    feedback, since there are only 3 slots total, delete-one-by-one
    makes more sense as the primary flow than an all-or-nothing wipe,
    with the bulk option still available as the last item in the list."""
    idx = 0
    while True:
        items = list(SLOT_NAMES) + ["Clear All"]
        render_menu("Clear Locations", items, idx, "SEL=go BACK=exit")
        ev = wait_menu_event()
        if ev == 'up':
            idx = (idx - 1) % len(items)
        elif ev == 'down':
            idx = (idx + 1) % len(items)
        elif ev == 'back':
            return
        elif ev == 'sos':
            trigger_sos()
        elif ev == 'select':
            if idx == len(items) - 1:   # "Clear All"
                render_text_screen(["Clear ALL saved", "locations?"], "SEL=yes BACK=no")
                confirm = wait_for_event()
                if confirm == 'select':
                    ok = gps.clear_locations()
                    message_flash(["Locations", "Cleared"] if ok else "Clear Failed", 1200)
                    return   # nothing left to browse - back to Clear Data
                elif confirm == 'sos':
                    trigger_sos()
            else:
                slot = items[idx]
                if not gps.has_location(slot):
                    # Per feedback: no point confirming a delete of
                    # something that doesn't exist - just say so plainly
                    # instead of asking "Clear Home2?" for an empty slot,
                    # which reads as if there's something there to lose.
                    message_flash(["No Saved Loc", "in " + slot], 1200)
                    continue
                render_text_screen(["Clear " + slot + "?"], "SEL=yes BACK=no")
                confirm = wait_for_event()
                if confirm == 'select':
                    ok = gps.clear_location(slot)
                    message_flash([slot, "Cleared"] if ok else [slot, "Clear Failed"], 1200)
                elif confirm == 'sos':
                    trigger_sos()


def _confirm_clear_history():
    render_text_screen(["Clear ALL msg", "history?"], "SEL=yes BACK=no")
    ev = wait_for_event()
    if ev == 'select':
        _message_history.clear()
        _pending_incoming.clear()
        message_flash("History Cleared", 1200)
    elif ev == 'sos':
        trigger_sos()


# ---------------------------------------------------------------- SLEEP / IDLE


def enter_sleep_mode():
    """
    30s idle at the main menu -> turn the OLED off and drop into a
    low-poll loop, 'waiting for an incoming message from the other node'.
    The LoRa radio itself stays in RX_CONTINUOUS the whole time (that's
    hardware state, unaffected by this software sleep loop) - and
    drain_lora_rx() is still polled here, so a message arriving while
    "asleep" wakes the device and displays normally via the same
    show_incoming_message() flow used everywhere else, instead of
    silently sitting unprocessed (and un-ACKed) until the next button press.
    """
    oled.poweroff()
    led_red.value(0)
    led_green.value(0)
    while True:
        evs = poll_events()
        if evs:
            # BUG FIX: previously just did `if poll_events(): break`,
            # which consumed and discarded the actual event list - a SOS
            # press here woke the device but the press itself vanished,
            # silently breaking "SOS always wins, from any screen" for
            # the one screen where a stressed user is most likely to
            # reach for it first (grabbing the device out of standby).
            oled.poweron()
            if 'sos' in evs:
                trigger_sos()
            elif 'morse_long' in evs:
                # Same swallow-bug pattern as the SOS fix above, same
                # fix: don't just wake and discard the event - a user
                # reaching for the device specifically because the
                # display is damaged is exactly the user who can't see
                # well enough to press MORSE a second time once awake.
                blind_morse_mode()
            break
        gps.poll()
        drain_lora_rx()
        if _pending_incoming:
            oled.poweron()
            show_incoming_message(_pending_incoming.pop(0))
            oled.poweroff()
            continue
        time.sleep_ms(100)   # slower poll while "asleep"
    oled.poweron()


# ---------------------------------------------------------------- MAIN MENU / ENTRY

def main_menu():
    idx = 0
    while True:
        unread = sum(1 for h in _message_history if not h.get('read'))
        items = ["Send Message", "Location", "Inbox [%d]" % unread, "Settings"]
        # "SEL=open  SOS=alert" (20 chars) was silently clipped past the
        # ~16-char-per-row font limit - shortened so it renders in full.
        # Kept deliberately even though SOS already works from every
        # screen: the main menu is the one screen every user passes
        # through repeatedly (boot, every 3-min timeout-home, every
        # wake-from-sleep), so reinforcing "SOS always works" here earns
        # its row even though it's technically redundant with the
        # underlying global behaviour.
        render_menu("%s EMERGENCY" % NODE_ID, items, idx, "SEL=open SOS=go")
        ev = wait_for_event(timeout_ms=INACTIVITY_SLEEP_MS)
        if ev is None:
            enter_sleep_mode()
            continue
        if ev == 'up':
            idx = (idx - 1) % len(items)
        elif ev == 'down':
            idx = (idx + 1) % len(items)
        elif ev == 'sos':
            trigger_sos()
        elif ev == 'morse_short':
            menu_morse_compose()
        # NOTE: no 'morse_long' case needed here anymore - wait_for_event()
        # now intercepts it centrally (see its docstring) so Blind Morse
        # Mode is reachable from every screen, not just this one.
        elif ev == 'select':
            if idx == 0:
                menu_messages()
            elif idx == 1:
                menu_location()
            elif idx == 2:
                menu_inbox()
            elif idx == 3:
                menu_settings()


# ---------------------------------------------------------------- BOOT SELF-TEST

def _check_oled():
    return True   # already initialized successfully to have gotten this far


def _check_buttons():
    return True   # no fault-detectable state without a live press


def _check_rotary():
    return True


def _check_leds():
    led_pulse(led_red, 80)
    led_pulse(led_green, 80)
    return True


def _check_buzzer():
    beep(morse.READY_FREQ, 80)
    return True


def _check_lora():
    global _lora_ready
    try:
        lora.begin()          # reads RegVersion over SPI - real presence check
        lora.recv()            # start listening immediately - the radio spends
                                # almost all its time in RX mode, only briefly
                                # switching to TX to send something
        _lora_ready = True
        return True
    except LoRaError as e:
        print("[LoRa] begin failed:", e)
        return False
    except Exception as e:
        print("[LoRa] unexpected error:", e)
        return False


def _check_gps():
    # Not waiting for a full valid fix here (real cold-start GPS fixes can
    # take 30s+ outdoors, far too long to block boot) - just confirming the
    # module is present and actively transmitting *something* on UART.
    start = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), start) < 1500:
        if _gps_uart.any():
            return True
        time.sleep_ms(20)
    return False


SELF_TEST_ITEMS = [
    ("OLED", _check_oled),
    ("Buttons", _check_buttons),
    ("Rotary", _check_rotary),
    ("LEDs", _check_leds),
    ("Buzzer", _check_buzzer),
    ("LoRa", _check_lora),
    ("GPS", _check_gps),
]


def boot_self_test():
    lines = ["%s - LoRa Dev" % NODE_ID, "Starting..."]
    render_text_screen(lines)
    time.sleep_ms(500)
    for name, check_fn in SELF_TEST_ITEMS:
        ok = check_fn()
        if ok:
            lines.append("OK " + name)
            render_text_screen(lines[-6:])
            time.sleep_ms(200)
        else:
            beep_error(times=3, ms=200)
            render_text_screen([name.upper() + " ERROR", "", "Press SEND to", "Continue"])
            while True:
                # FIX: previously a bare poll_events() loop with no
                # drain_lora_rx()/pending-incoming handling at all - if an
                # earlier self-test step (e.g. LoRa) already passed and a
                # LATER one (e.g. GPS) then fails, the radio is fully live
                # here and any incoming message would go completely
                # unhandled - not even ACKed - while stuck on this screen.
                # Deliberately wait_for_event() and NOT wait_menu_event():
                # boot_self_test() runs before main()'s try/except GoHome,
                # so the exception-raising 3-min-timeout variant would
                # crash an uncaught boot instead of gracefully going home.
                ev = wait_for_event()
                if ev == 'transmit':
                    break
                if ev == 'sos':
                    trigger_sos()
                    render_text_screen([name.upper() + " ERROR", "", "Press SEND to", "Continue"])
            lines.append("SKIP " + name)
            render_text_screen(lines[-6:])
            time.sleep_ms(200)
    # PSM: now that the self-test above has already confirmed presence
    # (which needs to see genuine NMEA chatter - sleeping any earlier
    # would make that check fail even on a perfectly working module),
    # put the GPS to low power immediately. It stays asleep by default
    # from here on, waking only for the duration of an actual Send Live
    # GPS / Save Location flow (see acquire_gps_fix_interactive()).
    gps.sleep()
    render_text_screen(lines[-5:] + ["Ready"])
    beep(morse.CONFIRM_FREQ, 150)
    time.sleep_ms(600)


def main():
    boot_self_test()
    while True:
        try:
            main_menu()
        except GoHome:
            pass   # unwound from a 3-min timeout anywhere -> restart at main menu


if __name__ == '__main__':
    main()
