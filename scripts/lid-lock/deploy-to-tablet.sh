#!/bin/bash
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Reversible installer / uninstaller for sheng-lid-lock LaunchAgent.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${TABLET_SSH:-}
SSH_KEY=${TABLET_SSH_KEY:-}
KNOWN_HOSTS=${TABLET_KNOWN_HOSTS:-}
ARCH=${ARCH:-arm64e}
TARGET_UID=""
ACTION="install"

validate_uid() {
    local u="$1"
    if [[ ! "$u" =~ ^[1-9][0-9]{0,9}$ ]]; then
        return 1
    fi
    if [ "${#u}" -eq 10 ] && [[ "$u" > "2147483647" ]]; then
        return 1
    fi
    return 0
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --host) shift; [ "$#" -gt 0 ] || { echo "error: missing --host value" >&2; exit 2; }; HOST="$1" ;;
        -i|--identity) shift; [ "$#" -gt 0 ] || { echo "error: missing --identity value" >&2; exit 2; }; SSH_KEY="$1" ;;
        --known-hosts) shift; [ "$#" -gt 0 ] || { echo "error: missing --known-hosts value" >&2; exit 2; }; KNOWN_HOSTS="$1" ;;
        --arch) shift; [ "$#" -gt 0 ] || { echo "error: missing --arch value" >&2; exit 2; }; ARCH="$1" ;;
        --uid) shift; [ "$#" -gt 0 ] || { echo "error: missing --uid value" >&2; exit 2; }; TARGET_UID="$1"; validate_uid "$TARGET_UID" || { echo "error: --uid must be a canonical positive decimal UID (1..2147483647)" >&2; exit 2; } ;;
        --uninstall) ACTION="uninstall" ;;
        --status) ACTION="status" ;;
        *) echo "usage: $0 --host <user@ip> [-i <key>] [--known-hosts <alias>] [--arch arm64e|arm64] [--uid <uid>] [--status|--uninstall]" >&2; exit 2 ;;
    esac
    shift
done

[ -n "$HOST" ] || { echo "error: --host is required" >&2; exit 2; }
case "$HOST" in
    -*|*[[:space:]]*) echo "error: invalid --host" >&2; exit 2 ;;
esac
case "$ARCH" in
    arm64e|arm64) ;;
    *) echo "error: --arch must be arm64e or arm64" >&2; exit 2 ;;
esac
if [ -n "$KNOWN_HOSTS" ]; then
    case "$KNOWN_HOSTS" in
        -*|*[[:space:]]*) echo "error: invalid --known-hosts" >&2; exit 2 ;;
    esac
fi
if [ -n "$TARGET_UID" ] && ! validate_uid "$TARGET_UID"; then
    echo "error: --uid must be a canonical positive decimal UID (1..2147483647)" >&2
    exit 2
fi

SSH_ARGS=(-o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=yes)
if [ -n "$SSH_KEY" ]; then
    SSH_ARGS+=(-o IdentitiesOnly=yes -i "$SSH_KEY")
fi
if [ -n "$KNOWN_HOSTS" ]; then
    SSH_ARGS+=(-o "HostKeyAlias=$KNOWN_HOSTS")
fi

BIN_SRC="$HERE/build/sheng-lid-lock"
PLIST_SRC="$HERE/org.unixnu.sheng-lid-lock.plist"

if [ "$ACTION" = "status" ]; then
    ssh "${SSH_ARGS[@]}" -- "$HOST" bash -s -- "$TARGET_UID" <<'REMOTE'
set -euo pipefail
TARGET_UID="${1:-}"
if [ -z "$TARGET_UID" ]; then
    TARGET_UID=$(stat -f%u /dev/console)
fi
echo "console_uid=$TARGET_UID"
ls -la /private/var/ngpu/bin/sheng-lid-lock /Library/LaunchAgents/org.unixnu.sheng-lid-lock.plist 2>&1 || true
if [[ "$TARGET_UID" =~ ^[1-9][0-9]{0,9}$ ]]; then
    OUT=""
    if OUT=$(launchctl print "gui/${TARGET_UID}/org.unixnu.sheng-lid-lock" 2>&1); then
        printf '%s\n' "$OUT" | sed -n '1,30p'
    else
        echo "launchctl print failed:"
        printf '%s\n' "$OUT" | sed -n '1,10p'
    fi
