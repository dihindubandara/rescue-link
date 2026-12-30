# messages.py
# Predefined emergency messages + a MOCK GPS source.
#
# NOTE ON GPS SIMULATION:
# Wokwi has no official NEO-6M part. A real one requires a hand-written
# "custom chip" (C code) which is fiddly to verify without live testing.
# Since this test round is about proving out the UI / messaging / Morse /
# SOS logic (not the radio or GPS hardware), GPS is mocked in software here.
# get_live_fix() returns a plausible, slightly-jittered coordinate after a
# simulated "acquiring fix" delay, so the menu flow and screens behave
# exactly like they will with a real GPS attached later.
#
# TO SWITCH TO REAL HARDWARE LATER:
#   Replace MockGPS with a driver that reads NMEA sentences over UART1
#   (GP8 = GPS TX, GP9 = GPS RX are free once LoRa takes GP16-21 for SPI)
#   and parses $GPRMC / $GPGGA sentences for lat/lon.

import time
import urandom

PREDEFINED_MESSAGES = [
    ("MSG01", "Need Food"),
    ("MSG02", "Need Water"),
    ("MSG03", "Need Medicine"),
    ("MSG04", "Need Rescue"),
    ("MSG05", "Need Shelter"),
    ("MSG06", "Safe"),
]


def _jitter(value, spread):
    # crude pseudo-random jitter without needing 'random' module's uniform()
    r = (urandom.getrandbits(16) / 65535.0) * 2 - 1  # -1..1
    return value + r * spread


class MockGPS:
    def __init__(self, base_lat=6.9271, base_lon=79.8612):
        # Defaults roughly centered on Colombo, Sri Lanka -- change as needed.
        self.base_lat = base_lat
        self.base_lon = base_lon
        self.home_lat = None
        self.home_lon = None

    def get_live_fix(self, fix_delay_ms=800):
        """Simulate 'acquiring satellite fix' delay, then return (lat, lon)."""
        time.sleep_ms(fix_delay_ms)
        lat = _jitter(self.base_lat, 0.01)
        lon = _jitter(self.base_lon, 0.01)
        return round(lat, 5), round(lon, 5)

    def save_home(self, lat, lon):
        self.home_lat = lat
        self.home_lon = lon

    def get_home(self):
        return self.home_lat, self.home_lon

    def has_home(self):
        return self.home_lat is not None
