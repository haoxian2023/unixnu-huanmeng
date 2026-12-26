#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Inspect ESP payload hashes against ota-version.json and safely restore unixnu.toml."""
import argparse
import datetime
import errno
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
from contextlib import contextmanager
from pathlib import Path

VERSION_REL = "EFI/UniXNU/ota-version.json"
STATE_REL = "EFI/UniXNU/ota-state.json"
TOML_REL = "EFI/UniXNU/unixnu.toml"
REQUIRED = (
    "EFI/UniXNU/Payloads/kernel.macho",
    "EFI/UniXNU/Payloads/kernel.macho.adt",
    "EFI/UniXNU/Payloads/kernel.macho.trustcache",
    "EFI/UniXNU/Payloads/kernel.macho.vroot",
    "EFI/UniXNU/Payloads/kernel.macho.crypto-hmac.json",
    TOML_REL,
)
OPTIONAL = (
    "EFI/UniXNU/Payloads/kernel.macho.gpuaddon",
    "EFI/UniXNU/THIRD_PARTY_LICENSES.txt",
)
MANAGED = set(REQUIRED) | set(OPTIONAL)
ALLOWED_INITRDS = {"efi/unixnu/payloads/scratch-data.img"}
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
ACTIVE_PHASES = {"backing_up", "writing", "rolling_back"}
SHARED_LOCK_DIR = "/tmp/unixnu-ota-lock"


def _sha256_fd(fd: int) -> str:
    h = hashlib.sha256()
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        chunk = os.read(fd, 1024 * 1024)
        if not chunk:
            break
        h.update(chunk)
    return h.hexdigest()


def _read_all_fd(fd: int, max_bytes: int = 16 * 1024 * 1024) -> bytes:
    os.lseek(fd, 0, os.SEEK_SET)
    chunks = []
    total = 0
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise OSError(errno.EFBIG, "file exceeds maximum size")
        chunks.append(chunk)
    return b"".join(chunks)


def _open_dir_nofollow(path: str, parent_fd=None) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path, flags, dir_fd=parent_fd)
    st = os.fstat(fd)
    if not stat.S_ISDIR(st.st_mode):
        os.close(fd)
        raise OSError(errno.ENOTDIR, f"not a directory: {path}")
    return fd


def _open_dir_chain(root_fd: int, parts):
    fds = []
    cur = root_fd
    try:
        for p in parts:
            nfd = _open_dir_nofollow(p, parent_fd=cur)
            fds.append(nfd)
            cur = nfd
        return cur, fds
    except Exception:
        for fd in reversed(fds):
            os.close(fd)
        raise


def _open_rel_nofollow(root_fd: int, rel: str):
    parts = rel.split("/")
    parent_fd, opened = _open_dir_chain(root_fd, parts[:-1])
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_fd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            raise OSError(errno.EINVAL, f"not a regular file: {rel}")
        return fd, st
    finally:
        for dfd in reversed(opened):
            os.close(dfd)


def _validate_version_schema(ver):
    if not isinstance(ver, dict):
        return "ota-version.json root must be a JSON object"
    v = ver.get("version")
    if not isinstance(v, str) or not v or v != v.strip() or v.lower() == "factory":
        return "ota-version.json missing valid version"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", v):
        return "ota-version.json invalid version syntax"
    if "version_epoch" in ver:
        ep = ver["version_epoch"]
        if type(ep) is not int or ep < 0:
            return "ota-version.json invalid version_epoch"
    files = ver.get("files")
    if not isinstance(files, dict) or set(files.keys()) != MANAGED:
        return "ota-version.json files must contain the exact managed whitelist"
    for rel, digest in files.items():
        if digest is None and rel in OPTIONAL:
            continue
        if not isinstance(digest, str) or not HEX64_RE.fullmatch(digest):
            return f"ota-version.json invalid sha256 for {rel}"
    seeds = ver.get("initrd_sha256", {})
    if not isinstance(seeds, dict):
        return "ota-version.json initrd_sha256 must be an object"
    for k, digest in seeds.items():
        if not isinstance(k, str) or k.lower() not in ALLOWED_INITRDS:
            return f"ota-version.json unexpected initrd_sha256 key: {k}"
        if not isinstance(digest, str) or not HEX64_RE.fullmatch(digest):
            return f"ota-version.json invalid initrd_sha256 digest for {k}"
    return None


