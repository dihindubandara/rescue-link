# RescueLink

**Stage 03 · GPS acquisition and saved locations**  
Raspberry Pi Pico · MicroPython · Individual Design Project, General Sir John Kotelawala Defence University

RescueLink explores how people can exchange short messages and locations when cellular service and internet access are unavailable. The project grew out of Dihindu Bandara’s experience of a prolonged blackout in Kandy during Cyclone Ditwah.

Stage 03 lets a user save a position while a GPS fix is available and send it later. The Pico reads GPS data during menu waits and while the display is asleep. Three named locations survive a restart when saved successfully.

> [!WARNING]
> **Experimental single-node build.** A “live” position can be stale. The radio driver targets a Wokwi model and delivery acknowledgements are simulated. Even the SOS confirmation can appear after a local timeout. Do not rely on this build for emergency communication.

## Try the location workflow

1. Open **Location → Save Location**. Pick **Home1**, **Home2** or **Emergency**. Use BACK to cancel the search if no fix is available.
2. Check for the saved confirmation. After a restart, open **Send Saved Loc** and look for `[set]` beside the slot.
3. Choose the slot to attempt transmission. The serial log identifies the slot and includes its coordinates. Use synthetic data for demonstrations.

```mermaid
flowchart TD
    UART["UART1 GPS sentences"] --> Cache["Last valid position in RAM"]
    Cache --> Live["Send Live GPS"]
    Cache --> Save["Save Location"]
    Save --> Slots["Home1 · Home2 · Emergency"]
    Slots -->|Successful write| Disk["saved_locations.json"]
    Disk -->|Restart| Slots
    Slots --> Saved["Send Saved Loc"]
    Live --> TX["Local radio attempt"]
    Saved --> TX
```

**Send Live GPS** uses the last valid fix, even if it was acquired earlier. **Send Saved Loc** uses a named position and works without a current fix. Selecting the Emergency slot does not trigger SOS.

## Two display revisions

The [first revision](https://github.com/dihindubandara/rescue-link/tree/42f74fc5cc319c4c48bf3c960ac21ab1c4153d62) prints the label and coordinates together. The second puts the label above the coordinates. A save confirmation shows four decimal places, while the live-send screen shows five. Both packet formats retain five decimal places.

## Run the prototype

- [Setup and pin assignments](docs/stage-03.md) covers the Pico connections, boot checks and controls.
- [Verification](docs/verification.md) explains the desktop tests, bench checks and limitations.
- [Development history](CHANGELOG.md) links the archived stages.

| Firmware | Role |
| --- | --- |
| [main.py](firmware/main.py) | Startup, menus, feedback and payload construction |
| [gps_driver.py](firmware/gps_driver.py) | Background polling, coordinate conversion and persistent storage |
| [lora_driver.py](firmware/lora_driver.py) | SX1278 register access, FIFO writes and transmit completion |
| [messages.py](firmware/messages.py) | Six presets. The older MockGPS class remains in the file but is unused. |
| [morse.py](firmware/morse.py) | Encoder, decoder and SOS timing |
| [ssd1306.py](firmware/ssd1306.py) | Community OLED driver with original attribution |

**Dihindu Bandara** · Electronic & Telecommunication Engineering  
*LoRa-Based Low-Power Emergency Communication System with Button-Based Messaging*
