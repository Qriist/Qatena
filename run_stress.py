#!/usr/bin/env python
"""Entry launcher for the stress bijection test: pass a seed, get the result.

    python run_stress.py [SEED]          -- one seed, one run
    python run_stress.py --sweep [N]     -- the seed campaign (default N=10000)

Single-seed mode: SEED defaults to 20261201 (mirroring the test module's
constant) when omitted. The seed travels via QATENA_STRESS_SEED, read at
test-module import; the plain unittest paths are unaffected when unset.

Sweep mode (--sweep [N]): randomly generates N-1 additional seeds --
tracked in memory only, never saved -- and runs the stable seed plus all
of them on WORKERS threads (default 20), rotating through the pool; each
seed is still ONE child process (crash isolation + clean state). A child
that exceeds SEED_TIMEOUT is killed and counted as a failure -- a hang
is a finding. Reports how many passed ALL tests, how many failed ANY
test, and the list of failed seeds (sorted); the failure list is saved
as a JSON array alongside this file (failed_seeds.json). Purpose:
searching for invalid data states for more robust handling.
"""
import concurrent.futures
import json
import os
import random
import subprocess
import sys
import time
import unittest

DEFAULT_SEED = "20261201"
SWEEP_TOTAL = 10000                   # the stable seed + 9999 random
WORKERS = 20                          # threads rotated through the pool
SEED_TIMEOUT = 300                    # s; a normal run is ~7-40s even
                                      # under contention -- a hang is a finding
FAILURE_FILE = "failed_seeds.json"    # saved alongside this script
FAIL_LOG_DIR = os.path.join(                    # failed seeds' captured
    os.path.dirname(os.path.abspath(__file__)),  # output (tracebacks)
    "scratch", "fail_logs")
PROGRESS_EVERY = 250


def _record_failure(seed, out, err, killed=False):
    """A failed seed is exactly when the traceback is wanted: the sweep
    used to discard the child's output (capture_output=True, rc-only),
    so a transient/environmental failure left no evidence at all. The
    captured stdout+stderr land in scratch/fail_logs/<seed>.log."""
    os.makedirs(FAIL_LOG_DIR, exist_ok=True)
    path = os.path.join(FAIL_LOG_DIR, f"{seed}.log")
    with open(path, "wb") as f:
        f.write(out or b"")
        f.write(b"\n--- stderr ---\n")
        f.write(err or b"")
        if killed:
            f.write(f"\n[killed at {SEED_TIMEOUT}s timeout]\n".encode())
    return path


def _run_one(seed):
    """Launch one seed as a child process; return its exit code.
    -1 marks a timeout (the child was killed by the pool). A non-zero
    rc (or a kill) saves the child's captured output to
    scratch/fail_logs/<seed>.log -- the failure list comes with the
    tracebacks attached."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        p = subprocess.run(
            [sys.executable, os.path.join(here, "run_stress.py"), str(seed)],
            capture_output=True, cwd=here,
            timeout=SEED_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        _record_failure(seed, exc.stdout, exc.stderr, killed=True)
        return -1
    if p.returncode != 0:
        _record_failure(seed, p.stdout, p.stderr)
    return p.returncode


def sweep(total=SWEEP_TOTAL, out_path=None):
    # -- generate + track (never save): the stable seed first, then
    #    random draws (OS entropy -- this is exploration, not a
    #    reproducibility channel); deduped so the tracked set is
    #    exactly `total` distinct seeds.
    gen = random.SystemRandom()
    stable = int(DEFAULT_SEED)
    seeds = [stable]
    seen = {stable}
    while len(seeds) < total:
        s = gen.randint(1, 2**31 - 1)
        if s not in seen:
            seen.add(s)
            seeds.append(s)

    if out_path is None:
        out_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), FAILURE_FILE)

    passed = failed = timeouts = 0
    failures = []
    t0 = time.time()
    print(f"sweep: {total} seeds tracked (1 stable + {total - 1} random), "
          f"launched on {WORKERS} threads", flush=True)
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(_run_one, seed): seed for seed in seeds}
        for future in concurrent.futures.as_completed(futures):
            seed = futures[future]
            rc = future.result()
            done += 1
            if rc == 0:
                passed += 1
            else:
                failed += 1
                failures.append(seed)
                if rc == -1:
                    timeouts += 1
                    print(f"TIMEOUT seed={seed} "
                          f"(killed at {SEED_TIMEOUT}s) -- output: "
                          f"scratch\\fail_logs\\{seed}.log", flush=True)
                else:
                    print(f"FAIL seed={seed} (rc={rc}) -- output: "
                          f"scratch\\fail_logs\\{seed}.log", flush=True)
            if done % PROGRESS_EVERY == 0 or done == total:
                el = time.time() - t0
                eta = el / done * (total - done)
                print(f"  {done}/{total} done -- passed {passed}, failed "
                      f"{failed} -- elapsed {el / 60:.1f}m, ETA "
                      f"{eta / 60:.1f}m", flush=True)

    # -- the failure list, sorted, saved as a JSON array alongside
    #    this file (completion order is nondeterministic under the
    #    pool; the artifact is deterministic)
    failures.sort()
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(failures, f)
    print(f"sweep complete: {passed} passed ALL tests, {failed} failed ANY"
          + (f" ({timeouts} timeouts)" if timeouts else ""))
    print(f"failed seeds: {failures}")
    print(f"failure list saved: {out_path}")
    return 0 if failed == 0 else 1


def main(argv):
    if len(argv) > 1 and argv[1] == "--sweep":
        total = SWEEP_TOTAL
        if len(argv) > 2:
            try:
                total = int(argv[2])
            except ValueError:
                print(f"sweep count must be an integer, got: {argv[2]!r}")
                return 2
            if total < 1:
                print("sweep count must be >= 1")
                return 2
        return sweep(total=total)
    seed = argv[1] if len(argv) > 1 else DEFAULT_SEED
    try:
        int(seed)
    except ValueError:
        print(f"seed must be an integer, got: {seed!r}")
        return 2
    os.environ["QATENA_STRESS_SEED"] = seed
    print(f"stress launcher: seed={seed}")
    suite = unittest.TestLoader().loadTestsFromName(
        "tests.test_stress_bijection.StressBijection")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    ok = result.wasSuccessful()
    print(f"RESULT: {'PASS' if ok else 'FAIL'} (seed {seed})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))