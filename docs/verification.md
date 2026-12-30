# Stage 07 verification

[Stage guide](stage-07.md) · [Checksums](stage-07.sha256) · [Test source](../tests/test_stage07.py)

## Desktop checks

Run from the repository root with Python 3.11 or newer. The tests use only the standard library.

```sh
python tools/check.py
```

The [runner](../tools/check.py) checks SHA-256 digests and syntax for the ten archived files, then runs three suites in a temporary directory.

| Suite | Expected result | Coverage |
| --- | --- | --- |
| [Application](../tests/test_stage07.py) | 64 tests pass | Mocked Pico peripherals, two-node messaging, GPS, survey routing, cancellation, radio recovery and low storage |
| [Survey engine](../tests/test_survey.py) | ALL SURVEY TESTS PASSED | Ten tests covering timing, losses, duplicates, interrupted runs and CSV output |
| [Analysis](../tests/test_analyze.py) | ANALYSIS TESTS PASSED | Compare merged results with simulated deliveries, including a silent receiver, missing logs and a radio mismatch |

The analyzer suite runs assertions at script level. Ordinary unittest discovery alone misses this coverage. Both original survey scripts use simulated radio traffic. The original application retains an unused local variable in `show_incoming_message`.

## Bench checks still needed

| Procedure | What to record |
| --- | --- |
| [Run a paired survey](survey.md) and swap roles | Check session IDs, failed sends, forward delivery and round-trip success against the original rows. |
| Set brightness and reverse the encoder, then power cycle | Confirm both choices persist and the physical direction changes. |
| Send a test message between two nodes, then inspect Device Info | Identify which node received the ACK. Record the last packet readings separately from current channel activity. |
| Search outdoors, then interrupt GPS traffic | Compare satellites in view with fix status. Check that an expired position cannot be sent as live. |
| Cancel a search and repeat it | Capture UART activity and acquisition time. Measure receiver current independently before drawing conclusions about sleep. |
| Save a synthetic location, clear it and restart | Confirm the selected slot is empty and other slots remain intact. |
| Send Morse text and receive an alert while reading the inbox | Check audible feedback, popup dismissal and return to the previous screen. |

Desktop results do not establish RF range, antenna performance, battery life or suitability for emergency use.
