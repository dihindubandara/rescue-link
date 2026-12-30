#!/usr/bin/env python3
"""survey_analyze.py - merge the two nodes' survey logs into one table.

Usage:
    python3 survey_analyze.py node1_survey_log.csv node2_survey_log.csv
    python3 survey_analyze.py node1.csv node2.csv --out summary.csv

Copy each node's survey_log.csv off the Pico first (Thonny: View > Files,
right-click the file on the Pico > Download). Either file alone also works:
a TX log alone gives sent / ACK-return figures, an RX log alone gives
delivery and signal figures (delivery is then measured against the run's
planned probe count n).

One output row per run (TX node + run number). Pairing assumes the two
nodes of this project: probes heard by node X belong to the run of the
other node. Standard library only.

COLUMNS
    pdr_pct       distinct probes heard by the RX node / probes sent
    ack_pct       survey ACKs that returned / probes sent
    ack_given_delivered_pct
                  of the probes that WERE heard, how many ACKs got back
                  (the return-path reliability)
    max_loss_streak
                  longest run of consecutive probes not heard
    rssi_*        packet RSSI at the RX node, dBm, from the raw register
                  with the plain datasheet offset (-164 at 433 MHz)
    rssi_ref_med  same packets using Semtech's reference-driver formula
                  (adds raw/16, and adds the SNR when SNR is negative) -
                  shown side by side because the correct calibration is
                  still an open question; the raw bytes are in the log
    snr_*         packet SNR, dB, from the signed raw register
    noise_rx_med / noise_tx_med
                  idle-channel level (register 0x1b), dBm, at each end
                  (an uncalibrated indicator, not a measured noise floor)
"""
import argparse
import csv
import statistics
import sys
from collections import defaultdict

CONFIG_KEYS = ("freq_mhz", "bw_hz", "sf", "cr", "sync", "preamble")


# ---------------------------------------------------------------- parsing
def parse_log(path):
    """-> list of {'meta': {...}, 'rows': [dict, ...], 'file': path}"""
    runs, cur, header = [], None, None
    with open(path, newline="") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                meta = {}
                for tok in line[1:].split():
                    if "=" in tok:
                        k, v = tok.split("=", 1)
                        meta[k] = v
                cur = {"meta": meta, "rows": [], "file": path}
                runs.append(cur)
            elif line.startswith("run,"):
                header = line.split(",")
            elif header and cur is not None:
                cur["rows"].append(dict(zip(header, next(csv.reader([line])))))
    return runs


