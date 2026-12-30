# lora_driver.py
#
# Real SX127x driver - replaces the earlier Wokwi-simulation-matched
# placeholder (which never configured frequency/modem parameters at all).
# Register configuration logic is adapted from wybiral/micropython-lora
# (MIT licensed): https://github.com/wybiral/micropython-lora - a real,
# complete SX127x driver, not a minimal register subset.
#
# Two fixes made to the original during review:
#   1. Its version-check retry loop referenced `time.sleep_ms()` without
#      importing the `time` module (only `sleep_ms` was imported bare) -
#      would crash with NameError if the chip didn't respond instantly.
#      Also, that check ran unconditionally inside __init__, meaning a
#      disconnected/faulty radio would hang the ENTIRE device before it
#      even booted. Restructured so hardware detection happens in
#      begin() with a bounded timeout, raising LoRaError instead -
#      matches this project's boot self-test, which needs a missing
#      radio to be a recoverable error screen, not a frozen device.
#   2. Its "set auto AGC" line wrote 0x00 to REG_MODEM_CONFIG_3, but bit 2
#      (0x04) is the actual AgcAutoOn bit per the SX1276/78 datasheet -
#      as written it left AGC OFF despite the comment. Fixed to 0x04.
#
# Defaults are set for a 433MHz LoRa-02/Ra-01 style module (matching this
# project's bench-tested hardware) with a private sync word (0x12, NOT
# the public LoRaWAN default of 0x34) - override via kwargs if needed.
# BOTH nodes must use identical frequency/bandwidth/spreading
# factor/coding rate/sync word to hear each other at all.
#
# main.py only ever calls begin(), send(payload), recv(), and
# poll_receive() - the last two support real message reception with a
# genuine ACK protocol (see main.py's drain_lora_rx()/wait_for_ack()).
# poll_receive() is deliberately polling-based rather than IRQ-driven
# (on_recv()/_irq_recv() below still exist but aren't used by main.py) -
# an interrupt firing an SPI transaction while other code is mid-way
# through its own SPI transaction on the same bus is a real hazard;
# polling from the same cooperative loop everything else already runs in
# avoids that class of bug entirely.

import gc
import time
from machine import Pin

TX_BASE_ADDR = 0x00
RX_BASE_ADDR = 0x00
PA_BOOST = 0x80
PA_OUTPUT_RFO_PIN = 0
PA_OUTPUT_PA_BOOST_PIN = 1

REG_FIFO = 0x00
REG_OP_MODE = 0x01
REG_FRF_MSB = 0x06
REG_FRF_MID = 0x07
REG_FRF_LSB = 0x08
REG_PA_CONFIG = 0x09
REG_LNA = 0x0c
REG_FIFO_ADDR_PTR = 0x0d
REG_FIFO_TX_BASE_ADDR = 0x0e
REG_FIFO_RX_BASE_ADDR = 0x0f
REG_FIFO_RX_CURRENT_ADDR = 0x10
REG_IRQ_FLAGS = 0x12
REG_RX_NB_BYTES = 0x13
REG_PKT_SNR_VALUE = 0x19    # packet SNR, signed, x4 (was wrongly 0x1b - see get_snr())
REG_PKT_RSSI_VALUE = 0x1a   # RSSI of the last received packet
REG_RSSI_VALUE = 0x1b       # CURRENT channel RSSI (live noise/interference level)
REG_MODEM_CONFIG_1 = 0x1d
REG_MODEM_CONFIG_2 = 0x1e
REG_PREAMBLE_MSB = 0x20
REG_PREAMBLE_LSB = 0x21
REG_PAYLOAD_LENGTH = 0x22
REG_MODEM_CONFIG_3 = 0x26
REG_DETECTION_OPTIMIZE = 0x31
REG_DETECTION_THRESHOLD = 0x37
REG_SYNC_WORD = 0x39
REG_DIO_MAPPING_1 = 0x40
REG_VERSION = 0x42
REG_PA_DAC = 0x4d

MODE_LORA = 0x80
MODE_SLEEP = 0x00
MODE_STDBY = 0x01
MODE_TX = 0x03
MODE_RX_CONTINUOUS = 0x05

IRQ_TX_DONE_MASK = 0x08
IRQ_RX_DONE_MASK = 0x40
IRQ_PAYLOAD_CRC_ERROR_MASK = 0x20

MAX_PKT_LENGTH = 255


class LoRaError(Exception):
    pass


