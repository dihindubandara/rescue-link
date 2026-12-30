# Stage 03 · Location guide

[Overview](../README.md) · [Verification](verification.md) · [Previous prototype](https://github.com/dihindubandara/rescue-link/tree/v0.2.0)

## Reproduce the build

The [first revision](https://github.com/dihindubandara/rescue-link/tree/42f74fc5cc319c4c48bf3c960ac21ab1c4153d62) uses `main3.py`. The current revision uses the original `main4.py`, `gps_driver1.py` and `lora_driver0.py` as `main.py`, `gps_driver.py` and `lora_driver.py`. Both revisions use identical GPS, radio, display, message and Morse modules.

1. Use a Pico running MicroPython or an equivalent simulator with the expected peripheral models. Back up the board filesystem first.
2. Copy all five support modules from [firmware](../firmware/) to the board root. Copy `main.py` last. Keep the filenames as published.
3. Restart with a serial console open. The main menu reads **N1 EMERGENCY**. Press SEND to bypass a failed LoRa or GPS check for a UI demonstration. Bypassing a check does not repair the connection.

This snapshot includes Python sources only. The custom Wokwi chip models and simulator wiring project are separate dependencies. The signal map below follows the code and does not specify power connections or level conversion.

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
| Encoder | GP11 CLK, GP12 DT, GP13 switch | Falling-edge interrupt on CLK |
| SX1278 | GP16 MISO, GP17 CS, GP18 SCK, GP19 MOSI | SPI0, 5 MHz, mode 0 |
| Radio control | GP22 reset, GP26 DIO0 | DIO0 is assigned. The driver polls the IRQ register over SPI. |
| NEO-6M | GP20 Pico TX → GPS RX, GP21 Pico RX ← GPS TX | UART1 at 9600 baud |

## Controls

Rotate the encoder or use UP/DOWN to navigate. Press the encoder to select. In the predefined and location menus, both SELECT and SEND activate the highlighted action. For custom text, SELECT adds a character and SEND submits the message.

From the main menu, tap MORSE to compose or hold it for 1.5 seconds for Blind Morse mode. UP enters a dot, DOWN a dash and SELECT decodes a character. SOS plays the local distress pattern before attempting the alert. The SOS packet contains no coordinates.

## Finding a position

The startup check accepts any UART traffic within roughly 1.5 seconds. A valid position requires an active GPRMC sentence. The parser handles split lines and converts degrees and minutes to signed decimal degrees. It does not verify the NMEA checksum.

The event loop calls `gps.poll()` while waiting for input. The idle loop also polls with the OLED off. This is cooperative polling, so long blocking operations can interrupt it. The Location title shows the cached status when the menu redraws.

**Send Live GPS** and **Save Location** use the same search screen. If the cache is empty, the screen updates about once a second. The five-minute hint is an estimate. The search has no fixed deadline or three-minute menu timeout. BACK cancels and SOS invokes the alert handler before the search resumes. The separate three-second `get_live_fix()` fallback is not used by this screen.

Once cached, a fix has no age limit. A void sentence or loss of UART traffic leaves the previous coordinates available. The label “OK” means a fix was acquired at some point during this boot.

## Saving and sending

| Menu choice | Source | Result |
| --- | --- | --- |
| Send Live GPS | Cached or newly acquired fix | Attempts a GPS packet |
| Send Saved Loc | Selected slot in memory | Attempts a LOC packet or reports an empty slot |
| Save Location | Cached or newly acquired fix | Overwrites the selected slot without sending |

The driver updates RAM first, writes `saved_locations.json.tmp`, then renames it to `saved_locations.json`. A failed rename can leave the new value visible in RAM while the old value remains on disk. After “Save failed!”, verify the stored position before using it. Missing or invalid JSON starts with empty slots. Existing JSON dictionaries are accepted without checking every slot value.

The first revision draws each save or live-send confirmation on one line, which can clip coordinates on the 128-pixel display. The second draws the label at y=24 and the coordinates at y=34. Long signed coordinate pairs can still exceed the 16-character width. Single-line notices retain y=28.

### Example serial output

These examples use synthetic coordinates. The log is printed before the SPI transfer.

```text
[TX] FROM:NODE1|TYPE:GPS|LAT:7.50000|LON:80.25000
[TX] FROM:NODE1|TYPE:LOC|SLOT:Home2|LAT:7.50000|LON:80.25000
```

**Radio.** Startup expects register 0x42 to read 0x12. Sending writes the payload and polls for TxDone for up to one second. The driver does not set carrier frequency, spreading factor or bandwidth. There is no peer receive path. After local completion the application compares a random byte with 217 to choose feedback. This threshold says nothing about radio range.

**Privacy.** The JSON files and serial console can contain precise coordinates. Keep both JSON files off GitHub. Use synthetic sentences for demonstrations and remove real locations from shared logs.
