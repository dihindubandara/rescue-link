# Development history

## v0.7.0 · Stage 07 · Two-node LoRa surveys

### Latest · Stable working snapshot

Move both nodes to 434.000 MHz with an explicit 17 dBm software ceiling. Show the requested frequency and power in Device Info. Label logs `survey-3` and add the application version to run metadata. Keep the GPS receiver listening continuously after the sleep experiment.

### [main19.py](https://github.com/dihindubandara/rescue-link/tree/ff962ff4ff8ce83967ec72efa43255ec831db3cb) · First archived survey build

Add Settings → Survey, numbered probes, survey acknowledgements, packet and channel register logging, and a two-log desktop analyzer. Keep survey traffic separate from the inbox. Change the missing-ACK display to “Not Confirmed” because a reply can be lost after delivery. This snapshot requests 433 MHz at 17 dBm and labels logs `survey-1`.

## v0.6.0 · Stage 06 · Device settings and diagnostics

### [main18.py](https://github.com/dihindubandara/rescue-link/tree/v0.6.0) · Repeated archive snapshot

Preserve the separately named main18.py milestone. Its bytes match main17.py exactly, and the selected drivers are unchanged.

### [main17.py](https://github.com/dihindubandara/rescue-link/tree/2ca6cc6103e2b6cf7b555521187245c8aa2024cb) · Live channel level

Refresh Device Info about once per second. Read channel RSSI separately and correct the packet SNR register in the historical LoRa driver.

### [main16.py](https://github.com/dihindubandara/rescue-link/tree/14b215fd5c6cbdf4013b5694211c0c1faf5d2449) · UART diagnostics and inbox labels

Log GPS commands and pending UART data during requested sleep. Expand the inbox detail prompt to SEL=delete BACK.

### [main15.py](https://github.com/dihindubandara/rescue-link/tree/8ef4c999b1020f907263d05206e1121060ea2bce) · GPS sleep experiment

Request wake before acquisition and sleep on exit. Capture the timestamp alongside coordinates before clearing the fix.

### [main14.py](https://github.com/dihindubandara/rescue-link/tree/bf10caf0863b4a85e88d4f59b0d86f88b3c7b95e) · Continuous Blind Morse input

Keep the mode active after SEND, signal empty sends and skip deletion prompts for empty location slots.

### [main13.py](https://github.com/dihindubandara/rescue-link/tree/2da8fde38f5b6aa565430f56a43facc1ff658bef) · Settings and GPS freshness

Add brightness and encoder preferences, data clearing, packet diagnostics and satellite counts. Reject void or expired fixes and include local fix time when available. Process incoming alerts while waiting for an ACK or reading the inbox.

## v0.5.0 · Stage 05 · Controls and accessibility

### [main12.py](https://github.com/dihindubandara/rescue-link/tree/v0.5.0) · OLED layout and send results

Center the outgoing SOS heading, add space to the GPS search screen and route SOS results through the shared send-status display.

### [main11.py](https://github.com/dihindubandara/rescue-link/tree/cf1a4e0d8b741d3e1da98cc689ae3a538310d2f1) · Dismissal and deletion cues

Label the incoming SOS action SEND=dismiss. Play a deletion cue when BACK removes a custom-text character.

### [main10.py](https://github.com/dihindubandara/rescue-link/tree/99afbab56e62d1e1c035ff490eb6780725572cf9) · Blind Morse shortcuts

Handle a long MORSE press in shared event waits and during idle. Guard against nested sessions, expand custom punctuation and show inbox capacity.

### [main9.py](https://github.com/dihindubandara/rescue-link/tree/28ebcb849dd71b3d17a84821430748f7f1c17b7e) · Encoder and SOS wake-up

Track both quadrature signals on rising and falling edges. Count two signed transitions per navigation event and process SOS when it wakes the display.

## v0.4.0 · Stage 04 · Two-way LoRa messaging

### [main8.py](https://github.com/dihindubandara/rescue-link/tree/v0.4.0) · Reception during alerts

Poll the radio and GPS during normal popups, SOS alerts and inbox detail views. Sound the error tone on failed SOS attempts and confirm custom character selection audibly.

### [main7.py](https://github.com/dihindubandara/rescue-link/tree/82e76f96c653f6102ff1b8bb1fc8c5cf133772b0) · OLED feedback

Limit scrolling menus to four visible entries, label SOS history as Emergency and show a two-line failure notice for ordinary sends.

### [main6.py](https://github.com/dihindubandara/rescue-link/tree/cdd9a7ae227f739147b338f0b01a44afccbb60f4) · Separate message identifiers

Use MID for transmission numbers and ID for preset codes. Extend the ACK window to six seconds, track unread entries and report missing replies on the send screens.

### [main5.py](https://github.com/dihindubandara/rescue-link/tree/ead8977c201ac951e8dda51352941dd248414d51) · Two-way radio and inbox

Configure the SX1278, listen for incoming packets, acknowledge numeric IDs and retain the last ten messages. The first implementation uses a three-second reply window and reuses ID in presets.

## v0.3.0 · Stage 03 · GPS acquisition and saved locations

### OLED confirmations · main4.py

- Separated live-send and save labels from their coordinate values while retaining single-line notices.
- Preserved the GPS driver, storage format and radio payloads from the first revision.
- Updated the [location guide](https://github.com/dihindubandara/rescue-link/blob/v0.3.0/docs/stage-03.md) and [verification results](https://github.com/dihindubandara/rescue-link/blob/v0.3.0/docs/verification.md).

### [Background polling · main3.py](https://github.com/dihindubandara/rescue-link/tree/42f74fc5cc319c4c48bf3c960ac21ab1c4153d62)

- Integrated gps_driver1.py with the existing event and idle loops.
- Added a cancellable GPS search with SOS handling and three persistent slots in place of the single in-memory home location.
- Added live and saved coordinate packet checks and tests for storage failures.

## v0.2.0 · Stage 02 · Radio and GPS interfaces

### OLED recovery · main2.py

- Added the historical startup delay, six display attempts and recurring audible and visual alerts until recovery. No changes to the radio, GPS or message logic between the two snapshots.
- Documented [pin assignments and startup behavior](https://github.com/dihindubandara/rescue-link/blob/v0.2.0/docs/stage-02.md) and [verification results](https://github.com/dihindubandara/rescue-link/blob/v0.2.0/docs/verification.md).

### [Initial integration · main1.py](https://github.com/dihindubandara/rescue-link/tree/473a6d2709ebc0aff45a88544ce667f51c664d34)

- Preserved the first hardware-interface snapshot, main1.py, with gps_driver0.py and lora_driver0.py under their runtime module names.
- Replaced the simulated GPS source in the application with UART parsing. Added a sender ID, SPI transmission and local completion checks. Peer acknowledgement remains simulated.
- Added desktop regression tests for the historical behavior.

## v0.1.0 · Stage 01 · Single-node interface

The first prototype combines button and encoder input, an OLED menu, Morse composition, local SOS feedback and a simulated location workflow. The [stage guide](https://github.com/dihindubandara/rescue-link/blob/v0.1.0/docs/stage-01.md) records the controls for this version.

The four firmware files preserve the original Stage 01 source, including comments. The entry point was renamed from `main0.py` to `main.py`. The desktop tests and documentation are separate additions.
