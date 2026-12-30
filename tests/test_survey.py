"""PC tests for survey.py (run: python3 test_survey.py). No hardware needed."""
import csv
import os
import random
import tempfile
import threading
import time

import survey as S

C = {n: i for i, n in enumerate(S.CSV_COLUMNS)}


# ------------------------------------------------------------ virtual-clock io
class VIO:
    """Deterministic io: time only moves when the engine calls service()
    or send(). `on_send(text, t)` may schedule incoming packets."""

    def __init__(self, idle=100):
        self.t = 0
        self.events = []            # (due, kind, fields, rssi, snr)
        self.q = {'SVY': [], 'SVA': []}
        self.sent = []
        self.stop_at = None
        self.jump = {}              # time -> extra ms to burn (simulated SOS)
        self.on_send = None
        self.progress_views = []
        self.idle_vals = idle
        self.idle_calls = 0
        self.send_ok = True

    def now(self): return self.t
    def diff(self, a, b): return a - b

    def schedule(self, due, tag, text, rssi=90, snr=40):
        parsed = S.parse(text)
        self.events.append((due, tag, parsed[1], rssi, snr))

    def service(self, ms):
        self.t += ms
        for t, extra in list(self.jump.items()):
            if self.t >= t:
                self.t += extra
                del self.jump[t]
        due = [e for e in self.events if e[0] <= self.t]
        for e in sorted(due, key=lambda x: x[0]):
            self.q[e[1]].append((e[2], e[3], e[4], e[0]))
            self.events.remove(e)
        if self.stop_at is not None and self.t >= self.stop_at:
            return S.STOP
        return None

    def send(self, text):
        self.sent.append((self.t, text))
        self.t += 5
        if self.on_send:
            self.on_send(text, self.t)
        return self.send_ok

    def idle_raw(self):
        self.idle_calls += 1
        v = self.idle_vals
        return v() if callable(v) else v

    def take_probe(self): return self.q['SVY'].pop(0) if self.q['SVY'] else None
    def take_ack(self): return self.q['SVA'].pop(0) if self.q['SVA'] else None
    def progress(self, view): self.progress_views.append(dict(view))


def ack_for(io, q, delay, sid=1, node="NODE2", rssi=88, snr=36):
    io.schedule(io.t + delay, 'SVA', S.build_ack(node, sid, q), rssi, snr)


# ------------------------------------------------------------ tests
def test_packets_and_airtime():
    p = S.build_probe("NODE1", 9999, 100, 100, 99)
    assert len(p) == S.PROBE_LEN, len(p)
    tag, f = S.parse(p)
    assert tag == "SVY" and f['F'] == "NODE1" and f['S'] == "9999" and f['Q'] == "100"
    assert S.parse("FROM:NODE1|MID:1|TYPE:TXT") is None
    assert S.parse("ACK:5|FROM:NODE2") is None
    a = S.build_ack("NODE2", 7, 3)
    assert S.parse(a) == ("SVA", {'F': 'NODE2', 'S': '7', 'Q': '3'})
    pt, at = S.airtime_ms(S.PROBE_LEN), S.airtime_ms(len(a))
    assert 80 < pt < 84 and 50 < at < 53, (pt, at)
    assert 60 < S.airtime_ms(len(S.build_ack('NODE2', 9999, 100))) < 64
    print("packets/airtime OK: probe %.1f ms, ack %.1f ms, duty %.1f %%"
          % (pt, at, 100 * (pt + at) / S.PROBE_PERIOD_MS))
    assert S.rssi_dbm(65) == -99 and S.snr_db(240) == -4.0 and S.snr_db(38) == 9.5
    assert S.pdr_percent(46, 50) == 92 and S.pdr_percent(0, 50) == 0 and S.pdr_percent(3, -1) is None