class SimpleLoRa:
    def __init__(self, spi, cs, reset, dio0=None, **kw):
        self.spi = spi
        self.cs = cs
        self.reset = reset
        self.rx = dio0          # DIO0 - also usable as the RX-done IRQ pin
        self._kw = kw
        self._began = False
        self._implicit = False
        self._frequency = 433.0
        self._bandwidth = 125000
        self._on_recv = None
        self.cs.value(1)

    def begin(self, timeout_ms=2000):
        """Bounded-time hardware check + full modem configuration. Raises
        LoRaError instead of hanging forever if the radio doesn't respond -
        the boot self-test relies on this to show a recoverable error
        screen rather than freezing the whole device."""
        self._reset_chip()

        start = time.ticks_ms()
        while self._read(REG_VERSION) != 0x12:
            if time.ticks_diff(time.ticks_ms(), start) > timeout_ms:
                raise LoRaError("SX1278 not detected (no response on SPI)")
            time.sleep_ms(50)

        self.sleep()
        # Defaults are the conservative project settings (inside the 433.05-434.79
        # MHz allocation, ~6 mW EIRP with the stock antenna); main.py passes both
        # explicitly. Do not raise the power default without TRCSL clearance.
        self.set_frequency(self._kw.get('frequency', 434.0))
        self.set_bandwidth(self._kw.get('bandwidth', 125000))
        self.set_spreading_factor(self._kw.get('spreading_factor', 7))
        self.set_coding_rate(self._kw.get('coding_rate', 5))
        self.set_preamble_length(self._kw.get('preamble_length', 8))
        self.set_crc(self._kw.get('crc', True))
        self._write(REG_LNA, self._read(REG_LNA) | 0x03)   # LNA boost
        self._write(REG_MODEM_CONFIG_3, 0x04)               # auto AGC ON (fixed)
        self.set_tx_power(self._kw.get('tx_power', 6))
        self.set_implicit(self._kw.get('implicit', False))
        self.set_sync_word(self._kw.get('sync_word', 0x12))   # private, not public LoRaWAN
        self._write(REG_FIFO_TX_BASE_ADDR, TX_BASE_ADDR)
        self._write(REG_FIFO_RX_BASE_ADDR, RX_BASE_ADDR)
        self._write(REG_DIO_MAPPING_1, 0x00)   # DIO0 = TxDone in TX mode, RxDone in RX mode
        self.standby()
        self._began = True
        return True

    def _reset_chip(self):
        self.reset.value(0)
        time.sleep_ms(5)
        self.reset.value(1)
        time.sleep_ms(10)

    # ---- sending ----

    def begin_packet(self):
        self.standby()
        self._write(REG_FIFO_ADDR_PTR, TX_BASE_ADDR)
        self._write(REG_PAYLOAD_LENGTH, 0)

    def write_packet(self, b):
        n = self._read(REG_PAYLOAD_LENGTH)
        m = len(b)
        p = MAX_PKT_LENGTH - TX_BASE_ADDR
        if n + m > p:
            raise ValueError('Max payload length is ' + str(p))
        for i in range(m):
            self._write(REG_FIFO, b[i])
        self._write(REG_PAYLOAD_LENGTH, n + m)

    def end_packet(self, timeout_ms=2000):
        self._write(REG_OP_MODE, MODE_LORA | MODE_TX)
        start = time.ticks_ms()
        while (self._read(REG_IRQ_FLAGS) & IRQ_TX_DONE_MASK) == 0:
            if time.ticks_diff(time.ticks_ms(), start) > timeout_ms:
                return False
            time.sleep_ms(2)
        self._write(REG_IRQ_FLAGS, IRQ_TX_DONE_MASK)
        gc.collect()
        return True

    def send(self, x, timeout_ms=2000):
        """Matches the interface main.py already calls: send(payload) ->
        True/False. Blocks until TxDone or timeout_ms elapses."""
        if isinstance(x, str):
            x = x.encode()
        self.begin_packet()
        self.write_packet(x)
        return self.end_packet(timeout_ms=timeout_ms)

    # ---- receiving (driver supports it - not yet wired into main.py) ----

    def on_recv(self, callback):
        self._on_recv = callback
        if self.rx:
            if callback:
                self._write(REG_DIO_MAPPING_1, 0x00)
                self.rx.irq(handler=self._irq_recv, trigger=Pin.IRQ_RISING)
            else:
                self.rx.irq(handler=None, trigger=0)

    def recv(self):
        self._write(REG_OP_MODE, MODE_LORA | MODE_RX_CONTINUOUS)

    def poll_receive(self):
        """Non-blocking, non-IRQ receive check - call this often (e.g.
        every main-loop tick) while the radio is in RX_CONTINUOUS mode.
        Cheap when idle: just reads the DIO0 pin state directly (no SPI
        traffic at all) unless a packet has actually arrived. Returns the
        payload bytes on a new valid packet, or None otherwise."""
        if self.rx is None or not self.rx.value():
            return None
        flags = self._get_irq_flags()   # also clears all flags
        if flags & IRQ_PAYLOAD_CRC_ERROR_MASK:
            return None                 # bad CRC, discard
        if flags & IRQ_RX_DONE_MASK == 0:
            return None                 # DIO0 was high for some other reason
        return self._read_payload()

    def _irq_recv(self, event_source):
        f = self._get_irq_flags()
        if f & IRQ_PAYLOAD_CRC_ERROR_MASK == 0:
            if self._on_recv:
                self._on_recv(self._read_payload())

    def _read_payload(self):
        self._write(REG_FIFO_ADDR_PTR, self._read(REG_FIFO_RX_CURRENT_ADDR))
        n = self._read(REG_PAYLOAD_LENGTH) if self._implicit else self._read(REG_RX_NB_BYTES)
        payload = bytearray()
        for i in range(n):
            payload.append(self._read(REG_FIFO))
        gc.collect()
        return bytes(payload)

    def _get_irq_flags(self):
        f = self._read(REG_IRQ_FLAGS)
        self._write(REG_IRQ_FLAGS, f)
        return f

    # ---- raw packet registers (kept so survey logs can be reprocessed) ----

    def get_rssi_raw(self):
        """RegPktRssiValue (0x1a), unsigned byte, as read."""
        return self._read(REG_PKT_RSSI_VALUE)

    def get_snr_raw(self):
        """RegPktSnrValue (0x19), unsigned byte as read (two's complement,
        quarter-dB steps; see snr_from_raw)."""
        return self._read(REG_PKT_SNR_VALUE)

    def get_channel_rssi_raw(self):
        """RegRssiValue (0x1b), unsigned byte, live channel level."""
        return self._read(REG_RSSI_VALUE)

    def rssi_from_raw(self, raw):
        """Provisional dBm conversion: plain datasheet offset (-164 for the
        433 MHz low-frequency port, -157 for the high-frequency port)."""
        return raw - 157 if self._frequency >= 779.0 else raw - 164

    def snr_from_raw(self, raw):
        if raw > 127:
            raw -= 256
        return raw * 0.25

    def get_rssi(self):
        return self.rssi_from_raw(self._read(REG_PKT_RSSI_VALUE))

    def get_channel_rssi(self):
        """Live RSSI of the channel right now (RegRssiValue, 0x1b), same
        offset rule as get_rssi(). With nothing transmitting nearby this is
        the noise/interference floor: a clean 125 kHz channel typically
        reads very roughly -100 to -115 dBm, while local digital noise or
        an interferer pushes it up. Every dB of excess noise costs a dB of
        range, so this is a direct way to see whether something is
        desensitising the receiver."""
        return self.rssi_from_raw(self._read(REG_RSSI_VALUE))

    def get_snr(self):
        """RegPktSnrValue is a two's-complement SIGNED byte per the
        SX1276/78 datasheet (actual SNR = raw/4) - unlike RSSI's
        register, which genuinely is unsigned. A plain 0-255 read with
        no sign conversion silently produced impossible values (e.g.
        raw byte 240 -> the correct -4.0 dB reported as +60.0 dB) for
        any negative SNR, which is the common case near the noise
        floor - exactly the readings a range/reliability test cares
        about most. Fixed here.

        ALSO FIXED: this used to read register 0x1b, which is the
        CURRENT channel RSSI, not the packet SNR (0x19). Anything
        displayed as "SNR" before that fix was really that live
        channel level scaled by 0.25, not a true SNR."""
        return self.snr_from_raw(self._read(REG_PKT_SNR_VALUE))

    def get_config(self):
        """Read the radio's live configuration back from its registers, so
        survey logs record what the chip is actually set to (not what the
        code intended). tx_dbm is -1 when the PA setting is not the plain
        PA_BOOST 2..17 dBm case."""
        frf = (self._read(REG_FRF_MSB) << 16) | (self._read(REG_FRF_MID) << 8) \
            | self._read(REG_FRF_LSB)
        cfg1 = self._read(REG_MODEM_CONFIG_1)
        cfg2 = self._read(REG_MODEM_CONFIG_2)
        pa = self._read(REG_PA_CONFIG)
        pa_dac = self._read(REG_PA_DAC)
        bws = (7800, 10400, 15600, 20800, 31250, 41700, 62500, 125000, 250000, 500000)
        bw_i = cfg1 >> 4
        return {
            'freq_mhz': round(frf * 61.03515625 / 1000000.0, 3),
            'bw_hz': bws[bw_i] if bw_i < len(bws) else -1,
            'sf': cfg2 >> 4,
            'cr': ((cfg1 >> 1) & 0x07) + 4,
            'implicit': cfg1 & 0x01,
            'crc': (cfg2 >> 2) & 0x01,
            'tx_dbm': (2 + (pa & 0x0f)) if ((pa & 0x80) and pa_dac == 0x84) else -1,
            'pa': pa,
            'pa_dac': pa_dac,
            'cfg1': cfg1,
            'cfg2': cfg2,
            'cfg3': self._read(REG_MODEM_CONFIG_3),
            'sync': self._read(REG_SYNC_WORD),
            'preamble': (self._read(REG_PREAMBLE_MSB) << 8) | self._read(REG_PREAMBLE_LSB),
            'lna': self._read(REG_LNA),
        }

    # ---- config ----

    def standby(self):
        self._write(REG_OP_MODE, MODE_LORA | MODE_STDBY)

    def sleep(self):
        self._write(REG_OP_MODE, MODE_LORA | MODE_SLEEP)

    def set_tx_power(self, level, output_pin=PA_OUTPUT_PA_BOOST_PIN):
        if output_pin == PA_OUTPUT_RFO_PIN:
            level = min(max(level, 0), 14)
            self._write(REG_PA_CONFIG, 0x70 | level)
        else:
            level = min(max(level, 2), 17)
            self._write(REG_PA_CONFIG, PA_BOOST | (level - 2))

    def set_frequency(self, frequency):
        self._frequency = frequency
        hz = frequency * 1000000.0
        x = round(hz / 61.03515625)
        self._write(REG_FRF_MSB, (x >> 16) & 0xff)
        self._write(REG_FRF_MID, (x >> 8) & 0xff)
        self._write(REG_FRF_LSB, x & 0xff)

    def set_spreading_factor(self, sf):
        if sf < 6 or sf > 12:
            raise ValueError('Spreading factor must be between 6-12')
        self._write(REG_DETECTION_OPTIMIZE, 0xc5 if sf == 6 else 0xc3)
        self._write(REG_DETECTION_THRESHOLD, 0x0c if sf == 6 else 0x0a)
        reg2 = self._read(REG_MODEM_CONFIG_2)
        self._write(REG_MODEM_CONFIG_2, (reg2 & 0x0f) | ((sf << 4) & 0xf0))

    def set_bandwidth(self, bw):
        self._bandwidth = bw
        bws = (7800, 10400, 15600, 20800, 31250, 41700, 62500, 125000, 250000)
        i = 9
        for j in range(len(bws)):
            if bw <= bws[j]:
                i = j
                break
        x = self._read(REG_MODEM_CONFIG_1) & 0x0f
        self._write(REG_MODEM_CONFIG_1, x | (i << 4))

    def set_coding_rate(self, denom):
        denom = min(max(denom, 5), 8)
        cr = denom - 4
        reg1 = self._read(REG_MODEM_CONFIG_1)
        self._write(REG_MODEM_CONFIG_1, (reg1 & 0xf1) | (cr << 1))

    def set_preamble_length(self, n):
        self._write(REG_PREAMBLE_MSB, (n >> 8) & 0xff)
        self._write(REG_PREAMBLE_LSB, (n >> 0) & 0xff)

    def set_crc(self, crc=True):
        modem_config_2 = self._read(REG_MODEM_CONFIG_2)
        self._write(REG_MODEM_CONFIG_2, (modem_config_2 | 0x04) if crc else (modem_config_2 & 0xfb))

    def set_sync_word(self, sw):
        self._write(REG_SYNC_WORD, sw)

    def set_implicit(self, implicit=False):
        self._implicit = implicit
        modem_config_1 = self._read(REG_MODEM_CONFIG_1)
        self._write(REG_MODEM_CONFIG_1, (modem_config_1 | 0x01) if implicit else (modem_config_1 & 0xfe))

    # ---- low-level SPI ----

    def _transfer(self, addr, x=0x00):
        resp = bytearray(1)
        self.cs.value(0)
        self.spi.write(bytes([addr]))
        self.spi.write_readinto(bytes([x]), resp)
        self.cs.value(1)
        return resp

    def _read(self, addr):
        return self._transfer(addr & 0x7f)[0]

    def _write(self, addr, x):
        self._transfer(addr | 0x80, x)
