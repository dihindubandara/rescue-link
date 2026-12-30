# RescueLink

**Off-grid emergency messaging over LoRa**  
**Status · Ongoing** &nbsp; | &nbsp; Raspberry Pi Pico · MicroPython &nbsp; | &nbsp; [Stage 07 · v0.7.0](https://github.com/dihindubandara/rescue-link/releases/tag/v0.7.0)

RescueLink lets two people exchange short messages, SOS alerts and GPS coordinates directly over radio when cellular service and internet access are unavailable. Each device can send and receive, and neither needs a gateway.

[Hardware and setup](docs/stage-07.md) · [Survey guide](docs/survey.md) · [Verification](docs/verification.md) · [Development history](CHANGELOG.md)

<table>
  <tr>
    <td width="53%" align="center"><img src="docs/images/rescuelink-pair.webp" width="100%" alt="Two powered RescueLink boards side by side, each with an antenna and an illuminated OLED menu"></td>
    <td width="47%" align="center"><img src="docs/images/rescuelink-node.webp" width="100%" alt="Close-up of one board with the Pico on the left, GPS above the OLED, six buttons on the right and rotary encoder below"></td>
  </tr>
  <tr>
    <td align="center"><em>Two working prototypes for direct LoRa communication</em></td>
    <td align="center"><em>One node with the emergency menu open</em></td>
  </tr>
</table>

## Why RescueLink

During Cyclone Ditwah, a prolonged blackout in Kandy prompted a practical question. How could someone ask for water, report that they were safe or share their location if the usual networks went down? RescueLink puts those actions on a dedicated device with physical controls and audible feedback.

> [!WARNING]
> RescueLink is an experimental prototype. A radio acknowledgement cannot confirm that someone read the message or dispatched help. Do not rely on it as your sole means of emergency communication.

## What each node can do

| Function | How it works |
| --- | --- |
| Emergency messaging | Choose one of six presets, including **Need Water**, **Need Rescue** and **Safe**, or compose custom text. |
| SOS | Trigger a repeating alert on the receiving node. SEND dismisses it locally. Share coordinates separately. |
| Location sharing | Send a live GPS fix less than ten seconds old or choose a saved location. |
| Morse input | Hold MORSE for 1.5 seconds and release. Enter dots and dashes with distinct tones, then click the encoder to decode a letter. |
| Inbox | Review up to ten messages and track unread entries. Restarting clears the inbox. |
| Link survey | Exchange numbered probes and log signal strength, signal-to-noise ratio and acknowledgements on both nodes. |

## Hardware and firmware

| Component | Role |
| --- | --- |
| Raspberry Pi Pico | Runs the [MicroPython application](firmware/main.py) and handles the controls |
| SX1278 Ra-02 | Sends and receives [LoRa packets](firmware/lora_driver.py) over SPI |
| NEO-6M | Supplies [coordinates and fix time](firmware/gps_driver.py) over UART |
| SSD1306 OLED | Displays menus, incoming messages and radio diagnostics |
| Six push buttons, rotary encoder, LEDs and buzzer | Provide navigation, text entry and visual and audible feedback |

The current `survey-3` build requests **434 MHz**, **125 kHz bandwidth**, **SF7** and **17 dBm** transmit power. These are configuration values. Actual output power and usable range require measurement. GPS stays active because the prototype receiver continued sending data during earlier sleep experiments.

## Getting started

### Test on a computer

From the repository root, use Python 3.11 or newer. The desktop checks use the standard library.

```sh
python tools/check.py
```

The [test runner](tools/check.py) verifies the ten archived source files, runs the application tests and simulates radio links with packet loss. See [verification](docs/verification.md) for expected results and hardware checks.

### Exchange a message on two Picos

1. Follow the [wiring and startup guide](docs/stage-07.md). Use the same firmware revision on both boards and confirm that the radio settings are permitted where you operate.
2. Copy the six supporting modules from [firmware](firmware/) to each Pico. In the second board’s deployment copy of `main.py`, change `NODE_ID` to `"NODE2"`. Copy `main.py` last.
3. Check that both radios pass startup. On NODE1, open **Send Message → Predefined**, choose **Safe** and press SEND. Check NODE2’s inbox.

NODE2 automatically replies with the message number. If NODE1 displays **Not Confirmed**, either the message or its reply may have been lost. The inbox on NODE2 helps distinguish the two outcomes.

## Measuring link performance

A survey records both sides of the exchange. For example, if NODE2 receives 18 of 20 probes and NODE1 receives 15 replies, forward delivery is **90%** and round-trip success is **75%**. This example illustrates the calculation.

1. Open **Settings → Survey** on both devices and set the same location ID.
2. Start **Run RX** on NODE2. On NODE1 select 20 probes, choose **Run TX** and press SEND.
3. Copy each board’s `survey_log.csv` to your computer as `node1.csv` and `node2.csv`. Logs can contain GPS coordinates. Review them before sharing.
4. Run the [analyzer](tools/survey_analyze.py) from the repository root.

```sh
python tools/survey_analyze.py node1.csv node2.csv --out summary.csv
```

The [survey guide](docs/survey.md) explains how to pair runs, interpret missing replies and compare signal measurements.

## Ongoing evaluation

The [seven development stages](CHANGELOG.md) trace the project from the first prototype to the current survey firmware. Field evaluation will compare line-of-sight and obstructed paths, measure delivery and latency at different distances, and assess power consumption during GPS acquisition, listening and transmission.

---

**[Dihindu Bandara](https://github.com/dihindubandara)** · Electronic & Telecommunication Engineering  
Individual Design Project · General Sir John Kotelawala Defence University  
*LoRa-Based Low-Power Emergency Communication System with Button-Based Messaging*
