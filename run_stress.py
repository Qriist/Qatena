#!/usr/bin/env python
"""Entry launcher for the stress bijection test: pass a seed, get the result.

    python run_stress.py [SEED]          -- one seed, one run
    python run_stress.py --sweep [N]     -- the seed campaign (default N=100;
                                           pass 10000 to probe for regressions
                                           after a family/feature is complete)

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

RAM disk (both modes): the launcher derives a free drive letter, creates
a memory-only ManagedDrive RAM disk on it (mdrive create --capacity-mb,
no image -- discarded on unmount; capacity is a ceiling, not a
reservation), and points TMPDIR/TEMP/TMP at it, so the test temp dirs
never touch the physical disk. ManagedDrive/WinFsp needs NO elevation
(verified: non-elevated create/unmount cycle clean, 5/5, no zombie
devices -- the ImDisk failure modes this replaces). Every failure path
(no mdrive / no free letter / failed create / never-ready volume)
degrades to the default %TEMP% with a visible warning.
QATENA_STRESS_NORAMDISK=1 skips the RAM disk entirely. The lifecycle
sits at the script entry (__main__), top and bottom, wrapping the
dispatch: it fires exactly once per launcher invocation and never per
child (children inherit the marker and reuse the parent's disk).
"""
import concurrent.futures
import glob
import json
import os
import random
import shutil
import subprocess
import sys
import time
import unittest

DEFAULT_SEED = "20261201"
SWEEP_TOTAL = 100                     # the stable seed + 99 random (user
                                      # ruling 2026-12-08: the general case;
                                      # 10k fires only as a regression probe
                                      # after a family/feature is complete)
WORKERS = 20                          # threads rotated through the pool
SEED_TIMEOUT = 300                    # s; a normal run is ~7-40s even
                                      # under contention -- a hang is a finding
FAILURE_FILE = "failed_seeds.json"    # saved alongside this script
FAIL_LOG_DIR = os.path.join(                    # failed seeds' captured
    os.path.dirname(os.path.abspath(__file__)),  # output (tracebacks)
    "scratch", "fail_logs")

# -- RAM disk (ManagedDrive) ---------------------------------------------
# The stress temp dirs are small and churn-heavy (~14 MB peak per seed,
# ~280 MB for 20 concurrent children, measured 2026-12-08); a RAM disk
# takes the churn off the physical disk. Measured caveat: the test is
# CPU-bound (a C:-vs-T: A/B was ~1% apart), so this is for the wear/
# quiet factor, not wall time. Tool: ManagedDrive (mdrive CLI, WinFsp-
# based) -- memory-only disks (no image; discarded on unmount), capacity
# is a CEILING not a reservation, and NO elevation is needed (verified
# non-elevated create/unmount clean, 5/5 cycles, no zombie devices --
# the ImDisk failure modes that killed the first attempt; see
# scratch/RAMDISK_PLAN.md). Everything degrades gracefully: no mdrive /
# no free letter / a failed create -> warn and run on the default %TEMP%.
RAMDISK_SIZE_MB = 1024      # ample over the measured ~280 MB peak
RAMDISK_LABEL = "QatenaStress"
RAMDISK_READY_TIMEOUT = 15  # seconds for the fresh volume to answer
                            # (mdrive create is synchronous in practice;
                            # the poll is belt-and-braces)
MDRIVE_CANDIDATES = (
    r"C:\Program Files\ManagedDrive\mdrive.exe",
)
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


# ----------------------------------------------------------------------
# RAM disk lifecycle (ManagedDrive / mdrive)
# ----------------------------------------------------------------------

def _find_mdrive():
    """The mdrive CLI: the standard install location first, then PATH
    (mdrive auto-launches the ManagedDrive app over a named pipe when
    it is not already running)."""
    for p in MDRIVE_CANDIDATES:
        if os.path.isfile(p):
            return p
    return shutil.which("mdrive")


