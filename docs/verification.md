# Stage 05 · Verification

[Overview](../README.md) · [Controls guide](stage-05.md) · [Revision history](../CHANGELOG.md)

## Repeat the desktop checks

Run from the repository root with Python 3.11 or newer. The second command verifies the [firmware manifest](stage-05.sha256) on systems with sha256sum.

```sh
python -B tests/test_stage05.py -v
sha256sum -c docs/stage-05.sha256
```

| Historical source | Tests passed | Revision focus |
| --- | ---: | --- |
| main9.py | 38 | Encoder and SOS wake-up |
| main10.py | 43 | Blind Morse shortcuts |
| main11.py | 45 | Dismissal and deletion cues |
| main12.py | 48 | OLED layout and send results |

Each count belongs to the test suite in that revision. The suites share tests, so the counts are not cumulative. Run the suite from the desired commit.

## Interface checks

The tests feed encoder states and button releases into the application. They exercise both directions, reversed wiring configuration, contact reversal, invalid jumps, SOS wake-up and the 1,499 versus 1,500 ms MORSE boundary. A scripted dot and dash decode to A before SEND.

The long-press checks cover idle entry, shared event handling, SOS priority, nested entry prevention and cleanup after a timeout.

The suite verifies the delete cue and checks the incoming SOS footer separately from the local dismissal notice.

Display checks cover the centered SOS heading, long text alignment, GPS spacing and the success and failure display paths. These tests inspect drawing calls, not physical legibility.

## Messaging and GPS regression checks

The [desktop suite](../tests/test_stage05.py) loads two copies of the application and sets the second node ID in memory. A simulated link passes outgoing bytes into the peer packet handler and queues replies for the sender. Separate driver checks exercise register logic with simulated inputs. The test harness substitutes the clock, peripherals and display, and uses temporary storage.

- A text message reaches the peer history. Its automatic ACK completes the send without creating an inbox entry on the sender.
- Dropping only the ACK leaves the original message in the receiver history while the sender reports failure.
- The preset test follows the field names used by this revision. Tests preserve historical limitations, including unmatched replies surviving counter wrap.
- Driver checks cover radio detection, CRC rejection, transmit completion, timeout and return to listening after a send error.
- Regression checks cover GPS slots, stale fixes, storage failures, Morse and OLED startup.

## Physical checks still required

- [ ] Turn the encoder slowly and quickly. Compare menu movement with physical detents in both directions.
- [ ] With the screen idle, verify the wake gesture on an isolated test setup with radio output simulated.
- [ ] Enter, correct and cancel a Morse message using only the sound cues after startup. Record any ambiguous tones.
- [ ] Check text clipping and readability on the actual OLED.
- [ ] Confirm both node labels, radio startup and matching settings.
- [ ] Exchange custom text in both directions. Compare the sender’s transmission number with the receiver’s reply.
- [ ] Compare preset and custom text behavior. Record the actual response on both displays.
- [ ] In a controlled bench demonstration, compare an ordinary popup with a local SOS alert. Distinguish the radio ACK from user dismissal.
- [ ] Check incoming traffic during an open alert and inbox detail screen. Record missed or delayed messages.
- [ ] Restart and compare volatile history with the saved location slots.

No physical range, latency, energy consumption or delivery rate is inferred from these tests.
