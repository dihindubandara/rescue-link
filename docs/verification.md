# Stage 04 · Verification

[Overview](../README.md) · [Two-node guide](stage-04.md) · [Revision history](../CHANGELOG.md)

## Repeat the desktop checks

Run from the repository root with Python 3.11 or newer. The second command verifies the [firmware manifest](stage-04.sha256) on systems with sha256sum.

```sh
python -B tests/test_stage04.py -v
sha256sum -c docs/stage-04.sha256
```

| Historical source | Tests passed | Revision focus |
| --- | ---: | --- |
| main5.py | 29 | Two-way radio and inbox |
| main6.py | 30 | Separate message identifiers |
| main7.py | 31 | OLED feedback |
| main8.py | 32 | Reception during alerts |

Each count belongs to the test suite in that revision. The suites share tests, so the counts are not cumulative. Run the suite from the desired commit.

## What the tests establish

The [desktop suite](../tests/test_stage04.py) loads two copies of the application and sets the second node ID in memory. A simulated link passes outgoing bytes into the peer packet handler and queues replies for the sender. Separate driver checks exercise register logic with simulated inputs. The test harness substitutes the clock, peripherals and display, and uses temporary storage.

- A text message reaches the peer history. Its automatic ACK completes the send without creating an inbox entry on the sender.
- Dropping only the ACK leaves the original message in the receiver history while the sender reports failure.
- The preset test follows the field names used by this revision. Tests preserve historical limitations, including unmatched replies surviving counter wrap.
- Driver checks cover radio detection, CRC rejection, transmit completion, timeout and return to listening after a send error.
- Regression checks cover GPS slots, stale fixes, storage failures, Morse and OLED startup.

## Physical checks still required

- [ ] Confirm both node labels, radio startup and matching settings.
- [ ] Exchange custom text in both directions. Compare the sender’s transmission number with the receiver’s reply.
- [ ] Compare preset and custom text behavior. Record the actual response on both displays.
- [ ] In a controlled bench demonstration, compare an ordinary popup with a local SOS alert. Distinguish the radio ACK from user dismissal.
- [ ] Check incoming traffic during an open alert and inbox detail screen. Record missed or delayed messages.
- [ ] Restart and compare volatile history with the saved location slots.

No physical range, latency, energy consumption or delivery rate is inferred from these tests.