def _manageddrive_app_running():
    """True when the ManagedDrive APP process is already running. The
    check gates the cleanup `mdrive exit`: the launcher must not leave
    behind an app it auto-launched itself, and must not touch the
    user's own app session. (The ManagedDriveHelper SERVICE is not the
    app -- it runs independently and is not what mdrive auto-launches.)
    On a check failure, assume RUNNING: never exit what we can't
    verify."""
    try:
        p = subprocess.run(
            ["tasklist", "/fi", "imagename eq ManagedDrive.exe",
             "/fo", "csv", "/nh"],
            capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return "ManagedDrive.exe" in (p.stdout or b"").decode(errors="replace")


def _exit_manageddrive(exe):
    """Shut down the app the launcher auto-launched (only called when
    the app was NOT running at startup AND an mdrive command actually
    ran -- `mdrive exit` would otherwise auto-launch the app just to
    close it)."""
    try:
        subprocess.run([exe, "exit"], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _free_drive_letter():
    """The highest UNCLAIMED letter (Z: downward): a drive is claimed
    when the system bitmask says it exists."""
    import ctypes
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for letter in range(ord("Z"), ord("D") - 1, -1):
        if not (mask >> (letter - ord("A"))) & 1:
            return chr(letter)
    return None


def _mount_ramdisk():
    """Establish the RAM disk; return (exe, letter, touched). letter
    None = fell back to the default %TEMP% (every failure path
    degrades: no mdrive / no free letter / a failed create / a
    never-ready volume); touched = an mdrive command actually ran (it
    may have auto-launched the ManagedDrive app -- main()'s cleanup
    exits the app in that case, but only when the app was NOT running
    at startup). No elevation is involved: mdrive create runs
    unprivileged (verified)."""
    if os.environ.get("QATENA_STRESS_NORAMDISK") == "1":
        print("ramdisk: QATENA_STRESS_NORAMDISK=1 -- running on %TEMP%")
        return None, None, False
    inherited = os.environ.get("QATENA_STRESS_RAMDISK")
    if inherited:
        # a swept child of the launcher: the PARENT already created the
        # disk and redirected TMP/TEMP (inherited via os.environ), so
        # reuse it -- do NOT create another and do NOT unmount (the
        # parent owns the lifecycle)
        print(f"ramdisk: reusing the parent's {inherited} (inherited env)")
        return None, None, False
    exe = _find_mdrive()
    if exe is None:
        print("ramdisk: mdrive.exe not found -- running on %TEMP%")
        return None, None, False
    letter = _free_drive_letter()
    if letter is None:
        print("ramdisk: no free drive letter (D:-Z: all claimed) -- "
              "running on %TEMP%")
        return None, None, False
    cmd = [exe, "create", f"{letter}:",
           "--capacity-mb", str(RAMDISK_SIZE_MB),
           "--label", RAMDISK_LABEL]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        print("ramdisk: create timed out -- running on %TEMP%")
        return exe, None, True
    if p.returncode != 0:
        detail = (p.stderr or p.stdout or b"").decode(errors="replace").strip()
        print(f"ramdisk: create failed rc={p.returncode}: {detail} -- "
              "running on %TEMP%")
        return exe, None, True
    root = f"{letter}:\\"
    deadline = time.time() + RAMDISK_READY_TIMEOUT
    while time.time() < deadline:
        try:
            os.listdir(root)
            return exe, letter, True
        except OSError:
            time.sleep(0.25)
    print(f"ramdisk: {letter}: never became ready within "
          f"{RAMDISK_READY_TIMEOUT}s -- unmounting, running on %TEMP%")
    subprocess.run([exe, "unmount", f"{letter}:"],
                   capture_output=True, timeout=60)
    return exe, None, True


def _unmount_ramdisk(exe, letter):
    """Best effort: sweep leftover qatena-* dirs (killed children skip
    tearDown), then unmount (memory-only: the disk is discarded)."""
    for d in glob.glob(f"{letter}:\\qatena-*"):
        shutil.rmtree(d, ignore_errors=True)
    try:
        subprocess.run([exe, "unmount", f"{letter}:"],
                       capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        pass


def main(argv):
    """Pure dispatch -- the RAM disk lifecycle lives at the script
    entry (__main__), top and bottom, structurally OUTSIDE this: it
    fires exactly once per launcher invocation and no dispatch path
    can skip it (user 2026-12-08, after a direct sweep() call bypassed
    the in-main lifecycle and left 100 children mounting independently)."""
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
    # --- TOP: the RAM disk lifecycle, outside nearly all other
    # execution (user 2026-12-08). Fires exactly once per launcher
    # invocation, wrapping the dispatch. A swept child runs this same
    # entry but inherits the marker: _mount_ramdisk reuses the
    # parent's disk (no mount, no unmount, no exit on its side).
    app_was_running = _manageddrive_app_running()
    exe, letter, touched = _mount_ramdisk()
    if letter is not None:
        # tempfile honors TMPDIR > TEMP > TMP; point all three at the
        # RAM disk. Children inherit os.environ (subprocess default),
        # so BOTH modes land their temp dirs on the RAM disk: the
        # in-process single seed and the swept children.
        root = f"{letter}:\\"
        os.environ["TMPDIR"] = root
        os.environ["TEMP"] = root
        os.environ["TMP"] = root
        # the marker: swept children inherit it and REUSE the disk
        # instead of each creating their own
        os.environ["QATENA_STRESS_RAMDISK"] = root
        print(f"ramdisk: {letter}: mounted ({RAMDISK_SIZE_MB} MB), "
              "TMPDIR/TEMP/TMP redirected")
    try:
        rc = main(sys.argv)
    finally:
        # --- BOTTOM: teardown, the mirror of the top
        if letter is not None:
            _unmount_ramdisk(exe, letter)
            print(f"ramdisk: {letter}: unmounted")
        if touched and not app_was_running:
            # our own mdrive command auto-launched the app; shut it
            # down (the user's own session, had one been running at
            # startup, is never touched)
            _exit_manageddrive(exe)
            print("ramdisk: ManagedDrive app exited (launcher-started)")
    sys.exit(rc)
