# messages.py
# Predefined emergency messages catalog.
#
# NOTE: this file previously also held a MockGPS class used to simulate
# GPS fixes back when this project targeted Wokwi (which has no official
# NEO-6M part). That's been removed - real GPS hardware is driven by
# gps_driver.GPSReader, which does genuine NMEA parsing over UART. This
# file's only remaining job is the predefined message catalog below.

PREDEFINED_MESSAGES = [
    ("MSG01", "Need Food"),
    ("MSG02", "Need Water"),
    ("MSG03", "Need Medicine"),
    ("MSG04", "Need Rescue"),
    ("MSG05", "Need Shelter"),
    ("MSG06", "Safe"),
]
