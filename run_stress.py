#!/usr/bin/env python
"""Entry launcher for the stress bijection test: pass a seed, get the result.

    python run_stress.py [SEED]

SEED defaults to 20261201 (mirroring the test module's constant) when
omitted. The seed travels via QATENA_STRESS_SEED, read at test-module
import; the plain unittest paths are unaffected when it is unset. One
seed per invocation -- variance across runs is a later decision (the
seed-redesign item); this is the channel it will ride on.
"""
import os
import sys
import unittest

DEFAULT_SEED = "20261201"


def main(argv):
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