@contextmanager
def _ota_lock():
    try:
        os.mkdir(SHARED_LOCK_DIR, 0o755)
    except FileExistsError:
        pass
    st = os.lstat(SHARED_LOCK_DIR)
    if not stat.S_ISDIR(st.st_mode) or (st.st_mode & 0o022):
        raise RuntimeError(f"unsafe lock directory: {SHARED_LOCK_DIR}")
    lock_path = os.path.join(SHARED_LOCK_DIR, "ota.lock")
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(lock_path, flags | os.O_CREAT | os.O_EXCL, 0o666)
    except FileExistsError:
        fd = os.open(lock_path, flags)
    try:
        lst = os.fstat(fd)
        if not stat.S_ISREG(lst.st_mode) or lst.st_nlink != 1:
            raise RuntimeError(f"unsafe lock file: {lock_path}")
        if lst.st_uid == os.geteuid():
            os.fchmod(fd, 0o666)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def _check_esp_fd(root_fd: int):
    try:
        vfd, _ = _open_rel_nofollow(root_fd, VERSION_REL)
    except FileNotFoundError:
        print(f"ERROR: missing {VERSION_REL}", file=sys.stderr)
        return 2, None, []
    except OSError as e:
        print(f"ERROR: cannot open {VERSION_REL}: {e}", file=sys.stderr)
        return 2, None, []
    try:
        ver = json.loads(_read_all_fd(vfd, 4 * 1024 * 1024).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError) as e:
        print(f"ERROR: invalid {VERSION_REL}: {e}", file=sys.stderr)
        return 2, None, []
    finally:
        os.close(vfd)

    schema_err = _validate_version_schema(ver)
    if schema_err:
        print(f"ERROR: {schema_err}", file=sys.stderr)
        return 2, None, []

    print(f"version={ver.get('version')} epoch={ver.get('version_epoch', 0)}")
    diffs = []
    for rel in sorted(MANAGED):
        want = ver["files"][rel]
        if want is None:
            try:
                fd, _ = _open_rel_nofollow(root_fd, rel)
            except FileNotFoundError:
                print(f"OK   {rel} (absent)")
                continue
            except OSError as e:
                if e.errno in (errno.ENOTDIR, errno.ELOOP, errno.EINVAL):
                    print(f"DIFF {rel} live=UNSAFE ({e}) want=ABSENT")
                    diffs.append(rel)
                    continue
                print(f"ERROR: cannot inspect {rel}: {e}", file=sys.stderr)
                return 2, ver, diffs
            os.close(fd)
            print(f"DIFF {rel} live=EXISTS want=ABSENT")
            diffs.append(rel)
            continue
        try:
            fd, _ = _open_rel_nofollow(root_fd, rel)
        except OSError as e:
            if e.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EINVAL):
                print(f"DIFF {rel} live=MISSING_OR_UNSAFE ({e}) want={want[:12]}")
                diffs.append(rel)
                continue
            print(f"ERROR: cannot read {rel}: {e}", file=sys.stderr)
            return 2, ver, diffs
        try:
            got = _sha256_fd(fd)
        finally:
            os.close(fd)
        if got == want:
            print(f"OK   {rel} {got[:12]}")
        else:
            print(f"DIFF {rel} live={got[:12]} want={want[:12]}")
            diffs.append(rel)

    for rel, want in sorted((ver.get("initrd_sha256") or {}).items()):
        actual_rel = "EFI/UniXNU/Payloads/scratch-data.img"
        try:
            fd, _ = _open_rel_nofollow(root_fd, actual_rel)
        except OSError as e:
            print(f"DIFF {rel} live=MISSING_OR_UNSAFE ({e}) want={want[:12]}")
            diffs.append(rel)
            continue
        try:
            got = _sha256_fd(fd)
        finally:
            os.close(fd)
        if got == want:
            print(f"OK   {rel} {got[:12]}")
        else:
            print(f"DIFF {rel} live={got[:12]} want={want[:12]}")
            diffs.append(rel)

    return (0 if not diffs else 1), ver, diffs


def _ensure_no_active_tx(root_fd: int):
    try:
        sfd, _ = _open_rel_nofollow(root_fd, STATE_REL)
    except FileNotFoundError:
        return
    try:
        st = json.loads(_read_all_fd(sfd, 1024 * 1024).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError) as e:
        raise RuntimeError(f"invalid {STATE_REL}: {e}")
    finally:
        os.close(sfd)
    if not isinstance(st, dict):
        raise RuntimeError(f"invalid {STATE_REL}: root must be an object")
    phase = st.get("phase")
    if not isinstance(phase, str) or phase not in {"complete", "rolled_back", "rolled_back_factory"}:
        raise RuntimeError(f"non-idle or invalid OTA transaction state (phase={phase!r}); refusing to restore")


