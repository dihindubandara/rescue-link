# gps_driver.py
#
# Reads NMEA sentences from a UART and parses $GPRMC for lat/lon. This is
# real NMEA parsing (not mocked), so it works unchanged against both the
# simulated NEO-6M chip in this project (gps-neo6m.chip.c) and a real
# NEO-6M module later - both speak standard NMEA at 9600 baud.
#
# Also handles persistent, named-slot storage for user-saved locations
# (Home1, Home2, Emergency, ...) - written to the Pico's flash filesystem
# so they survive power loss/reset, unlike a plain in-RAM variable would.
#
# FIX (field testing, indoor/outdoor transition): the fix-validity state
# used to be "sticky" - once a valid fix was captured, last_lat/last_lon
# (and therefore has_fix()) stayed True forever, even long after the
# receiver had genuinely lost satellite lock (confirmed independently by
# the module's own PPS LED going dark). Two distinct problems, both fixed
# below:
#   1. _parse_gprmc() returned early on an explicit 'V' (invalid) status
#      sentence without ever clearing the cached fix - so an explicit
#      "I've lost lock" report from the receiver was silently ignored.
#   2. There was no timestamp anywhere, so even if (1) were fixed, a
#      receiver that stops producing sentences entirely (rather than
#      sending explicit 'V' ones - e.g. antenna disconnected, UART
#      hiccup) would STILL never get invalidated, since nothing would
#      ever trigger the clear. A staleness check is the independent
#      safety net for that case.
# Consequence this fixes: "Send Live GPS" transmitting a location the
# device hasn't actually been at for minutes, with Location[OK] on
# screen giving no indication anything was wrong - a real safety gap for
# a device whose whole purpose is reporting where the user currently is.

import time
import json
import os

SLOT_NAMES = ("Home1", "Home2", "Emergency")
LOCATIONS_FILE = "saved_locations.json"

# Days per month for the day-rollover math used by _parse_fix_datetime()
# below - a fix taken close to UTC midnight can cross into the next
# LOCAL calendar day once shifted to Sri Lanka time (UTC+5:30).
_DAYS_IN_MONTH = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _is_leap_year(yy):
    """yy is NMEA's 2-digit year (00-99). Assumed to fall in 2000-2099,
    which is safe for any realistic deployment window of this device."""
    year = 2000 + yy
    return (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)


def _days_in_month(mm, yy):
    if mm == 2 and _is_leap_year(yy):
        return 29
    return _DAYS_IN_MONTH[mm - 1]


def _add_one_day(dd, mm, yy):
    dd += 1
    if dd > _days_in_month(mm, yy):
        dd = 1
        mm += 1
        if mm > 12:
            mm = 1
            yy = (yy + 1) % 100
    return dd, mm, yy

# A fix older than this is treated as unknown, even if it was never
# explicitly invalidated by a 'V' sentence. NMEA GPRMC is typically
# emitted at 1 Hz, so anything comfortably north of one message interval
# but still short enough to mean "current position" is reasonable here -
# 10s gives some slack for an occasional dropped/garbled sentence without
# letting a genuinely stale fix pass as current for long.
FIX_STALE_MS = 10_000

# UBX-RXM-PMREQ packet requesting indefinite backup/standby mode.
# Class=0x02 (RXM), ID=0x41 (PMREQ), 8-byte payload: duration=0 (infinite -
# stays asleep until explicitly woken, not a fixed timer), flags=0x00000002
# (the "backup" bit). Checksum independently verified against the u-blox 6
# Fletcher-8 algorithm (Class through end of payload, sync chars and
# checksum itself excluded) - not just copied on faith from a reference.
# VCC stays powered throughout - this is a software-level low-power state,
# not a physical power cut, so ephemeris/almanac survive for a fast
# warm/hot start on wake rather than forcing a cold start every time.
_UBX_GPS_SLEEP = bytes([
    0xB5, 0x62,               # UBX sync chars
    0x02, 0x41,               # Class: RXM, ID: PMREQ
    0x08, 0x00,               # Payload length = 8 (little-endian)
    0x00, 0x00, 0x00, 0x00,   # Duration = 0 (infinite / until woken)
    0x02, 0x00, 0x00, 0x00,   # Flags = backup mode
    0x4D, 0x3B,               # Checksum
])

