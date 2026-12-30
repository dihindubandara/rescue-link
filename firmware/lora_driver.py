# lora_driver.py
#
# Minimal SX1278 driver matched to THIS project's simulated Wokwi chip
# (sx1278.chip.c). It implements just enough of the real SX127x register
# interface to prove out SPI wiring, FIFO burst writes, and the TX/IRQ
# handshake - it is NOT a full LoRa modem driver (no real frequency
# synthesizer or modem-config math), since the simulated chip doesn't
# model actual RF and there's no second simulated node to talk to yet.
#
# TO SWITCH TO REAL HARDWARE:
#   Replace this file with a full driver, e.g. the community 'sx127x'
#   MicroPython library used at
#   https://wokwi.com/projects/383932581911302145 - real silicon needs
#   the full modem configuration (spreading factor, bandwidth, coding
#   rate, etc.) that this class intentionally skips. main.py only calls
#   begin() and send(), so swapping the implementation is a drop-in change.

import time

REG_FIFO = 0x00
REG_OP_MODE = 0x01
REG_FIFO_ADDR_PTR = 0x0D
REG_IRQ_FLAGS = 0x12
REG_PAYLOAD_LENGTH = 0x22
REG_VERSION = 0x42

MODE_SLEEP = 0x00
MODE_STDBY = 0x01
MODE_TX = 0x03
LORA_MODE = 0x80

IRQ_TX_DONE = 0x08


class LoRaError(Exception):
    pass


class SimpleLoRa:
    def __init__(self, spi, cs, reset, dio0=None):
        self.spi = spi
        self.cs = cs
        self.reset = reset
        self.dio0 = dio0
        self.cs.value(1)
        self._reset_chip()

    def _reset_chip(self):
        self.reset.value(0)
        time.sleep_ms(5)
        self.reset.value(1)
        time.sleep_ms(10)

    def _write_reg(self, addr, value):
        self.cs.value(0)
        self.spi.write(bytes([0x80 | addr, value]))
        self.cs.value(1)

    def _read_reg(self, addr):
        self.cs.value(0)
        self.spi.write(bytes([addr & 0x7F]))
        result = self.spi.read(1)
        self.cs.value(1)
        return result[0]

    def begin(self):
        version = self._read_reg(REG_VERSION)
        if version != 0x12:
            raise LoRaError("SX1278 not detected (got version 0x%02X)" % version)
        self._write_reg(REG_OP_MODE, LORA_MODE | MODE_SLEEP)
        self._write_reg(REG_OP_MODE, LORA_MODE | MODE_STDBY)
        return True

    def send(self, payload, timeout_ms=1000):
        if isinstance(payload, str):
            payload = payload.encode()

        self._write_reg(REG_FIFO_ADDR_PTR, 0x00)
        self.cs.value(0)
        self.spi.write(bytes([0x80 | REG_FIFO]))  # burst-write starting at FIFO
        self.spi.write(payload)
        self.cs.value(1)

        self._write_reg(REG_PAYLOAD_LENGTH, len(payload))
        self._write_reg(REG_IRQ_FLAGS, 0xFF)      # clear all flags
        self._write_reg(REG_OP_MODE, LORA_MODE | MODE_TX)

        start = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
            flags = self._read_reg(REG_IRQ_FLAGS)
            if flags & IRQ_TX_DONE:
                self._write_reg(REG_IRQ_FLAGS, IRQ_TX_DONE)  # clear TxDone
                self._write_reg(REG_OP_MODE, LORA_MODE | MODE_STDBY)
                return True
            time.sleep_ms(5)
        return False