def test_tx_all_acked_and_timing():
    io = VIO()
    io.on_send = lambda text, t: ack_for(io, S.parse(text)[1]['Q'] and int(S.parse(text)[1]['Q']), 30)
    r = S.run_tx(io, "NODE1", 1, 3, 5)
    rows = r['rows']
    assert r['done'] and len(rows) == 5 and r['stats']['acked'] == 5
    ts = [row[C['t_ms']] for row in rows]
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    assert all(2995 <= g <= 3040 for g in gaps), gaps
    assert all(row[C['ack']] == 1 and 25 <= row[C['ack_dt_ms']] <= 60 for row in rows)
    assert all(row[C['noise_raw']] == 100 and row[C['tx_ok']] == 1 for row in rows)
    assert rows[0][C['sid']] == 1 and rows[0][C['loc']] == 3 and rows[0][C['n']] == 5
    print("TX all-acked + 3 s spacing OK: gaps", gaps)


def test_tx_lost_late_and_stray_acks():
    io = VIO()

    def on_send(text, t):
        q = int(S.parse(text)[1]['Q'])
        if q == 1:
            ack_for(io, 1, 20)                      # prompt
        elif q == 2:
            pass                                    # ACK never comes
        elif q == 3:
            ack_for(io, 3, 2500)                    # arrives after the 2 s window
            ack_for(io, 1, 100, sid=99)             # ACK from some other run
    io.on_send = on_send
    r = S.run_tx(io, "NODE1", 1, 3, 4)
    rows, st = r['rows'], r['stats']
    assert [row[C['ack']] for row in rows] == [1, 0, 1, 0], [row[C['ack']] for row in rows]
    assert rows[2][C['ack_dt_ms']] >= 2000          # late ACK keeps its true delay
    assert st['late'] == 1 and st['stray'] == 1 and st['acked'] == 2 and st['sent'] == 4
    print("TX lost/late/stray ACK handling OK:", st)


def test_tx_stop_and_sos_delay():
    io = VIO()
    io.on_send = lambda text, t: ack_for(io, int(S.parse(text)[1]['Q']), 20)
    io.stop_at = 7000
    r = S.run_tx(io, "NODE1", 1, 3, 50)
    assert not r['done'] and 2 <= len(r['rows']) <= 4, len(r['rows'])
    io = VIO()
    io.on_send = lambda text, t: ack_for(io, int(S.parse(text)[1]['Q']), 20)
    io.jump[3500] = 8000        # a long SOS exchange swallows several slots
    r = S.run_tx(io, "NODE1", 1, 3, 6)
    ts = [row[C['t_ms']] for row in r['rows']]
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    assert r['done'] and len(ts) == 6 and min(gaps) >= 2990, gaps    # no catch-up burst
    print("TX stop + SOS-delay (no burst) OK: gaps", gaps)


def test_tx_blackout_logs_every_attempt():
    io = VIO()
    r = S.run_tx(io, "NODE1", 2, 7, 6)
    assert r['done'] and len(r['rows']) == 6 and r['stats']['acked'] == 0
    assert all(row[C['ack']] == 0 and row[C['ack_rssi_raw']] is None for row in r['rows'])
    print("TX blackout: 6 attempts logged, 0 acked OK")


def feed_probes(io, sid, seqs, n, start=100, gap=3000, node="NODE1", rssi=80, snr=30):
    for i, q in enumerate(seqs):
        io.schedule(start + i * gap, 'SVY', S.build_probe(node, sid, q, n, 3), rssi + i, snr)


