# Stage 06 · Device settings and diagnostics

[Overview](../README.md) · [Desktop and bench checks](verification.md) · [Stage 05](https://github.com/dihindubandara/rescue-link/tree/v0.5.0)

## Reproduce the snapshot

This checkout preserves `main18.py` as `firmware/main.py`. Each commit uses the filenames expected by the Pico imports. The firmware bytes, including comments and indentation, match the original Older Versions archive. Driver pairings are inferred from the available methods and archive timestamps. There is no per-board deployment manifest.

| Application | GPS module | LoRa module | Change |
| --- | --- | --- | --- |
| main13.py | gps_driver2.py | lora_driver2.py | Settings and GPS freshness |
| main14.py | gps_driver2.py | lora_driver2.py | Continuous Blind Morse input |
| main15.py | gps_driver3.py | lora_driver2.py | GPS sleep experiment |
| main16.py | gps_driver4.py | lora_driver2.py | UART diagnostics and inbox labels |
| main17.py | gps_driver4.py | lora_driver3.py | Live channel level |
| main18.py | gps_driver4.py | lora_driver3.py | Repeated archive snapshot |

The [changelog](../CHANGELOG.md) links earlier commits. Use the entire firmware directory from one commit to keep its driver interfaces together.

1. Start with the [desktop tests](verification.md) for a reproducible exchange without radio hardware.
2. For a bench setup, use two MicroPython Picos with compatible SX1278 modules, antennas and the peripherals below. Back up each filesystem. Copy the five supporting modules from [firmware](../firmware/) to each board root.
3. The archived source identifies NODE1. In a separate deployment copy for the second board, set `NODE_ID` to `"NODE2"`. Copy each board’s `main.py` last. Keep both boards on the same protocol revision.
4. Verify the radio self-test on each board. Skipping an error with SEND leaves the radio unavailable. Use synthetic positions for demonstrations. Only operate where the selected radio settings are permitted.

## Settings and storage

Brightness previews OLED contrast values 40, 90, 140, 190 and 255. BACK writes the choice. SELECT in Encoder Dir toggles and saves the direction immediately. The application writes a temporary file before renaming it to `device_settings.json`. Missing or unreadable settings fall back to maximum brightness and normal direction. A save failure is logged to the console, so verify persistence after restarting.

Clear Data separates inbox history from the saved coordinates. Back up `saved_locations.json` before clearing a slot or all positions. Restarting clears the inbox and retains the saved files.

## Reading Device Info

**Noise** samples current channel RSSI about once a second. A nearby transmission can raise it even when no packet is decoded. **RSSI** and **SNR** describe the last received packet, including an ACK. A dash pair means no value is available. Packet RSSI is reported in dBm and SNR in dB.

For comparisons across revisions, exclude SNR from main13–main16. The older driver scales register 0x1B as signed quarter-decibels. The newer driver reads packet SNR at 0x19, packet RSSI at 0x1A and current channel RSSI at 0x1B. The Noise row is a single sample and can include traffic.

## Encoder and wake-up

The encoder interrupt reads CLK and DT together. The transition table adds or subtracts one for a valid step and ignores a two-bit jump. Reversing direction before the threshold cancels partial progress. With the original direction setting, `00 → 10 → 11` emits UP and `00 → 01 → 11` emits DOWN. An encoder with a different number of transitions per detent may feel different.

After 30 seconds at the main menu the OLED turns off. The Pico still polls inputs, GPS and radio traffic. An ordinary wake gesture is consumed. An SOS release powers the display and invokes the alert handler. An incoming message can also wake the display temporarily.

## Blind Morse mode

Hold MORSE for at least 1.5 seconds and release. The shared event loop and idle loop recognize this gesture. SOS has priority if both events arrive together. A guard prevents an exit gesture from starting a second session and resets even if a timeout interrupts the session.

Some screens read buttons directly. In particular, incoming message popups do not use the shared shortcut handler. Close the popup or return to a menu before entering the mode. The shortcut cannot bypass a failed OLED startup.

| Input | Effect in Blind Morse mode |
| --- | --- |
| UP / DOWN | Append a dot or dash with an audible cue. |
| Encoder click | Decode the current symbol group. An invalid group triggers error tones and the red LED. |
| BACK | Clear the pending group, or remove the last decoded character if the group is empty. |
| SEND | Send decoded text, clear it and stay in the mode. Empty SEND gives an error cue. A pending group must be decoded first. |
| Long MORSE | Leave without sending. |

The three-minute menu inactivity limit also applies here. Blind Morse does not save an unfinished draft. This mode provides audio cues after startup. Usability with a physical device remains to be evaluated.

Custom text now includes `+ - / : ? !`. The inbox title shows the stored count and capacity. Closing a received SOS shows “SOS Dismissed”.

The incoming SOS footer reads `SEND=dismiss`. Dismissing the popup does not transmit another ACK. In Custom Text, BACK sounds the delete cue only when a character is removed.

## Display details

The outgoing SOS heading starts at x=20, y=10 on the 128 × 64 display. The GPS search screen leaves a blank line above “SOS still works”. The text renderer clamps the left position to zero for oversized centered strings without wrapping them.

On SOS success the screen shows “SOS SENT”. On failure it shows “No Ack Received” and “Message Not Sent”. The same failure display covers a local transmit problem and a lost reply. The latter can occur even when the other node has the message.

## Radio and packet format

The application requests 433 MHz, 17 dBm and sync word 0x12. The driver defaults to 125 kHz bandwidth, SF7, coding rate 4/5, an eight-symbol preamble, explicit headers and CRC. These are software settings. No output power or range was measured here.

At startup the driver checks the version register for 0x12. The application switches to continuous reception. A high DIO0 prompts a flag check. The driver discards CRC errors and requires RxDone before reading the FIFO. For outgoing packets the driver waits for TxDone with a nominal two-second timeout. The application returns to receive mode and waits for a numeric ACK after successful transmission.

| Field | Meaning |
| --- | --- |
| FROM | Sending node label |
| MID | Transmission number, wrapping after 9999 |
| TYPE | PRE, TXT, MOR, SOS, GPS or LOC |
| MSG | Preset text, custom text, decoded Morse or emergency message |
| TIME | Optional local fix time for live GPS |
| SLOT, LAT, LON | Saved slot name where applicable and coordinates |
| ACK | Number echoed by the receiving node |

Use the same revision on both nodes. MID identifies the transmission and ID identifies a preset such as MSG02. The OLED text “Message Not Sent” also appears if the receiver got the packet but the reply was lost. Check the peer inbox before interpreting that notice. The radio and GPS continue to be polled inside incoming alert and inbox detail loops. Blocking tones and screen delays can still postpone other work.

## Limits of the acknowledgement

Matching uses the number alone. The firmware does not check the reply sender against an expected peer. Unmatched ACKs can remain in memory until a number is reused. A late reply can therefore look like confirmation for a later send. The ten-entry history limit does not cap the separate queue of pending popups. Repeated packets may appear more than once.

## Cold-start recovery

The Pico waits 400 ms before setting up I²C and tries the display up to six times. Each OSError adds a 200 ms delay. If all six attempts fail, the red LED and a 300 Hz buzzer turn on for 150 ms, followed by 700 ms off and another attempt. This cycle repeats until the display responds.

A persistent alert means the firmware has not reached the normal self-test. Check the display address, SDA and SCL. The SEND bypass applies only after display initialization succeeds.

## Pico signals

| Peripheral | GPIO assignments | Configuration |
| --- | --- | --- |
| SSD1306 OLED | GP0 SDA, GP1 SCL | I²C0 at 400 kHz, 128 × 64, address 0x3C |
| Navigation | GP2 UP, GP3 DOWN, GP4 BACK | Internal pull-ups |
| Actions | GP5 SEND, GP6 SOS, GP7 MORSE | Internal pull-ups |
| Feedback | GP8 buzzer, GP9 red LED, GP10 green LED | PWM buzzer, digital indicators |
| Encoder | GP11 CLK, GP12 DT, GP13 switch | Both edges on CLK and DT |
| SX1278 | GP16 MISO, GP17 CS, GP18 SCK, GP19 MOSI | SPI0, 5 MHz, mode 0 |
| Radio control | GP22 reset, GP26 DIO0 | DIO0 signals packet arrival. The driver reads IRQ flags over SPI. |
| NEO-6M | GP20 Pico TX → GPS RX, GP21 Pico RX ← GPS TX | UART1 at 9600 baud |

## Controls

Rotate the encoder or use UP/DOWN to navigate. Press the encoder to select. In the predefined and location menus, both SELECT and SEND activate the highlighted action. For custom text, SELECT adds a character and SEND submits the message.

From the main menu, tap MORSE to compose or hold it for 1.5 seconds for Blind Morse mode. UP enters a dot, DOWN a dash and SELECT decodes a character. SOS plays the local distress pattern before attempting the alert. The SOS packet contains no coordinates.

## Finding a position

The startup check accepts any UART traffic within roughly 1.5 seconds. A valid position requires an active GPRMC sentence. The parser handles split lines and converts degrees and minutes to signed decimal degrees. It does not verify the NMEA checksum.

The event loop calls `gps.poll()` while waiting for input. The idle loop also polls with the OLED off. This is cooperative polling, so long blocking operations can interrupt it. The Location title shows the cached status when the menu redraws.

**Send Live GPS** and **Save Location** use the same search screen. If the cache is empty, the screen updates about once a second. The five-minute hint is an estimate. The search has no fixed deadline or three-minute menu timeout. BACK cancels and SOS invokes the alert handler before the search resumes. The separate three-second `get_live_fix()` fallback is not used by this screen.

A void GPRMC sentence clears the fix. At an age of 10,000 ms, `has_fix()` rejects even a retained coordinate pair. GPGSV counts satellites in view independently. When the receiver provides timing data, live packets can include the fix time in Sri Lanka local time (UTC+05:30). Saved slots contain coordinates only.

### GPS sleep experiment

After self-test the application requests sleep. A search sends wake bytes, captures the fix and time together, then requests sleep again on success or cancellation. The driver clears the cached fix and stops parsing while marked asleep. This can leave the menu showing no fix immediately after a successful search.

The project’s later hardware notes report continued UART traffic despite the sleep request. The software flag cannot confirm receiver standby or reduced power consumption. The archived build retains these commands for reproducibility.

## Saving and sending

| Menu choice | Source | Result |
| --- | --- | --- |
| Send Live GPS | Cached or newly acquired fix | Attempts a GPS packet |
| Send Saved Loc | Selected slot in memory | Attempts a LOC packet or reports an empty slot |
| Save Location | Cached or newly acquired fix | Overwrites the selected slot without sending |

The driver updates RAM first, writes `saved_locations.json.tmp`, then renames it to `saved_locations.json`. A failed rename can leave the new value visible in RAM while the old value remains on disk. After “Save failed!”, verify the stored position before using it. Missing or invalid JSON starts with empty slots. Existing JSON dictionaries are accepted without checking every slot value.

### Example location packets

```text
FROM:NODE1|MID:2|TYPE:GPS|LAT:7.50000|LON:80.25000|TIME:01/01 01:30 LKT
FROM:NODE1|MID:3|TYPE:LOC|SLOT:Home2|LAT:7.50000|LON:80.25000
```

The payloads are plain text. Keep real coordinates, saved location files and private serial logs out of shared demonstrations.
