# Stage 01 · Verification

[Overview](../README.md) · [Setup and controls](stage-01.md)

## Desktop checks

From the repository root, run the [test suite](../tests/test_stage01.py) with Python 3.11 or later. It uses the standard library and substitutes a virtual clock, hardware interfaces, display and random input.

```sh
python -B tests/test_stage01.py -v
```

| Check | Expected result |
| --- | --- |
| Morse | All 36 characters round-trip, SOS encodes correctly and invalid symbols return a question mark. |
| Mock GPS | Fixed random inputs produce predictable coordinates. A new receiver has no saved home. |
| Preset selection | SELECT and SEND produce the same Need Water payload. |
| Send boundary | A random byte of 216 succeeds and 217 fails. |
| SOS | Both simulated outcomes print the emergency payload and display the same confirmation. |

The simulation waits 400 ms and compares a random byte with 217. The resulting success probability is a programmed parameter. It conveys no information about radio range or packet delivery. The GPS startup check also uses a random byte. The LoRa startup check always returns true.

## Bench checklist

These are manual checks to perform on a Pico. Record the board revision, MicroPython version, observations and any failed steps separately.

- [ ] Confirm that the startup display, red and green LEDs and buzzer operate.
- [ ] Navigate using both buttons and the encoder. Verify the switch selects the intended item.
- [ ] Compare the serial output for a preset with the [README example](../README.md).
- [ ] Compose a Morse letter and try an invalid sequence. Check the difference in feedback.
- [ ] Save a home location, read it back and restart. Verify that the saved location is gone.
- [ ] Leave the main menu idle for 30 seconds, wake it and verify the next input works.
- [ ] Trigger SOS from the active main menu and compare the local pattern with the serial output.

## Source integrity

The [SHA-256 manifest](stage-01.sha256) covers the four original files. The entry point is stored as main.py so the Pico can start it automatically. To verify an extracted Stage 01 checkout on a system with sha256sum, run the following from the repository root.

```sh
(cd firmware && sha256sum -c ../docs/stage-01.sha256)
```