def _write_exclusive_in_dir(dir_fd: int, prefix: str, data: bytes) -> str:
    for idx in range(0, 1000):
        name = prefix if idx == 0 else f"{prefix}-{idx}"
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=dir_fd)
        except FileExistsError:
            continue
        try:
            view = memoryview(data)
            sent = 0
            while sent < len(view):
                n = os.write(fd, view[sent:])
                if n <= 0:
                    raise OSError("short write")
                sent += n
            os.fsync(fd)
        except Exception:
            os.close(fd)
            try:
                os.unlink(name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        os.close(fd)
        return name
    raise RuntimeError(f"could not create unique file for prefix {prefix}")


def restore_toml(esp: Path, backup: Path) -> int:
    try:
        with _ota_lock():
            root_fd = _open_dir_nofollow(str(esp))
            try:
                _ensure_no_active_tx(root_fd)
                rc, ver, _ = _check_esp_fd(root_fd)
                if ver is None or rc == 2:
                    return 2
                want = ver["files"][TOML_REL]
                if not isinstance(want, str):
                    print(f"ERROR: ota-version.json has no sha256 for {TOML_REL}", file=sys.stderr)
                    return 2

                # Open and verify backup via descriptor (no-follow + fstat).
                bfd = os.open(str(backup), os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    bst = os.fstat(bfd)
                    if not stat.S_ISREG(bst.st_mode):
                        print(f"ERROR: backup is not a regular file: {backup}", file=sys.stderr)
                        return 2
                    bak_bytes = _read_all_fd(bfd, 1024 * 1024)
                finally:
                    os.close(bfd)
                got_bak = hashlib.sha256(bak_bytes).hexdigest()
                if got_bak != want:
                    print(f"ERROR: backup SHA-256 mismatch: got={got_bak} want={want}", file=sys.stderr)
                    return 2

                ux_fd, opened = _open_dir_chain(root_fd, ["EFI", "UniXNU"])
                tmp_name = None
                try:
                    # Reject non-regular destination; skip unnecessary rewrite when already matching.
                    cur_bytes = None
                    try:
                        cfd = os.open("unixnu.toml", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=ux_fd)
                    except FileNotFoundError:
                        cfd = None
                    if cfd is not None:
                        try:
                            cst = os.fstat(cfd)
                            if not stat.S_ISREG(cst.st_mode):
                                print(f"ERROR: destination is not a regular file: {TOML_REL}", file=sys.stderr)
                                return 2
                            cur_bytes = _read_all_fd(cfd, 1024 * 1024)
                        finally:
                            os.close(cfd)
                    if cur_bytes is not None and hashlib.sha256(cur_bytes).hexdigest() == want:
                        print(f"{TOML_REL} already matches ota-version.json ({want})")
                        return rc

                    if cur_bytes is not None:
                        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                        sidecar = _write_exclusive_in_dir(ux_fd, f"unixnu.toml.bak-before-restore-{stamp}", cur_bytes)
                        os.fsync(ux_fd)
                        print(f"saved current config to EFI/UniXNU/{sidecar}")

                    tmp_name = _write_exclusive_in_dir(ux_fd, f"unixnu.toml.restore-tmp-{os.getpid()}", bak_bytes)
                    tfd = os.open(tmp_name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=ux_fd)
                    try:
                        if _sha256_fd(tfd) != want:
                            print("ERROR: copied temp file failed SHA-256 verification", file=sys.stderr)
                            return 2
                    finally:
                        os.close(tfd)
                    os.replace(tmp_name, "unixnu.toml", src_dir_fd=ux_fd, dst_dir_fd=ux_fd)
                    tmp_name = None
                    os.fsync(ux_fd)
                    print(f"restored {TOML_REL} ({want})")
                finally:
                    if tmp_name is not None:
                        try:
                            os.unlink(tmp_name, dir_fd=ux_fd)
                        except OSError:
                            pass
                    for fd in reversed(opened):
                        os.close(fd)

                rc2, _, _ = _check_esp_fd(root_fd)
                return rc2
            finally:
                os.close(root_fd)
    except (OSError, RuntimeError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


def main() -> int:
    ap = argparse.ArgumentParser(description="Check ESP payload hashes against ota-version.json")
    ap.add_argument("--esp", default="/Volumes/WINESP", help="Mounted ESP path")
    ap.add_argument("--restore-toml", help="Restore unixnu.toml from backup ONLY if its SHA-256 matches ota-version.json")
    a = ap.parse_args()
    esp = Path(a.esp)
    if a.restore_toml:
        return restore_toml(esp, Path(a.restore_toml))
    try:
        root_fd = _open_dir_nofollow(str(esp))
        try:
            rc, _, _ = _check_esp_fd(root_fd)
            return rc
        finally:
            os.close(root_fd)
    except OSError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
