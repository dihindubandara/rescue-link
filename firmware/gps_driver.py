# gps_driver.py
#
# Reads NMEA sentences from a UART and parses $GPRMC for lat/lon. This is
# real NMEA parsing (not mocked), so it works unchanged against both the
# simulated NEO-6M chip in this project (gps-neo6m.chip.c) and a real
# NEO-6M module later - both speak standard NMEA at 9600 baud.

import time


class GPSReader:
    def __init__(self, uart):
        self.uart = uart
        self._buf = b""
        self.last_lat = None
        self.last_lon = None
        self.home_lat = None
        self.home_lon = None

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

    def get_live_fix(self, timeout_ms=3000):
        """Poll the UART until a valid fix is parsed, or timeout_ms elapses.
        Returns (lat, lon), or (None, None) if no fix was ever received."""
        start = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
            for line in self._poll_lines():
                if line.startswith(b"$GPRMC"):
                    self._parse_gprmc(line)
                    if self.last_lat is not None:
                        return round(self.last_lat, 5), round(self.last_lon, 5)
            time.sleep_ms(50)
        return self.last_lat, self.last_lon

    def save_home(self, lat, lon):
        self.home_lat = lat
        self.home_lon = lon

    def get_home(self):
        return self.home_lat, self.home_lon

    def has_home(self):
        return self.home_lat is not None