def test_rx_basic_dup_session_bad():
    io = VIO(idle=lambda: 60)
    feed_probes(io, 1, [1, 2, 3, 3, 5], 5)             # seq 3 twice, 4 lost
    r = S.run_rx(io, "NODE2", 11, 3)
    rows, st = r['rows'], r['stats']
    assert r['done'] and st['rx'] == 4 and st['dup'] == 1 and st['n'] == 5, st
    assert len(rows) == 5 and len(io.sent) == 5                 # every probe ACKed, dup included
    assert all(S.parse(t)[0] == "SVA" for _, t in io.sent)
    assert sorted({row[C['seq']] for row in rows}) == [1, 2, 3, 5]
    assert st['rssi_med_raw'] is not None and rows[0][C['noise_raw']] == 60
    print("RX basic/dup OK:", {k: st[k] for k in ('rx', 'dup', 'n')})

    io = VIO()
    feed_probes(io, 7, [1, 2], 3)
    feed_probes(io, 8, [1, 2, 3], 3, start=20000)       # a new run begins
    r = S.run_rx(io, "NODE2", 12, 3)
    st = r['stats']
    assert st['sid'] == 8 and st['rx'] == 3 and st['n'] == 3
    assert {row[C['sid']] for row in r['rows']} == {7, 8} and len(r['rows']) == 5
    print("RX new-session restart OK: old rows kept, counters reset")

    io = VIO()
    io.schedule(100, 'SVY', "SVY|F:NODE1|S:x|L:1|", 80, 30)    # malformed
    feed_probes(io, 1, [1], 1, start=200)
    r = S.run_rx(io, "NODE2", 13, 3)
    assert r['stats']['bad'] == 1 and r['stats']['rx'] == 1
    print("RX malformed probe counted OK")


