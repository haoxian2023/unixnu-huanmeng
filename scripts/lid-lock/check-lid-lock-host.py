#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
import os, re, subprocess, tempfile, time
from pathlib import Path

repo = Path(__file__).resolve().parent

c_tests = r'''
#include <assert.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include "LidLockPolicy.h"
#include "LidLockSubprocess.h"

int main(void) {
    struct lid_lock_state s = {0, 0, 0, 0, 0};
    uint64_t gen = 0, edge_gen = 0;

    // Failed initial read does not seed state.
    assert(lid_lock_observe(&s, LidLockUnknown, &gen) == LidLockRetry);
    assert(s.initialized == 0);

    // Starting while already closed seeds without triggering.
    assert(lid_lock_observe(&s, LidLockTrue, &gen) == LidLockSeedInitial);
    assert(s.initialized == 1 && gen == 1);
    assert(lid_lock_observe(&s, LidLockTrue, &gen) == LidLockNone);
    assert(lid_lock_observe(&s, LidLockUnknown, &gen) == LidLockRetry);
    assert(s.prev_closed == 1);
    assert(lid_lock_observe(&s, LidLockFalse, &gen) == LidLockReopened);
    assert(gen == 2);

    // Force-reopened preserves rapid open -> close even when registry reads closed.
    assert(lid_lock_observe(&s, LidLockTrue, &edge_gen) == LidLockRisingEdge);
    assert(edge_gen == 3);
    lid_lock_force_reopened(&s);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 1000) == LidLockSkipStale);
    assert(lid_lock_observe(&s, LidLockTrue, &edge_gen) == LidLockRisingEdge);
    assert(edge_gen == 5);

    // Policy epoch gate prevents stale worker from satisfying a new lifecycle close.
    struct lid_lock_policy_gate pg = {1, 0, 0};
    uint64_t e1 = 0, e2 = 0;
    assert(lid_lock_policy_try_start(&pg, &e1) == 1 && e1 == 1);
    assert(lid_lock_policy_try_start(&pg, &e2) == 0); // already in flight
    lid_lock_policy_invalidate(&pg); // sleep/wake bumped epoch to 2
    assert(lid_lock_policy_complete(&pg, e1) == 0); // stale completion discarded
    assert(lid_lock_policy_try_start(&pg, &e2) == 1 && e2 == 2);
    assert(lid_lock_policy_complete(&pg, e2) == 1);

    // Rising edge triggers when internal-only, unlocked, and immediate.
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 1000) == LidLockTrigger);
    // Failed lock invocation must NOT consume cooldown.
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 1010) == LidLockTrigger);
    lid_lock_note_locked(&s, 1, 1000);
    assert(lid_lock_observe(&s, LidLockFalse, &gen) == LidLockReopened);
    assert(lid_lock_observe(&s, LidLockTrue, &edge_gen) == LidLockRisingEdge);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 1999) == LidLockSkipCooldown);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 500) == LidLockSkipCooldown);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 2000) == LidLockTrigger);
    lid_lock_invalidate(&s);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 2500) == LidLockSkipStale);

    // Unknown / external / locked / non-immediate / clock error / stale closed.
    assert(lid_lock_observe(&s, LidLockFalse, &gen) == LidLockReopened);
    assert(lid_lock_observe(&s, LidLockTrue, &edge_gen) == LidLockRisingEdge);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockTrue, LidLockFalse, LidLockTrue, 1, 5000) == LidLockSkipExternal);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockUnknown, LidLockFalse, LidLockTrue, 1, 5000) == LidLockSkipProbeError);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockTrue, LidLockTrue, 1, 5000) == LidLockSkipAlreadyLocked);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockUnknown, LidLockTrue, 1, 5000) == LidLockSkipProbeError);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockFalse, 1, 5000) == LidLockSkipPolicy);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockUnknown, 1, 5000) == LidLockSkipProbeError);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 0, 0) == LidLockSkipClockError);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockFalse, LidLockFalse, LidLockFalse, LidLockTrue, 1, 5000) == LidLockSkipStale);
    assert(lid_lock_can_trigger(&s, edge_gen, LidLockUnknown, LidLockFalse, LidLockFalse, LidLockTrue, 1, 5000) == LidLockSkipStale);

    // Repeated now_ms == 0 properly enforces cooldown via has_last_lock.
    struct lid_lock_state z = {0, 0, 0, 0, 0};
    assert(lid_lock_observe(&z, LidLockFalse, &gen) == LidLockSeedInitial);
    assert(lid_lock_observe(&z, LidLockTrue, &edge_gen) == LidLockRisingEdge);
    assert(lid_lock_can_trigger(&z, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 0) == LidLockTrigger);
    lid_lock_note_locked(&z, 1, 0);
    assert(lid_lock_can_trigger(&z, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 0) == LidLockSkipCooldown);
    assert(lid_lock_can_trigger(&z, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 999) == LidLockSkipCooldown);
    assert(lid_lock_can_trigger(&z, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, 1000) == LidLockTrigger);

    // Values near UINT64_MAX do not overflow.
    lid_lock_note_locked(&z, 1, UINT64_MAX - 500ull);
    assert(lid_lock_can_trigger(&z, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, UINT64_MAX) == LidLockSkipCooldown);
    lid_lock_note_locked(&z, 1, UINT64_MAX - 1000ull);
    assert(lid_lock_can_trigger(&z, edge_gen, LidLockTrue, LidLockFalse, LidLockFalse, LidLockTrue, 1, UINT64_MAX) == LidLockTrigger);
    assert(lid_lock_add_ms(UINT64_MAX - 5ull, 100ull) == UINT64_MAX);

    // DP status parser tri-state and boundaries.
    assert(lid_lock_parse_dp_connected("ext conn=1 2560x1440@120") == LidLockTrue);
    assert(lid_lock_parse_dp_connected("\tconn=1\r\n") == LidLockTrue);
    assert(lid_lock_parse_dp_connected("ext conn=0 stage=1") == LidLockFalse);
    assert(lid_lock_parse_dp_connected("ext conn=10 foo") == LidLockUnknown);
    assert(lid_lock_parse_dp_connected("ext conn=2 foo") == LidLockUnknown);
    assert(lid_lock_parse_dp_connected("myconn=1") == LidLockUnknown);
    assert(lid_lock_parse_dp_connected("conn=0 conn=1") == LidLockUnknown);
    assert(lid_lock_parse_dp_connected("") == LidLockUnknown);
    assert(lid_lock_parse_dp_connected(NULL) == LidLockUnknown);

    // screenLock strict parser checks (including Codex R2 M13 cases).
    assert(lid_lock_parse_screenlock_immediate("2026-12-26 13:34:18.287 sysadminctl[42928:57150387] screenLock delay is immediate\n") == LidLockTrue);
    assert(lid_lock_parse_screenlock_immediate("screenLock delay is immediate   \r\n") == LidLockTrue);
    assert(lid_lock_parse_screenlock_immediate("screenLock delay is 300 seconds\n") == LidLockFalse);
    assert(lid_lock_parse_screenlock_immediate("screenLock delay is 5 minutes\n") == LidLockFalse);
    assert(lid_lock_parse_screenlock_immediate("screenLock delay is off\n") == LidLockFalse);
    assert(lid_lock_parse_screenlock_immediate("screenLock is off\n") == LidLockFalse);
    assert(lid_lock_parse_screenlock_immediate("screenLock is off screenLock delay is immediate\n") == LidLockUnknown);
    assert(lid_lock_parse_screenlock_immediate("screenLock delay is 60 seconds\nscreenLock delay is 300 seconds\n") == LidLockUnknown);
    assert(lid_lock_parse_screenlock_immediate("screenLock delay is immediate\nscreenLock delay is 60 seconds\n") == LidLockUnknown);
    assert(lid_lock_parse_screenlock_immediate("screenLock delay is immediate\nscreenLock delay is immediate\n") == LidLockUnknown);
    assert(lid_lock_parse_screenlock_immediate("screenLock delay is immediatefoo\n") == LidLockUnknown);
    assert(lid_lock_parse_screenlock_immediate("foo screenLock delay is immediate\n") == LidLockUnknown);
    assert(lid_lock_parse_screenlock_immediate("unrelated\n") == LidLockUnknown);
    assert(lid_lock_parse_screenlock_immediate(NULL) == LidLockUnknown);
    const char nul_sample[] = "screenLock delay is immediate\0screenLock is off";
    assert(lid_lock_parse_screenlock_immediate_len(nul_sample, sizeof(nul_sample) - 1) == LidLockUnknown);

    // Virtual display vendor ID.
    assert(lid_lock_is_virtual_vendor(0x756e6b6eu) == 1);
    assert(lid_lock_is_virtual_vendor(0x0610u) == 0);

    // Subprocess runner checks with elapsed time verification.
    _Atomic int cancel = 0;
    char buf[16384];
    size_t len = 0;
    int code = -1;
    uint64_t t0 = 0, t1 = 0;

    // Fast exit 0.
    const char *const ok_cmd[] = {"/bin/sh", "-c", "printf '2026-12-26 12:00:00.001 sysadminctl[1:2] screenLock delay is immediate\\n'", NULL};
    assert(lid_lock_run_capture(ok_cmd, buf, sizeof(buf), &len, 1000, 200, &cancel, &code) == LidLockExecOk);
    assert(code == 0 && lid_lock_parse_screenlock_immediate_len(buf, len) == LidLockTrue);

    // Pre-canceled returns immediately.
    atomic_store(&cancel, 1);
    assert(lid_lock_run_capture(ok_cmd, buf, sizeof(buf), &len, 1000, 200, &cancel, &code) == LidLockExecCanceled);
    atomic_store(&cancel, 0);

    // Large output (> 64KB) terminates cleanly without pipe deadlock.
    char small[4096];
    const char *const big_cmd[] = {"/bin/sh", "-c", "dd if=/dev/zero bs=1024 count=128 2>/dev/null | tr '\\0' 'A'", NULL};
    assert(lid_lock_run_capture(big_cmd, small, sizeof(small), &len, 2000, 200, &cancel, &code) == LidLockExecTooLarge);

    // Timeout kills process ignoring SIGTERM via SIGKILL escalation and stays bounded.
    assert(lid_lock_monotonic_ms(&t0));
    const char *const hang_cmd[] = {"/bin/sh", "-c", "trap '' TERM; sleep 10", NULL};
    assert(lid_lock_run_capture(hang_cmd, buf, sizeof(buf), &len, 200, 100, &cancel, &code) == LidLockExecTimeout);
    assert(lid_lock_monotonic_ms(&t1) && (t1 - t0) < 1500ull);

    // Non-zero exit.
    const char *const fail_cmd[] = {"/bin/sh", "-c", "echo fail; exit 7", NULL};
    assert(lid_lock_run_capture(fail_cmd, buf, sizeof(buf), &len, 1000, 200, &cancel, &code) == LidLockExecNonZero);
    assert(code == 7);

    // Signal termination.
    const char *const sig_cmd[] = {"/bin/sh", "-c", "kill -9 $$", NULL};
    assert(lid_lock_run_capture(sig_cmd, buf, sizeof(buf), &len, 1000, 200, &cancel, &code) == LidLockExecSignaled);

    // Delayed EOF with descendant ignoring SIGTERM: runner kills group before reaping and cleans up.
    char marker[128];
    snprintf(marker, sizeof(marker), "/tmp/lid-lock-eof-%d", (int)getpid());
    unlink(marker);
    char script[512];
    snprintf(script, sizeof(script), "(trap '' TERM; sleep 0.6; touch %s) & echo done; exit 0", marker);
    const char *const eof_cmd[] = {"/bin/sh", "-c", script, NULL};
    assert(lid_lock_monotonic_ms(&t0));
    assert(lid_lock_run_capture(eof_cmd, buf, sizeof(buf), &len, 250, 100, &cancel, &code) == LidLockExecTimeout);
    assert(lid_lock_monotonic_ms(&t1) && (t1 - t0) < 1500ull);
    usleep(600000);
    assert(access(marker, F_OK) != 0); // descendant must have been SIGKILLed

    puts("PASS lid_lock_policy + subprocess host checks");
    return 0;
}
'''

