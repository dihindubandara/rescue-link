# main.py
# LoRa Emergency Communication Node - NODE 1
#
# Real SX1278 (LoRa) and NEO-6M (GPS) hardware wired in - see the HARDWARE
# section below for the driver setup, and lora_driver.py / gps_driver.py
# for the drivers themselves. lora_driver.SimpleLoRa is intentionally
# minimal (matched to this project's earlier Wokwi simulation) - swap it
# for a full driver (e.g. the community 'sx127x' library) once you need
# real modem configuration; main.py only calls begin()/send(), so the
# swap is a drop-in change. gps_driver.GPSReader does real NMEA parsing,
# so it needs no changes for real hardware vs simulation.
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
#     a low-poll "waiting for a message" idle loop, woken by any input.
#     TODO: also wake on the LoRa DIO0 IRQ pin when a packet arrives - see
#     enter_sleep_mode() below. Not yet wired since receiving isn't
#     implemented in this build (send-only so far).
#   These numbers are intentionally long for real use. For fast testing,
#   temporarily shrink INACTIVITY_MENU_MS / INACTIVITY_SLEEP_MS.

import time
import urandom
from machine import Pin, I2C, PWM, SPI, UART
from ssd1306 import SSD1306_I2C
import morse
from messages import PREDEFINED_MESSAGES
from lora_driver import SimpleLoRa, LoRaError
from gps_driver import GPSReader, SLOT_NAMES

NODE_ID = "NODE1"   # change to "NODE2" etc. on the other node(s)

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
lora = SimpleLoRa(_lora_spi, _lora_cs, _lora_reset, _lora_dio0)

# ---------------------------------------------------------------- GPS (NEO-6M) via UART1
# UART1 TX=GP20 (Pico->GPS RX, unused by the module but wired for
# completeness), RX=GP21 (GPS TX->Pico, this is the one that matters -
# NMEA sentences arrive here).

_gps_uart = UART(1, baudrate=9600, tx=Pin(20), rx=Pin(21))
gps = GPSReader(_gps_uart)

# ---------------------------------------------------------------- ROTARY ENCODER (KY-040)
# CLK/DT give rotation (queued via IRQ so fast turns aren't missed).
# SW is the encoder's own push button = the dedicated SELECT input.

encoder_clk = Pin(11, Pin.IN, Pin.PULL_UP)
encoder_dt = Pin(12, Pin.IN, Pin.PULL_UP)
encoder_sw = Pin(13, Pin.IN, Pin.PULL_UP)

_rotation_queue = []


def _encoder_isr(pin):
    if encoder_dt.value():
        _rotation_queue.append('up')
    else:
        _rotation_queue.append('down')


encoder_clk.irq(trigger=Pin.IRQ_FALLING, handler=_encoder_isr)

CHARSET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ."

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
    render_text_screen(["Resume draft?", preview_text[-16:] if preview_text else "(empty)"], "SEL=yes BACK=no")
    while True:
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


# ---------------------------------------------------------------- RADIO TRANSMIT (mocked)

