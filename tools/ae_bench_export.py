#!/usr/bin/env python3
"""
ae_bench_export.py -- export Alpha Engine index closes for the model-portfolio app.

Reads index_prices from the Alpha Engine's stock_data.db READ-ONLY (immutable
mode: no locks, no writes) and writes data/bench/ae_indices.csv in this repo:
one row per date, one column per index_id (NIFTY_MICROCAP_250, ...). In the app
a benchmark ticker "AE:<index_id>" reads from that file.

    python3 tools/ae_bench_export.py           dry run: shows what would change
    python3 tools/ae_bench_export.py --apply   write the CSV only
    python3 tools/ae_bench_export.py --push    write, commit and push (the daily job)

Run it from its own clone (~/LocalProjects/model_portfolio_feed), never from the
folder you work in. Safety: refuses to write if the new data has fewer rows or
an older last date than the file already there. Only stdlib is used, so Apple's
/usr/bin/python3 runs it.
"""
import csv, io, os, sqlite3, subprocess, sys, time
from urllib.parse import quote

HOME = os.path.expanduser("~")
DB = os.environ.get("AE_STOCK_DB", os.path.join(HOME, "LocalProjects", "alpha_engine", "stock_data.db"))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "data", "bench", "ae_indices.csv")
START = "2023-01-01"
LOG = os.path.join(HOME, "Library", "Logs", "ae_bench_export.log")


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line)
    try:
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def git(*args):
    r = subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout.strip()


def read_db():
    uri = "file:" + quote(DB) + "?immutable=1"
    con = sqlite3.connect(uri, uri=True)
    try:
        rows = con.execute("SELECT date, index_id, close FROM index_prices "
                           "WHERE date >= ? AND close IS NOT NULL AND close > 0", (START,)).fetchall()
    finally:
        con.close()
    table, ids = {}, set()
    for d, i, c in rows:
        table.setdefault(d, {})[i] = c
        ids.add(i)
    return table, sorted(ids)


def render(table, ids):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["date"] + ids)
    for d in sorted(table):
        w.writerow([d] + [("%.2f" % table[d][i]) if i in table[d] else "" for i in ids])
    return buf.getvalue()


def summary(text):
    lines = text.strip().splitlines()
    return (len(lines) - 1, lines[-1].split(",")[0] if len(lines) > 1 else None)


def main():
    mode = "--push" if "--push" in sys.argv else "--apply" if "--apply" in sys.argv else "dry"
    if not os.path.exists(DB):
        log(f"FAIL database not found: {DB}"); return 2
    if mode == "--push":
        if git("status", "--porcelain"):
            log("FAIL feed clone has local changes; not touching it"); return 2
        git("pull", "--rebase", "--quiet")
    table, ids = read_db()
    if not table:
        log("FAIL no rows read from index_prices"); return 2
    new = render(table, ids)
    old = open(OUT).read() if os.path.exists(OUT) else ""
    n_new, last_new = summary(new)
    n_old, last_old = summary(old) if old else (0, None)
    if old and (n_new < n_old or (last_old and last_new < last_old)):
        log(f"FAIL refusing: new data {n_new} rows to {last_new}, file has {n_old} rows to {last_old}"); return 3
    if new == old:
        log(f"OK no change ({n_new} rows, last {last_new})"); return 0
    log(f"{'DRY RUN ' if mode == 'dry' else ''}update: {n_old} -> {n_new} rows, last {last_old} -> {last_new}, "
        f"{len(ids)} indices")
    if mode == "dry":
        return 0
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        f.write(new)
    os.replace(tmp, OUT)
    if mode == "--apply":
        return 0
    git("add", "data/bench/ae_indices.csv")
    git("commit", "--quiet", "-m", f"ae-bench-{last_new}")
    for attempt in range(3):
        try:
            git("push", "--quiet"); log("OK pushed"); return 0
        except RuntimeError as e:
            log(f"push failed ({e}); pulling and retrying")
            time.sleep(5)
            git("pull", "--rebase", "--quiet")
    log("FAIL push failed 3 times"); return 4


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"FAIL {type(e).__name__}: {e}")
        sys.exit(1)
