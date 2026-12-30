# RescueLink

**Stage 02 · Radio and GPS interfaces**  
Raspberry Pi Pico · MicroPython · Individual Design Project, General Sir John Kotelawala Defence University

RescueLink explores how people can exchange short messages and locations when cellular service and internet access are unavailable. The project grew out of Dihindu Bandara’s experience of a prolonged blackout in Kandy during Cyclone Ditwah.

[Stage 01](https://github.com/dihindubandara/rescue-link/tree/v0.1.0) simulated both location and delivery. Stage 02 reads GPS sentences over UART and writes outgoing packets to an SX1278 register interface over SPI. The same buttons and rotary encoder still drive the menus.

> [!WARNING]
> **Single-node experiment.** The radio driver targets a Wokwi model and omits full modem configuration. Delivery acknowledgements are random. The screen can say `SOS SENT` after a local timeout, and a location can be stale. Do not rely on this build for emergency use.

## Two startup revisions

The [first revision](https://github.com/dihindubandara/rescue-link/tree/473a6d2709ebc0aff45a88544ce667f51c664d34) brings up the radio and GPS interfaces. The current revision adds OLED startup recovery for cold power-on. Both retain the same messaging logic and drivers.

## Follow a message

Choose **Send Message → Predefined → Need Water** and press SEND. The serial console prints `[TX] FROM:NODE1|TYPE:PRE|ID:MSG02|MSG:Need Water` before the radio attempt. The prefix identifies the sender. The log records an attempt, even if the driver subsequently times out.

```mermaid
flowchart TD
    Menu["Buttons and encoder"] --> Text["Preset, text, Morse or SOS"]
    Menu --> Location["Location menu"]
    GPS["UART1 · GPRMC"] --> Location
    Location --> Packet["Add NODE1 sender ID"]
    Text --> Packet
    Packet --> FIFO["Write payload over SPI0"]
    FIFO --> Done{"Local TxDone?"}
    Done -->|Timeout or error| Fail["Failure feedback"]
    Done -->|Yes| Random["Simulate delivery response"]
    Random -->|Success| OK["Green LED"]
    Random -->|Timeout| Fail
```

## Run the prototype

- [Setup and pin assignments](docs/stage-02.md) covers the Pico connections, boot checks and controls.
- [Verification](docs/verification.md) explains the desktop tests, bench checks and limitations.
- [Development history](CHANGELOG.md) links the archived stages.

| Firmware | Role |
| --- | --- |
| [main.py](firmware/main.py) | Startup, menus, feedback and payload construction |
| [gps_driver.py](firmware/gps_driver.py) | UART buffering, coordinate conversion and home location |
| [lora_driver.py](firmware/lora_driver.py) | SX1278 register access, FIFO writes and transmit completion |
| [messages.py](firmware/messages.py) | Six presets. The older MockGPS class remains in the file but is unused. |
| [morse.py](firmware/morse.py) | Encoder, decoder and SOS timing |
| [ssd1306.py](firmware/ssd1306.py) | Community OLED driver with original attribution |

**Dihindu Bandara** · Electronic & Telecommunication Engineering  
*LoRa-Based Low-Power Emergency Communication System with Button-Based Messaging*