def test_rx_idle_end_stop_and_idle_sampling():
    io = VIO(idle=lambda: 70 + (io.t // 1000) % 5)
    feed_probes(io, 1, [1, 2], 10)                     # run never completes
    r = S.run_rx(io, "NODE2", 14, 3, end_idle_ms=8000)
    assert r['done'] and r['stats']['rx'] == 2 and r['stats']['n'] == 10
    assert io.idle_calls > 5                           # sampled about once a second
    io = VIO()
    io.stop_at = 500                                    # user BACK before any probe
    r = S.run_rx(io, "NODE2", 15, 3)
    assert not r['done'] and r['rows'] == [] and r['stats']['rx'] == 0
    print("RX idle-end, stop, idle sampling OK (%d idle samples)" % io.idle_calls)


def test_ack_tx_failure_is_logged():
    io = VIO()
    io.send_ok = False
    feed_probes(io, 1, [1], 1)
    r = S.run_rx(io, "NODE2", 16, 3)
    assert r['rows'][0][C['tx_ok']] == 0 and r['stats']['ack_fail'] == 1
    print("RX survey-ACK TX failure logged OK")


def test_csv_roundtrip():
    io = VIO()
    io.on_send = lambda text, t: ack_for(io, int(S.parse(text)[1]['Q']), 25)
    io.on_send = lambda text, t: ack_for(io, int(S.parse(text)[1]['Q']), 25, sid=4)
    r = S.run_tx(io, "NODE1", 4, 2, 3)
    d = tempfile.mkdtemp()
    path = os.path.join(d, "survey_log.csv")
    meta = S.meta_line([("run", 4), ("node", "NODE1"), ("role", "T"), ("loc", 2)])
    S.append_run(path, meta, r['rows'])
    S.append_run(path, S.meta_line([("run", 5)]), r['rows'][:1])
    lines = open(path).read().splitlines()
    assert lines[0] == S.csv_header() and sum(1 for l in lines if l.startswith("run,")) == 1
    assert sum(1 for l in lines if l.startswith("#")) == 2
    data = [l for l in lines[1:] if not l.startswith("#")]
    rows = list(csv.DictReader([lines[0]] + data))
    assert len(rows) == 4 and rows[0]['ack'] == '1' and rows[0]['rx'] == ''
    assert all(len(l.split(",")) == len(S.CSV_COLUMNS) for l in [lines[0]] + data)
    print("CSV append/round-trip OK (header once, '#' meta lines, 17 columns)")


# ------------------------------------------------------------ threaded two-node simulation
class Air:
    def __init__(self, p_probe, p_ack, seed):
        self.rng = random.Random(seed)
        self.p_probe, self.p_ack = p_probe, p_ack
        self.lock = threading.Lock()
        self.inbox = {'A': {'SVY': [], 'SVA': []}, 'B': {'SVY': [], 'SVA': []}}
        self.probes_sent, self.probes_delivered = [], set()
        self.acks_sent, self.acks_delivered = [], set()


class TIO:
    def __init__(self, me, air, stop_evt):
        self.me, self.peer, self.air, self.stop = me, ('B' if me == 'A' else 'A'), air, stop_evt

    def now(self): return int(time.monotonic() * 1000)
    def diff(self, a, b): return a - b

    def service(self, ms):
        time.sleep(0.003)
        return S.STOP if self.stop.is_set() else None

    def send(self, text):
        time.sleep(0.004)
        tag, f = S.parse(text)
        q = int(f['Q'])
        with self.air.lock:
            if tag == "SVY":
                self.air.probes_sent.append(q)
                ok = self.air.rng.random() < self.air.p_probe
                if ok:
                    self.air.probes_delivered.add(q)
            else:
                self.air.acks_sent.append(q)
                ok = self.air.rng.random() < self.air.p_ack
                if ok:
                    self.air.acks_delivered.add(q)
            if ok:
                self.air.inbox[self.peer][tag].append(
                    (f, self.air.rng.randint(60, 110), self.air.rng.randint(0, 40), self.now()))
        return True

    def idle_raw(self): return 75 + self.air.rng.randint(0, 6)
    def _pop(self, tag):
        with self.air.lock:
            box = self.air.inbox[self.me][tag]
            return box.pop(0) if box else None
    def take_probe(self): return self._pop('SVY')
    def take_ack(self): return self._pop('SVA')
    def progress(self, view): pass


def run_pair(n, p_probe, p_ack, seed, period=60, ack_wait=40, rx_idle=400):
    air = Air(p_probe, p_ack, seed)
    stop = threading.Event()
    out = {}
    tio_a, tio_b = TIO('A', air, stop), TIO('B', air, stop)
    rx = threading.Thread(target=lambda: out.update(rx=S.run_rx(tio_b, "NODE2", 21, 3, end_idle_ms=rx_idle)))
    rx.start()
    time.sleep(0.05)
    tx = threading.Thread(target=lambda: out.update(tx=S.run_tx(tio_a, "NODE1", 21, 3, n, period, ack_wait)))
    tx.start()
    tx.join(30)
    if p_probe == 0:
        time.sleep(0.2)
        stop.set()
    rx.join(30)
    stop.set()
    return air, out


def test_threaded_lossy_channel():
    for (n, pp, pa, seed) in ((40, 0.8, 0.9, 1), (30, 0.5, 0.5, 2), (25, 1.0, 1.0, 3), (20, 0.0, 1.0, 4)):
        air, out = run_pair(n, pp, pa, seed)
        tx_rows, rx_rows = out['tx']['rows'], out['rx']['rows']
        rx_seqs = {r[C['seq']] for r in rx_rows}
        assert len(tx_rows) == n and sorted(air.probes_sent) == list(range(1, n + 1))
        assert rx_seqs == air.probes_delivered, (sorted(rx_seqs), sorted(air.probes_delivered))
        acked = {r[C['seq']] for r in tx_rows if r[C['ack']] == 1}
        assert acked == air.acks_delivered, (sorted(acked), sorted(air.acks_delivered))
        pdr = S.pdr_percent(len(rx_seqs), n)
        assert pdr == S.pdr_percent(len(air.probes_delivered), n)
        print("threaded n=%d p_probe=%.1f p_ack=%.1f: delivered %d (PDR %s%%), acked %d - logs match ground truth"
              % (n, pp, pa, len(rx_seqs), pdr, len(acked)))


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL SURVEY TESTS PASSED")
