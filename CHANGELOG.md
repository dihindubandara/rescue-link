# Development history

## Stage 02 · Initial integration

- Preserved the first hardware-interface snapshot, main1.py, with gps_driver0.py and lora_driver0.py under their runtime module names.
- Replaced the simulated GPS source in the application with UART parsing. Added a sender ID, SPI transmission and local completion checks. Peer acknowledgement remains simulated.
- Added desktop regression tests for the historical behavior.

## v0.1.0 · Stage 01 · Single-node interface

The first prototype combines button and encoder input, an OLED menu, Morse composition, local SOS feedback and a simulated location workflow. The [stage guide](https://github.com/dihindubandara/rescue-link/blob/v0.1.0/docs/stage-01.md) records the controls for this version.

The four firmware files preserve the original Stage 01 source, including comments. The entry point was renamed from `main0.py` to `main.py`. The desktop tests and documentation are separate additions.
