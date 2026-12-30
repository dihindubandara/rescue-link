# Stage 02 · Verification

[Overview](../README.md) · [Setup](stage-02.md)

## Desktop checks

Run from the repository root with Python 3.11 or newer. The [tests](../tests/test_stage02.py) use the standard library and load the original application, message catalog, Morse tables and both historical drivers. They substitute a virtual clock, deterministic random inputs, a display and MicroPython hardware interfaces.

```sh
python -B tests/test_stage02.py -v
sha256sum -c docs/stage-02.sha256
```

The second command checks the [six firmware hashes](stage-02.sha256) on systems with sha256sum.

| Area | Expected behavior |
| --- | --- |
| Display | An initial OLED error propagates before the menu starts. |
| GPS | UART activity alone passes startup. Split sentences, southern and western coordinates, home storage and stale fixes are exercised. |
| Radio | The driver accepts version 0x12 and rejects an unexpected version. A timeout or SPI exception skips the simulated acknowledgement. |
| Messaging | The app prefixes NODE1, supports both preset actions and switches the simulated result between random values 216 and 217. |
| SOS and Morse | The SOS screen still says SENT after a timeout. All 36 Morse characters round-trip. |

## Bench checklist

These checks require equipment. Desktop tests provide no measurements of radio range, position accuracy, power consumption or actual delivery.

- [ ] Observe the OLED during a cold start and record any initialization errors.
- [ ] Confirm that absent UART traffic produces the GPS error screen. Press SEND to continue.
- [ ] Supply a synthetic active GPRMC sentence, then a void sentence. Compare the displayed position with the previous fix.
- [ ] Save a home location and restart to verify that the stored position clears.
- [ ] In a radio simulator, compare TxDone and timeout behavior with the same preset. Record the serial output and LED pattern separately.