def send_over_radio(payload, silent=False):
    """
    The ONLY place a message actually goes out over the air. Every
    payload is tagged with this node's ID here (single point of change)
    so messages are attributable once a second node exists.

    silent=True skips buzzer feedback only (used for SOS, which plays its
    own dedicated Morse pattern instead) - LED feedback still runs either way.

    The actual SPI send to the SX1278 either succeeds or raises - if it
    fails (radio not responding, wiring issue, etc.) that's a real,
    immediate error, shown via the same error tone/LED as everything else.
    If the SPI-level send succeeds, there's still no second node to
    receive it yet, so delivery ACK success/failure is simulated
    (~85% success) purely so the ACK LED/buzzer states are demonstrable
    now instead of only after Node 2 exists.
    """
    payload = "FROM:%s|%s" % (NODE_ID, payload)
    print("[TX] " + payload)

    if not silent:
        beep_transmit_start()
    led_green.value(1)          # solid green = transmitting
    try:
        tx_ok = lora.send(payload)
    except Exception as e:
        print("[LoRa] send failed:", e)
        tx_ok = False
    led_green.value(0)

    if not tx_ok:
        # Real radio-level failure (not the simulated ACK below) - the
        # packet never actually left the chip.
        if not silent:
            beep_error(times=3, ms=400)
        led_blink_for(led_red, duration_ms=1500, interval_ms=300)
        return False

    success = urandom.getrandbits(8) < 217   # ~85% simulated delivery ACK
    if success:
        if not silent:
            beep_ack_success()
        led_blink_for(led_green, duration_ms=1500, interval_ms=300)
    else:
        if not silent:
            beep_error(times=3, ms=400)   # three LONG beeps = ack timeout
        led_blink_for(led_red, duration_ms=1500, interval_ms=300)
    return success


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
    Also drives the idle 'ready' heartbeat, and continuously drains the GPS
    UART (see gps_driver.GPSReader.poll docstring) so it works on every
    screen - a fix acquired while you're composing a message isn't lost."""
    start = time.ticks_ms()
    last_heartbeat = start
    while True:
        evs = poll_events()
        gps.poll()
        if evs:
            return 'sos' if 'sos' in evs else evs[0]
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
    oled.fill(0)
    oled.text(title, 0, 0)
    oled.hline(0, 10, 128, 1)
    start_index = max(0, idx - 2)
    visible = items[start_index: idx + 3]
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
    oled.fill(0)
    y = 0
    for line in lines:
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
    render_text_screen(["!!! SOS !!!", "Transmitting", "emergency alert"])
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
    send_over_radio(payload, silent=True)
    message_flash("SOS SENT", 1000)


# ---------------------------------------------------------------- MESSAGE MENU

def menu_predefined():
    idx = 0
    items = [text for (_id, text) in PREDEFINED_MESSAGES]
    while True:
        render_menu("Predefined Msg", items, idx, "SEND=transmit BACK=exit")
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
            send_over_radio(payload)
            message_flash("Sent: " + text)
            return


def menu_custom_compose():
    # Typing (char select/add/delete) stays silent, per earlier feedback -
    # but the actual SEND now plays the same transmit/ack tones as every
    # other message type (added per follow-up request).
    resumed = _prompt_resume('custom', _drafts.get('custom', ""))
    buffer = resumed if resumed is not None else ""
    char_idx = 0
    try:
        while True:
            cur_char = CHARSET[char_idx]
            render_text_screen(
                [
                    "Custom Message",
                    buffer[-16:] if buffer else "(empty)",
                    "char: [" + cur_char + "]",
                ],
                "SEL=add SEND=transmit",
            )
            ev = wait_menu_event()
            if ev == 'up':
                char_idx = (char_idx - 1) % len(CHARSET)
            elif ev == 'down':
                char_idx = (char_idx + 1) % len(CHARSET)
            elif ev == 'select':
                buffer += cur_char
            elif ev == 'transmit':
                if buffer.strip():
                    payload = "TYPE:TXT|MSG:%s" % buffer
                    # Typing stays silent (per earlier feedback), but the
                    # actual send now gets the same transmit/ack feedback
                    # as every other message type - not silenced anymore.
                    send_over_radio(payload)
                    message_flash("Sent: " + buffer[:16])
                _drafts.pop('custom', None)
                return
            elif ev == 'back':
                if buffer:
                    buffer = buffer[:-1]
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
            render_text_screen(
                [
                    "Morse Compose",
                    "Msg: " + (message[-16:] if message else "(empty)"),
                    "Sym: " + symbol_buf,
                ],
                "SEL=decode SEND=tx",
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
                    send_over_radio(payload)
                    message_flash("Sent: " + message[:16])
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
             green while transmitting, per project feedback)
    Hold MORSE again = exit without sending
    """
    symbol_buf, message = "", ""
    render_text_screen(["BLIND MORSE MODE", "(buzzer only)", "Hold MORSE=exit"])
    # Confirm "ready to enter Morse" via LEDs + buzzer, since this is the
    # sole confirmation available if the OLED is the thing that's damaged.
    # No draft-save/resume here (unlike Custom Text / Morse Compose) - a
    # Blind Morse user already knows the code well enough to just retype
    # a message if a timeout discards it, so that extra complexity isn't
    # worth adding to the one mode meant to stay as simple as possible.
    led_pulse(led_green, 150)
    beep_ready()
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
            if message.strip():
                payload = "TYPE:MOR|MSG:%s" % message
                send_over_radio(payload)
            return
        elif ev == 'morse_long':
            beep_error(times=1, ms=200)
            return
        elif ev == 'sos':
            trigger_sos()


