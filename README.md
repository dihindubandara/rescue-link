# RescueLink

**Stage 01 · Single-node prototype**  
Raspberry Pi Pico · MicroPython · Individual Design Project, General Sir John Kotelawala Defence University

RescueLink explores how people can exchange short messages and locations over LoRa when cellular service and internet access are unavailable. The project grew out of Dihindu Bandara’s experience of a prolonged blackout in Kandy during Cyclone Ditwah.

This first build focuses on a practical question. How can someone compose a request for help with six buttons, a rotary encoder and a small display?

> [!WARNING]
> **Stage 01 cannot send an emergency alert.** The Pico generates sample coordinates and simulates delivery locally. The screen can show `SOS SENT` even when the simulation reports failure.

## Try the interface

With the [Pico set up](docs/stage-01.md), open **Send Message → Predefined**, move down once to **Need Water** and press **SEND**. The serial console prints `[TX] TYPE:PRE|ID:MSG02|MSG:Need Water`. The buzzer and LEDs demonstrate the feedback a user would receive after a send attempt.

| Interaction | What happens on the node |
| --- | --- |
| Predefined messages | Choose food, water, medicine, rescue, shelter or a safe-status message. |
| Custom text | Turn the encoder to choose a character and click to add it. |
| Morse input | Enter dots and dashes, then decode each character. Blind Morse mode adds audio and LED cues. |
| Location | Generate a sample fix or save a home position for the current session. |
| SOS | Play the local Morse distress pattern and simulate sending an emergency message. |

## How it works

```mermaid
flowchart TD
  Inputs["Buttons and encoder"] --> Menu["Pico event loop"]
  Menu --> Compose["Preset, text or Morse"]
  Menu --> Position["Mock GPS and home position"]
  Menu --> Alert["Local SOS pattern"]
  Compose --> Send["Simulated send"]
  Position --> Send
  Alert --> Send
  Send --> Log["Serial payload"]
  Send --> Result["Random success or timeout"]
  Result --> Feedback["LED and buzzer feedback"]
  Menu --> Screen["OLED menus"]
```

## Explore the build

- [Setup, pin assignments and controls](docs/stage-01.md)
- [Desktop tests and bench checklist](docs/verification.md)
- [Development history](CHANGELOG.md)

| Firmware | Responsibility |
| --- | --- |
| [main.py](firmware/main.py) | Startup, events, menus, drafts, SOS and simulated transmission |
| [messages.py](firmware/messages.py) | Six predefined messages and the simulated GPS receiver |
| [morse.py](firmware/morse.py) | Character tables, sound timings and SOS pattern |
| [ssd1306.py](firmware/ssd1306.py) | Community MicroPython OLED driver with its original attribution |

## Project direction

The project is ongoing. This repository follows the development sequence, beginning with the interface prototype. The next stage introduces hardware interfaces for the radio and GPS. Two-node delivery, range and energy consumption require separate measurements.

**Dihindu Bandara** · Electronic & Telecommunication Engineering  
*LoRa-Based Low-Power Emergency Communication System with Button-Based Messaging*
