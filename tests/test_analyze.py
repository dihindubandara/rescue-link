"""PC test for survey_analyze.py: logs produced by the real survey engines over a
simulated lossy channel are merged and compared with the channel's own ground truth."""
import os, random, statistics, tempfile, threading, time
import survey as S
import survey_analyze as A
import test_survey as T

C = {n: i for i, n in enumerate(S.CSV_COLUMNS)}

class TIO2(T.TIO):
    def send(self, text):
        time.sleep(0.004)
        tag, f = S.parse(text)
        q = int(f['Q'])
        a = self.air
        with a.lock:
            if tag == "SVY":
                a.probes_sent.append(q)
                ok = a.rng.random() < a.p_probe
                if ok:
                    a.probes_delivered.add(q)
                    a.sig[q] = (a.rng.randint(*a.rssi_rng), a.rng.randint(*a.snr_rng))
                    rs, sn = a.sig[q]
            else:
                a.acks_sent.append(q)
                ok = a.rng.random() < a.p_ack
                if ok:
                    a.acks_delivered.add(q)
                    rs, sn = a.rng.randint(60, 110), 38
            if ok:
                a.inbox[self.peer][tag].append((f, rs, sn, self.now()))
        return True

def meta(node, role, run, loc, n, done, cfg):
    p = [("run", run), ("node", node), ("role", role), ("loc", loc), ("n", n), ("done", done),
         ("freq_mhz", cfg.get("freq_mhz", 433.0)), ("bw_hz", 125000), ("sf", cfg.get("sf", 7)),
         ("cr", 5), ("sync", "0x12"), ("preamble", 8), ("lat", 6.8186), ("lon", 79.8943)]
    return S.meta_line(p)

def simulate(loc, n, p_probe, p_ack, rssi_rng, snr_rng, seed, run_tx, run_rx, f1, f2, cfg2=None):
    air = T.Air(p_probe, p_ack, seed)
    air.sig = {}; air.rssi_rng = rssi_rng; air.snr_rng = snr_rng
    stop = threading.Event(); out = {}
    a, b = TIO2('A', air, stop), TIO2('B', air, stop)
    rx = threading.Thread(target=lambda: out.update(rx=S.run_rx(b, "NODE2", run_rx, loc, end_idle_ms=400)))
    rx.start(); time.sleep(0.05)
    tx = threading.Thread(target=lambda: out.update(tx=S.run_tx(a, "NODE1", run_tx, loc, n, 60, 40)))
    tx.start(); tx.join(30)
    rx.join(1.5)
    if rx.is_alive():          # RX never heard the final probe: the operator presses BACK
        stop.set(); rx.join(5)
    stop.set()
    S.append_run(f1, meta("NODE1", "T", run_tx, loc, n, 1, {}), out['tx']['rows'])
    S.append_run(f2, meta("NODE2", "R", run_rx, loc, n, 1 if out['rx']['done'] else 0, cfg2 or {}), out['rx']['rows'])
    return air, out

d = tempfile.mkdtemp(); f1, f2 = os.path.join(d, "n1.csv"), os.path.join(d, "n2.csv")
plan = [  # loc, n, p_probe, p_ack, rssi raw range, snr raw range (240..255 = negative), seed
    (1, 40, 1.0, 1.0, (100, 110), (30, 40), 11),
    (2, 40, 0.7, 0.8, (70, 85), (230, 255), 12),     # weak: negative SNRs
    (3, 30, 0.1, 1.0, (60, 66), (225, 250), 13),
    (4, 20, 0.0, 1.0, (60, 66), (0, 10), 14),         # nothing gets through
]
truth = {}
for k, (loc, n, pp, pa, rr, sr, seed) in enumerate(plan):
    air, out = simulate(loc, n, pp, pa, rr, sr, seed, 100 + k, 200 + k, f1, f2)
    truth[loc] = (n, air)

runs = A.parse_log(f1) + A.parse_log(f2)
res = {r['loc']: r for r in A.analyse(runs)}
assert set(res) == {1, 2, 3, 4}, set(res)
for loc, (n, air) in truth.items():
    r = res[loc]
    dlv = air.probes_delivered
    assert r['sent'] == n and r['delivered'] == len(dlv), (loc, r['delivered'], len(dlv))
    assert r['pdr_pct'] == round(100.0 * len(dlv) / n, 1)
    acked = air.acks_delivered
    assert r['ack_pct'] == round(100.0 * len(acked) / n, 1), (loc, r['ack_pct'])
    exp_streak = 0; cur = 0
    for q in range(1, n + 1):
        cur = 0 if q in dlv else cur + 1; exp_streak = max(exp_streak, cur)
    assert r['max_loss_streak'] == exp_streak
    if dlv:
        plain = [air.sig[q][0] - 164 for q in dlv]
        ref = [A.rssi_ref(air.sig[q][0], air.sig[q][1]) for q in dlv]
        snr = [A.snr_db(air.sig[q][1]) for q in dlv]
        assert r['rssi_med'] == statistics.median(plain) and r['rssi_ref_med'] == statistics.median(ref)
        assert r['snr_med'] == statistics.median(snr) and r['snr_min'] == min(snr) and r['snr_max'] == max(snr)
    else:
        assert r['delivered'] == 0 and r['pdr_pct'] == 0 and r['rssi_med'] is None
    print("loc %d: PDR %5.1f%% ack %5.1f%% streak %2d  rssi %s  ref %s  snr %s  | matches channel ground truth"
          % (loc, r['pdr_pct'], r['ack_pct'], r['max_loss_streak'], A._fmt(r['rssi_med']), A._fmt(r['rssi_ref_med']), A._fmt(r['snr_med'])))

# Semtech reference formula spot checks (values worked from the reference source)
assert A.rssi_ref(138, 38) == -164 + 138 + 8 == -18
assert A.rssi_ref(77, 20) == -164 + 77 + 4 == -83
assert A.rssi_ref(70, 0xF0) == -164 + 70 + 4 + (((0xF0 - 256) + 2) >> 2)      # negative SNR adds the (rounded) integer dB
assert A.snr_db(0xF0) == -4.0

# one-sided logs and mismatches
only_tx = A.analyse(A.parse_log(f1)); only_rx = A.analyse(A.parse_log(f2))
assert all(r['delivered'] is None and 'no RX log' in r['notes'] for r in only_tx)
assert all(r['ack_pct'] is None and 'no TX log' in r['notes'] for r in only_rx)
assert [r['pdr_pct'] for r in only_rx] == [res[l]['pdr_pct'] for l in sorted(res)]   # RX alone still gives PDR vs planned n
f3 = os.path.join(d, "n3.csv")
simulate(9, 10, 1.0, 1.0, (90, 95), (30, 40), 5, 500, 600, os.path.join(d, "t.csv"), f3, cfg2={"sf": 9})
mm = [r for r in A.analyse(A.parse_log(os.path.join(d, "t.csv")) + A.parse_log(f3)) if r['loc'] == 9][0]
assert "radio setting mismatch: sf 7 vs 9" in mm['notes'], mm['notes']
print("one-sided logs and radio-setting mismatch handled")

# CLI end to end
import io, contextlib
buf = io.StringIO(); outcsv = os.path.join(d, "summary.csv")
with contextlib.redirect_stdout(buf):
    A.main([f1, f2, "--out", outcsv])
txt = buf.getvalue()
assert "pdr_pct" in txt and "wrote" in txt and os.path.getsize(outcsv) > 200
print("\n" + "\n".join(txt.splitlines()[:6]))
print("\nANALYSIS TESTS PASSED")