def run_deploy_cli_tests():
    deploy = repo / "deploy-to-tablet.sh"
    text = deploy.read_text()
    with tempfile.TemporaryDirectory(prefix="lid-lock-deploy-") as td:
        tdir = Path(td)
        fake_bin = tdir / "bin"
        fake_bin.mkdir()
        log_file = tdir / "ssh.log"
        ssh = fake_bin / "ssh"
        ssh.write_text("#!/bin/sh\n" f"printf '%s\\n' \"$@\" >> '{log_file}'\n" "exit 0\n")
        ssh.chmod(0o755)
        env = dict(os.environ)
        env["PATH"] = f"{fake_bin}:{env['PATH']}"

        for bad_args in (
            ["--host", "-oProxyCommand=bad"],
            ["--host", "user@example", "--arch", "x86_64"],
            ["--host", "user@example", "--uid", ""],
            ["--host", "user@example", "--uid", "00"],
            ["--host", "user@example", "--uid", "9999999999"],
        ):
            r = subprocess.run([str(deploy), *bad_args], env=env, capture_output=True, text=True, timeout=10)
            assert r.returncode == 2, f"expected rc=2 for {bad_args}, got {r.returncode}"

        # Preserve identity path with spaces in SSH argv.
        key = tdir / "my key file"
        key.write_text("dummy")
        r = subprocess.run([str(deploy), "--host", "user@example", "-i", str(key), "--status"], env=env, capture_output=True, text=True, timeout=10)
        assert r.returncode == 0, r.stderr
        assert str(key) in log_file.read_text().splitlines()

        # Verify default remote install snippet handles omitted 4th arg (SSH empty-arg drop).
        m = re.search(r"ssh \"\$\{SSH_ARGS\[@\]\}\" -- \"\$HOST\" bash -s -- \"\$REMOTE_STAGE\" \"\$BIN_SHA\" \"\$PLIST_SHA\" \"\$TARGET_UID\" <<'REMOTE'\n(.*?)\nREMOTE", text, re.S)
        assert m, "install REMOTE block not found"
        remote_body = m.group(1)
        mock_sudo = "stat() { echo 501; }\nsudo() { echo \"SUDO_OK $*\"; }\n"
        r = subprocess.run(
            ["/bin/bash", "-s", "--", "/private/tmp/sheng-lid-lock.AbCdEf", "aaa", "bbb"],
            input=mock_sudo + remote_body, capture_output=True, text=True, timeout=10
        )
        assert r.returncode == 0 and "SUDO_OK" in r.stdout, f"omitted uid failed: rc={r.returncode} out={r.stdout} err={r.stderr}"

        # Verify uninstall refuses deletion on: (a) stays loaded, (b) launchctl print error, (c) who error.
        blocks = re.findall(r"sudo bash -s -- \"\$TARGET_UID\" <<'ROOT'\n(.*?)\nROOT", text, re.S)
        assert blocks, "uninstall ROOT block not found"
        u_root = blocks[0].replace("exec /usr/bin/lockf -k -t 30 \"$LOCK_FILE\" bash -s -- \"$TARGET_UID\" \"$LABEL\" \"$PLIST\" \"$BIN\" <<'LOCKED'", "bash -s -- \"$TARGET_UID\" \"$LABEL\" \"$PLIST\" \"$BIN\" <<'LOCKED'")
        u_root = u_root.replace("check_safe_dir /private\ncheck_safe_dir /private/var\ncheck_safe_dir /private/var/db\ncheck_safe_lock_file \"$LOCK_FILE\"\n", "")
        u_root = u_root.replace("check_safe_dir /Library\ncheck_safe_dir \"$PLIST_DIR\"\n", "")
        u_root = u_root.replace('NGPU_DIR="/private/var/ngpu"', f'NGPU_DIR="{tdir}/ngpu"')
        u_root = u_root.replace('PLIST="/Library/LaunchAgents/${LABEL}.plist"', f'PLIST="{tdir}/mock_plist"')
        u_root = u_root.replace('BIN="/private/var/ngpu/bin/sheng-lid-lock"', f'BIN="{tdir}/mock_bin"')
        (tdir / "mock_plist").write_text("plist")
        (tdir / "mock_bin").write_text("bin")
        for desc, scripts in [
            ("stays loaded", {"stat": "echo 501", "who": "echo u console", "id": "echo 501", "launchctl": "exit 0", "rm": "echo RM_CALLED; exit 99"}),
            ("print fails", {"stat": "echo 501", "who": "echo u console", "id": "echo 501", "launchctl": "echo boom; exit 1", "rm": "echo RM_CALLED; exit 99"}),
            ("who fails", {"stat": "echo 0", "who": "exit 1", "id": "echo 501", "launchctl": "echo 'Could not find service'; exit 113", "rm": "echo RM_CALLED; exit 99"}),
            ("sort fails", {"stat": "echo 0", "who": "echo u ttys000", "sort": "exit 9", "id": "echo 501", "launchctl": "echo 'Could not find service'; exit 113", "rm": "echo RM_CALLED; exit 99"}),
        ]:
            mdir = tdir / f"m_{desc.replace(' ', '_')}"
            mdir.mkdir()
            for name, body in scripts.items():
                p = mdir / name
                p.write_text("#!/bin/sh\n" + body + "\n")
                p.chmod(0o755)
            menv = dict(os.environ)
            menv["PATH"] = f"{mdir}:{menv['PATH']}"
            r = subprocess.run(["/bin/bash", "-s", "--", ""], input=u_root, env=menv, capture_output=True, text=True, timeout=10)
            assert r.returncode != 0 and "RM_CALLED" not in r.stdout, f"uninstall case {desc} failed: rc={r.returncode} out={r.stdout} err={r.stderr}"
            assert (tdir / "mock_plist").exists() and (tdir / "mock_bin").exists()

        # Missing GUI domain (112) on second user does not block clean uninstall.
        mdir_112 = tdir / "m_domain_112"
        mdir_112.mkdir()
        (mdir_112 / "stat").write_text("#!/bin/sh\necho 501\n")
        (mdir_112 / "who").write_text("#!/bin/sh\nprintf 'u1 console\\nu2 ttys001\\n'\n")
        (mdir_112 / "id").write_text("#!/bin/sh\nif [ \"$2\" = u1 ]; then echo 501; else echo 502; fi\n")
        (mdir_112 / "launchctl").write_text("#!/bin/sh\nif [ \"$1\" = print ] && [ \"$2\" = gui/502/org.unixnu.sheng-lid-lock ]; then echo 'Could not find domain for user gui'; exit 112; fi\necho 'Could not find service'; exit 113\n")
        for f in mdir_112.iterdir(): f.chmod(0o755)
        menv = dict(os.environ); menv["PATH"] = f"{mdir_112}:{menv['PATH']}"
        r = subprocess.run(["/bin/bash", "-s", "--", ""], input=u_root, env=menv, capture_output=True, text=True, timeout=10)
        assert r.returncode == 0 and "uninstalled" in r.stdout, f"domain 112 failed: rc={r.returncode} out={r.stdout} err={r.stderr}"
        assert not (tdir / "mock_plist").exists() and not (tdir / "mock_bin").exists()

        # Verify rollback runs on SIGTERM and skips re-bootstrap if backup restoration is incomplete.
        rb_match = re.search(r"(rollback\(\) \{.*?\ntrap 'exit 143' TERM)", text, re.S)
        assert rb_match, "rollback block not found"
        rb_body = (
            "set -euo pipefail\n"
            "ROOT_BIN_STAGE='' ROOT_PLIST_STAGE='' BK='' HAD_BIN=0 HAD_PLIST=0 WAS_LOADED=0 MUTATED=1 COMMITTED=0\n"
            "TARGET_UID=501 LABEL=org.unixnu.test BIN_DST=/nonexistent/bin PLIST_DST=/nonexistent/plist\n"
            "query_loaded() { return 1; }\n"
            "launchctl() { echo LC_CALLED; return 0; }\n"
            "rm() { echo RM_CALLED \"$*\"; return 0; }\n"
            + rb_match.group(1) + "\ntrue\nkill -TERM $$\n"
        )
        r = subprocess.run(["/bin/bash", "-s"], input=rb_body, capture_output=True, text=True, timeout=10)
        assert r.returncode == 143 and "RM_CALLED" in r.stdout and "rolling back" in r.stderr, \
            f"SIGTERM rollback failed: rc={r.returncode} out={r.stdout} err={r.stderr}"

        rb_plist = tdir / "rb_plist"
        rb_plist.write_text("existing-plist")
        rb_stage_p = tdir / "rb_stage_p"
        rb_stage_p.mkdir()
        rb_bk = tdir / "rb_bk"
        rb_bk.mkdir()
        (rb_bk / "org.unixnu.test.plist").write_text("orig-plist")
        # Binary backup intentionally absent while plist backup and destination plist exist.
        rb_incomplete = (
            "set -euo pipefail\n"
            f"ROOT_BIN_STAGE='' ROOT_PLIST_STAGE='{rb_stage_p}' BK='{rb_bk}' HAD_BIN=1 HAD_PLIST=1 WAS_LOADED=1 MUTATED=1 COMMITTED=0\n"
            f"TARGET_UID=501 LABEL=org.unixnu.test BIN_DST='{tdir}/rb_bin' PLIST_DST='{rb_plist}'\n"
            "query_loaded() { echo QL_CALLED; return 1; }\n"
            "launchctl() { echo \"LC:$*\"; return 0; }\n"
            + rb_match.group(1) + "\nexit 1\n"
        )
        r = subprocess.run(["/bin/bash", "-s"], input=rb_incomplete, capture_output=True, text=True, timeout=10)
        assert r.returncode == 1 and "QL_CALLED" in r.stdout and "bootstrap" not in r.stdout and "skipping re-bootstrap" in r.stderr, \
            f"incomplete rollback bootstrapped anyway: rc={r.returncode} out={r.stdout} err={r.stderr}"
        assert rb_plist.read_text() == "orig-plist"

        # Successful bootout that STILL reports loaded must fail unload confirmation and skip re-bootstrap.
        rb_stage_p2 = tdir / "rb_stage_p2"
        rb_stage_p2.mkdir()
        rb_still_loaded = (
            "set -euo pipefail\n"
            f"ROOT_BIN_STAGE='' ROOT_PLIST_STAGE='{rb_stage_p2}' BK='{rb_bk}' HAD_BIN=0 HAD_PLIST=1 WAS_LOADED=1 MUTATED=1 COMMITTED=0\n"
            f"TARGET_UID=501 LABEL=org.unixnu.test BIN_DST='{tdir}/rb_bin2' PLIST_DST='{rb_plist}'\n"
            "query_loaded() { echo QL_STILL_LOADED; return 0; }\n"
            "launchctl() { echo \"LC:$*\"; return 0; }\n"
            + rb_match.group(1) + "\nexit 1\n"
        )
        r = subprocess.run(["/bin/bash", "-s"], input=rb_still_loaded, capture_output=True, text=True, timeout=10)
        assert r.returncode == 1 and "QL_STILL_LOADED" in r.stdout and "bootstrap" not in r.stdout and "failed to confirm unload" in r.stderr, \
            f"rollback skipped unload confirmation: rc={r.returncode} out={r.stdout} err={r.stderr}"

    print("PASS deploy-to-tablet.sh mocked CLI checks")

with tempfile.TemporaryDirectory(prefix="lid-lock-host-") as td:
    src = Path(td) / "test.c"
    exe = Path(td) / "test"
    src.write_text(c_tests)
    subprocess.run([
        "cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
        "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
        "-I", str(repo), str(src), "-o", str(exe)
    ], check=True, timeout=15)
    subprocess.run([str(exe)], check=True, timeout=15)

run_deploy_cli_tests()
