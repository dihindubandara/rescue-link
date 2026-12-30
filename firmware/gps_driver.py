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

import time
import json
import os

SLOT_NAMES = ("Home1", "Home2", "Emergency")
LOCATIONS_FILE = "saved_locations.json"


class GPSReader:
    def __init__(self, uart):
        self.uart = uart
        self._buf = b""
        self.last_lat = None
        self.last_lon = None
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
            return
        lat = self._nmea_to_decimal(parts[3], parts[4])
        lon = self._nmea_to_decimal(parts[5], parts[6])
        if lat is not None and lon is not None:
            self.last_lat = lat
            self.last_lon = lon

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
        for line in self._poll_lines():
            if line.startswith(b"$GPRMC"):
                self._parse_gprmc(line)

    def has_fix(self):
        return self.last_lat is not None

    def get_cached_fix(self):
        """Returns whatever fix is currently known (possibly acquired
        minutes ago in the background via poll()), instantly, with no
        waiting. (None, None) if nothing has been acquired yet."""
        if self.last_lat is None:
            return None, None
        return round(self.last_lat, 5), round(self.last_lon, 5)

    def get_live_fix(self, timeout_ms=3000):
        """Blocking fallback: wait up to timeout_ms for a fix, checking
        the cache first so it returns instantly if poll() already caught
        one in the background. Only actually blocks if nothing's cached
        yet - and even then, timeout_ms should be generous (real cold
        starts take minutes), not a few seconds."""
        if self.last_lat is not None:
            return self.get_cached_fix()
        start = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
            self.poll()
            if self.last_lat is not None:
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

    def get_location(self, slot):
        loc = self.locations.get(slot)
        if loc is None:
            return None, None
        return loc[0], loc[1]

    def has_location(self, slot):
        return slot in self.locations