# DISABLED (hardware test finding, not a guess): the packet above is
# correctly formed per the u-blox 6 spec and its checksum was
# independently re-derived and verified - but testing this specific
# module showed it does not honor it at all. The "data pending while
# asleep" diagnostic in poll() fired continuously and immediately after
# every sleep() call, and the PPS/blue LED never stopped blinking -
# both say plainly that the module kept running normally the whole
# time. Worse than a harmless no-op: a live session with 16 satellites
# in view (an excellent number - should lock in well under a minute
# normally) still had no fix after nearly 9 minutes, far worse than
# this project's own pre-PSM baseline. The likely cause is that sleep()
# and wake() both write raw, unexpected bytes into the module's UART
# RX line while it's mid-acquisition, which this module's firmware
# appears to not be parsing as the intended command at all - plausibly
# desyncing whatever framing/parsing state it's in rather than doing
# nothing. Until that's actually understood (e.g. confirming this exact
# module's firmware implements PMREQ, or testing it in total isolation
# outside the full app), sleep()/wake() are no-ops below, and GPS stays
# continuously listening - the behavior already field-verified to work
# reliably across this whole project. Flip this to True to re-enable
# once the module-side question is actually resolved; nothing else
# needs to change when that happens.
GPS_PSM_ENABLED = False


