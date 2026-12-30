# RescueLink

**Stage 04 · Two-way LoRa messaging**  
Raspberry Pi Pico · MicroPython · Individual Design Project, General Sir John Kotelawala Defence University

RescueLink explores how people can exchange short messages and locations when cellular service and internet access are unavailable. The project grew out of Dihindu Bandara’s experience of a prolonged blackout in Kandy during Cyclone Ditwah.

Stage 04 replaces the simulated delivery result with a reply from a second node. Each Pico listens for messages, replies automatically and keeps the ten most recent entries in memory. Presets, custom text, Morse messages, SOS alerts and GPS locations share the radio link.

> [!WARNING]
> **Experimental firmware.** A radio acknowledgement does not establish that a person read the message or that help is on the way. A missing reply leaves delivery uncertain. Do not rely on this prototype in an emergency.

## Follow a message

Suppose NODE1 sends the text `OK` to NODE2. The radio first reports local transmission completion. NODE1 then listens for up to 6 seconds for a matching acknowledgement (ACK).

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

- [Setup and pin assignments](docs/stage-04.md) covers the Pico connections, boot checks and controls.
- [Verification](docs/verification.md) explains the desktop tests, bench checks and limitations.
- [Development history](CHANGELOG.md) links the archived stages.

| Firmware | Role |
| --- | --- |
| [main.py](firmware/main.py) | Startup, menus, feedback and payload construction |
| [gps_driver.py](firmware/gps_driver.py) | Background polling, coordinate conversion and persistent storage |
| [lora_driver.py](firmware/lora_driver.py) | SX1278 configuration, packet I/O and CRC checks |
| [messages.py](firmware/messages.py) | Six presets. The older MockGPS class remains in the file but is unused. |
| [morse.py](firmware/morse.py) | Encoder, decoder and SOS timing |
| [ssd1306.py](firmware/ssd1306.py) | Community OLED driver with original attribution |

**Dihindu Bandara** · Electronic & Telecommunication Engineering  
*LoRa-Based Low-Power Emergency Communication System with Button-Based Messaging*