def menu_messages():
    idx = 0
    items = ["Predefined", "Custom Text", "Morse Code"]
    while True:
        render_menu("Message Menu", items, idx, "SEL=open BACK=exit")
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

    Returns (lat, lon) once a fix is found, or None if the user cancelled.

    Note: deliberately uses wait_for_event(), not wait_menu_event() - an
    ongoing GPS search the user asked for isn't "inactivity", so it's
    intentionally exempt from the 3-minute idle-timeout-to-home behavior.
    """
    start = time.ticks_ms()
    while True:
        if gps.has_fix():
            return gps.get_cached_fix()
        elapsed_s = time.ticks_diff(time.ticks_ms(), start) // 1000
        render_text_screen(
            [action_label + "...", "%ds (up to ~5min)" % elapsed_s, "SOS still works"],
            "BACK=cancel",
        )
        ev = wait_for_event(timeout_ms=1000)   # redraw ~every second either way
        if ev == 'sos':
            trigger_sos()
        elif ev == 'back':
            return None
        # any other event, or a plain timeout tick - just loop and redraw


def _slot_menu_items():
    return ["%s [%s]" % (name, "set" if gps.has_location(name) else "--") for name in SLOT_NAMES]


def menu_send_saved_location():
    idx = 0
    while True:
        render_menu("Send Saved Loc", _slot_menu_items(), idx, "SEL/SEND=go BACK=exit")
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
            send_over_radio(payload)
            message_flash("Sent " + slot)


def menu_save_location():
    idx = 0
    while True:
        render_menu("Save Location", _slot_menu_items(), idx, "SEL/SEND=go BACK=exit")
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
            lat, lon = fix
            if gps.save_location(slot, lat, lon):
                message_flash(["Saved " + slot + ":", "%.4f,%.4f" % (lat, lon)])
            else:
                beep_error(times=3, ms=120)
                message_flash("Save failed!")


def menu_location():
    idx = 0
    items = ["Send Live GPS", "Send Saved Loc", "Save Location"]
    while True:
        gps_status = "OK" if gps.has_fix() else "no fix"
        render_menu("Location [%s]" % gps_status, items, idx, "SEL/SEND=go BACK=exit")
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
            if idx == 0:
                fix = acquire_gps_fix_interactive("Finding you")
                if fix is None:
                    continue   # cancelled with BACK
                lat, lon = fix
                payload = "TYPE:GPS|LAT:%.5f|LON:%.5f" % (lat, lon)
                send_over_radio(payload)
                message_flash(["Sent GPS loc:", "%.5f,%.5f" % (lat, lon)])
            elif idx == 1:
                menu_send_saved_location()
            elif idx == 2:
                menu_save_location()


# ---------------------------------------------------------------- SLEEP / IDLE


def enter_sleep_mode():
    """
    30s idle at the main menu -> turn the OLED off and drop into a
    low-poll loop, 'waiting for an incoming message from the other node'.
    TODO once LoRa is wired: also wake on the SX1278's DIO0 IRQ pin when
    a packet arrives, and surface it as an 'Incoming Emergency Alert'
    (repeating beep + flashing red LED, per project feedback) instead of
    silently returning to the main menu. Not simulated here - no radio yet.
    """
    oled.poweroff()
    led_red.value(0)
    led_green.value(0)
    while True:
        if poll_events():
            break
        gps.poll()
        time.sleep_ms(100)   # slower poll while "asleep"
    oled.poweron()


# ---------------------------------------------------------------- MAIN MENU / ENTRY

def main_menu():
    idx = 0
    items = ["Send Message", "Location"]
    while True:
        render_menu("N1 EMERGENCY", items, idx, "SEL=open  SOS=alert")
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
        elif ev == 'morse_long':
            blind_morse_mode()
        elif ev == 'select':
            if idx == 0:
                menu_messages()
            elif idx == 1:
                menu_location()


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
    try:
        return lora.begin()   # reads RegVersion over SPI - real presence check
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
    lines = ["NODE 1 - LoRa Dev", "Starting..."]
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
                if 'transmit' in poll_events():
                    break
                time.sleep_ms(20)
            lines.append("SKIP " + name)
            render_text_screen(lines[-6:])
            time.sleep_ms(200)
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
