# RescueLink

**Stage 07 · Two-node LoRa surveys**  
Raspberry Pi Pico · MicroPython · Individual Design Project, General Sir John Kotelawala Defence University

RescueLink explores how people can exchange short messages and locations when cellular service and internet access are unavailable. The project grew out of Dihindu Bandara’s experience of a prolonged blackout in Kandy during Cyclone Ditwah.

**Ongoing project** · main19.py · survey-1 · 433 MHz

When a sender gets no reply, did the message fail to arrive, or did the reply get lost? RescueLink’s survey mode records both sides of a LoRa exchange. The receiver logs the probes it heard. The transmitter logs the acknowledgements it received. Matching the two logs separates forward delivery from round-trip success.

> [!WARNING]
> **Experimental firmware.** A radio acknowledgement does not establish that a person read the message or that help is on the way. A missing reply leaves delivery uncertain. Do not rely on this prototype in an emergency.

## Run a survey

1. Follow the [Pico setup guide](docs/stage-07.md) to prepare two nodes with distinct IDs and the same firmware revision.
2. On both nodes open **Settings → Survey** and select the same location ID. Start **Run RX** first. On the transmitter select **20 probes**, open **Run TX** and press SEND.
3. Copy each board’s `survey_log.csv` to a different filename. From the repository root run the analyzer on your computer.

```sh
python tools/survey_analyze.py node1.csv node2.csv --out summary.csv
```

For example, if 18 of 20 probes arrive and 15 replies return, forward delivery is **90%** and round-trip success is **75%**. These are illustrative numbers. See the [survey guide](docs/survey.md) for the log format, timing and interpretation.

**Without hardware**, run `python tools/check.py` with Python 3.11 or newer to verify the archived files and simulate two nodes.

## Check a node

1. Open **Settings → Brightness**. Use UP or DOWN to preview five levels, then BACK to save. Use **Encoder Dir** to reverse navigation.
2. Open **Location → Send Live GPS**. The satellite count shows search progress. A valid fix must be younger than ten seconds. BACK cancels the search.
3. Open **Settings → Device Info**. **Noise** samples current channel RSSI about once a second. A nearby transmission can raise it even when no packet is decoded. **RSSI** and **SNR** describe the last received packet, including an ACK.

See the [stage guide](docs/stage-07.md) for driver versions, GPS limitations and example packets.

## Try Morse input

Start at the main menu, in a submenu using the shared input loop, or with the display idle. Hold MORSE for at least 1.5 seconds, then release it to enter Blind Morse mode. The green LED and ready tone signal entry.

| Action | Result |
| --- | --- |
| Press UP, then DOWN | Enter a dot and a dash. Each has a distinct tone. |
| Click the encoder | Decode `.-` as the letter A. |
| Press SEND | Attempt to send `TYPE:MOR|MSG:A` and stay in the mode. |
| Hold and release MORSE again | Exit the mode. |

The [stage guide](docs/stage-07.md) explains when the shortcut is available and how to interpret the cues. The interface still needs the OLED to initialize at boot.

## Follow a message

Suppose NODE1 sends the text `OK` to NODE2. The radio first reports local transmission completion. NODE1 then uses a nominal 6-second window for a matching acknowledgement (ACK).

```mermaid
sequenceDiagram
    participant A as NODE1
    participant B as NODE2
    A->>B: FROM:NODE1|MID:1|TYPE:TXT|MSG:OK
    B-->>A: ACK:1|FROM:NODE2
    B->>B: Queue popup and update inbox
    A->>A: Match reply to transmission 1
```

The sender uses MID for the transmission number and reserves ID for the preset code. Both nodes should run the same revision.

## What the operator sees

- **Ordinary message** — SEND dismisses the popup. It also closes after about 15 seconds.
- **SOS** — The alert repeats until the user presses SEND. This action dismisses the local alert. The automatic radio reply has already been attempted.
- **Inbox** — Opening a message in the inbox clears its unread marker. Dismissing its popup alone leaves the marker in place. Restarting clears message history. Saved GPS locations use separate persistent storage.

## Run the prototype

- [Setup and pin assignments](docs/stage-07.md) covers the Pico connections, boot checks and controls.
- [Verification](docs/verification.md) explains the desktop tests, bench checks and limitations.
- [Development history](CHANGELOG.md) links the archived stages.

| Firmware | Role |
| --- | --- |
| [survey.py](firmware/survey.py) | Probe scheduling, reply matching and CSV logging |
| [main.py](firmware/main.py) | Startup, menus, feedback and payload construction |
| [gps_driver.py](firmware/gps_driver.py) | Background polling, coordinate conversion and persistent storage |
| [lora_driver.py](firmware/lora_driver.py) | SX1278 configuration, packet I/O and CRC checks |
| [messages.py](firmware/messages.py) | Six presets. The older MockGPS class remains in the file but is unused. |
| [morse.py](firmware/morse.py) | Encoder, decoder and SOS timing |
| [ssd1306.py](firmware/ssd1306.py) | Community OLED driver with original attribution |

**Dihindu Bandara** · Electronic & Telecommunication Engineering  
*LoRa-Based Low-Power Emergency Communication System with Button-Based Messaging*
