# Stage 06 verification

[Stage guide](stage-06.md) · [Checksums](stage-06.sha256) · [Test source](../tests/test_stage06.py)

## Desktop checks

Run from the repository root with Python 3.11 or newer and GNU sha256sum.

```sh
sha256sum -c docs/stage-06.sha256
python -B -m unittest discover -s tests -v
```

Expect six matching firmware files and 57 passing tests in this snapshot. The suite uses temporary storage, a simulated clock and mocked Pico peripherals. Two application instances exchange packets in memory. The tests cover delivery with a lost reply, encoder transitions, settings recovery, slot deletion, fix expiry, midnight rollover and radio register selection.

A passing register test confirms the historical address used by that revision. It does not validate a physical measurement. The original unused local variable `text` in `show_incoming_message` is retained.

## Bench checks still needed

| Procedure | What to record |
| --- | --- |
| Set brightness and reverse the encoder, then power cycle | Confirm both choices persist and the physical direction changes. |
| Send a test message between two nodes, then inspect Device Info | Identify which node received the ACK. Record the last packet readings separately from current channel activity. |
| Search outdoors, then interrupt GPS traffic | Compare satellites in view with fix status. Check that an expired position cannot be sent as live. |
| Cancel a search and repeat it | Capture UART activity and acquisition time. Measure receiver current independently before drawing conclusions about sleep. |
| Save a synthetic location, clear it and restart | Confirm the selected slot is empty and other slots remain intact. |
| Send Morse text and receive an alert while reading the inbox | Check audible feedback, popup dismissal and return to the previous screen. |

Desktop results do not establish RF range, antenna performance, battery life or suitability for emergency use.
