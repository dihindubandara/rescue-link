"""survey.py - numbered-probe link survey for the LoRa emergency nodes.

PURPOSE
    Answers "what fraction of packets get through at this location, and
    how strong are they?" without depending on the normal message/ACK
    protocol or on anyone watching a screen. Both nodes log every packet
    attempt, so a failed location still produces data on BOTH ends (zero
    received is a result, not a gap).

HOW A RUN WORKS
    TX node: sends N numbered probes, one every PROBE_PERIOD_MS.
             "SVY|F:NODE1|S:<run>|Q:<seq>|N:<total>|L:<loc>|xxxx" (padded
             to PROBE_LEN so every probe has the same airtime).
    RX node: logs every probe it decodes (raw RSSI/SNR registers plus its
             most recent idle-channel sample) and answers with a short
             survey ACK "SVA|F:NODE2|S:<run>|Q:<seq>".
    The TX node records, per probe, whether that ACK came back (ack, raw
    ACK RSSI/SNR, delay). Probe delivery (RX log) and ACK return (TX log)
    are therefore separate measurements. The normal chat protocol is
    untouched: SVY/SVA packets never reach the inbox and never trigger
    the normal ACK.

LOGGING
    One CSV (survey_log.csv) per node. Each run adds a '#' comment line
    (settings read back from the radio registers, GPS position if a fix
    exists, totals) and then one row per probe. Raw register bytes are
    stored, not converted dBm/dB, so the numbers can be reprocessed if the
    conversion is ever corrected. Columns (CSV_COLUMNS):
      run      this node's run counter           node    NODE_ID
      role     T = probe sent, R = probe heard   loc     location number
      sid      run counter of the TX node        seq, n  probe number / total
      t_ms     ms since this run started
      tx_ok    T rows: probe radio TX completed; R rows: survey-ACK TX completed
      rx       R rows: 1
      rssi_raw, snr_raw   R rows: registers 0x1A / 0x19 for the probe
      noise_raw   register 0x1B sampled while idle (T: just before the
                  probe; R: latest sample before the probe arrived)
      ack      T rows: 1 if the survey ACK came back
      ack_rssi_raw, ack_snr_raw   T rows: registers for that ACK
      ack_dt_ms   T rows: probe TX end -> ACK received; R rows: probe
                  received -> ACK transmission finished
    Delivery ratio for one run = distinct seq values in the RX node's R
    rows / n. survey_analyze.py (PC) merges the two nodes' files.

AIRTIME / DUTY CYCLE
    A 40-byte probe is about 82 ms and its ACK 51-62 ms (depending on the
    digits in the counters) at SF7/125 kHz (airtime_ms() below), so one
    cycle every 3 s is roughly 4.5 % airtime across both nodes. Confirm the permitted duty cycle and power for the
    band before running this outdoors.

STRUCTURE
    No hardware imports. The run engines talk to the outside world only
    through an `io` object (see the contract below), so the same code runs
    on the Pico and, with a fake `io`, in PC tests.

    io.now() / io.diff(a, b)   millisecond clock, diff = a - b (wrap-safe)
    io.service(ms)             idle ~ms: keep the UI, GPS and radio drain
                               alive. Returns STOP (user pressed BACK),
                               REDRAW (screen needs repainting) or None.
    io.send(text) -> bool      transmit, then return the radio to receive
    io.idle_raw()              register 0x1B now (or None)
    io.take_probe() / io.take_ack()
                               oldest queued (fields, rssi_raw, snr_raw,
                               t_rx) of that kind, else None
    io.progress(view)          repaint the run screen from a dict
"""

PROBE_TAG = "SVY"
ACK_TAG = "SVA"
PROBE_LEN = 40            # bytes on air - fixed so airtime is constant
PROBE_PERIOD_MS = 3000    # start-to-start spacing of probes
ACK_WAIT_MS = 2000        # how long the TX node waits for each survey ACK
IDLE_SAMPLE_MS = 1000     # RX node idle-channel sampling interval
RX_END_IDLE_MS = 60000    # RX run ends this long after the last probe
PROBE_COUNTS = (20, 50, 100)

STOP = "stop"
REDRAW = "redraw"

CSV_COLUMNS = (
    "run", "node", "role", "loc", "sid", "seq", "n", "t_ms", "tx_ok", "rx",
    "rssi_raw", "snr_raw", "noise_raw", "ack", "ack_rssi_raw", "ack_snr_raw",
    "ack_dt_ms",
)
_C = {name: i for i, name in enumerate(CSV_COLUMNS)}


# ---------------------------------------------------------------- packets

def build_probe(node, sid, seq, n, loc):
    s = "%s|F:%s|S:%d|Q:%d|N:%d|L:%d|" % (PROBE_TAG, node, sid, seq, n, loc)
    if len(s) < PROBE_LEN:
        s += "x" * (PROBE_LEN - len(s))
    return s