fi
log show --info --last 10m --style compact --predicate 'subsystem == "org.unixnu.sheng-lid-lock"' 2>&1 | tail -n 25 || true
REMOTE
    exit 0
fi

if [ "$ACTION" = "uninstall" ]; then
    ssh "${SSH_ARGS[@]}" -- "$HOST" bash -s -- "$TARGET_UID" <<'REMOTE'
set -euo pipefail
TARGET_UID="${1:-}"
sudo bash -s -- "$TARGET_UID" <<'ROOT'
set -euo pipefail
LABEL="org.unixnu.sheng-lid-lock"
PLIST="/Library/LaunchAgents/${LABEL}.plist"
BIN="/private/var/ngpu/bin/sheng-lid-lock"
LOCK_FILE="/private/var/db/.sheng-lid-lock.lock"
TARGET_UID="${1:-}"

validate_uid() {
    local u="$1"
    [[ "$u" =~ ^[1-9][0-9]{0,9}$ ]] || return 1
    if [ "${#u}" -eq 10 ] && [[ "$u" > "2147483647" ]]; then return 1; fi
    return 0
}
check_safe_dir() {
    local d="$1"
    [ ! -L "$d" ] && [ -d "$d" ] || { echo "error: unsafe directory: $d" >&2; exit 1; }
    local owner group mode
    owner=$(stat -f%u "$d")
    group=$(stat -f%g "$d")
    mode=$(stat -f%Lp "$d")
    [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: directory not owned by root:wheel: $d ($owner:$group)" >&2; exit 1; }
    [ "$((0$mode & 022))" -eq 0 ] || { echo "error: directory group/world writable: $d (mode=$mode)" >&2; exit 1; }
}
check_safe_lock_file() {
    local f="$1"
    if [ -L "$f" ]; then echo "error: lock file is a symlink: $f" >&2; exit 1; fi
    if [ -e "$f" ]; then
        [ -f "$f" ] || { echo "error: lock file is not a regular file: $f" >&2; exit 1; }
        local owner group
        owner=$(stat -f%u "$f")
        group=$(stat -f%g "$f")
        [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: lock file not root:wheel: $f ($owner:$group)" >&2; exit 1; }
    fi
}
check_safe_dir /private
check_safe_dir /private/var
check_safe_dir /private/var/db
check_safe_lock_file "$LOCK_FILE"

exec /usr/bin/lockf -k -t 30 "$LOCK_FILE" bash -s -- "$TARGET_UID" "$LABEL" "$PLIST" "$BIN" <<'LOCKED'
set -euo pipefail
TARGET_UID="${1:-}"
LABEL="$2"
PLIST="$3"
BIN="$4"
NGPU_DIR="/private/var/ngpu"
BIN_DIR="${NGPU_DIR}/bin"
PLIST_DIR="/Library/LaunchAgents"

validate_uid() {
    local u="$1"
    [[ "$u" =~ ^[1-9][0-9]{0,9}$ ]] || return 1
    if [ "${#u}" -eq 10 ] && [[ "$u" > "2147483647" ]]; then return 1; fi
    return 0
}
check_safe_dir() {
    local d="$1"
    [ ! -L "$d" ] && [ -d "$d" ] || { echo "error: unsafe directory: $d" >&2; exit 1; }
    local owner group mode
    owner=$(stat -f%u "$d")
    group=$(stat -f%g "$d")
    mode=$(stat -f%Lp "$d")
    [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: directory not owned by root:wheel: $d ($owner:$group)" >&2; exit 1; }
    [ "$((0$mode & 022))" -eq 0 ] || { echo "error: directory group/world writable: $d (mode=$mode)" >&2; exit 1; }
}
check_safe_existing_file() {
    local f="$1"
    if [ -L "$f" ]; then echo "error: destination is a symlink: $f" >&2; exit 1; fi
    if [ -e "$f" ] && [ ! -f "$f" ]; then echo "error: destination is not a regular file: $f" >&2; exit 1; fi
}
query_loaded() {
    local target="$1" out rc=0
    out=$(launchctl print "$target" 2>&1) || rc=$?
    if [ "$rc" -eq 0 ]; then
        return 0
    fi
    if [ "$rc" -eq 113 ] && [[ "$out" == *"Could not find service"* ]]; then
        return 1
    fi
    if [ "$rc" -eq 112 ] && [[ "$out" == *"Could not find domain for user gui"* ]]; then
        return 1
    fi
    echo "error: indeterminate launchctl print for $target (rc=$rc): $out" >&2
    return 2
}

# Validate destination hierarchy before any bootout or deletion.
check_safe_dir /Library
check_safe_dir "$PLIST_DIR"
check_safe_existing_file "$PLIST"
if [ -e "$NGPU_DIR" ] || [ -L "$NGPU_DIR" ]; then
    check_safe_dir "$NGPU_DIR"
fi
if [ -e "$BIN_DIR" ] || [ -L "$BIN_DIR" ]; then
    check_safe_dir "$BIN_DIR"
    check_safe_existing_file "$BIN"
elif [ -L "$BIN" ]; then
    echo "error: destination is a symlink: $BIN" >&2
    exit 1
fi

if [ -z "$TARGET_UID" ]; then
    TARGET_UID=$(stat -f%u /dev/console)
fi
UIDS=()
if [ "$TARGET_UID" != "0" ]; then
    validate_uid "$TARGET_UID" || { echo "error: invalid console/target UID: $TARGET_UID" >&2; exit 1; }
    UIDS+=("$TARGET_UID")
fi

# Capture pipeline output so awk/sort failures abort under set -euo pipefail.
WHO_OUT=$(who)
WHO_USERS=$(printf '%s\n' "$WHO_OUT" | awk '{print $1}' | sort -u)
while IFS= read -r u; do
    [ -n "$u" ] || continue
    uid_val=$(id -u "$u")
    if [ "$uid_val" = "0" ]; then continue; fi
    validate_uid "$uid_val" || { echo "error: invalid login UID: $uid_val" >&2; exit 1; }
    seen=0
    for existing in "${UIDS[@]+"${UIDS[@]}"}"; do
        [ "$existing" = "$uid_val" ] && seen=1 && break
    done
    [ "$seen" -eq 0 ] && UIDS+=("$uid_val")
done <<< "$WHO_USERS"

# Pass 1: inspect every candidate UID before beginning any bootouts.
LOADED_TARGETS=()
for u in "${UIDS[@]+"${UIDS[@]}"}"; do
    target="gui/${u}/${LABEL}"
    qmc=0
    query_loaded "$target" || qmc=$?
    if [ "$qmc" -eq 2 ]; then
        echo "refusing to uninstall with indeterminate state for $target" >&2
        exit 1
    fi
    if [ "$qmc" -eq 0 ]; then
        LOADED_TARGETS+=("$target")
    fi
done

# Pass 2: unload all confirmed targets and verify absence before deleting files.
for target in "${LOADED_TARGETS[@]+"${LOADED_TARGETS[@]}"}"; do
    launchctl bootout "$target"
    qmc=0
    query_loaded "$target" || qmc=$?
    if [ "$qmc" -ne 1 ]; then
        echo "error: $target not confirmed unloaded (state=$qmc); refusing to delete shared files" >&2
        exit 1
    fi
done
[ -f "$PLIST" ] && rm -f -- "$PLIST"
[ -f "$BIN" ] && rm -f -- "$BIN"
echo "uninstalled ${LABEL}"
LOCKED
ROOT
REMOTE
    exit 0
fi

mkdir -p "$HERE/build"
xcrun clang -fobjc-arc -Wall -Wextra -Werror -O2 \
    -target "${ARCH}-apple-macos15.0" \
    -I "$HERE" \
    -framework Foundation -framework CoreGraphics -framework IOKit \
    "$HERE/sheng-lid-lock.m" -o "$BIN_SRC"
codesign --force --sign - "$BIN_SRC"
codesign --verify --strict "$BIN_SRC"
plutil -lint "$PLIST_SRC" >/dev/null
BIN_SHA=$(shasum -a 256 "$BIN_SRC" | awk '{print $1}')
PLIST_SHA=$(shasum -a 256 "$PLIST_SRC" | awk '{print $1}')

REMOTE_STAGE=$(ssh "${SSH_ARGS[@]}" -- "$HOST" 'umask 077 && mktemp -d /private/tmp/sheng-lid-lock.XXXXXX')
if [[ ! "$REMOTE_STAGE" =~ ^/private/tmp/sheng-lid-lock\.[A-Za-z0-9]{6,}$ ]]; then
    echo "error: unexpected remote stage path: $REMOTE_STAGE" >&2
    exit 1
fi
cleanup_remote_stage() {
    set +e
    ssh "${SSH_ARGS[@]}" -- "$HOST" rm -rf -- "$REMOTE_STAGE" >/dev/null 2>&1 || true
}
trap cleanup_remote_stage EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

scp "${SSH_ARGS[@]}" -- "$BIN_SRC" "${HOST}:${REMOTE_STAGE}/sheng-lid-lock"
scp "${SSH_ARGS[@]}" -- "$PLIST_SRC" "${HOST}:${REMOTE_STAGE}/org.unixnu.sheng-lid-lock.plist"

ssh "${SSH_ARGS[@]}" -- "$HOST" bash -s -- "$REMOTE_STAGE" "$BIN_SHA" "$PLIST_SHA" "$TARGET_UID" <<'REMOTE'
set -euo pipefail
USER_STAGE="${1:-}"
BIN_SHA="${2:-}"
PLIST_SHA="${3:-}"
TARGET_UID="${4:-}"

if [[ ! "$USER_STAGE" =~ ^/private/tmp/sheng-lid-lock\.[A-Za-z0-9]{6,}$ ]]; then
    echo "error: invalid user stage path: $USER_STAGE" >&2
    exit 1
fi
if [ -z "$TARGET_UID" ]; then
    TARGET_UID=$(stat -f%u /dev/console)
fi
if [[ ! "$TARGET_UID" =~ ^[1-9][0-9]{0,9}$ ]] || { [ "${#TARGET_UID}" -eq 10 ] && [[ "$TARGET_UID" > "2147483647" ]]; }; then
    echo "error: no active canonical non-root GUI user (uid=$TARGET_UID)" >&2
    exit 1
fi

sudo bash -s -- "$USER_STAGE" "$BIN_SHA" "$PLIST_SHA" "$TARGET_UID" <<'ROOT'
set -euo pipefail
USER_STAGE="$1"
BIN_SHA="$2"
PLIST_SHA="$3"
TARGET_UID="$4"
LABEL="org.unixnu.sheng-lid-lock"
LOCK_FILE="/private/var/db/.sheng-lid-lock.lock"
NGPU_DIR="/private/var/ngpu"
BIN_DIR="${NGPU_DIR}/bin"
PLIST_DIR="/Library/LaunchAgents"
BIN_DST="${BIN_DIR}/sheng-lid-lock"
PLIST_DST="${PLIST_DIR}/${LABEL}.plist"

check_safe_dir() {
    local d="$1"
    [ ! -L "$d" ] || { echo "error: directory is a symlink: $d" >&2; exit 1; }
    [ -d "$d" ] || { echo "error: directory missing: $d" >&2; exit 1; }
    local owner group mode
    owner=$(stat -f%u "$d")
    group=$(stat -f%g "$d")
    mode=$(stat -f%Lp "$d")
    [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: directory not owned by root:wheel: $d ($owner:$group)" >&2; exit 1; }
    [ "$((0$mode & 022))" -eq 0 ] || { echo "error: directory group/world writable: $d (mode=$mode)" >&2; exit 1; }
}
check_safe_lock_file() {
    local f="$1"
    if [ -L "$f" ]; then echo "error: lock file is a symlink: $f" >&2; exit 1; fi
    if [ -e "$f" ]; then
        [ -f "$f" ] || { echo "error: lock file is not a regular file: $f" >&2; exit 1; }
        local owner group
        owner=$(stat -f%u "$f")
        group=$(stat -f%g "$f")
        [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: lock file not root:wheel: $f ($owner:$group)" >&2; exit 1; }
    fi
}
check_safe_existing_file() {
    local f="$1"
    if [ -L "$f" ]; then
        echo "error: destination is a symlink: $f" >&2
        exit 1
    fi
    if [ -e "$f" ] && [ ! -f "$f" ]; then
        echo "error: destination is not a regular file: $f" >&2
        exit 1
    fi
}

# Validate existing trusted ancestor directories before creating anything.
check_safe_dir /private
check_safe_dir /private/var
check_safe_dir /private/var/db
check_safe_lock_file "$LOCK_FILE"
check_safe_dir /Library
check_safe_dir "$PLIST_DIR"
if [ -e "$NGPU_DIR" ] || [ -L "$NGPU_DIR" ]; then
    check_safe_dir "$NGPU_DIR"
fi
if [ -e "$BIN_DIR" ] || [ -L "$BIN_DIR" ]; then
    check_safe_dir "$BIN_DIR"
fi

exec /usr/bin/lockf -k -t 30 "$LOCK_FILE" bash -s -- "$USER_STAGE" "$BIN_SHA" "$PLIST_SHA" "$TARGET_UID" "$LABEL" "$NGPU_DIR" "$BIN_DIR" "$PLIST_DIR" "$BIN_DST" "$PLIST_DST" <<'LOCKED'
set -euo pipefail
USER_STAGE="$1"
BIN_SHA="$2"
PLIST_SHA="$3"
TARGET_UID="$4"
LABEL="$5"
NGPU_DIR="$6"
BIN_DIR="$7"
PLIST_DIR="$8"
BIN_DST="$9"
PLIST_DST="${10}"

ROOT_BIN_STAGE=""
ROOT_PLIST_STAGE=""
BK=""
HAD_BIN=0
HAD_PLIST=0
WAS_LOADED=0
MUTATED=0
COMMITTED=0

check_safe_dir() {
    local d="$1"
    [ ! -L "$d" ] && [ -d "$d" ] || { echo "error: unsafe directory: $d" >&2; exit 1; }
    local owner group mode
    owner=$(stat -f%u "$d")
    group=$(stat -f%g "$d")
    mode=$(stat -f%Lp "$d")
    [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: directory not owned by root:wheel: $d ($owner:$group)" >&2; exit 1; }
    [ "$((0$mode & 022))" -eq 0 ] || { echo "error: directory group/world writable: $d (mode=$mode)" >&2; exit 1; }
}
check_safe_existing_file() {
    local f="$1"
    if [ -L "$f" ]; then echo "error: destination is a symlink: $f" >&2; exit 1; fi
    if [ -e "$f" ] && [ ! -f "$f" ]; then echo "error: destination is not a regular file: $f" >&2; exit 1; fi
}
query_loaded() {
    local target="$1" out rc=0
    out=$(launchctl print "$target" 2>&1) || rc=$?
    if [ "$rc" -eq 0 ]; then return 0; fi
    if [ "$rc" -eq 113 ] && [[ "$out" == *"Could not find service"* ]]; then return 1; fi
    if [ "$rc" -eq 112 ] && [[ "$out" == *"Could not find domain for user gui"* ]]; then return 1; fi
    echo "error: indeterminate launchctl print for $target (rc=$rc): $out" >&2
    return 2
}

rollback() {
    local rc=$?
    trap - EXIT HUP INT TERM
    set +e
    local rb_rc=0
    local restore_ok=1
    if [ "$COMMITTED" -eq 0 ] && [ "$MUTATED" -eq 1 ]; then
        echo "error: install failed (rc=$rc); rolling back" >&2
        launchctl bootout "gui/${TARGET_UID}/${LABEL}" >/dev/null 2>&1 || true
        local qrc=0
        query_loaded "gui/${TARGET_UID}/${LABEL}" || qrc=$?
        if [ "$qrc" -ne 1 ]; then
            echo "error: failed to confirm unload during rollback (state=$qrc)" >&2
            rb_rc=1
            restore_ok=0
        fi
        if [ "$HAD_BIN" -eq 1 ]; then
            if [ -n "$BK" ] && [ -f "$BK/sheng-lid-lock" ] && [ -n "$ROOT_BIN_STAGE" ] && cp -p "$BK/sheng-lid-lock" "$ROOT_BIN_STAGE/restore-bin" && mv -f "$ROOT_BIN_STAGE/restore-bin" "$BIN_DST"; then
                :
            else
                echo "error: failed to restore $BIN_DST from backup" >&2
                rb_rc=1
                restore_ok=0
            fi
        else
            rm -f -- "$BIN_DST" || { echo "error: failed to remove $BIN_DST" >&2; rb_rc=1; restore_ok=0; }
        fi
        if [ "$HAD_PLIST" -eq 1 ]; then
            if [ -n "$BK" ] && [ -f "$BK/${LABEL}.plist" ] && [ -n "$ROOT_PLIST_STAGE" ] && cp -p "$BK/${LABEL}.plist" "$ROOT_PLIST_STAGE/restore-plist" && mv -f "$ROOT_PLIST_STAGE/restore-plist" "$PLIST_DST"; then
                :
            else
                echo "error: failed to restore $PLIST_DST from backup" >&2
                rb_rc=1
                restore_ok=0
            fi
        else
            rm -f -- "$PLIST_DST" || { echo "error: failed to remove $PLIST_DST" >&2; rb_rc=1; restore_ok=0; }
        fi
        if [ "$WAS_LOADED" -eq 1 ]; then
            if [ "$restore_ok" -eq 1 ] && [ -f "$PLIST_DST" ]; then
                if ! launchctl bootstrap "gui/${TARGET_UID}" "$PLIST_DST"; then
                    echo "error: failed to re-bootstrap previous $LABEL" >&2
                    rb_rc=1
                fi
            else
                echo "error: skipping re-bootstrap due to incomplete rollback" >&2
                rb_rc=1
            fi
        fi
    fi
    [ -n "$ROOT_BIN_STAGE" ] && rm -rf -- "$ROOT_BIN_STAGE"
    [ -n "$ROOT_PLIST_STAGE" ] && rm -rf -- "$ROOT_PLIST_STAGE"
    if [ "$rc" -eq 0 ] && [ "$rb_rc" -ne 0 ]; then rc=1; fi
    exit "$rc"
}
trap rollback EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Create missing destination directories individually with explicit ownership/mode.
[ -d "$NGPU_DIR" ] || install -d -o root -g wheel -m 0755 "$NGPU_DIR"
check_safe_dir "$NGPU_DIR"
[ -d "$BIN_DIR" ] || install -d -o root -g wheel -m 0755 "$BIN_DIR"
check_safe_dir "$BIN_DIR"
check_safe_dir "$PLIST_DIR"
check_safe_existing_file "$BIN_DST"
check_safe_existing_file "$PLIST_DST"

# Verify target GUI user can traverse the binary directory.
TARGET_USER=$(id -un "$TARGET_UID")
su -m "$TARGET_USER" -c "test -x '$BIN_DIR'" || { echo "error: uid=$TARGET_UID ($TARGET_USER) cannot traverse $BIN_DIR" >&2; exit 1; }

ROOT_BIN_STAGE=$(mktemp -d "${BIN_DIR}/.stage-lid-lock.XXXXXX")
chmod 0700 "$ROOT_BIN_STAGE"
ROOT_PLIST_STAGE=$(mktemp -d "${PLIST_DIR}/.stage-lid-lock.XXXXXX")
chmod 0700 "$ROOT_PLIST_STAGE"

# Copy into root-owned private staging before digest and signature validation.
install -o root -g wheel -m 0755 "${USER_STAGE}/sheng-lid-lock" "${ROOT_BIN_STAGE}/sheng-lid-lock"
install -o root -g wheel -m 0644 "${USER_STAGE}/${LABEL}.plist" "${ROOT_PLIST_STAGE}/${LABEL}.plist"

ACTUAL_BIN_SHA=$(shasum -a 256 "${ROOT_BIN_STAGE}/sheng-lid-lock" | awk '{print $1}')
ACTUAL_PLIST_SHA=$(shasum -a 256 "${ROOT_PLIST_STAGE}/${LABEL}.plist" | awk '{print $1}')
[ "$ACTUAL_BIN_SHA" = "$BIN_SHA" ] || { echo "error: staged binary sha mismatch" >&2; exit 1; }
[ "$ACTUAL_PLIST_SHA" = "$PLIST_SHA" ] || { echo "error: staged plist sha mismatch" >&2; exit 1; }
plutil -lint "${ROOT_PLIST_STAGE}/${LABEL}.plist" >/dev/null
codesign --verify --strict "${ROOT_BIN_STAGE}/sheng-lid-lock"

[ -f "$BIN_DST" ] && HAD_BIN=1
[ -f "$PLIST_DST" ] && HAD_PLIST=1
qmc=0
query_loaded "gui/${TARGET_UID}/${LABEL}" || qmc=$?
if [ "$qmc" -eq 2 ]; then
    exit 1
fi
[ "$qmc" -eq 0 ] && WAS_LOADED=1
if [ "$WAS_LOADED" -eq 1 ] && { [ "$HAD_BIN" -ne 1 ] || [ "$HAD_PLIST" -ne 1 ]; }; then
    echo "error: existing service loaded without complete backup files (bin=$HAD_BIN plist=$HAD_PLIST)" >&2
    exit 1
fi

if [ "$HAD_BIN" -eq 1 ] || [ "$HAD_PLIST" -eq 1 ]; then
    BK=$(mktemp -d "${BIN_DIR}/backup-lid-lock-$(date +%Y%m%d-%H%M%S).XXXXXX")
    chmod 0700 "$BK"
    [ "$HAD_BIN" -eq 1 ] && cp -p "$BIN_DST" "${BK}/sheng-lid-lock"
    [ "$HAD_PLIST" -eq 1 ] && cp -p "$PLIST_DST" "${BK}/${LABEL}.plist"
fi

MUTATED=1
if [ "$WAS_LOADED" -eq 1 ]; then
    launchctl bootout "gui/${TARGET_UID}/${LABEL}"
fi
mv -f "${ROOT_BIN_STAGE}/sheng-lid-lock" "$BIN_DST"
mv -f "${ROOT_PLIST_STAGE}/${LABEL}.plist" "$PLIST_DST"

GOT_BIN_SHA=$(shasum -a 256 "$BIN_DST" | awk '{print $1}')
GOT_PLIST_SHA=$(shasum -a 256 "$PLIST_DST" | awk '{print $1}')
[ "$GOT_BIN_SHA" = "$BIN_SHA" ] || { echo "error: installed binary sha mismatch" >&2; exit 1; }
[ "$GOT_PLIST_SHA" = "$PLIST_SHA" ] || { echo "error: installed plist sha mismatch" >&2; exit 1; }

launchctl bootstrap "gui/${TARGET_UID}" "$PLIST_DST"
PRINT_OUT=$(launchctl print "gui/${TARGET_UID}/${LABEL}" 2>&1)
COMMITTED=1
printf '%s\n' "$PRINT_OUT" | sed -n '1,25p'
echo "installed ${LABEL} for uid=${TARGET_UID} bin_sha=${GOT_BIN_SHA} plist_sha=${GOT_PLIST_SHA}"
LOCKED
ROOT
REMOTE
