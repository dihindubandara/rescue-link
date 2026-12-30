# Stage 03 · Verification

[Overview](../README.md) · [Location guide](stage-03.md)

## Desktop checks

Run from the repository root using Python 3.11 or newer. The standard-library [tests](../tests/test_stage03.py) load the original application and drivers with a virtual clock, mock peripherals and temporary storage. They use synthetic coordinates. The second command checks the [six firmware hashes](stage-03.sha256) on systems with sha256sum.

```sh
python -B tests/test_stage03.py -v
sha256sum -c docs/stage-03.sha256
```

The [first revision](https://github.com/dihindubandara/rescue-link/tree/42f74fc5cc319c4c48bf3c960ac21ab1c4153d62) passed 23 desktop tests. The second passed 25. The revised checks verify two-line confirmations, unchanged single-line notices and the absence of automatic wrapping for long coordinates. The tests record historical behavior, including known limitations.

| Area | Checks |
| --- | --- |
| GPS | Activity without a fix, split sentences, sign conversion, cached positions after void data and silence |
| Event loop | Polling during menu waits and idle, SOS handling and cancellation during search |
| Storage | Three slots, overwrite, reload, missing or invalid JSON, failed rename and RAM versus disk state |
| Interface | Empty-slot handling, packet formatting and the OLED text calls for live and saved confirmations |
| Regression | Display startup retries, radio detection, timeout and exception handling, simulated acknowledgements, presets, Morse and SOS |

## Bench checklist

These checks remain unverified on physical hardware. Use a simulator or controlled test setup with synthetic positions. Record observations independently of the desktop results.

- [ ] Acquire a fix while another menu is open and again while the display is asleep.
- [ ] Start with no fix. Try BACK during acquisition and check that the chosen slot remains unchanged.
- [ ] Save all three slots, restart and compare the retrieved positions with the inputs.
- [ ] Compare the OLED output for short and long signed coordinates. Check the rightmost digits.
- [ ] Compare a live payload and a saved payload with the receiver disconnected after acquisition.
- [ ] Check actual flash behavior when replacing an existing JSON file.

The tests do not establish position accuracy, battery life, radio range or delivery to a second node.
