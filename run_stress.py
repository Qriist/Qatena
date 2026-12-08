#!/usr/bin/env python
"""Entry launcher for the stress bijection test: pass a seed, get the result.

    python run_stress.py [SEED]          -- one seed, one run
    python run_stress.py --sweep         -- the 10000-seed campaign

Single-seed mode: SEED defaults to 20261201 (mirroring the test module's
constant) when omitted. The seed travels via QATENA_STRESS_SEED, read at
test-module import; the plain unittest paths are unaffected when unset.

Sweep mode (--sweep): randomly generates 9999 additional seeds -- tracked
in memory only, never saved -- and runs the stable seed plus all of them
in succession (one child process per seed, so a hard crash on one seed
cannot take the campaign down). Reports how many passed ALL tests, how
many failed ANY test, and the list of failed seeds; the failure list is
saved as a JSON array alongside this file (failed_seeds.json). Purpose:
searching for invalid data states for more robust handling.
"""
import json
import os
import random
import subprocess
import sys
import time
import unittest

DEFAULT_SEED = "20261201"
SWEEP_TOTAL = 10000                   # the stable seed + 9999 random
FAILURE_FILE = "failed_seeds.json"    # saved alongside this script
PROGRESS_EVERY = 250


def _run_one(seed):
    """Launch one seed as a child process; return its exit code."""
    here = os.path.dirname(os.path.abspath(__file__))
    return subprocess.run(
        [sys.executable, os.path.join(here, "run_stress.py"), str(seed)],
        capture_output=True, cwd=here).returncode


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

    passed = failed = 0
    failures = []
    t0 = time.time()
    print(f"sweep: {total} seeds tracked (1 stable + {total - 1} random), "
          f"launched in succession", flush=True)
    for i, seed in enumerate(seeds):
        rc = _run_one(seed)
        if rc == 0:
            passed += 1
        else:
            failed += 1
            failures.append(seed)
            print(f"FAIL seed={seed} (rc={rc})", flush=True)
        done = i + 1
        if done % PROGRESS_EVERY == 0 or done == total:
            el = time.time() - t0
            eta = el / done * (total - done)
            print(f"  {done}/{total} done -- passed {passed}, failed "
                  f"{failed} -- elapsed {el / 60:.1f}m, ETA "
                  f"{eta / 60:.1f}m", flush=True)

    # -- the failure list, saved as a JSON array alongside this file --
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(failures, f)
    print(f"sweep complete: {passed} passed ALL tests, {failed} failed ANY")
    print(f"failed seeds: {failures}")
    print(f"failure list saved: {out_path}")
    return 0 if failed == 0 else 1


def main(argv):
    if len(argv) > 1 and argv[1] == "--sweep":
        return sweep()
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