class GPSReader:
    def __init__(self, uart):
        self.uart = uart
        self._buf = b""
        self.last_lat = None
        self.last_lon = None
        self.last_fix_ts = None   # time.ticks_ms() of the last VALID fix seen
        self.last_fix_time_str = None   # "DD/MM HH:MM LKT" - date+time of
                                          # fix, from GPS's own UTC fields,
                                          # see _parse_fix_datetime()
        self.sats_in_view = 0   # from $GPGSV - see _parse_gpgsv(). Purely
                                  # informational (search-progress display),
                                  # so unlike the fix itself this has no
                                  # staleness guard - unnecessary for a
                                  # counter refreshed on a ~1s cadence by
                                  # the same background poll() loop that
                                  # already drives everything else here.
        self.asleep = False   # NOT set True here - main.py's boot self-test
                                # needs to see genuine NMEA chatter to confirm
                                # the module is actually present, so it calls
                                # sleep() itself once that check has already
                                # passed, rather than starting asleep from
                                # construction and breaking that check.
        self.locations = {}   # slot name -> [lat, lon]
        self._load_locations()

    def _poll_lines(self):
        if self.uart.any():
            self._buf += self.uart.read()
        lines = []
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            lines.append(line.strip())
        return lines

    @staticmethod
    def _nmea_to_decimal(coord_str, hemi):
        if not coord_str or not hemi:
            return None
        dot = coord_str.find('.')
        if dot < 2:
            return None
        deg_len = dot - 2
        degrees = float(coord_str[:deg_len])
        minutes = float(coord_str[deg_len:])
        value = degrees + minutes / 60.0
        if hemi in ('S', 'W'):
            value = -value
        return value

    def _invalidate_fix(self):
        """Clear whatever fix is currently cached. Called the instant the
        receiver itself reports it no longer has one - don't let a stale
        value keep answering for the device's actual current position."""
        self.last_lat = None
        self.last_lon = None
        self.last_fix_ts = None
        self.last_fix_time_str = None

    @staticmethod
    def _parse_fix_datetime(time_field, date_field):
        """Convert NMEA's UTC time (hhmmss(.ss)) and date (ddmmyy) fields
        - both from the SAME GPRMC sentence, satellite-synced - into a
        single Sri Lanka local (UTC+5:30) "DD/MM HH:MM LKT" string.
        Returns None if either field is missing/malformed, or if
        date_field wasn't even present in a short/older-style sentence -
        a bad/missing date shouldn't stop the lat/lon fix itself from
        being accepted.

        Handles the day-rollover case explicitly: a fix taken close to
        UTC midnight can cross into the next LOCAL calendar day (e.g.
        19:00 UTC on the 19th -> 00:30 LKT on the 20th). Just pairing
        the raw UTC date with the already-shifted local time would show
        the wrong day for roughly 5.5 hours around that boundary each
        day, so the date is advanced by one (via _add_one_day(), which
        handles month-end and February/leap-year correctly) whenever the
        +5:30 shift pushes the hour past 24."""
        if not time_field or len(time_field) < 6:
            return None
        if not date_field or len(date_field) < 6:
            return None
        try:
            utc_hour = int(time_field[0:2])
            utc_min = int(time_field[2:4])
            dd = int(date_field[0:2])
            mm = int(date_field[2:4])
            yy = int(date_field[4:6])
        except ValueError:
            return None

        local_min = utc_min + 30
        carry = local_min // 60
        local_min %= 60
        local_hour_raw = utc_hour + 5 + carry
        local_hour = local_hour_raw % 24
        if local_hour_raw >= 24:
            dd, mm, yy = _add_one_day(dd, mm, yy)

        return "%02d/%02d %02d:%02d LKT" % (dd, mm, local_hour, local_min)

    def _parse_gpgsv(self, line):
        """$GPGSV,NoMsg,MsgNo,NoSv,{,sv,elv,az,cno}*cs - a GSV sentence
        batch can span multiple messages (NoMsg/MsgNo), but the total
        "satellites in view" count (NoSv, field index 3) is repeated
        identically in EVERY message of the batch - so a single sentence
        is enough, no need to accumulate across the batch. Unlike GGA's
        "satellites used in fix" (which reads 0 until a fix actually
        exists - useless for showing progress DURING a search), GSV
        updates independent of fix status, which is exactly what's
        needed for the acquisition screen."""
        try:
            text = line.decode()
        except Exception:
            return
        parts = text.split(',')
        if len(parts) < 4 or 'GPGSV' not in parts[0]:
            return
        try:
            self.sats_in_view = int(parts[3])
        except ValueError:
            pass   # malformed field - keep the last known-good count rather than reset to 0

    def _parse_gprmc(self, line):
        try:
            text = line.decode()
        except Exception:
            return
        parts = text.split(',')
        if len(parts) < 7 or 'GPRMC' not in parts[0]:
            return
        status = parts[2]
        if status != 'A':          # 'A' = valid fix, 'V' = no fix
            # FIX: previously just returned here, leaving whatever fix
            # was cached (however old) fully intact and reporting as
            # valid indefinitely. The receiver is explicitly telling us
            # it has no fix right now - believe it immediately.
            self._invalidate_fix()
            return
        lat = self._nmea_to_decimal(parts[3], parts[4])
        lon = self._nmea_to_decimal(parts[5], parts[6])
        if lat is not None and lon is not None:
            self.last_lat = lat
            self.last_lon = lon
            self.last_fix_ts = time.ticks_ms()
            # Date field (ddmmyy) lives at index 9 - the length check
            # above only guarantees indices up to 6 exist, so guard this
            # separately rather than assuming a 10-field sentence.
            date_field = parts[9] if len(parts) > 9 else None
            self.last_fix_time_str = self._parse_fix_datetime(parts[1], date_field)

    def poll(self):
        """Non-blocking: parse whatever's currently sitting in the UART's
        buffer, if anything, and update last_lat/last_lon if a valid fix
        is found. Call this OFTEN from the main loop (every tick is fine -
        it's cheap) regardless of which screen is active. A real GPS cold
        start can take minutes to acquire a fix; the only way to actually
        catch it is to keep draining the UART the whole time, not just in
        the few seconds after the user opens the Location menu - the
        module's hardware buffer is small and old data gets overwritten
        if nobody reads it in time."""
        if self.asleep:
            # Cheap early-exit while in PSM backup mode - the module isn't
            # emitting NMEA sentences at all right now, so _poll_lines()
            # would just find an empty buffer anyway; skipping straight
            # past it avoids even that small amount of UART bus traffic
            # on every single main-loop tick while GPS is deliberately
            # powered down for the session.
            #
            # DIAGNOSTIC: if bytes are actually sitting here anyway, the
            # physical module did NOT honor sleep() - it's still
            # transmitting normally despite believing it's asleep.
            # Logged only, behavior unchanged (still discarded below) -
            # this is purely to make that situation visible in the
            # Thonny shell rather than silently invisible.
            if self.uart.any():
                print("[GPS] WARNING: data pending while asleep - module may not have honored sleep()")
            return
        for line in self._poll_lines():
            if line.startswith(b"$GPRMC"):
                self._parse_gprmc(line)
            elif line.startswith(b"$GPGSV"):
                self._parse_gpgsv(line)

    def sleep(self):
        """Puts the GPS into UBX backup/standby mode (see _UBX_GPS_SLEEP)
        to save power whenever no fix is currently needed. Also
        invalidates any cached fix immediately - once asleep, no new fix
        is coming until wake() is called, and there's no reason to wait
        for has_fix()'s own staleness timeout to eventually notice that
        on its own when we already know it for certain right now.

        No-op while GPS_PSM_ENABLED is False - see that constant's
        comment for why. self.asleep is NEVER set True in that state,
        so poll() keeps draining normally and the cached fix is left
        alone - this intentionally reverts to the always-listening
        behavior that was field-verified to work before PSM existed."""
        if not GPS_PSM_ENABLED:
            return
        print("[GPS] sleep() - sending UBX-RXM-PMREQ, asleep=True")
        self.uart.write(_UBX_GPS_SLEEP)
        self.asleep = True
        self._invalidate_fix()

    def wake(self):
        """Wakes the GPS from backup mode. Per the u-blox spec, ANY UART
        activity triggers this - the module isn't parsing protocol while
        asleep, it just needs an edge on its RX line to fire the wake
        interrupt, so the specific byte value sent here doesn't matter.
        Doesn't block waiting for the module to be fully ready - the
        caller's own fix-acquisition loop (acquire_gps_fix_interactive()
        in main.py) already polls patiently and tolerates a warm/cold
        start taking real time, so there's nothing extra to do here.

        No-op while GPS_PSM_ENABLED is False, for the same reason as
        sleep() above - there's nothing to wake up from if sleep()
        never actually put anything to sleep."""
        if not GPS_PSM_ENABLED:
            return
        print("[GPS] wake() - sending wake bytes, asleep=False")
        self.uart.write(b'\xFF\xFF')
        self.asleep = False

    def has_fix(self):
        """True only if a fix was captured AND it's still fresh. Two
        independent guards, per the header comment: an explicit 'V'
        sentence clears last_fix_ts immediately (see _invalidate_fix),
        and this staleness check catches the other failure mode - the
        receiver going quiet entirely, with no further sentences at all
        to trigger that clear."""
        if self.last_lat is None or self.last_fix_ts is None:
            return False
        age_ms = time.ticks_diff(time.ticks_ms(), self.last_fix_ts)
        return age_ms < FIX_STALE_MS

    def get_cached_fix(self):
        """Returns whatever fix is currently known (possibly acquired
        minutes ago in the background via poll()), instantly, with no
        waiting. (None, None) if nothing has been acquired yet - callers
        should check has_fix() first, since that's what enforces
        freshness; this just returns the raw cached value."""
        if self.last_lat is None:
            return None, None
        return round(self.last_lat, 5), round(self.last_lon, 5)

    def get_cached_fix_time(self):
        """Sri Lanka local date+time ("DD/MM HH:MM LKT") of the last
        valid fix, or None if nothing's cached / it's since been
        invalidated. Kept separate from get_cached_fix() (rather than
        returning a 3-tuple) so every other existing caller - Save
        Location, Send Saved Loc, etc. - is completely unaffected by
        this; only Send Live GPS needs it."""
        return self.last_fix_time_str

    def get_satellite_count(self):
        """Satellites currently in view, per the most recent $GPGSV
        sentence seen - 0 if none has been received yet (either the
        module hasn't found anything yet, or it simply hasn't emitted a
        GSV sentence in this poll cycle - the two aren't distinguishable
        from this value alone, which is fine for a progress indicator
        but worth knowing if this is ever used for anything stricter)."""
        return self.sats_in_view

    def get_live_fix(self, timeout_ms=3000):
        """Blocking fallback: wait up to timeout_ms for a fix, checking
        the cache first so it returns instantly if poll() already caught
        one in the background. Only actually blocks if nothing's cached
        yet - and even then, timeout_ms should be generous (real cold
        starts take minutes), not a few seconds."""
        if self.has_fix():
            return self.get_cached_fix()
        start = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
            self.poll()
            if self.has_fix():
                return self.get_cached_fix()
            time.sleep_ms(50)
        return self.last_lat, self.last_lon

    def _load_locations(self):
        """Read saved slots from flash on boot. Any problem (file doesn't
        exist yet, or got corrupted by a power loss mid-write) just falls
        back to an empty dict rather than crashing - a missing saved
        location is recoverable (re-save it); crashing main.py isn't."""
        try:
            with open(LOCATIONS_FILE, 'r') as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.locations = data
        except (OSError, ValueError):
            self.locations = {}

    def _save_locations(self):
        """Write-through to flash, using a temp-file-then-rename so a
        power loss mid-write can never leave a half-written, corrupted
        file behind - you either keep the old complete file or get the
        new complete file, never something in between. Returns True/False
        so the caller can tell the user if persistence genuinely failed
        (e.g. flash full) - the in-RAM value is kept either way."""
        tmp_file = LOCATIONS_FILE + ".tmp"
        try:
            with open(tmp_file, 'w') as f:
                json.dump(self.locations, f)
            os.rename(tmp_file, LOCATIONS_FILE)
            return True
        except OSError as e:
            print("[GPS] failed to persist saved locations:", e)
            return False

    def save_location(self, slot, lat, lon):
        """Overwrites whatever was previously saved in this slot, per
        design - a saved location doesn't expire with time, only ever
        changes when the user explicitly re-saves it."""
        self.locations[slot] = [lat, lon]
        return self._save_locations()

    def clear_locations(self):
        """Deletes ALL saved location slots (Home1, Home2, Emergency,
        ...) and persists the empty state to flash. Returns True/False
        exactly like save_location() - a genuine failure to persist
        doesn't undo the in-RAM clear, consistent with how a save
        failure is already handled elsewhere in this class. Public
        method (not reaching into _save_locations() directly) so the
        caller doesn't need to touch this class's internals."""
        self.locations = {}
        return self._save_locations()

    def clear_location(self, slot):
        """Deletes ONE saved location slot and persists the change.
        No-op (still returns True, still persists) if the slot was
        already empty - deleting something that isn't there isn't a
        failure. Added per feedback: with only 3 slots total, a
        per-slot clear (plus clear_locations() as the "clear all"
        option) makes more sense than only ever offering all-or-nothing."""
        self.locations.pop(slot, None)
        return self._save_locations()

    def get_location(self, slot):
        loc = self.locations.get(slot)
        if loc is None:
            return None, None
        return loc[0], loc[1]

    def has_location(self, slot):
        return slot in self.locations
