# Stage 01 · Setup and controls

[Overview](../README.md) · [Verification](verification.md)

## Hardware

Use a Raspberry Pi Pico running MicroPython, a 128 × 64 SSD1306 I²C display, six momentary buttons, a KY-040 rotary encoder with a push switch, a PWM buzzer and two LEDs. This build needs neither a second node nor a radio or GPS module.

The table follows [main.py](../firmware/main.py). GP numbers refer to GPIO signals, not physical header positions.

| Peripheral | Pico GPIO | Configuration |
| --- | --- | --- |
| OLED | GP0 SDA, GP1 SCL | I²C0 at 400 kHz, driver default address 0x3C |
| Navigation | GP2 UP, GP3 DOWN, GP4 BACK | Inputs with internal pull-ups |
| Actions | GP5 SEND, GP6 SOS, GP7 MORSE | Inputs with internal pull-ups |
| Buzzer | GP8 | PWM output |
| Indicators | GP9 red, GP10 green | Digital outputs |
| Encoder | GP11 CLK, GP12 DT, GP13 SW | Falling edge on CLK, SW selects |

Use normally open button contacts to ground. Check module voltage compatibility, LED current limiting and buzzer drive requirements against the actual components. This is a signal map, not a complete circuit schematic.

## Start the prototype

1. Connect to the Pico through a MicroPython editor such as Thonny. Back up any existing files on the board.
2. Copy `messages.py`, `morse.py` and `ssd1306.py` from [firmware](../firmware/) to the root of the Pico filesystem.
3. Copy `main.py` last, alongside the other three files. Restart the board and watch the serial console.
4. Look for the startup checks and the **EMERGENCY COMM** menu. A simulated GPS error can appear by design. Press **SEND** to continue past it.

The OLED initializes before the self-test. If startup stops there, check the I²C connection and display address. If importing MockGPS fails, make sure all four files came from this stage.

## Controls

| Screen | Action |
| --- | --- |
| Main menu | Rotate or use UP/DOWN to navigate. Click the encoder to open an item. |
| Predefined | Either SELECT or SEND submits the highlighted preset in this build. |
| Custom Text | Cycle through letters, digits, space and period. SELECT adds a character. BACK removes one. SEND submits the composed text. |
| Morse Code | UP enters a dot, DOWN a dash. SELECT decodes the current group. SEND submits the decoded text. |
| Main menu, MORSE shortcut | A short press opens Morse composition. Hold for at least 1.5 seconds to enter Blind Morse mode. SEND exits that mode after processing the message. A long MORSE press exits without sending. |
| Location | SELECT or SEND activates the highlighted action. Save Home Loc stores a generated fix in RAM. Restarting clears it. |

**Example** — To compose the letter A, press UP, DOWN and then click the encoder. The input `.-` becomes `A`. Press SEND and look for `[TX] TYPE:MOR|MSG:A` in the console.

The main menu turns off the OLED after 30 seconds of inactivity. The first input wakes the display and is consumed. Submenus use a three-minute timeout. Custom text and standard Morse composition support draft recovery in RAM. Idle mode still polls inputs and provides no measurement of battery life.
