# Measuring a two-node link

[Setup](stage-07.md) · [Survey engine](../firmware/survey.py) · [Analyzer](../tools/survey_analyze.py)

## Before the run

Use one transmitter and one receiver. Confirm different node IDs and matching radio settings. Record the site, distance, antenna orientation, obstructions and which node is transmitting. Use a new location ID for each measurement point. The number is a label you choose, independent of GPS.

Open **Settings → Survey** on both nodes. Set **Loc ID** from 01 to 99 with UP or DOWN and save with BACK. Select **Probes** to cycle through 20, 50 and 100. The transmitter determines the count. The default is 50.

## Collect paired logs

1. On the receiving node choose **Run RX**. It waits indefinitely for the first probe. If nothing arrives, wait until TX finishes and use BACK to record the silent run.
2. On the other node choose **Run TX**, check the location and count, then press SEND. BACK cancels before transmission or stops an active run.
3. Allow roughly one minute for 20 probes. The nominal spacing is three seconds with a two-second reply window. Interruptions such as SOS can extend the run. RX ends on the final sequence number or after about 60 seconds of silence following a probe.
4. Check both save results. Copy each `survey_log.csv` off the board before using **Log / Clear**. Preserve the original filenames in separate folders or rename the copies. Swap roles and repeat to measure the opposite direction.

## Trace a probe

| Packet | Example before padding | Meaning |
| --- | --- | --- |
| Probe | `SVY|F:NODE1|S:7|Q:3|N:20|L:5|` | Session 7, sequence 3 of 20, location 5 |
| Reply | `SVA|F:NODE2|S:7|Q:3` | NODE2 acknowledges sequence 3 in session 7 |

The engine pads short probes to 40 characters. It does not truncate longer packets. Keep IDs short and ASCII for comparable payload sizes. Survey traffic bypasses the ordinary inbox and ACK handler. During a run, the firmware keeps up to 16 pending survey packets. A late matching reply can update an earlier row while the transmitter is still collecting replies.

## Analyze one pair of nodes

```sh
python tools/survey_analyze.py node1.csv node2.csv --out summary.csv
```

Each file has one header, a `# run=...` metadata line per run and per-packet rows. Keep those metadata lines. The receiver has its own local run counter. Its `sid` identifies the transmitter’s run. If the receiver heard nothing, the analyzer uses location and run order to infer a pairing. Verify these cases against field notes. Separate data collected before and after a settings reset to avoid reused session numbers.

| Summary field | Interpretation |
| --- | --- |
| `sent`, `tx_fail` | Attempt rows, including local transmission failures, and the count of those failures |
| `pdr_pct` | Distinct received sequences divided by attempted probes, as a percentage |
| `ack_pct` | Acknowledged sequences divided by attempted probes, as a percentage |
| `ack_given_delivered_pct` | Percentage of delivered sequences also acknowledged at TX |
| `max_loss_streak` | Longest consecutive gap in received sequence numbers |
| `rssi_med`, `snr_med` | Median signal level in dBm and signal-to-noise ratio in dB for first receptions |
| `noise_rx_med`, `noise_tx_med` | Median sampled channel levels, which can include unrelated traffic |
| `notes` | Missing logs, inferred matches, early stops or configuration differences |

Without a transmitter log the analyzer uses the planned count. Without a receiver log, delivery is unknown. Check the metadata for frequency, power and firmware before pooling results. The TX value of `ack_dt_ms` measures the interval from local TX completion to reply reception. The RX value measures reply turnaround. Neither is one-way latency.

## Protect the data

Rows are buffered until the run ends. Power loss can discard the current run. The application checks for at least 16 KiB of free space before appending and prints the run to serial even on a file write failure. Capture the serial output if space is low. Coordinates and GPS time can appear in metadata when a fresh fix exists at save time. Review logs, summaries and serial captures before sharing.