def _i(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- conversions
def rssi_plain(raw, freq_mhz=433.0):
    return raw - (157 if freq_mhz >= 779.0 else 164)


def snr_db(raw):
    return (raw - 256 if raw > 127 else raw) * 0.25


def rssi_ref(raw_rssi, raw_snr, freq_mhz=433.0):
    """Semtech LoRaMac-node sx1276.c: offset + rssi + (rssi >> 4), plus the
    integer SNR (rounded) when it is negative."""
    s8 = raw_snr - 256 if raw_snr > 127 else raw_snr
    snr_int = (s8 + 2) >> 2
    off = -157 if freq_mhz >= 779.0 else -164
    r = off + raw_rssi + (raw_rssi >> 4)
    return r + snr_int if snr_int < 0 else r


def _med(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def _min(vals):
    vals = [v for v in vals if v is not None]
    return min(vals) if vals else None


def _max(vals):
    vals = [v for v in vals if v is not None]
    return max(vals) if vals else None


def _pct(a, b):
    return None if not b else round(100.0 * a / b, 1)


def _streak(delivered, total):
    best = cur = 0
    for q in range(1, total + 1):
        cur = 0 if q in delivered else cur + 1
        best = max(best, cur)
    return best


# ---------------------------------------------------------------- analysis
def analyse(runs):
    nodes = {r["meta"].get("node") for r in runs}
    units = defaultdict(lambda: {"tx": None, "rx_rows": [], "rx_meta": [], "order_pair": False})
    zero_rx = []
    for r in runs:
        m = r["meta"]
        node = m.get("node")
        if m.get("role") == "T":
            units[(node, _i(m.get("run")))]["tx"] = r
        elif m.get("role") == "R":
            if not r["rows"]:
                zero_rx.append(r)        # heard nothing: no session id to pair on
            others = nodes - {node}
            tx_node = next(iter(others)) if len(others) == 1 else "?"
            for row in r["rows"]:
                u = units[(tx_node, _i(row.get("sid")))]
                u["rx_rows"].append(row)
                if r not in u["rx_meta"]:
                    u["rx_meta"].append(r)

    # An RX run that heard nothing has no session id. Pair it with an
    # unmatched TX run from the other node at the same location, in run
    # order, and say so in the notes.
    unmatched = sorted((k for k, u in units.items() if u["tx"] and not u["rx_meta"]),
                       key=lambda k: k[1] or 0)
    silent = sorted(zero_rx, key=lambda r: _i(r["meta"].get("run")) or 0)
    used = set()
    for k in unmatched:
        loc_k = _i(units[k]["tx"]["meta"].get("loc"))
        for r in silent:
            if (id(r) not in used and r["meta"].get("node") != k[0]
                    and _i(r["meta"].get("loc")) == loc_k):
                units[k]["rx_meta"].append(r)
                units[k]["order_pair"] = True
                used.add(id(r))
                break
    for i, r in enumerate(x for x in silent if id(x) not in used):
        units[("?", -(i + 1))]["rx_meta"].append(r)

    out = []
    for (tx_node, sid), u in units.items():
        notes = []
        tx, rx_rows = u["tx"], u["rx_rows"]
        tx_meta = tx["meta"] if tx else {}
        rx_meta = u["rx_meta"][0]["meta"] if u["rx_meta"] else {}
        freq = float(tx_meta.get("freq_mhz") or rx_meta.get("freq_mhz") or 433.0)
        loc = _i(tx_meta.get("loc")) if tx else (
            _i(rx_rows[0].get("loc")) if rx_rows else _i(rx_meta.get("loc")))
        n = _i(tx_meta.get("n")) if tx else (
            _i(rx_rows[0].get("n")) if rx_rows else _i(rx_meta.get("n")))
        tx_rows = tx["rows"] if tx else []
        sent = len(tx_rows) if tx else n
        if tx and tx_meta.get("done") == "0":
            notes.append("TX stopped early")
        if not tx:
            notes.append("no TX log (PDR vs planned n)")
        if u["order_pair"]:
            notes.append("RX heard nothing; paired by location/run order")
        elif not tx and not rx_rows and u["rx_meta"]:
            notes.append("RX heard nothing")

        first = {}
        for row in rx_rows:
            q = _i(row.get("seq"))
            if q is not None and q not in first:
                first[q] = row
        delivered = set(first)
        have_rx = bool(rx_rows) or bool(u["rx_meta"])
        if not have_rx:
            notes.append("no RX log")
        acked = {_i(r["seq"]) for r in tx_rows if r.get("ack") == "1"}

        rssi_p = [rssi_plain(v, freq) for v in (_i(r.get("rssi_raw")) for r in first.values()) if v is not None]
        rssi_r = [rssi_ref(a, b, freq) for a, b in
                  ((_i(r.get("rssi_raw")), _i(r.get("snr_raw"))) for r in first.values())
                  if a is not None and b is not None]
        snr = [snr_db(v) for v in (_i(r.get("snr_raw")) for r in first.values()) if v is not None]
        noise_rx = [rssi_plain(v, freq) for v in (_i(r.get("noise_raw")) for r in rx_rows) if v is not None]
        noise_tx = [rssi_plain(v, freq) for v in (_i(r.get("noise_raw")) for r in tx_rows) if v is not None]
        ack_rssi = [rssi_plain(v, freq) for v in (_i(r.get("ack_rssi_raw")) for r in tx_rows) if v is not None]

        if tx and u["rx_meta"]:
            for k in CONFIG_KEYS:
                if tx_meta.get(k) != rx_meta.get(k):
                    notes.append("radio setting mismatch: %s %s vs %s" % (k, tx_meta.get(k), rx_meta.get(k)))
            if loc is not None and rx_rows and _i(rx_rows[0].get("loc")) != loc:
                notes.append("location number differs between nodes")

        out.append({
            "loc": loc, "tx_node": tx_node, "sid": sid if (sid is None or sid > 0) else None,
            "n": n, "sent": sent,
            "tx_fail": sum(1 for r in tx_rows if r.get("tx_ok") == "0") if tx else None,
            "delivered": len(delivered) if have_rx else None,
            "pdr_pct": _pct(len(delivered), sent) if have_rx else None,
            "ack_pct": _pct(len(acked), sent) if tx else None,
            "ack_given_delivered_pct": (_pct(len(acked & delivered), len(delivered))
                                        if (tx and have_rx and delivered) else None),
            "max_loss_streak": _streak(delivered, sent) if (have_rx and sent) else None,
            "rssi_med": _med(rssi_p), "rssi_min": _min(rssi_p), "rssi_max": _max(rssi_p),
            "rssi_ref_med": _med(rssi_r),
            "snr_med": _med(snr), "snr_min": _min(snr), "snr_max": _max(snr),
            "noise_rx_med": _med(noise_rx), "noise_tx_med": _med(noise_tx),
            "ack_rssi_med": _med(ack_rssi),
            "lat": tx_meta.get("lat") or rx_meta.get("lat") or "",
            "lon": tx_meta.get("lon") or rx_meta.get("lon") or "",
            "notes": "; ".join(notes),
        })
    out.sort(key=lambda r: (r["loc"] if r["loc"] is not None else 1 << 30, r["sid"] or 0))
    return out


COLUMNS = ["loc", "tx_node", "sid", "n", "sent", "tx_fail", "delivered", "pdr_pct", "ack_pct",
           "ack_given_delivered_pct", "max_loss_streak", "rssi_med", "rssi_min", "rssi_max",
           "rssi_ref_med", "snr_med", "snr_min", "snr_max", "noise_rx_med", "noise_tx_med",
           "ack_rssi_med", "lat", "lon", "notes"]


def _fmt(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return ("%.1f" % v).rstrip("0").rstrip(".")
    return str(v)


def print_table(results):
    cols = ["loc", "tx_node", "sid", "sent", "delivered", "pdr_pct", "ack_pct", "max_loss_streak",
            "rssi_med", "rssi_ref_med", "snr_med", "noise_rx_med", "notes"]
    rows = [[_fmt(r[c]) for c in cols] for r in results]
    widths = [max(len(c), *(len(x[i]) for x in rows)) if rows else len(c) for i, c in enumerate(cols)]
    print("  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    for x in rows:
        print("  ".join(v.ljust(w) for v, w in zip(x, widths)))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Merge survey logs from both nodes.")
    ap.add_argument("files", nargs="+", help="survey_log.csv from each node")
    ap.add_argument("--out", help="write the full per-run table to this CSV")
    args = ap.parse_args(argv)
    runs = []
    for p in args.files:
        runs += parse_log(p)
    if not runs:
        sys.exit("no survey runs found (expected '# run=...' lines)")
    seen = defaultdict(int)
    for r in runs:
        seen[(r["meta"].get("node"), r["meta"].get("role"), r["meta"].get("run"))] += 1
    for k, c in seen.items():
        if c > 1:
            print("WARNING: run counter %s appears %d times (settings reset?)" % (k, c), file=sys.stderr)
    results = analyse(runs)
    print_table(results)
    if args.out:
        with open(args.out, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS)
            w.writeheader()
            for r in results:
                w.writerow({k: ("" if r[k] is None else r[k]) for k in COLUMNS})
        print("\nwrote", args.out)
    return results


if __name__ == "__main__":
    main()