def build_ack(node, sid, seq):
    return "%s|F:%s|S:%d|Q:%d" % (ACK_TAG, node, sid, seq)


def parse(text):
    """-> (tag, fields) for a survey packet, else None."""
    if not (text.startswith("SVY|") or text.startswith("SVA|")):
        return None
    fields = {}
    for part in text.split('|')[1:]:
        if ':' in part:
            k, v = part.split(':', 1)
            fields[k] = v
    return text[:3], fields


def _int(fields, key, default=-1):
    try:
        return int(fields.get(key, default))
    except (ValueError, TypeError):
        return default


# ---------------------------------------------------------------- conversions
# Provisional: plain datasheet offsets (-164 dB for the 433 MHz low-frequency
# port). The log keeps the raw bytes so these can be redone later.

def rssi_dbm(raw, freq_mhz=433.0):
    if raw is None:
        return None
    return raw - (157 if freq_mhz >= 779.0 else 164)


def snr_db(raw):
    if raw is None:
        return None
    return (raw - 256 if raw > 127 else raw) * 0.25


def median(values):
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    mid = len(v) // 2
    return v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2


def pdr_percent(rx, n):
    if n is None or n <= 0:
        return None
    return int(100.0 * rx / n + 0.5)


def airtime_ms(payload_len, sf=7, bw=125000, cr=5, preamble=8, crc=True,
               explicit=True):
    """LoRa time-on-air (Semtech formula). cr is the denominator (5..8)."""
    ts = (1 << sf) * 1000.0 / bw
    de = 1 if ts > 16.0 else 0
    h = 0 if explicit else 1
    num = 8 * payload_len - 4 * sf + 28 + (16 if crc else 0) - 20 * h
    den = 4 * (sf - 2 * de)
    n_pay = 8 + max(-(-num // den) * cr, 0)
    return (preamble + 4.25 + n_pay) * ts


# ---------------------------------------------------------------- CSV

def csv_header():
    return ",".join(CSV_COLUMNS)


def csv_line(row):
    return ",".join("" if v is None else str(v) for v in row)


def meta_line(pairs):
    return "# " + " ".join("%s=%s" % (k, v) for k, v in pairs)


def append_run(path, meta, rows):
    """Append one run (header row first time only). One write per run, not
    per packet, so flash wear and timing stay out of the measurement."""
    import os
    need_header = False
    try:
        os.stat(path)
    except OSError:
        need_header = True
    with open(path, 'a') as f:
        if need_header:
            f.write(csv_header() + "\n")
        f.write(meta + "\n")
        for r in rows:
            f.write(csv_line(r) + "\n")
    return len(rows)


# ---------------------------------------------------------------- TX engine

def run_tx(io, node, run, loc, n, period_ms=PROBE_PERIOD_MS,
           ack_wait_ms=ACK_WAIT_MS):
    """Send n numbered probes. Returns {'rows', 'done', 'stats', 'view'}."""
    rows = []
    t_done_list = []     # probe TX-end time per row (for late-ACK delays)
    st = {'sent': 0, 'tx_fail': 0, 'acked': 0, 'late': 0, 'stray': 0}
    view = {'role': 'T', 'loc': loc, 'seq': 0, 'n': n, 'sent': 0,
            'acked': 0, 'ack_rssi_raw': None, 'idle_raw': None}
    t0 = io.now()
    io.progress(view)

    def absorb(cur_seq, cur_done):
        """Drain queued survey ACKs. Returns the ACK for cur_seq if one was
        among them; earlier-probe ACKs that arrive late fill in their row."""
        got = None
        while True:
            a = io.take_ack()
            if a is None:
                return got
            f, rssi_raw, snr_raw, t_rx = a
            sid, q = _int(f, 'S'), _int(f, 'Q')
            if sid != run:
                st['stray'] += 1
            elif q == cur_seq and got is None:
                got = (rssi_raw, snr_raw, io.diff(t_rx, cur_done))
            elif 1 <= q <= len(rows) and rows[q - 1][_C['ack']] == 0:
                row = rows[q - 1]
                row[_C['ack']] = 1
                row[_C['ack_rssi_raw']] = rssi_raw
                row[_C['ack_snr_raw']] = snr_raw
                row[_C['ack_dt_ms']] = io.diff(t_rx, t_done_list[q - 1])
                st['acked'] += 1
                st['late'] += 1
            else:
                st['stray'] += 1

    seq = 0
    stopped = False
    next_at = io.now()
    while seq < n and not stopped:
        while io.diff(next_at, io.now()) > 0:        # idle until the slot
            r = io.service(20)
            if r == STOP:
                stopped = True
                break
            if r == REDRAW:
                io.progress(view)
            absorb(-1, io.now())
        if stopped:
            break

        seq += 1
        noise = io.idle_raw()
        t_tx = io.now()
        ok = io.send(build_probe(node, run, seq, n, loc))
        t_done = io.now()

        ack = None
        while ack is None and io.diff(io.now(), t_done) < ack_wait_ms:
            r = io.service(20)
            if r == STOP:
                stopped = True
                break
            if r == REDRAW:
                io.progress(view)
            ack = absorb(seq, t_done)

        row = [None] * len(CSV_COLUMNS)
        row[_C['run']] = run
        row[_C['node']] = node
        row[_C['role']] = 'T'
        row[_C['loc']] = loc
        row[_C['sid']] = run
        row[_C['seq']] = seq
        row[_C['n']] = n
        row[_C['t_ms']] = io.diff(t_tx, t0)
        row[_C['tx_ok']] = 1 if ok else 0
        row[_C['noise_raw']] = noise
        row[_C['ack']] = 1 if ack else 0
        if ack:
            row[_C['ack_rssi_raw']], row[_C['ack_snr_raw']], row[_C['ack_dt_ms']] = ack
            st['acked'] += 1
            view['ack_rssi_raw'] = ack[0]
        rows.append(row)
        t_done_list.append(t_done)
        st['sent'] += 1
        if not ok:
            st['tx_fail'] += 1
        view.update(seq=seq, sent=st['sent'], acked=st['acked'], idle_raw=noise)
        io.progress(view)

        next_at = t_tx + period_ms
        if io.diff(io.now(), next_at) > 0:      # fell behind (e.g. an SOS)
            next_at = io.now()

    view.update(acked=st['acked'])
    return {'rows': rows, 'done': not stopped, 'stats': st, 'view': view}


# ---------------------------------------------------------------- RX engine

def run_rx(io, node, run, loc, end_idle_ms=RX_END_IDLE_MS):
    """Listen for probes and log them. Ends after the final probe, after
    end_idle_ms of silence following the first probe, or when the user
    stops it. Returns {'rows', 'done', 'stats', 'view'}."""
    rows = []
    st = {'sid': None, 'n': -1, 'rx': 0, 'dup': 0, 'bad': 0, 'ack_fail': 0,
          'rssi_raws': []}
    view = {'role': 'R', 'loc': loc, 'seq': 0, 'n': -1, 'rx': 0,
            'rssi_raw': None, 'snr_raw': None, 'idle_raw': None}
    seen = set()
    t0 = io.now()
    idle = io.idle_raw()
    idle_t = t0
    last_rx = None
    finished = False
    stopped = False
    io.progress(dict(view, idle_raw=idle))

    while not finished:
        r = io.service(20)
        if r == STOP:
            stopped = True
            break
        if r == REDRAW:
            io.progress(dict(view, idle_raw=idle))

        while True:
            p = io.take_probe()
            if p is None:
                break
            f, rssi_raw, snr_raw, t_rx = p
            sid, seq, n = _int(f, 'S'), _int(f, 'Q'), _int(f, 'N')
            if sid < 0 or seq < 1:
                st['bad'] += 1
                continue
            if st['sid'] != sid:             # a new run started: restart counts
                st.update(sid=sid, n=n, rx=0, dup=0, rssi_raws=[])
                seen = set()
            if seq in seen:
                st['dup'] += 1
            else:
                seen.add(seq)
                st['rx'] += 1
                st['rssi_raws'].append(rssi_raw)
            ok = io.send(build_ack(node, sid, seq))
            t_a = io.now()
            if not ok:
                st['ack_fail'] += 1
            row = [None] * len(CSV_COLUMNS)
            row[_C['run']] = run
            row[_C['node']] = node
            row[_C['role']] = 'R'
            row[_C['loc']] = loc
            row[_C['sid']] = sid
            row[_C['seq']] = seq
            row[_C['n']] = n
            row[_C['t_ms']] = io.diff(t_rx, t0)
            row[_C['tx_ok']] = 1 if ok else 0
            row[_C['rx']] = 1
            row[_C['rssi_raw']] = rssi_raw
            row[_C['snr_raw']] = snr_raw
            row[_C['noise_raw']] = idle
            row[_C['ack_dt_ms']] = io.diff(t_a, t_rx)
            rows.append(row)
            last_rx = t_a
            view.update(seq=seq, n=n, rx=st['rx'], rssi_raw=rssi_raw,
                        snr_raw=snr_raw)
            io.progress(dict(view, idle_raw=idle))
            if n > 0 and seq >= n:           # final probe of this run
                finished = True

        now = io.now()
        if io.diff(now, idle_t) >= IDLE_SAMPLE_MS and (
                last_rx is None or io.diff(now, last_rx) > 300):
            idle = io.idle_raw()
            idle_t = now
            io.progress(dict(view, idle_raw=idle))
        if last_rx is not None and io.diff(now, last_rx) > end_idle_ms:
            break

    st['rssi_med_raw'] = median(st['rssi_raws'])
    return {'rows': rows, 'done': not stopped, 'stats': st, 'view': view}
