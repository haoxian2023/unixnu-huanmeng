#!/bin/bash
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Reversible installer, status inspector, and 6-step convergent uninstaller for
# macOS 27.3 Dynamic Island toggle on Xiaomi Pad 6S Pro (sheng).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${TABLET_SSH:-}
SSH_KEY=${TABLET_SSH_KEY:-}
KNOWN_HOSTS=${TABLET_KNOWN_HOSTS:-}
ACTION="install"
SKIP_BUILD=0

usage() {
    echo "usage: $0 --host <user@ip> [-i <key>] [--known-hosts <alias>] [--skip-build] [--status|--uninstall]" >&2
    exit 2
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --host) shift; [ "$#" -gt 0 ] || usage; HOST="$1" ;;
        -i|--identity) shift; [ "$#" -gt 0 ] || usage; SSH_KEY="$1" ;;
        --known-hosts) shift; [ "$#" -gt 0 ] || usage; KNOWN_HOSTS="$1" ;;
        --skip-build) SKIP_BUILD=1 ;;
        --uninstall) ACTION="uninstall" ;;
        --status) ACTION="status" ;;
        *) usage ;;
    esac
    shift
done

[ -n "$HOST" ] || { echo "error: --host is required" >&2; exit 2; }
case "$HOST" in
    -*|*[[:space:]]*) echo "error: invalid --host" >&2; exit 2 ;;
esac
if [ -n "$KNOWN_HOSTS" ]; then
    case "$KNOWN_HOSTS" in
        -*|*[[:space:]]*) echo "error: invalid --known-hosts" >&2; exit 2 ;;
    esac
fi

SSH_ARGS=(-o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=yes)
if [ -n "$SSH_KEY" ]; then
    SSH_ARGS+=(-o IdentitiesOnly=yes -i "$SSH_KEY")
fi
if [ -n "$KNOWN_HOSTS" ]; then
    SSH_ARGS+=(-o "HostKeyAlias=$KNOWN_HOSTS")
fi

BUILD_DIR="$HERE/build"
CLI_SRC="$BUILD_DIR/sheng-dynamic-island"
DAEMON_SRC="$BUILD_DIR/sheng-dynamic-islandd"
APP_SRC="$BUILD_DIR/Dynamic Island.app"
DPLIST_SRC="$HERE/org.unixnu.dynamic-islandd.plist"
APLIST_SRC="$HERE/org.unixnu.dynamic-island-menubar.plist"

if [ "$ACTION" = "status" ]; then
    # m6: Preserve the requested status exit code separately from informational listing.
    ssh "${SSH_ARGS[@]}" -- "$HOST" bash -s <<'REMOTE_STATUS'
set -euo pipefail
STATUS_RC=0
echo "console_uid=$(stat -f%u /dev/console 2>/dev/null || echo unknown)"
if [ -x /private/var/ngpu/bin/sheng-dynamic-island ]; then
    /private/var/ngpu/bin/sheng-dynamic-island --status || STATUS_RC=$?
else
    echo "cli=not_installed"
    STATUS_RC=1
fi
ls -lad /private/var/db/.sheng-dynamic-island-deploy.lock \
        /private/var/db/unixnu/dynamic-island \
        /private/var/db/unixnu/dynamic-island/lock \
        /private/var/db/unixnu/dynamic-island/state \
        /private/var/db/unixnu/dynamic-island/sock/control.sock \
        /private/var/ngpu/bin/sheng-dynamic-island \
        /private/var/ngpu/bin/sheng-dynamic-islandd \
        /Library/LaunchDaemons/org.unixnu.dynamic-islandd.plist \
        /Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist \
        "/Applications/Dynamic Island.app" 2>&1 || true
DPRINT_RC=0
launchctl print system/org.unixnu.dynamic-islandd 2>&1 | sed -n '1,20p' || DPRINT_RC=$?
echo "daemon_print_rc=${DPRINT_RC}"
CUID=$(stat -f%u /dev/console 2>/dev/null || echo 0)
if [[ "$CUID" =~ ^[1-9][0-9]{0,9}$ ]]; then
    APRINT_RC=0
    launchctl print "gui/${CUID}/org.unixnu.dynamic-island-menubar" 2>&1 | sed -n '1,20p' || APRINT_RC=$?
    echo "agent_print_rc=${APRINT_RC}"
fi
exit "$STATUS_RC"
REMOTE_STATUS
    exit $?
fi

if [ "$ACTION" = "uninstall" ]; then
    HELPER_STAGE=""
    HELPER_SHA=""
    is_valid_remote_uninst_stage() {
        [[ "$1" =~ ^/private/tmp/sheng-di-uninst\.[A-Za-z0-9]{6,}$ ]]
    }
    cleanup_uninst_remote_stage() {
        set +e
        if [ -n "$HELPER_STAGE" ] && is_valid_remote_uninst_stage "$HELPER_STAGE"; then
            ssh "${SSH_ARGS[@]}" -- "$HOST" rm -rf -- "$HELPER_STAGE" >/dev/null 2>&1 || true
        fi
    }
    if [ -x "$CLI_SRC" ]; then
        HELPER_SHA=$(shasum -a 256 "$CLI_SRC" | awk '{print $1}')
        trap cleanup_uninst_remote_stage EXIT
        trap 'exit 129' HUP
        trap 'exit 130' INT
        trap 'exit 143' TERM
        RAW_HELPER_STAGE=""
        SSH_UNINST_MKTEMP_RC=0
        RAW_HELPER_STAGE=$(ssh "${SSH_ARGS[@]}" -- "$HOST" 'umask 077 && mktemp -d /private/tmp/sheng-di-uninst.XXXXXX') || SSH_UNINST_MKTEMP_RC=$?
        if [ "$SSH_UNINST_MKTEMP_RC" -ne 0 ] || ! is_valid_remote_uninst_stage "$RAW_HELPER_STAGE"; then
            echo "error: unexpected remote uninstall stage path (rc=${SSH_UNINST_MKTEMP_RC}): ${RAW_HELPER_STAGE}" >&2
            exit 1
        fi
        HELPER_STAGE="$RAW_HELPER_STAGE"
        scp "${SSH_ARGS[@]}" -- "$CLI_SRC" "${HOST}:${HELPER_STAGE}/sheng-dynamic-island"
    fi

    ssh "${SSH_ARGS[@]}" -- "$HOST" bash -s -- "$HELPER_STAGE" "$HELPER_SHA" <<'REMOTE_UNINSTALL'
set -euo pipefail
USER_HELPER_STAGE="${1:-}"
USER_HELPER_SHA="${2:-}"

sudo bash -s -- "$USER_HELPER_STAGE" "$USER_HELPER_SHA" <<'ROOT_UNINSTALL'
set -euo pipefail
USER_HELPER_STAGE="${1:-}"
USER_HELPER_SHA="${2:-}"
DEPLOY_LOCK="/private/var/db/.sheng-dynamic-island-deploy.lock"

check_safe_dir() {
    local d="$1"
    [ ! -L "$d" ] && [ -d "$d" ] || { echo "error: unsafe directory: $d" >&2; return 1; }
    local owner="" group="" mode=""
    owner=$(stat -f%u "$d") || { echo "error: stat uid failed on $d" >&2; return 1; }
    group=$(stat -f%g "$d") || { echo "error: stat gid failed on $d" >&2; return 1; }
    mode=$(stat -f%Lp "$d") || { echo "error: stat mode failed on $d" >&2; return 1; }
    [[ "$owner" =~ ^[0-9]+$ ]] && [[ "$group" =~ ^[0-9]+$ ]] && [[ "$mode" =~ ^[0-7]+$ ]] || {
        echo "error: invalid stat output on $d ($owner:$group $mode)" >&2
        return 1
    }
    [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: dir not root:wheel: $d ($owner:$group)" >&2; return 1; }
    [ "$((0$mode & 022))" -eq 0 ] || { echo "error: dir group/world writable: $d (mode=$mode)" >&2; return 1; }
}

check_deploy_lock_pre() {
    local f="$1"
    [ ! -L "$f" ] || { echo "error: deploy lock is symlink: $f" >&2; return 1; }
    if [ -e "$f" ]; then
        [ -f "$f" ] || { echo "error: deploy lock not regular file: $f" >&2; return 1; }
        local owner="" group="" mode=""
        owner=$(stat -f%u "$f") || { echo "error: stat uid failed on $f" >&2; return 1; }
        group=$(stat -f%g "$f") || { echo "error: stat gid failed on $f" >&2; return 1; }
        mode=$(stat -f%Lp "$f") || { echo "error: stat mode failed on $f" >&2; return 1; }
        [[ "$owner" =~ ^[0-9]+$ ]] && [[ "$group" =~ ^[0-9]+$ ]] && [[ "$mode" =~ ^[0-7]+$ ]] || {
            echo "error: invalid stat output on $f ($owner:$group $mode)" >&2
            return 1
        }
        [ "$owner" = "0" ] && [ "$group" = "0" ] && [ "$mode" = "600" ] || {
            echo "error: deploy lock must be 0:0 0600: $f ($owner:$group $mode)" >&2
            return 1
        }
    fi
}

check_safe_dir /private
check_safe_dir /private/var
check_safe_dir /private/var/db
check_deploy_lock_pre "$DEPLOY_LOCK"

# Outer umask 077 guarantees newly created lockf file is strictly 0600.
umask 077
exec /usr/bin/lockf -k -t 30 "$DEPLOY_LOCK" /bin/bash -s -- "$DEPLOY_LOCK" "$USER_HELPER_STAGE" "$USER_HELPER_SHA" <<'LOCKED_UNINSTALL'
set -euo pipefail
DEPLOY_LOCK="$1"
USER_HELPER_STAGE="${2:-}"
USER_HELPER_SHA="${3:-}"

# First action inside locked child: verify 0:0 0600 lock, then immediately reset umask 022.
[ ! -L "$DEPLOY_LOCK" ] && [ -f "$DEPLOY_LOCK" ] || { echo "error: invalid deploy lock" >&2; exit 1; }
LOCK_STAT=$(stat -f '%u:%g:%Lp' "$DEPLOY_LOCK")
[ "$LOCK_STAT" = "0:0:600" ] || { echo "error: deploy lock mode/owner mismatch ($LOCK_STAT)" >&2; exit 1; }
umask 022

DAEMON_LABEL="org.unixnu.dynamic-islandd"
AGENT_LABEL="org.unixnu.dynamic-island-menubar"
LAUNCHCTL_BIN="/bin/launchctl"
DPLIST_DST="/Library/LaunchDaemons/${DAEMON_LABEL}.plist"
APLIST_DST="/Library/LaunchAgents/${AGENT_LABEL}.plist"
CLI_DST="/private/var/ngpu/bin/sheng-dynamic-island"
DAEMON_DST="/private/var/ngpu/bin/sheng-dynamic-islandd"
UNIXNU_DIR="/private/var/db/unixnu"
DATA_DIR="${UNIXNU_DIR}/dynamic-island"
MAINT_FILE="${DATA_DIR}/.maintenance"
APPS_DIR="/Applications"
APP_NAME="Dynamic Island.app"
APP_DST="${APPS_DIR}/${APP_NAME}"

UNINST_STAGE=""
UNINST_HELPER=""
UNINST_CLEANUP_DONE=0

remove_uninst_stage_checked() {
    [ -n "$UNINST_STAGE" ] || return 0
    rm -rf -- "$UNINST_STAGE" || return 1
    [ ! -e "$UNINST_STAGE" ] && [ ! -L "$UNINST_STAGE" ]
}

cleanup_uninst_helper() {
    local rc=$?
    trap - EXIT HUP INT TERM
    set +e
    if [ "$UNINST_CLEANUP_DONE" -ne 1 ]; then
        if ! remove_uninst_stage_checked; then
            echo "error: failed to remove temporary uninstall helper stage: $UNINST_STAGE" >&2
            [ "$rc" -ne 0 ] || rc=1
        fi
    fi
    exit "$rc"
}
trap cleanup_uninst_helper EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

validate_uid() {
    local u="$1"
    [[ "$u" =~ ^[1-9][0-9]{0,9}$ ]] || return 1
    if [ "${#u}" -eq 10 ] && [[ "$u" > "2147483647" ]]; then return 1; fi
    return 0
}

check_safe_dir() {
    local d="$1"
    [ ! -L "$d" ] && [ -d "$d" ] || { echo "error: unsafe directory: $d" >&2; return 1; }
    local owner="" group="" mode=""
    owner=$(stat -f%u "$d") || { echo "error: stat uid failed on $d" >&2; return 1; }
    group=$(stat -f%g "$d") || { echo "error: stat gid failed on $d" >&2; return 1; }
    mode=$(stat -f%Lp "$d") || { echo "error: stat mode failed on $d" >&2; return 1; }
    [[ "$owner" =~ ^[0-9]+$ ]] && [[ "$group" =~ ^[0-9]+$ ]] && [[ "$mode" =~ ^[0-7]+$ ]] || {
        echo "error: invalid stat output on $d ($owner:$group $mode)" >&2
        return 1
    }
    [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: dir not root:wheel: $d ($owner:$group)" >&2; return 1; }
    [ "$((0$mode & 022))" -eq 0 ] || { echo "error: dir group/world writable: $d (mode=$mode)" >&2; return 1; }
}

check_safe_optional_dir() {
    local d="$1"
    if [ -L "$d" ]; then
        echo "error: unsafe symlink in managed directory hierarchy: $d" >&2
        return 1
    fi
    if [ -e "$d" ]; then
        check_safe_dir "$d" || return 1
    fi
    return 0
}

# B1 + R3-M2: Dedicated macOS /Applications validation matching system template (0:80 0775 or 0:0 0755, no world-write).
check_safe_applications_dir() {
    local d="$1"
    [ ! -L "$d" ] && [ -d "$d" ] || { echo "error: unsafe Applications directory: $d" >&2; return 1; }
    local owner="" group="" mode=""
    owner=$(stat -f%u "$d") || { echo "error: stat uid failed on $d" >&2; return 1; }
    group=$(stat -f%g "$d") || { echo "error: stat gid failed on $d" >&2; return 1; }
    mode=$(stat -f%Lp "$d") || { echo "error: stat mode failed on $d" >&2; return 1; }
    [[ "$owner" =~ ^[0-9]+$ ]] && [[ "$group" =~ ^[0-9]+$ ]] && [[ "$mode" =~ ^[0-7]+$ ]] || {
        echo "error: invalid stat output on $d ($owner:$group $mode)" >&2
        return 1
    }
    [ "$owner" = "0" ] && { [ "$group" = "80" ] || [ "$group" = "0" ]; } || {
        echo "error: Applications dir must be root:admin or root:wheel: $d ($owner:$group)" >&2
        return 1
    }
    [ "$((0$mode & 0002))" -eq 0 ] || { echo "error: Applications dir world writable: $d (mode=$mode)" >&2; return 1; }
}

verify_exact_stat() {
    local path="$1" expected="$2" got=""
    [ ! -L "$path" ] || { echo "error: unexpected symlink: $path" >&2; return 1; }
    got=$(stat -f '%u:%g:%Lp' "$path") || { echo "error: stat failed on $path" >&2; return 1; }
    [ "$got" = "$expected" ] || { echo "error: stat mismatch on $path: got $got want $expected" >&2; return 1; }
}

check_helper_capabilities() {
    local bin="$1" caps="" rc=0
    [ -n "$bin" ] && [ ! -L "$bin" ] && [ -f "$bin" ] && [ -x "$bin" ] || return 1
    caps=$("$bin" --internal-capabilities 2>/dev/null) || rc=$?
    [ "$rc" -eq 0 ] && [ "$caps" = "sheng-di-internal-v4" ]
}

# M6 + R3-M3 + R3-M9: Require capability-verified helper for monotonic clock and bounded launchctl (no unbounded fallback!).
monotonic_now_ms() {
    if [ -z "$UNINST_HELPER" ] || [ ! -x "$UNINST_HELPER" ]; then
        echo "error: verified uninstall helper unavailable for monotonic clock" >&2
        return 1
    fi
    "$UNINST_HELPER" --internal-monotonic-ms
}

sleep_ms_clamped() {
    local ms="$1"
    if [ "$ms" -le 0 ]; then return 0; fi
    if [ "$ms" -ge 1000 ]; then
        sleep 1
    else
        sleep "$(printf '0.%03d' "$ms")"
    fi
}

run_launchctl_bounded() {
    local timeout_ms="$1"; shift
    if [ "$timeout_ms" -le 0 ]; then
        echo "launchctl timed out"
        return 124
    fi
    if [ -z "$UNINST_HELPER" ] || [ ! -x "$UNINST_HELPER" ]; then
        echo "error: verified uninstall helper unavailable for bounded launchctl" >&2
        return 126
    fi
    "$UNINST_HELPER" --internal-run-bounded "$timeout_ms" "$LAUNCHCTL_BIN" "$@"
}

query_loaded() {
    local target="$1" timeout_ms="${2:-2000}" out rc=0
    out=$(run_launchctl_bounded "$timeout_ms" print "$target" 2>&1) || rc=$?
    if [ "$rc" -eq 0 ]; then return 0; fi
    if [ "$rc" -eq 113 ] && [[ "$out" == *"Could not find service"* ]]; then return 113; fi
    if [[ "$target" == gui/* ]] && [ "$rc" -eq 112 ] && [[ "$out" == *"Could not find domain for"* ]]; then
        return 112
    fi
    echo "error: indeterminate launchctl print for $target (rc=$rc): $out" >&2
    return 2
}

# R2 M10 + R3-M9: Single <= 3000ms monotonic absolute deadline, clamped sleep, and final deadline check before success.
bootout_and_confirm_absent() {
    local target="$1" qrc=0 brc=0 bout=""
    local is_gui=0
    [[ "$target" == gui/* ]] && is_gui=1

    local start_ms deadline_ms now_ms rem_ms step_ms
    start_ms=$(monotonic_now_ms) || return 1
    deadline_ms=$((start_ms + 3000))

    now_ms=$(monotonic_now_ms) || return 1
    rem_ms=$((deadline_ms - now_ms))
    if [ "$rem_ms" -le 0 ]; then
        echo "error: $target bootout budget expired before initial query" >&2
        return 1
    fi
    query_loaded "$target" "$rem_ms" || qrc=$?
    if [ "$qrc" -eq 113 ] || { [ "$is_gui" -eq 1 ] && [ "$qrc" -eq 112 ]; }; then
        now_ms=$(monotonic_now_ms) || return 1
        [ "$now_ms" -le "$deadline_ms" ] && return 0
        echo "error: $target absence confirmation exceeded 3s budget" >&2
        return 1
    fi
    if [ "$qrc" -ne 0 ]; then return 1; fi

    now_ms=$(monotonic_now_ms) || return 1
    rem_ms=$((deadline_ms - now_ms))
    if [ "$rem_ms" -le 0 ]; then
        echo "error: $target bootout budget expired before bootout" >&2
        return 1
    fi
    bout=$(run_launchctl_bounded "$rem_ms" bootout "$target" 2>&1) || brc=$?
    if [ "$brc" -ne 0 ]; then
        if ! { [ "$brc" -eq 113 ] && [[ "$bout" == *"Could not find service"* ]]; } &&
           ! { [ "$is_gui" -eq 1 ] && [ "$brc" -eq 112 ] && [[ "$bout" == *"Could not find domain for"* ]]; }; then
            echo "error: launchctl bootout $target failed (rc=$brc): $bout" >&2
            return 1
        fi
    fi

    while true; do
        now_ms=$(monotonic_now_ms) || return 1
        rem_ms=$((deadline_ms - now_ms))
        if [ "$rem_ms" -le 0 ]; then
            break
        fi
        qrc=0
        query_loaded "$target" "$rem_ms" || qrc=$?
        if [ "$qrc" -eq 113 ] || { [ "$is_gui" -eq 1 ] && [ "$qrc" -eq 112 ]; }; then
            now_ms=$(monotonic_now_ms) || return 1
            [ "$now_ms" -le "$deadline_ms" ] && return 0
            break
        fi
        if [ "$qrc" -eq 2 ]; then return 1; fi
        now_ms=$(monotonic_now_ms) || return 1
        rem_ms=$((deadline_ms - now_ms))
        if [ "$rem_ms" -le 0 ]; then
            break
        fi
        step_ms=100
        if [ "$rem_ms" -lt "$step_ms" ]; then
            step_ms="$rem_ms"
        fi
        sleep_ms_clamped "$step_ms"
    done
    echo "error: $target did not confirm absent within 3s after bootout" >&2
    return 1
}

# R2 M3 + R3-M5: Strict plutil -expect string + sentinel newline preservation + canonical absolute path validation.
read_user_home_dir() {
    local uname="$1" plist_out="" rc=0 raw="" home=""
    plist_out=$(dscl -plist . -read "/Users/${uname}" NFSHomeDirectory 2>&1) || rc=$?
    if [ "$rc" -ne 0 ]; then
        echo "error: dscl -plist failed reading NFSHomeDirectory for ${uname} (rc=$rc): $plist_out" >&2
        return 1
    fi
    raw=$(printf '%s\n' "$plist_out" | /usr/bin/plutil -extract 'dsAttrTypeStandard:NFSHomeDirectory.0' raw -expect string - 2>/dev/null && printf 'X') || rc=$?
    if [ "$rc" -ne 0 ] || [ -z "$raw" ] || [ "${raw%X}" = "$raw" ]; then
        echo "error: failed to extract string NFSHomeDirectory from dscl plist for ${uname}" >&2
        return 1
    fi
    home="${raw%X}"
    if [ "${home%$'\n'}" != "$home" ]; then
        home="${home%$'\n'}"
    fi
    if [ -z "$home" ] || [[ "$home" == *$'\n'* ]] || [[ "$home" == *$'\r'* ]]; then
        echo "error: invalid newline/CR in NFSHomeDirectory for ${uname}" >&2
        return 1
    fi
    case "$home" in
        /*) ;;
        *)
            echo "error: non-absolute NFSHomeDirectory for ${uname}: ${home}" >&2
            return 1
            ;;
    esac
    if [ "$home" = "/" ] || [ "${home%/}" != "$home" ]; then
        echo "error: invalid trailing slash in NFSHomeDirectory for ${uname}: ${home}" >&2
        return 1
    fi
    case "$home" in
        *//*|*/.|*/..|*/./*|*/../*)
            echo "error: non-canonical NFSHomeDirectory for ${uname}: ${home}" >&2
            return 1
            ;;
    esac
    printf '%s' "$home"
}

# R2 M2: Explicitly check every enumeration command and pipeline under Bash 3.2 (never swallow failures).
collect_candidate_uids() {
    local uids=()
    local cuid=""
    cuid=$(stat -f%u /dev/console) || { echo "error: stat /dev/console failed" >&2; return 1; }
    if [ "$cuid" != "0" ]; then
        validate_uid "$cuid" || { echo "error: invalid console UID: $cuid" >&2; return 1; }
        uids+=("$cuid")
    fi

    local who_out="" who_users="" u uid_val seen existing
    who_out=$(who) || { echo "error: who enumeration failed" >&2; return 1; }
    if [ -n "$who_out" ]; then
        who_users=$(printf '%s\n' "$who_out" | awk '{print $1}' | sort -u) || {
            echo "error: who output parse failed" >&2; return 1;
        }
        while IFS= read -r u; do
            [ -n "$u" ] || continue
            uid_val=$(id -u "$u") || { echo "error: id -u failed for ${u}" >&2; return 1; }
            if [ "$uid_val" = "0" ]; then continue; fi
            validate_uid "$uid_val" || { echo "error: invalid login UID from who: $uid_val" >&2; return 1; }
            seen=0
            for existing in "${uids[@]+"${uids[@]}"}"; do
                [ "$existing" = "$uid_val" ] && seen=1 && break
            done
            [ "$seen" -eq 0 ] && uids+=("$uid_val")
        done <<< "$who_users"
    fi

    local dscl_out="" uname duid
    dscl_out=$(dscl . -list /Users UniqueID) || { echo "error: dscl user list failed" >&2; return 1; }
    while read -r uname duid; do
        [ -n "$uname" ] || continue
        if [ "$duid" = "0" ]; then continue; fi
        validate_uid "$duid" || continue
        [ "$duid" -ge 500 ] || continue
        seen=0
        for existing in "${uids[@]+"${uids[@]}"}"; do
            [ "$existing" = "$duid" ] && seen=1 && break
        done
        [ "$seen" -eq 0 ] && uids+=("$duid")
    done <<< "$dscl_out"

    for u in "${uids[@]+"${uids[@]}"}"; do
        printf '%s\n' "$u"
    done
}

# R3-B4: Validate managed binary directory ancestors BEFORE installed-helper fallback selection or removal!
check_safe_dir /private
check_safe_dir /private/var
check_safe_dir /private/var/db
check_safe_optional_dir /private/var/ngpu
if [ -d /private/var/ngpu ]; then
    check_safe_optional_dir /private/var/ngpu/bin
fi
check_safe_dir /Library
check_safe_dir /Library/LaunchDaemons
check_safe_dir /Library/LaunchAgents
check_safe_applications_dir "$APPS_DIR"

# R2 B5 + R3-M3 + m2: Stage root-owned private helper dir & binary as 0600 FIRST, verify digest + signature,
# chmod 0700, AND verify capability set (sheng-di-internal-v4) BEFORE any service or file mutation!
UNINST_STAGE=$(mktemp -d /private/var/db/.sheng-di-uninst.XXXXXX)
chown 0:0 "$UNINST_STAGE"
chmod 0700 "$UNINST_STAGE"
verify_exact_stat "$UNINST_STAGE" "0:0:700"
UNINST_HELPER_PATH="${UNINST_STAGE}/sheng-dynamic-island"

if [ -n "$USER_HELPER_STAGE" ] && [ -f "${USER_HELPER_STAGE}/sheng-dynamic-island" ]; then
    install -o root -g wheel -m 0600 "${USER_HELPER_STAGE}/sheng-dynamic-island" "$UNINST_HELPER_PATH"
    if [ -n "$USER_HELPER_SHA" ]; then
        GOT_HSHA=$(shasum -a 256 "$UNINST_HELPER_PATH" | awk '{print $1}')
        [ "$GOT_HSHA" = "$USER_HELPER_SHA" ] || { echo "error: uninstall helper sha mismatch" >&2; exit 1; }
    fi
elif [ -d /private/var/ngpu/bin ] && [ ! -L "$CLI_DST" ] && [ -f "$CLI_DST" ]; then
    verify_exact_stat "$CLI_DST" "0:0:755"
    install -o root -g wheel -m 0600 "$CLI_DST" "$UNINST_HELPER_PATH"
else
    echo "error: no dynamic-island helper binary available for uninstall" >&2
    exit 1
fi
codesign --verify --strict "$UNINST_HELPER_PATH"
chmod 0700 "$UNINST_HELPER_PATH"
verify_exact_stat "$UNINST_HELPER_PATH" "0:0:700"
check_helper_capabilities "$UNINST_HELPER_PATH" || {
    echo "error: uninstall helper lacks required internal capability interface (sheng-di-internal-v4)" >&2
    exit 1
}
UNINST_HELPER="$UNINST_HELPER_PATH"

# Step 1 (M1 + R3-M2): Validate/create .maintenance whenever ANY managed artifact exists (without overwriting an existing sentinel) ->
# remove BOTH plists first to block new-session auto-load -> 3-pass convergent gui/<uid> bootout ->
# daemon bootout -> native FD-relative managed binary removal.
if [ -L "$UNIXNU_DIR" ] || [ -L "$DATA_DIR" ]; then
    echo "error: symlink detected in managed data hierarchy" >&2
    exit 1
fi

HAS_MANAGED_ARTIFACTS=0
if [ -d "$DATA_DIR" ] || [ -e "$APLIST_DST" ] || [ -e "$DPLIST_DST" ] || \
   [ -e "$CLI_DST" ] || [ -e "$DAEMON_DST" ] || [ -e "$APP_DST" ]; then
    HAS_MANAGED_ARTIFACTS=1
else
    QUAR_SCAN=""
    QUAR_SCAN=$(find "$APPS_DIR" -maxdepth 1 -name '.DynamicIsland.removing.*') || {
        echo "error: failed to scan $APPS_DIR for quarantined bundles" >&2
        exit 1
    }
    if [ -n "$QUAR_SCAN" ]; then
        HAS_MANAGED_ARTIFACTS=1
    fi
fi

if [ "$HAS_MANAGED_ARTIFACTS" -eq 1 ]; then
    if [ -d "$UNIXNU_DIR" ]; then
        check_safe_dir "$UNIXNU_DIR"
    else
        install -d -o root -g wheel -m 0755 "$UNIXNU_DIR"
    fi
    if [ -d "$DATA_DIR" ]; then
        check_safe_dir "$DATA_DIR"
    else
        install -d -o root -g wheel -m 0755 "$DATA_DIR"
    fi
    if [ -L "$MAINT_FILE" ]; then
        echo "error: maintenance sentinel is a symlink: $MAINT_FILE" >&2
        exit 1
    elif [ -e "$MAINT_FILE" ]; then
        [ -f "$MAINT_FILE" ] || { echo "error: maintenance sentinel is not a regular file: $MAINT_FILE" >&2; exit 1; }
        verify_exact_stat "$MAINT_FILE" "0:0:644"
    else
        install -o root -g wheel -m 0644 /dev/null "$MAINT_FILE"
        verify_exact_stat "$MAINT_FILE" "0:0:644"
    fi
fi

if [ -L "$APLIST_DST" ] || [ -L "$DPLIST_DST" ]; then
    echo "error: launchd plist destination is a symlink" >&2
    exit 1
fi
rm -f -- "$APLIST_DST" "$DPLIST_DST"

CONVERGED=0
for pass in 1 2 3; do
    found_loaded=0
    CAND_UIDS=$(collect_candidate_uids) || { echo "error: user enumeration failed on pass ${pass}" >&2; exit 1; }
    while IFS= read -r uid; do
        [ -n "$uid" ] || continue
        qrc=0
        query_loaded "gui/${uid}/${AGENT_LABEL}" || qrc=$?
        if [ "$qrc" -eq 2 ]; then
            echo "error: indeterminate agent state for gui/${uid} on pass ${pass}" >&2
            exit 1
        fi
        if [ "$qrc" -eq 0 ]; then
            found_loaded=1
            bootout_and_confirm_absent "gui/${uid}/${AGENT_LABEL}"
        fi
    done <<< "$CAND_UIDS"
    if [ "$found_loaded" -eq 0 ]; then
        CONVERGED=1
        break
    fi
done
[ "$CONVERGED" -eq 1 ] || { echo "error: LaunchAgent gui/<uid> sweep did not converge in 3 passes" >&2; exit 1; }

bootout_and_confirm_absent "system/${DAEMON_LABEL}"
# R3-B4: Remove managed CLI/daemon binaries exclusively via native O_NOFOLLOW FD-relative helper.
"$UNINST_HELPER" --internal-remove-managed-bins

# Step 2 (R3-B3): Quiesce running GUI processes ONLY after verifying bundle CFBundleIdentifier on canonical /Applications!
if [ -d "$APP_DST" ] && [ ! -L "$APP_DST" ]; then
    "$UNINST_HELPER" --internal-quiesce-procs "$APPS_DIR" "$APP_NAME"
fi

# Step 3 (M1): ALWAYS invoke --internal-remove-bundle to reconcile incomplete .DynamicIsland.removing.*
# quarantines AND remove canonical bundle if present.
"$UNINST_HELPER" --internal-remove-bundle "$APPS_DIR" "$APP_NAME"

# Step 4 (B3): Drain runtime dynamic-island/lock via mandatory flock(LOCK_EX) and remove Data dir.
"$UNINST_HELPER" --internal-remove-data-dir

# Step 5 (M3 + M4): Multi-user preferences & handshake cleanup + explicit 4-path ENOENT + typed CFPreferences verify.
LOCAL_USERS=$(dscl . -list /Users UniqueID) || { echo "error: dscl user enumeration failed" >&2; exit 1; }
CAND_UIDS_CLEAN=$(collect_candidate_uids) || { echo "error: active GUI user enumeration failed" >&2; exit 1; }
CLEANED_KEYS=""

cleanup_one_user() {
    local uname="$1" uid="$2" uhome="$3" require_active="$4"
    if [ "$require_active" -eq 0 ]; then
        [[ "$uhome" == /Users/* ]] || return 0
    fi
    # R4-M5: Unconditionally reject empty paths, symlinks, and existing non-directories for BOTH active and inactive users!
    if [ -z "$uhome" ] || [ -L "$uhome" ]; then
        echo "error: invalid or symlink home directory for user ${uname} (uid=${uid}): ${uhome}" >&2
        exit 1
    fi
    if [ -e "$uhome" ] && [ ! -d "$uhome" ]; then
        echo "error: non-directory home path for user ${uname} (uid=${uid}): ${uhome}" >&2
        exit 1
    fi
    if [ ! -d "$uhome" ]; then
        if [ "$require_active" -eq 1 ]; then
            echo "error: missing home directory for active GUI user ${uname} (uid=${uid}): ${uhome}" >&2
            exit 1
        fi
        # Confirm genuine ENOENT via both stat and native O_NOFOLLOW helper (rejecting EACCES/ELOOP/ENOTDIR!).
        local st_out="" st_rc=0
        st_out=$(stat -f '%HT' "$uhome" 2>&1) || st_rc=$?
        if [ "$st_rc" -eq 0 ] || [[ "$st_out" != *"No such file or directory"* ]] || [ -e "$uhome" ] || [ -L "$uhome" ]; then
            echo "error: home directory inspection failed for inactive user ${uname} (uid=${uid}): ${uhome} (${st_out})" >&2
            exit 1
        fi
        "$UNINST_HELPER" --internal-clean-user-home "$uhome" "$uid" || {
            echo "error: native home absence verification failed for inactive user ${uname} (uid=${uid}): ${uhome}" >&2
            exit 1
        }
        return 0
    fi
    case "$CLEANED_KEYS" in
        *"|${uid}:${uhome}|"*) return 0 ;;
    esac
    CLEANED_KEYS="${CLEANED_KEYS}|${uid}:${uhome}|"

    local ugid
    ugid=$(id -g "$uname")

    # Determine whether gui/<uid> session is active so active-session cfprefsd is checked inside user session.
    local aqrc=0 has_gui_domain=0
    query_loaded "gui/${uid}/${AGENT_LABEL}" || aqrc=$?
    if [ "$aqrc" -eq 2 ]; then
        echo "error: indeterminate gui/${uid} state during user pref cleanup" >&2
        exit 1
    fi
    if [ "$aqrc" -eq 0 ] || [ "$aqrc" -eq 113 ]; then
        has_gui_domain=1
    fi

    # R2 B2: Run native O_NOFOLLOW mandatory lock-then-delete FIRST so menubar.lock is acquired
    # and validated BEFORE ANY destructive preference or support deletion!
    "$UNINST_HELPER" --internal-clean-user-home "$uhome" "$uid"

    # Flush active cfprefsd cache (and offline preference domain) AFTER menubar.lock has drained.
    if [ "$has_gui_domain" -eq 1 ]; then
        /bin/launchctl asuser "$uid" sudo -u "#${uid}" -H env -i \
            HOME="$uhome" USER="$uname" LOGNAME="$uname" PATH="/usr/bin:/bin" \
            defaults delete org.unixnu.dynamic-island.ui >/dev/null 2>&1 || true
    fi
    sudo -u "#${uid}" -H env -i \
        HOME="$uhome" USER="$uname" LOGNAME="$uname" PATH="/usr/bin:/bin" \
        defaults delete org.unixnu.dynamic-island.ui >/dev/null 2>&1 || true

    # R5-M5: Explicitly verify all 4 user paths are genuine ENOENT via native canonical O_NOFOLLOW walk
    # (distinguishing ENOENT from ENOTDIR/ELOOP/EACCES inspection errors!).
    "$UNINST_HELPER" --internal-verify-user-cleaned "$uhome" "$uid" || {
        echo "error: residual user artifacts or inspection error for ${uname} (uid=${uid})" >&2
        exit 1
    }

    # M4: Verify preference domain absence via typed CFPreferences helper (distinguishes absent vs sync/exec error).
    if [ "$has_gui_domain" -eq 1 ]; then
        /bin/launchctl asuser "$uid" env -i \
            HOME="$uhome" USER="$uname" LOGNAME="$uname" PATH="/usr/bin:/bin" \
            "$UNINST_HELPER" --internal-check-pref-absent --as-uid "$uid" "$ugid"
    else
        env -i HOME="$uhome" USER="$uname" LOGNAME="$uname" PATH="/usr/bin:/bin" \
            "$UNINST_HELPER" --internal-check-pref-absent --as-uid "$uid" "$ugid"
    fi
}

# 1. All local non-system users with /Users/* homes.
while read -r uname uid; do
    [ -n "$uname" ] || continue
    if [ "$uid" = "0" ]; then continue; fi
    validate_uid "$uid" || continue
    [ "$uid" -ge 500 ] || continue
    uhome=$(read_user_home_dir "$uname")
    cleanup_one_user "$uname" "$uid" "$uhome" 0
done <<< "$LOCAL_USERS"

# 2. All active non-zero GUI UIDs independently of /Users/* (M3).
while IFS= read -r uid; do
    [ -n "$uid" ] || continue
    aqrc=0
    query_loaded "gui/${uid}/${AGENT_LABEL}" || aqrc=$?
    if [ "$aqrc" -eq 2 ]; then
        echo "error: indeterminate gui/${uid} state during active-user cleanup" >&2
        exit 1
    fi
    if [ "$aqrc" -eq 112 ]; then
        continue
    fi
    uname=$(id -un "$uid")
    uhome=$(read_user_home_dir "$uname")
    cleanup_one_user "$uname" "$uid" "$uhome" 1
done <<< "$CAND_UIDS_CLEAN"

# Step 6: Final service convergence check + final status report before removing UNINST_HELPER.
FINAL_OK=0
for pass in 1 2; do
    straggler=0
    CAND_UIDS=$(collect_candidate_uids) || { echo "error: user enumeration failed on pass ${pass}" >&2; exit 1; }
    while IFS= read -r uid; do
        [ -n "$uid" ] || continue
        qrc=0
        query_loaded "gui/${uid}/${AGENT_LABEL}" || qrc=$?
        if [ "$qrc" -eq 2 ]; then
            echo "error: indeterminate agent state in final verification for gui/${uid}" >&2
            exit 1
        fi
        if [ "$qrc" -eq 0 ]; then
            straggler=1
            bootout_and_confirm_absent "gui/${uid}/${AGENT_LABEL}"
        fi
    done <<< "$CAND_UIDS"
    dqrc=0
    query_loaded "system/${DAEMON_LABEL}" || dqrc=$?
    if [ "$dqrc" -ne 113 ]; then
        if [ "$dqrc" -eq 0 ]; then
            straggler=1
            bootout_and_confirm_absent "system/${DAEMON_LABEL}"
        else
            echo "error: indeterminate daemon state in final verification (rc=$dqrc)" >&2
            exit 1
        fi
    fi
    if [ "$straggler" -eq 0 ]; then
        FINAL_OK=1
        break
    fi
done
[ "$FINAL_OK" -eq 1 ] || { echo "error: services failed final uninstall convergence check" >&2; exit 1; }

FINAL_STATUS_RC=0
"$UNINST_HELPER" --status || FINAL_STATUS_RC=$?
echo "final_status_rc=${FINAL_STATUS_RC}"

# R5-M10: Remove & confirm private UNINST_STAGE/UNINST_HELPER deletion BEFORE announcing clean uninstall!
if ! remove_uninst_stage_checked; then
    echo "error: uninstall completed but failed to remove temporary helper stage: $UNINST_STAGE" >&2
    exit 1
fi
UNINST_CLEANUP_DONE=1
echo "uninstalled dynamic-island userland components cleanly (reboot if current boot was OFF)"
LOCKED_UNINSTALL
ROOT_UNINSTALL
REMOTE_UNINSTALL
    exit 0
fi

# =============================================================================
# Install / Upgrade Mode
# =============================================================================
if [ "$SKIP_BUILD" -eq 0 ]; then
    "$HERE/build.sh"
fi

[ -x "$CLI_SRC" ] || { echo "error: missing $CLI_SRC" >&2; exit 1; }
[ -x "$DAEMON_SRC" ] || { echo "error: missing $DAEMON_SRC" >&2; exit 1; }
[ -d "$APP_SRC" ] || { echo "error: missing $APP_SRC" >&2; exit 1; }
plutil -lint "$DPLIST_SRC" >/dev/null
plutil -lint "$APLIST_SRC" >/dev/null
codesign --verify --strict "$CLI_SRC"
codesign --verify --strict "$DAEMON_SRC"
codesign --verify --deep --strict "$APP_SRC"

CLI_SHA=$(shasum -a 256 "$CLI_SRC" | awk '{print $1}')
DAEMON_SHA=$(shasum -a 256 "$DAEMON_SRC" | awk '{print $1}')
DPLIST_SHA=$(shasum -a 256 "$DPLIST_SRC" | awk '{print $1}')
APLIST_SHA=$(shasum -a 256 "$APLIST_SRC" | awk '{print $1}')

LOCAL_STAGE=$(umask 077 && mktemp -d /tmp/sheng-di-pkg.XXXXXX)
APP_TAR="${LOCAL_STAGE}/DynamicIsland.app.tar"
REMOTE_STAGE=""
is_valid_remote_install_stage() {
    [[ "$1" =~ ^/private/tmp/sheng-di-install\.[A-Za-z0-9]{6,}$ ]]
}
cleanup_local_and_remote() {
    set +e
    rm -rf -- "$LOCAL_STAGE"
    if [ -n "$REMOTE_STAGE" ] && is_valid_remote_install_stage "$REMOTE_STAGE"; then
        ssh "${SSH_ARGS[@]}" -- "$HOST" rm -rf -- "$REMOTE_STAGE" >/dev/null 2>&1 || true
    fi
}
trap cleanup_local_and_remote EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

COPYFILE_DISABLE=1 tar -C "$BUILD_DIR" -cf "$APP_TAR" "Dynamic Island.app"
APP_TAR_SHA=$(shasum -a 256 "$APP_TAR" | awk '{print $1}')

# R5-B3: Capture SSH output into untrusted temp var, check SSH exit status + regex BEFORE assigning REMOTE_STAGE!
RAW_REMOTE_STAGE=""
SSH_MKTEMP_RC=0
RAW_REMOTE_STAGE=$(ssh "${SSH_ARGS[@]}" -- "$HOST" 'umask 077 && mktemp -d /private/tmp/sheng-di-install.XXXXXX') || SSH_MKTEMP_RC=$?
if [ "$SSH_MKTEMP_RC" -ne 0 ] || ! is_valid_remote_install_stage "$RAW_REMOTE_STAGE"; then
    echo "error: unexpected remote stage path (rc=${SSH_MKTEMP_RC}): ${RAW_REMOTE_STAGE}" >&2
    exit 1
fi
REMOTE_STAGE="$RAW_REMOTE_STAGE"

scp "${SSH_ARGS[@]}" -- \
    "$CLI_SRC" \
    "$DAEMON_SRC" \
    "$DPLIST_SRC" \
    "$APLIST_SRC" \
    "$APP_TAR" \
    "${HOST}:${REMOTE_STAGE}/"

APP_TAR_BASE=$(basename "$APP_TAR")

ssh "${SSH_ARGS[@]}" -- "$HOST" bash -s -- \
    "$REMOTE_STAGE" "$CLI_SHA" "$DAEMON_SHA" "$DPLIST_SHA" "$APLIST_SHA" "$APP_TAR_BASE" "$APP_TAR_SHA" <<'REMOTE_INSTALL'
set -euo pipefail
USER_STAGE="$1"
CLI_SHA="$2"
DAEMON_SHA="$3"
DPLIST_SHA="$4"
APLIST_SHA="$5"
APP_TAR_BASE="$6"
APP_TAR_SHA="$7"

if [[ ! "$USER_STAGE" =~ ^/private/tmp/sheng-di-install\.[A-Za-z0-9]{6,}$ ]]; then
    echo "error: invalid user stage path: $USER_STAGE" >&2
    exit 1
fi

sudo bash -s -- "$USER_STAGE" "$CLI_SHA" "$DAEMON_SHA" "$DPLIST_SHA" "$APLIST_SHA" "$APP_TAR_BASE" "$APP_TAR_SHA" <<'ROOT_INSTALL'
set -euo pipefail
USER_STAGE="$1"
CLI_SHA="$2"
DAEMON_SHA="$3"
DPLIST_SHA="$4"
APLIST_SHA="$5"
APP_TAR_BASE="$6"
APP_TAR_SHA="$7"
DEPLOY_LOCK="/private/var/db/.sheng-dynamic-island-deploy.lock"

check_safe_dir() {
    local d="$1"
    [ ! -L "$d" ] && [ -d "$d" ] || { echo "error: unsafe directory: $d" >&2; return 1; }
    local owner="" group="" mode=""
    owner=$(stat -f%u "$d") || { echo "error: stat uid failed on $d" >&2; return 1; }
    group=$(stat -f%g "$d") || { echo "error: stat gid failed on $d" >&2; return 1; }
    mode=$(stat -f%Lp "$d") || { echo "error: stat mode failed on $d" >&2; return 1; }
    [[ "$owner" =~ ^[0-9]+$ ]] && [[ "$group" =~ ^[0-9]+$ ]] && [[ "$mode" =~ ^[0-7]+$ ]] || {
        echo "error: invalid stat output on $d ($owner:$group $mode)" >&2
        return 1
    }
    [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: dir not root:wheel: $d ($owner:$group)" >&2; return 1; }
    [ "$((0$mode & 022))" -eq 0 ] || { echo "error: dir group/world writable: $d (mode=$mode)" >&2; return 1; }
}

check_deploy_lock_pre() {
    local f="$1"
    [ ! -L "$f" ] || { echo "error: deploy lock is symlink: $f" >&2; return 1; }
    if [ -e "$f" ]; then
        [ -f "$f" ] || { echo "error: deploy lock not regular file: $f" >&2; return 1; }
        local owner="" group="" mode=""
        owner=$(stat -f%u "$f") || { echo "error: stat uid failed on $f" >&2; return 1; }
        group=$(stat -f%g "$f") || { echo "error: stat gid failed on $f" >&2; return 1; }
        mode=$(stat -f%Lp "$f") || { echo "error: stat mode failed on $f" >&2; return 1; }
        [[ "$owner" =~ ^[0-9]+$ ]] && [[ "$group" =~ ^[0-9]+$ ]] && [[ "$mode" =~ ^[0-7]+$ ]] || {
            echo "error: invalid stat output on $f ($owner:$group $mode)" >&2
            return 1
        }
        [ "$owner" = "0" ] && [ "$group" = "0" ] && [ "$mode" = "600" ] || {
            echo "error: deploy lock must be 0:0 0600: $f ($owner:$group $mode)" >&2
            return 1
        }
    fi
}

check_safe_dir /private
check_safe_dir /private/var
check_safe_dir /private/var/db
check_deploy_lock_pre "$DEPLOY_LOCK"

# Outer umask 077 guarantees newly created lockf file is strictly 0600.
umask 077
exec /usr/bin/lockf -k -t 30 "$DEPLOY_LOCK" /bin/bash -s -- \
    "$DEPLOY_LOCK" "$USER_STAGE" "$CLI_SHA" "$DAEMON_SHA" "$DPLIST_SHA" "$APLIST_SHA" "$APP_TAR_BASE" "$APP_TAR_SHA" <<'LOCKED_INSTALL'
set -euo pipefail
DEPLOY_LOCK="$1"
USER_STAGE="$2"
CLI_SHA="$3"
DAEMON_SHA="$4"
DPLIST_SHA="$5"
APLIST_SHA="$6"
APP_TAR_BASE="$7"
APP_TAR_SHA="$8"

# First action inside locked child: verify 0:0 0600 lock, then IMMEDIATELY reset umask 022.
[ ! -L "$DEPLOY_LOCK" ] && [ -f "$DEPLOY_LOCK" ] || { echo "error: invalid deploy lock" >&2; exit 1; }
LOCK_STAT=$(stat -f '%u:%g:%Lp' "$DEPLOY_LOCK")
[ "$LOCK_STAT" = "0:0:600" ] || { echo "error: deploy lock must be 0:0 0600 (got $LOCK_STAT)" >&2; exit 1; }
umask 022

# Constants
DAEMON_LABEL="org.unixnu.dynamic-islandd"
AGENT_LABEL="org.unixnu.dynamic-island-menubar"
LAUNCHCTL_BIN="/bin/launchctl"
UNIXNU_DIR="/private/var/db/unixnu"
DATA_DIR="${UNIXNU_DIR}/dynamic-island"
SOCK_DIR="${DATA_DIR}/sock"
RUNTIME_LOCK="${DATA_DIR}/lock"
MAINT_FILE="${DATA_DIR}/.maintenance"
NGPU_DIR="/private/var/ngpu"
BIN_DIR="${NGPU_DIR}/bin"
DPLIST_DIR="/Library/LaunchDaemons"
APLIST_DIR="/Library/LaunchAgents"
APPS_DIR="/Applications"
APP_NAME="Dynamic Island.app"
CLI_DST="${BIN_DIR}/sheng-dynamic-island"
DAEMON_DST="${BIN_DIR}/sheng-dynamic-islandd"
DPLIST_DST="${DPLIST_DIR}/${DAEMON_LABEL}.plist"
APLIST_DST="${APLIST_DIR}/${AGENT_LABEL}.plist"
APP_DST="${APPS_DIR}/${APP_NAME}"
MENUBAR_EXEC_DST="${APP_DST}/Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar"

# Step 0: Explicitly initialize ALL rollback/baseline state BEFORE installing trap or mutating anything.
BASELINE_CAPTURED=0
COMMITTED=0
CLEANUP_DONE=0
APP_STAGE_REMOVED=0
APP_STAGE_REMOVE_FAILED=0
restore_ok=1
DATA_HIERARCHY_TRUSTED=0
HAD_PREEXISTING_MAINT=0
MAINTENANCE_OWNED_BY_US=0
OPS_HELPER_DIR=""
OPS_HELPER=""
OPS_HELPER_VERIFIED=0
HAD_APP=0
APP_STATE="untouched"
HAD_CLI=0
HAD_DAEMON=0
HAD_DPLIST=0
HAD_APLIST=0
MUTATED_CLI=0
MUTATED_DAEMON=0
MUTATED_DPLIST=0
MUTATED_APLIST=0
DAEMON_QUIESCE_STATE=0
NEW_DAEMON_BOOT_STATE=0
WAS_DAEMON_LOADED=0
TRACKED_UIDS=()

ORIG_CLI_SHA=""
ORIG_DAEMON_SHA=""
ORIG_DPLIST_SHA=""
ORIG_APLIST_SHA=""
APPS_DIR_DEV=""
APPS_DIR_INO=""
ORIG_APP_DEV=""
ORIG_APP_INO=""
NEW_APP_DEV=""
NEW_APP_INO=""

ROOT_BIN_STAGE=""
ROOT_PLIST_STAGE=""
APP_STAGE_DIR=""
BK=""
GUI_RELEASED=0

validate_uid() {
    local u="$1"
    [[ "$u" =~ ^[1-9][0-9]{0,9}$ ]] || return 1
    if [ "${#u}" -eq 10 ] && [[ "$u" > "2147483647" ]]; then return 1; fi
    return 0
}

track_uid() {
    local u="$1" existing
    validate_uid "$u" || return 1
    for existing in "${TRACKED_UIDS[@]+"${TRACKED_UIDS[@]}"}"; do
        [ "$existing" = "$u" ] && return 0
    done
    TRACKED_UIDS+=("$u")
}

uid_set() {
    local prefix="$1" u="$2" val="$3"
    track_uid "$u"
    eval "${prefix}_${u}='${val}'"
}

uid_get() {
    local prefix="$1" u="$2" var="${1}_${2}"
    validate_uid "$u" || { echo "0"; return 0; }
    eval "printf '%s' \"\${${var}:-0}\""
}

check_safe_dir() {
    local d="$1"
    [ ! -L "$d" ] && [ -d "$d" ] || { echo "error: unsafe directory: $d" >&2; return 1; }
    local owner="" group="" mode=""
    owner=$(stat -f%u "$d") || { echo "error: stat uid failed on $d" >&2; return 1; }
    group=$(stat -f%g "$d") || { echo "error: stat gid failed on $d" >&2; return 1; }
    mode=$(stat -f%Lp "$d") || { echo "error: stat mode failed on $d" >&2; return 1; }
    [[ "$owner" =~ ^[0-9]+$ ]] && [[ "$group" =~ ^[0-9]+$ ]] && [[ "$mode" =~ ^[0-7]+$ ]] || {
        echo "error: invalid stat output on $d ($owner:$group $mode)" >&2
        return 1
    }
    [ "$owner" = "0" ] && [ "$group" = "0" ] || { echo "error: dir not root:wheel: $d ($owner:$group)" >&2; return 1; }
    [ "$((0$mode & 022))" -eq 0 ] || { echo "error: dir group/world writable: $d (mode=$mode)" >&2; return 1; }
}

# B1 + R3-M2: Dedicated macOS /Applications validation matching system template (0:80 0775 or 0:0 0755, no world-write).
check_safe_applications_dir() {
    local d="$1"
    [ ! -L "$d" ] && [ -d "$d" ] || { echo "error: unsafe Applications directory: $d" >&2; return 1; }
    local owner="" group="" mode=""
    owner=$(stat -f%u "$d") || { echo "error: stat uid failed on $d" >&2; return 1; }
    group=$(stat -f%g "$d") || { echo "error: stat gid failed on $d" >&2; return 1; }
    mode=$(stat -f%Lp "$d") || { echo "error: stat mode failed on $d" >&2; return 1; }
    [[ "$owner" =~ ^[0-9]+$ ]] && [[ "$group" =~ ^[0-9]+$ ]] && [[ "$mode" =~ ^[0-7]+$ ]] || {
        echo "error: invalid stat output on $d ($owner:$group $mode)" >&2
        return 1
    }
    [ "$owner" = "0" ] && { [ "$group" = "80" ] || [ "$group" = "0" ]; } || {
        echo "error: Applications dir must be root:admin or root:wheel: $d ($owner:$group)" >&2
        return 1
    }
    [ "$((0$mode & 0002))" -eq 0 ] || { echo "error: Applications dir world writable: $d (mode=$mode)" >&2; return 1; }
}

verify_exact_stat() {
    local path="$1" expected="$2" got=""
    [ ! -L "$path" ] || { echo "error: unexpected symlink: $path" >&2; return 1; }
    got=$(stat -f '%u:%g:%Lp' "$path") || { echo "error: stat failed on $path" >&2; return 1; }
    [ "$got" = "$expected" ] || { echo "error: stat mismatch on $path: got $got want $expected" >&2; return 1; }
}

check_helper_capabilities() {
    local bin="$1" caps="" rc=0
    [ -n "$bin" ] && [ ! -L "$bin" ] && [ -f "$bin" ] && [ -x "$bin" ] || return 1
    caps=$("$bin" --internal-capabilities 2>/dev/null) || rc=$?
    [ "$rc" -eq 0 ] && [ "$caps" = "sheng-di-internal-v4" ]
}

# Audit the complete tree in the native helper, bound to the staged identity in both slots.
verify_bundle_tree_perms() {
    "$OPS_HELPER" --internal-verify-bundle-perms "$1" "$APP_NAME" \
        --expect-dev-ino "$NEW_APP_DEV" "$NEW_APP_INO"
}

# B4: Explicit tri-state slot inspector: prints "present:<dev>:<ino>", "absent", or "indeterminate:<reason>".
inspect_app_slot() {
    local p="$1" out="" rc=0
    if [ -z "$p" ]; then
        printf 'indeterminate:empty_path'
        return 0
    fi
    if [ -L "$p" ]; then
        printf 'indeterminate:symlink'
        return 0
    fi
    out=$(stat -f '%HT:%d:%i' "$p" 2>&1) || rc=$?
    if [ "$rc" -ne 0 ]; then
        if [[ "$out" == *"No such file or directory"* ]] && [ ! -e "$p" ] && [ ! -L "$p" ]; then
            printf 'absent'
        else
            printf 'indeterminate:stat_err'
        fi
        return 0
    fi
    local ftype rest dev ino
    ftype="${out%%:*}"
    rest="${out#*:}"
    dev="${rest%%:*}"
    ino="${rest#*:}"
    if [ "$ftype" != "Directory" ]; then
        printf 'indeterminate:non_dir'
        return 0
    fi
    if [[ ! "$dev" =~ ^-?[0-9]+$ ]] || [[ ! "$ino" =~ ^[1-9][0-9]*$ ]]; then
        printf 'indeterminate:bad_id'
        return 0
    fi
    printf 'present:%s:%s' "$dev" "$ino"
}

# M6 + R3-M3 + R3-M9: Require capability-verified helper (zero SECONDS/unbounded fallback); clamped sleeps; final deadline check.
monotonic_now_ms() {
    local h=""
    h=$(helper_bin_for_ops) || { echo "error: verified ops helper unavailable for monotonic clock" >&2; return 1; }
    "$h" --internal-monotonic-ms
}

sleep_ms_clamped() {
    local ms="$1"
    if [ "$ms" -le 0 ]; then return 0; fi
    if [ "$ms" -ge 1000 ]; then
        sleep 1
    else
        sleep "$(printf '0.%03d' "$ms")"
    fi
}

run_launchctl_bounded() {
    local timeout_ms="$1"; shift
    if [ "$timeout_ms" -le 0 ]; then
        echo "launchctl timed out"
        return 124
    fi
    local h=""
    h=$(helper_bin_for_ops) || { echo "error: verified ops helper unavailable for bounded launchctl" >&2; return 126; }
    "$h" --internal-run-bounded "$timeout_ms" "$LAUNCHCTL_BIN" "$@"
}

query_loaded() {
    local target="$1" timeout_ms="${2:-2000}" out rc=0
    out=$(run_launchctl_bounded "$timeout_ms" print "$target" 2>&1) || rc=$?
    if [ "$rc" -eq 0 ]; then return 0; fi
    if [ "$rc" -eq 113 ] && [[ "$out" == *"Could not find service"* ]]; then return 113; fi
    if [[ "$target" == gui/* ]] && [ "$rc" -eq 112 ] && [[ "$out" == *"Could not find domain for"* ]]; then
        return 112
    fi
    echo "error: indeterminate launchctl print for $target (rc=$rc): $out" >&2
    return 2
}

bootout_and_confirm_absent() {
    local target="$1" qrc=0 brc=0 bout=""
    local is_gui=0
    [[ "$target" == gui/* ]] && is_gui=1

    local start_ms deadline_ms now_ms rem_ms step_ms
    start_ms=$(monotonic_now_ms) || return 1
    deadline_ms=$((start_ms + 3000))

    now_ms=$(monotonic_now_ms) || return 1
    rem_ms=$((deadline_ms - now_ms))
    if [ "$rem_ms" -le 0 ]; then
        echo "error: $target bootout budget expired before initial query" >&2
        return 1
    fi
    query_loaded "$target" "$rem_ms" || qrc=$?
    if [ "$qrc" -eq 113 ] || { [ "$is_gui" -eq 1 ] && [ "$qrc" -eq 112 ]; }; then
        now_ms=$(monotonic_now_ms) || return 1
        [ "$now_ms" -le "$deadline_ms" ] && return 0
        echo "error: $target absence confirmation exceeded 3s budget" >&2
        return 1
    fi
    if [ "$qrc" -ne 0 ]; then return 1; fi

    now_ms=$(monotonic_now_ms) || return 1
    rem_ms=$((deadline_ms - now_ms))
    if [ "$rem_ms" -le 0 ]; then
        echo "error: $target bootout budget expired before bootout" >&2
        return 1
    fi
    bout=$(run_launchctl_bounded "$rem_ms" bootout "$target" 2>&1) || brc=$?
    if [ "$brc" -ne 0 ]; then
        if ! { [ "$brc" -eq 113 ] && [[ "$bout" == *"Could not find service"* ]]; } &&
           ! { [ "$is_gui" -eq 1 ] && [ "$brc" -eq 112 ] && [[ "$bout" == *"Could not find domain for"* ]]; }; then
            echo "error: launchctl bootout $target failed (rc=$brc): $bout" >&2
            return 1
        fi
    fi

    while true; do
        now_ms=$(monotonic_now_ms) || return 1
        rem_ms=$((deadline_ms - now_ms))
        if [ "$rem_ms" -le 0 ]; then
            break
        fi
        qrc=0
        query_loaded "$target" "$rem_ms" || qrc=$?
        if [ "$qrc" -eq 113 ] || { [ "$is_gui" -eq 1 ] && [ "$qrc" -eq 112 ]; }; then
            now_ms=$(monotonic_now_ms) || return 1
            [ "$now_ms" -le "$deadline_ms" ] && return 0
            break
        fi
        if [ "$qrc" -eq 2 ]; then return 1; fi
        now_ms=$(monotonic_now_ms) || return 1
        rem_ms=$((deadline_ms - now_ms))
        if [ "$rem_ms" -le 0 ]; then
            break
        fi
        step_ms=100
        if [ "$rem_ms" -lt "$step_ms" ]; then
            step_ms="$rem_ms"
        fi
        sleep_ms_clamped "$step_ms"
    done
    echo "error: $target did not confirm absent within 3s after bootout" >&2
    return 1
}

# R2 M3 + R3-M5: Strict plutil -expect string + sentinel newline preservation + canonical absolute path validation.
read_user_home_dir() {
    local uname="$1" plist_out="" rc=0 raw="" home=""
    plist_out=$(dscl -plist . -read "/Users/${uname}" NFSHomeDirectory 2>&1) || rc=$?
    if [ "$rc" -ne 0 ]; then
        echo "error: dscl -plist failed reading NFSHomeDirectory for ${uname} (rc=$rc): $plist_out" >&2
        return 1
    fi
    raw=$(printf '%s\n' "$plist_out" | /usr/bin/plutil -extract 'dsAttrTypeStandard:NFSHomeDirectory.0' raw -expect string - 2>/dev/null && printf 'X') || rc=$?
    if [ "$rc" -ne 0 ] || [ -z "$raw" ] || [ "${raw%X}" = "$raw" ]; then
        echo "error: failed to extract string NFSHomeDirectory from dscl plist for ${uname}" >&2
        return 1
    fi
    home="${raw%X}"
    if [ "${home%$'\n'}" != "$home" ]; then
        home="${home%$'\n'}"
    fi
    if [ -z "$home" ] || [[ "$home" == *$'\n'* ]] || [[ "$home" == *$'\r'* ]]; then
        echo "error: invalid newline/CR in NFSHomeDirectory for ${uname}" >&2
        return 1
    fi
    case "$home" in
        /*) ;;
        *)
            echo "error: non-absolute NFSHomeDirectory for ${uname}: ${home}" >&2
            return 1
            ;;
    esac
    if [ "$home" = "/" ] || [ "${home%/}" != "$home" ]; then
        echo "error: invalid trailing slash in NFSHomeDirectory for ${uname}: ${home}" >&2
        return 1
    fi
    case "$home" in
        *//*|*/.|*/..|*/./*|*/../*)
            echo "error: non-canonical NFSHomeDirectory for ${uname}: ${home}" >&2
            return 1
            ;;
    esac
    printf '%s' "$home"
}

# R2 M2: Explicitly check every enumeration command and pipeline under Bash 3.2 (never swallow failures).
collect_candidate_uids() {
    local uids=()
    local cuid=""
    cuid=$(stat -f%u /dev/console) || { echo "error: stat /dev/console failed" >&2; return 1; }
    if [ "$cuid" != "0" ]; then
        validate_uid "$cuid" || { echo "error: invalid console UID: $cuid" >&2; return 1; }
        uids+=("$cuid")
    fi

    local who_out="" who_users="" u uid_val seen existing
    who_out=$(who) || { echo "error: who enumeration failed" >&2; return 1; }
    if [ -n "$who_out" ]; then
        who_users=$(printf '%s\n' "$who_out" | awk '{print $1}' | sort -u) || {
            echo "error: who output parse failed" >&2; return 1;
        }
        while IFS= read -r u; do
            [ -n "$u" ] || continue
            uid_val=$(id -u "$u") || { echo "error: id -u failed for ${u}" >&2; return 1; }
            if [ "$uid_val" = "0" ]; then continue; fi
            validate_uid "$uid_val" || { echo "error: invalid login UID from who: $uid_val" >&2; return 1; }
            seen=0
            for existing in "${uids[@]+"${uids[@]}"}"; do
                [ "$existing" = "$uid_val" ] && seen=1 && break
            done
            [ "$seen" -eq 0 ] && uids+=("$uid_val")
        done <<< "$who_users"
    fi

    local dscl_out="" uname duid
    dscl_out=$(dscl . -list /Users UniqueID) || { echo "error: dscl user list failed" >&2; return 1; }
    while read -r uname duid; do
        [ -n "$uname" ] || continue
        if [ "$duid" = "0" ]; then continue; fi
        validate_uid "$duid" || continue
        [ "$duid" -ge 500 ] || continue
        seen=0
        for existing in "${uids[@]+"${uids[@]}"}"; do
            [ "$existing" = "$duid" ] && seen=1 && break
        done
        [ "$seen" -eq 0 ] && uids+=("$duid")
    done <<< "$dscl_out"

    for u in "${uids[@]+"${uids[@]}"}"; do
        printf '%s\n' "$u"
    done
}

collect_active_gui_uids() {
    local cand uid qrc
    cand=$(collect_candidate_uids) || return 2
    while IFS= read -r uid; do
        [ -n "$uid" ] || continue
        qrc=0
        query_loaded "gui/${uid}/${AGENT_LABEL}" || qrc=$?
        if [ "$qrc" -eq 2 ]; then
            return 2
        fi
        if [ "$qrc" -eq 0 ] || [ "$qrc" -eq 113 ]; then
            printf '%s\n' "$uid"
        fi
    done <<< "$cand"
}

# R2 B4 + R3-M2: Validate existing .maintenance in place without overwriting; create only when absent!
write_maintenance_sentinel() {
    if [ "$DATA_HIERARCHY_TRUSTED" -ne 1 ]; then
        return 1
    fi
    check_safe_dir "$UNIXNU_DIR" || return 1
    check_safe_dir "$DATA_DIR" || return 1
    if [ -L "$MAINT_FILE" ]; then
        echo "error: maintenance sentinel is a symlink: $MAINT_FILE" >&2
        return 1
    fi
    if [ -e "$MAINT_FILE" ]; then
        [ -f "$MAINT_FILE" ] || { echo "error: maintenance sentinel is not a regular file: $MAINT_FILE" >&2; return 1; }
        verify_exact_stat "$MAINT_FILE" "0:0:644" || return 1
        return 0
    fi
    install -o root -g wheel -m 0644 /dev/null "$MAINT_FILE" || return 1
    verify_exact_stat "$MAINT_FILE" "0:0:644" || return 1
    if [ "$HAD_PREEXISTING_MAINT" -eq 0 ]; then
        MAINTENANCE_OWNED_BY_US=1
    fi
    return 0
}

remove_maintenance_sentinel() {
    local force_clear="${1:-0}"
    if [ "$DATA_HIERARCHY_TRUSTED" -ne 1 ]; then
        return 1
    fi
    if [ "$force_clear" != "1" ] && [ "$MAINTENANCE_OWNED_BY_US" -ne 1 ]; then
        return 0
    fi
    check_safe_dir "$UNIXNU_DIR" || return 1
    check_safe_dir "$DATA_DIR" || return 1
    [ ! -L "$MAINT_FILE" ] || return 1
    rm -f -- "$MAINT_FILE" || return 1
    [ ! -e "$MAINT_FILE" ] && [ ! -L "$MAINT_FILE" ]
}

# R2 B5 + R3-M3 + R3-B4: ONLY select a capability-verified ops helper (sheng-di-internal-v4),
# validating managed binary directories before any installed-CLI fallback!
helper_bin_for_ops() {
    if [ "$OPS_HELPER_VERIFIED" -eq 1 ] && [ -n "$OPS_HELPER" ] && [ -x "$OPS_HELPER" ]; then
        printf '%s' "$OPS_HELPER"
        return 0
    fi
    if check_safe_dir "$NGPU_DIR" >/dev/null 2>&1 && check_safe_dir "$BIN_DIR" >/dev/null 2>&1 && \
       [ ! -L "$CLI_DST" ] && [ -f "$CLI_DST" ] && [ -x "$CLI_DST" ]; then
        if verify_exact_stat "$CLI_DST" "0:0:755" >/dev/null 2>&1 && \
           codesign --verify --strict "$CLI_DST" >/dev/null 2>&1 && \
           check_helper_capabilities "$CLI_DST"; then
            printf '%s' "$CLI_DST"
            return 0
        fi
    fi
    return 1
}

# M4: Typed CFPreferences reader matching Swift CFBoolean semantics (distinguishes exec error vs sync_failed).
read_user_menubar_pref() {
    local helper="$1" uid="$2" ugid="$3" uname="$4" uhome="$5" out="" rc=0
    out=$(/bin/launchctl asuser "$uid" env -i \
        HOME="$uhome" USER="$uname" LOGNAME="$uname" PATH="/usr/bin:/bin" \
        "$helper" --internal-read-menubar-pref --as-uid "$uid" "$ugid" 2>&1) || rc=$?
    if [ "$rc" -ne 0 ]; then
        echo "error: typed CFPreferences helper failed for uid=${uid} (rc=$rc): $out" >&2
        return 1
    fi
    case "$out" in
        true|false|sync_failed) printf '%s' "$out"; return 0 ;;
        *)
            echo "error: unexpected typed pref helper output for uid=${uid}: $out" >&2
            return 1
            ;;
    esac
}

reactivate_menubar_agents() {
    local cand uid qrc krc kout uname ugid uhome pref helper
    cand=$(collect_candidate_uids) || { echo "error: user enumeration failed during reactivation" >&2; return 1; }
    while IFS= read -r uid; do
        [ -n "$uid" ] || continue
        qrc=0
        query_loaded "gui/${uid}/${AGENT_LABEL}" || qrc=$?
        if [ "$qrc" -eq 2 ]; then
            echo "error: indeterminate agent state during reactivation for gui/${uid}" >&2
            return 1
        fi
        if [ "$qrc" -ne 0 ]; then
            continue
        fi

        helper=$(helper_bin_for_ops) || { echo "error: helper binary missing for reactivation" >&2; return 1; }

        krc=0
        kout=$(/bin/launchctl kickstart -k "gui/${uid}/${AGENT_LABEL}" 2>&1) || krc=$?
        if [ "$krc" -ne 0 ]; then
            if [ "$krc" -eq 112 ] && [[ "$kout" == *"Could not find domain for"* ]]; then
                continue
            fi
            echo "error: launchctl kickstart -k gui/${uid}/${AGENT_LABEL} failed (rc=$krc): $kout" >&2
            return 1
        fi

        # M3: Do NOT silently skip when username/home lookup fails for a loaded GUI session!
        uname=$(id -un "$uid") || { echo "error: id -un failed for uid=${uid}" >&2; return 1; }
        ugid=$(id -g "$uname") || { echo "error: id -g failed for ${uname}" >&2; return 1; }
        uhome=$(read_user_home_dir "$uname") || return 1
        [ ! -L "$uhome" ] && [ -d "$uhome" ] || { echo "error: invalid home dir for uid=${uid}: $uhome" >&2; return 1; }

        pref=$(read_user_menubar_pref "$helper" "$uid" "$ugid" "$uname" "$uhome") || return 1
        if [ "$pref" = "true" ]; then
            if ! "$helper" --internal-check-menubar-ready expect-ready "$uhome" "$MENUBAR_EXEC_DST" 3000; then
                krc=0
                kout=$(/bin/launchctl kickstart -k "gui/${uid}/${AGENT_LABEL}" 2>&1) || krc=$?
                if [ "$krc" -eq 112 ] && [[ "$kout" == *"Could not find domain for"* ]]; then
                    continue
                fi
                if [ "$krc" -ne 0 ] || ! "$helper" --internal-check-menubar-ready expect-ready "$uhome" "$MENUBAR_EXEC_DST" 3000; then
                    echo "error: menubar agent failed readiness verification for uid=${uid}" >&2
                    return 1
                fi
            fi
        else
            if ! "$helper" --internal-check-menubar-ready expect-absent "$uhome" "$MENUBAR_EXEC_DST" 3000; then
                echo "error: disabled/sync-failed menubar agent left active lock or ready file for uid=${uid}" >&2
                return 1
            fi
        fi
    done <<< "$cand"
    return 0
}

restore_one_file() {
    local had="$1" dst="$2" bk_name="$3" orig_sha="$4" expected_stat="$5" stage_dir="$6"
    if [ "$had" -eq 1 ]; then
        if [ -n "$BK" ] && [ -f "${BK}/${bk_name}" ] && [ -n "$stage_dir" ] && [ -d "$stage_dir" ]; then
            cp -p "${BK}/${bk_name}" "${stage_dir}/restore-${bk_name}" && \
            chown 0:0 "${stage_dir}/restore-${bk_name}" && \
            chmod "0${expected_stat##*:}" "${stage_dir}/restore-${bk_name}" && \
            mv -f "${stage_dir}/restore-${bk_name}" "$dst" || return 1
            local got_sha
            got_sha=$(shasum -a 256 "$dst" | awk '{print $1}')
            [ "$got_sha" = "$orig_sha" ] || return 1
            verify_exact_stat "$dst" "$expected_stat" || return 1
        else
            return 1
        fi
    else
        rm -f -- "$dst" || return 1
        [ ! -e "$dst" ] && [ ! -L "$dst" ] || return 1
    fi
    return 0
}

remove_dir_checked() {
    local d="$1"
    [ -n "$d" ] || return 0
    rm -rf -- "$d" || return 1
    [ ! -e "$d" ] && [ ! -L "$d" ]
}

remove_empty_dir_checked() {
    local d="$1"
    [ -n "$d" ] || return 0
    rmdir -- "$d" || return 1
    [ ! -e "$d" ] && [ ! -L "$d" ]
}

remove_staged_bundle() {
    local helper="$1" dev="$2" ino="$3"
    [ -n "$helper" ] && [ -n "$dev" ] && [ -n "$ino" ] || return 1
    "$helper" --internal-verify-bundle-id "$APP_STAGE_DIR" "$APP_NAME" \
        --expect-dev-ino "$dev" "$ino" >/dev/null || return 1
    "$helper" --internal-remove-staged-bundle "$APP_STAGE_DIR" "$APP_NAME" "$dev" "$ino"
}

remove_app_stage_committed() {
    if [ "$HAD_APP" -eq 1 ]; then
        remove_staged_bundle "$1" "$ORIG_APP_DEV" "$ORIG_APP_INO" || return 1
    fi
    remove_empty_dir_checked "$APP_STAGE_DIR"
}

# R5-M1: In rollback cleanup, NEVER blindly rm -rf APP_STAGE_DIR when unexpected siblings may exist!
# Remove only our verified staged bundle (or private tar archive), then rmdir APP_STAGE_DIR so any
# unexpected sibling survives intact and causes rollback cleanup to preserve recovery artifacts!
cleanup_rollback_app_stage() {
    local rhelper="$1"
    [ -n "$APP_STAGE_DIR" ] || return 0
    if [ ! -e "$APP_STAGE_DIR" ] && [ ! -L "$APP_STAGE_DIR" ]; then
        return 0
    fi
    [ ! -L "$APP_STAGE_DIR" ] && [ -d "$APP_STAGE_DIR" ] || return 1
    verify_exact_stat "$APP_STAGE_DIR" "0:0:700" || return 1
    if [ -f "${APP_STAGE_DIR}/.app-bundle.tar" ] && [ ! -L "${APP_STAGE_DIR}/.app-bundle.tar" ]; then
        rm -f -- "${APP_STAGE_DIR}/.app-bundle.tar" || return 1
    fi
    local stg_slot=""
    stg_slot=$(inspect_app_slot "${APP_STAGE_DIR}/${APP_NAME}")
    if [ "$stg_slot" != "absent" ]; then
        if [ "$stg_slot" != "present:${NEW_APP_DEV}:${NEW_APP_INO}" ] ||
           ! remove_staged_bundle "$rhelper" "$NEW_APP_DEV" "$NEW_APP_INO"; then
            echo "error: refusing to delete unverified bundle in $APP_STAGE_DIR ($stg_slot); preserving stage dir" >&2
            return 1
        fi
    fi
    rmdir -- "$APP_STAGE_DIR" 2>/dev/null || {
        echo "error: unexpected leftover contents in $APP_STAGE_DIR; preserving stage dir and recovery artifacts" >&2
        return 1
    }
    [ ! -e "$APP_STAGE_DIR" ] && [ ! -L "$APP_STAGE_DIR" ]
}

# R4-M1 + R5-M1: Delegate stage verification to native descriptor-relative --internal-verify-stage-dir!
# Eliminates shell find/read truncation hazards and enforces full bundle trust on displaced upgrades.
verify_app_stage_contents() {
    local vhelper="$1"
    if [ -z "$APP_STAGE_DIR" ] || [ -z "$vhelper" ]; then
        echo "error: missing app stage directory or verified helper for stage verification" >&2
        return 1
    fi
    if [ "$HAD_APP" -eq 0 ]; then
        "$vhelper" --internal-verify-stage-dir "$APP_STAGE_DIR" empty
    else
        "$vhelper" --internal-verify-stage-dir "$APP_STAGE_DIR" displaced "$APP_NAME" "$ORIG_APP_DEV" "$ORIG_APP_INO"
    fi
}

# Even a failed sentinel creation must not short-circuit verified GUI drainage.
recover_released_gui() {
    local helper="$1" dev="$2" ino="$3" slot="" rest="" failed=0
    if ! write_maintenance_sentinel || [ -L "$MAINT_FILE" ] || [ ! -f "$MAINT_FILE" ] ||
       ! verify_exact_stat "$MAINT_FILE" "0:0:644"; then
        echo "CRITICAL: maintenance sentinel restoration failed at $MAINT_FILE" >&2
        failed=1
    fi
    slot=$(inspect_app_slot "$APP_DST")
    if [ "$slot" = "absent" ] && [ -z "$ino" ]; then
        return "$failed"
    fi
    # Before baseline capture the current slot must supply an identity to verify.
    if [ "$BASELINE_CAPTURED" -eq 0 ] && [ -z "$ino" ] && [[ "$slot" == present:* ]]; then
        rest="${slot#present:}"
        dev="${rest%%:*}"
        ino="${rest#*:}"
    fi
    if [ -z "$helper" ] || [ -z "$ino" ] || [ "$slot" != "present:${dev}:${ino}" ] ||
       ! "$helper" --internal-verify-bundle-id "$APPS_DIR" "$APP_NAME" \
           --expect-dev-ino "$dev" "$ino" >/dev/null ||
       ! "$helper" --internal-quiesce-procs "$APPS_DIR" "$APP_NAME" \
           --expect-dev-ino "$dev" "$ino"; then
        echo "CRITICAL: failed to verify and quiesce managed GUI at $APP_DST ($slot)" >&2
        failed=1
    fi
    return "$failed"
}

# Rollback Stages A0 -> B -> C -> D (Spec §4.5 + R2 B1/B4/B5 + R3-B1/B3/M10 + R4-M1/M4 + R5-M1 explicit trust & verification)
rollback() {
    local rc=$?
    trap - EXIT HUP INT TERM
    set +e
    if [ "$COMMITTED" -eq 1 ]; then
        if [ "$CLEANUP_DONE" -eq 1 ]; then
            exit "$rc"
        fi
        local clean_ok=1
        # R3-B1 + R4-M1 + R5-M1: Verify stage dir via native helper unless already removed;
        # use rmdir for expected-empty stage; remove BK ONLY AFTER APP_STAGE_DIR removal succeeds!
        if [ "$APP_STAGE_REMOVE_FAILED" -eq 1 ]; then
            clean_ok=0
        elif [ "$APP_STAGE_REMOVED" -eq 0 ]; then
            local vhelper=""
            vhelper=$(helper_bin_for_ops 2>/dev/null || true)
            if ! verify_app_stage_contents "$vhelper"; then
                echo "error: stage dir $APP_STAGE_DIR failed verification during EXIT cleanup; preserving recovery artifacts" >&2
                clean_ok=0
            fi
        fi
        remove_dir_checked "$ROOT_BIN_STAGE" || clean_ok=0
        remove_dir_checked "$ROOT_PLIST_STAGE" || clean_ok=0
        if [ "$clean_ok" -eq 1 ]; then
            if [ "$APP_STAGE_REMOVED" -eq 0 ]; then
                if remove_app_stage_committed "$vhelper"; then
                    APP_STAGE_REMOVED=1
                else
                    clean_ok=0
                fi
            fi
            if [ "$APP_STAGE_REMOVED" -eq 1 ]; then
                remove_dir_checked "$BK" || clean_ok=0
            fi
        fi
        if [ "$clean_ok" -eq 1 ]; then
            remove_dir_checked "$OPS_HELPER_DIR" || clean_ok=0
        fi
        if [ "$clean_ok" -ne 1 ]; then
            if [ "$GUI_RELEASED" -eq 1 ]; then
                local recovery_helper=""
                recovery_helper=$(helper_bin_for_ops) || recovery_helper=""
                recover_released_gui "$recovery_helper" "$NEW_APP_DEV" "$NEW_APP_INO" || clean_ok=0
            fi
            remove_dir_checked "$OPS_HELPER_DIR" || clean_ok=0
            echo "error: post-commit cleanup incomplete" >&2
            exit 1
        fi
        exit "$rc"
    fi

    echo "error: install failed (rc=$rc); executing rollback (TRUSTED=$DATA_HIERARCHY_TRUSTED BASELINE_CAPTURED=$BASELINE_CAPTURED APP_STATE=$APP_STATE MUTATED_APLIST=$MUTATED_APLIST)" >&2

    # R2 B4: If failure occurred BEFORE the Data hierarchy passed validation, perform ZERO mutations on Data/services!
    if [ "$DATA_HIERARCHY_TRUSTED" -ne 1 ]; then
        [ -n "$ROOT_BIN_STAGE" ] && rm -rf -- "$ROOT_BIN_STAGE"
        [ -n "$ROOT_PLIST_STAGE" ] && rm -rf -- "$ROOT_PLIST_STAGE"
        [ -n "$APP_STAGE_DIR" ] && remove_empty_dir_checked "$APP_STAGE_DIR"
        [ -n "$BK" ] && rm -rf -- "$BK"
        [ -n "$OPS_HELPER_DIR" ] && rm -rf -- "$OPS_HELPER_DIR"
        exit "$rc"
    fi

    restore_ok=1

    # Stage A0: Re-establish .maintenance -> MUTATED_APLIST-gated agent cleanup -> daemon cleanup -> quiesce verified bundle.
    local qhelper=""
    qhelper=$(helper_bin_for_ops 2>/dev/null || true)
    if [ "$GUI_RELEASED" -eq 1 ]; then
        recover_released_gui "$qhelper" "$NEW_APP_DEV" "$NEW_APP_INO" || restore_ok=0
        GUI_RELEASED=0
    elif ! write_maintenance_sentinel; then
        echo "CRITICAL: maintenance sentinel restoration failed at $MAINT_FILE" >&2
        restore_ok=0
    fi

    if [ "$MUTATED_APLIST" -eq 1 ]; then
        rm -f -- "$APLIST_DST" || restore_ok=0
        local converged=0 pass found_loaded cand uid qrc
        for pass in 1 2 3; do
            found_loaded=0
            cand=$(collect_candidate_uids) || { restore_ok=0; break; }
            while IFS= read -r uid; do
                [ -n "$uid" ] || continue
                qrc=0
                query_loaded "gui/${uid}/${AGENT_LABEL}" || qrc=$?
                if [ "$qrc" -eq 2 ]; then
                    restore_ok=0
                    found_loaded=1
                    continue
                fi
                if [ "$qrc" -eq 0 ]; then
                    found_loaded=1
                    bootout_and_confirm_absent "gui/${uid}/${AGENT_LABEL}" || restore_ok=0
                fi
            done <<< "$cand"
            if [ "$found_loaded" -eq 0 ]; then
                converged=1
                break
            fi
        done
        [ "$converged" -eq 1 ] || restore_ok=0
    else
        local u nb
        for u in "${TRACKED_UIDS[@]+"${TRACKED_UIDS[@]}"}"; do
            nb=$(uid_get NEW_AGENT_BOOT_STATE "$u")
            if [ "$nb" = "1" ] || [ "$nb" = "2" ]; then
                bootout_and_confirm_absent "gui/${u}/${AGENT_LABEL}" || restore_ok=0
            fi
        done
    fi

    if [ "$NEW_DAEMON_BOOT_STATE" -eq 1 ] || [ "$NEW_DAEMON_BOOT_STATE" -eq 2 ]; then
        bootout_and_confirm_absent "system/${DAEMON_LABEL}" || restore_ok=0
    fi

    # R3-B3: Bind rollback quiescence strictly to verified expected (dev, ino) & bundle identity!
    if [ "$APP_STATE" != "untouched" ]; then
        if [ -z "$qhelper" ]; then
            restore_ok=0
        elif [ "$APP_STATE" = "swapped" ]; then
            "$qhelper" --internal-quiesce-procs "$APPS_DIR" "$APP_NAME" \
                --expect-dev-ino "$NEW_APP_DEV" "$NEW_APP_INO" || restore_ok=0
        else
            local a0_dst_slot=""
            a0_dst_slot=$(inspect_app_slot "$APP_DST")
            if [ "$a0_dst_slot" = "present:${NEW_APP_DEV}:${NEW_APP_INO}" ]; then
                "$qhelper" --internal-quiesce-procs "$APPS_DIR" "$APP_NAME" \
                    --expect-dev-ino "$NEW_APP_DEV" "$NEW_APP_INO" || restore_ok=0
            elif [ "$HAD_APP" -eq 1 ] && [ "$a0_dst_slot" = "present:${ORIG_APP_DEV}:${ORIG_APP_INO}" ]; then
                "$qhelper" --internal-quiesce-procs "$APPS_DIR" "$APP_NAME" \
                    --expect-dev-ino "$ORIG_APP_DEV" "$ORIG_APP_INO" || restore_ok=0
            elif [ "$a0_dst_slot" != "absent" ]; then
                echo "error: Stage A0 refusing to quiesce unrecognized bundle at $APP_DST ($a0_dst_slot)" >&2
                restore_ok=0
            fi
        fi
    fi

    # Stage B (B4): Explicit present:<dev>:<ino> / absent / indeterminate reconciliation; NEVER substitute 0 inode!
    local stage_app=""
    if [ -n "$APP_STAGE_DIR" ]; then
        stage_app="${APP_STAGE_DIR}/${APP_NAME}"
    fi

    if [ "$APP_STATE" = "uncertain" ] || [ "$APP_STATE" = "post_swap_verify_failed" ]; then
        local dst_slot stg_slot
        dst_slot=$(inspect_app_slot "$APP_DST")
        stg_slot=$(inspect_app_slot "$stage_app")
        local new_slot="present:${NEW_APP_DEV}:${NEW_APP_INO}"
        local orig_slot="present:${ORIG_APP_DEV}:${ORIG_APP_INO}"

        if [ "$HAD_APP" -eq 0 ]; then
            if [ "$dst_slot" = "absent" ] && [ "$stg_slot" = "$new_slot" ]; then
                APP_STATE="untouched"
            elif [ "$dst_slot" = "$new_slot" ] && [ "$stg_slot" = "absent" ]; then
                APP_STATE="swapped"
            else
                echo "error: Stage B dual-slot reconciliation failed (HAD_APP=0 dst=$dst_slot stage=$stg_slot new=$new_slot)" >&2
                restore_ok=0
            fi
        else
            if [ "$dst_slot" = "$orig_slot" ] && [ "$stg_slot" = "$new_slot" ]; then
                APP_STATE="untouched"
            elif [ "$dst_slot" = "$new_slot" ] && [ "$stg_slot" = "$orig_slot" ]; then
                APP_STATE="swapped"
            else
                echo "error: Stage B dual-slot reconciliation failed (HAD_APP=1 dst=$dst_slot stage=$stg_slot orig=$orig_slot new=$new_slot)" >&2
                restore_ok=0
            fi
        fi
    fi

    if [ "$restore_ok" -eq 1 ] && [ "$APP_STATE" = "swapped" ]; then
        local dst_slot stg_slot
        dst_slot=$(inspect_app_slot "$APP_DST")
        stg_slot=$(inspect_app_slot "$stage_app")
        local new_slot="present:${NEW_APP_DEV}:${NEW_APP_INO}"
        local orig_slot="present:${ORIG_APP_DEV}:${ORIG_APP_INO}"

        if [ -z "$qhelper" ] || [ -z "$APP_STAGE_DIR" ]; then
            restore_ok=0
        elif [ "$HAD_APP" -eq 0 ]; then
            local stg_dir_slot
            stg_dir_slot=$(inspect_app_slot "$APP_STAGE_DIR")
            if [ "$dst_slot" = "$new_slot" ] && [ "$stg_slot" = "absent" ] && [[ "$stg_dir_slot" == present:* ]]; then
                local stg_rest="${stg_dir_slot#present:}"
                local stg_dir_dev="${stg_rest%%:*}"
                local stg_dir_ino="${stg_rest#*:}"
                "$qhelper" --internal-atomic-swap excl \
                    "$APPS_DIR" "$APP_NAME" "$APP_STAGE_DIR" "$APP_NAME" \
                    "$stg_dir_dev" "$stg_dir_ino" "$NEW_APP_DEV" "$NEW_APP_INO" || restore_ok=0
            else
                echo "error: Stage B reverse excl pre-check failed (dst=$dst_slot stg=$stg_slot stg_dir=$stg_dir_slot)" >&2
                restore_ok=0
            fi
        else
            if [ "$dst_slot" = "$new_slot" ] && [ "$stg_slot" = "$orig_slot" ]; then
                "$qhelper" --internal-atomic-swap swap \
                    "$APP_STAGE_DIR" "$APP_NAME" "$APPS_DIR" "$APP_NAME" \
                    "$APPS_DIR_DEV" "$APPS_DIR_INO" \
                    "$ORIG_APP_DEV" "$ORIG_APP_INO" "$NEW_APP_DEV" "$NEW_APP_INO" || restore_ok=0
            else
                echo "error: Stage B reverse swap pre-check failed (dst=$dst_slot stg=$stg_slot)" >&2
                restore_ok=0
            fi
        fi
    fi

    # Stage C: Restore mutated CLI, daemon, and plists while .maintenance remains active.
    if [ "$MUTATED_CLI" -eq 1 ]; then
        restore_one_file "$HAD_CLI" "$CLI_DST" "sheng-dynamic-island" "$ORIG_CLI_SHA" "0:0:755" "$ROOT_BIN_STAGE" || restore_ok=0
    fi
    if [ "$MUTATED_DAEMON" -eq 1 ]; then
        restore_one_file "$HAD_DAEMON" "$DAEMON_DST" "sheng-dynamic-islandd" "$ORIG_DAEMON_SHA" "0:0:755" "$ROOT_BIN_STAGE" || restore_ok=0
    fi
    if [ "$MUTATED_DPLIST" -eq 1 ]; then
        restore_one_file "$HAD_DPLIST" "$DPLIST_DST" "${DAEMON_LABEL}.plist" "$ORIG_DPLIST_SHA" "0:0:644" "$ROOT_PLIST_STAGE" || restore_ok=0
    fi
    if [ "$MUTATED_APLIST" -eq 1 ]; then
        restore_one_file "$HAD_APLIST" "$APLIST_DST" "${AGENT_LABEL}.plist" "$ORIG_APLIST_SHA" "0:0:644" "$ROOT_PLIST_STAGE" || restore_ok=0
    fi

    # Stage D: Restore prior services under .maintenance (single restoration pass), then remove .maintenance & reactivate.
    if [ "$restore_ok" -eq 1 ]; then
        if [ "$BASELINE_CAPTURED" -eq 1 ]; then
            if [ "$WAS_DAEMON_LOADED" -eq 1 ] && {
                [ "$DAEMON_QUIESCE_STATE" -eq 1 ] || [ "$DAEMON_QUIESCE_STATE" -eq 2 ] ||
                [ "$NEW_DAEMON_BOOT_STATE" -eq 1 ] || [ "$NEW_DAEMON_BOOT_STATE" -eq 2 ];
            }; then
                local dqrc=0
                query_loaded "system/${DAEMON_LABEL}" || dqrc=$?
                if [ "$dqrc" -eq 113 ]; then
                    /bin/launchctl bootstrap system "$DPLIST_DST" || restore_ok=0
                    dqrc=0
                    query_loaded "system/${DAEMON_LABEL}" || dqrc=$?
                    [ "$dqrc" -eq 0 ] || restore_ok=0
                elif [ "$dqrc" -ne 0 ]; then
                    restore_ok=0
                fi
            fi

            if [ "$HAD_APLIST" -eq 0 ]; then
                local cand uid aqrc
                cand=$(collect_candidate_uids) || restore_ok=0
                if [ "$restore_ok" -eq 1 ]; then
                    while IFS= read -r uid; do
                        [ -n "$uid" ] || continue
                        aqrc=0
                        query_loaded "gui/${uid}/${AGENT_LABEL}" || aqrc=$?
                        if [ "$aqrc" -ne 113 ] && [ "$aqrc" -ne 112 ]; then
                            restore_ok=0
                        fi
                    done <<< "$cand"
                fi
            else
                local union_uids=() cand uid existing seen
                cand=$(collect_candidate_uids) || restore_ok=0
                if [ "$restore_ok" -eq 1 ]; then
                    while IFS= read -r uid; do
                        [ -n "$uid" ] || continue
                        union_uids+=("$uid")
                    done <<< "$cand"
                    for uid in "${TRACKED_UIDS[@]+"${TRACKED_UIDS[@]}"}"; do
                        seen=0
                        for existing in "${union_uids[@]+"${union_uids[@]}"}"; do
                            [ "$existing" = "$uid" ] && seen=1 && break
                        done
                        [ "$seen" -eq 0 ] && union_uids+=("$uid")
                    done

                    for uid in "${union_uids[@]+"${union_uids[@]}"}"; do
                        local in_base was_l qst aqrc=0
                        in_base=$(uid_get BASELINE_ENUM_UID "$uid")
                        was_l=$(uid_get WAS_AGENT_LOADED "$uid")
                        qst=$(uid_get AGENT_QUIESCE_STATE "$uid")
                        query_loaded "gui/${uid}/${AGENT_LABEL}" || aqrc=$?
                        if [ "$aqrc" -eq 112 ]; then
                            continue
                        fi
                        if [ "$aqrc" -eq 2 ]; then
                            restore_ok=0
                            continue
                        fi

                        if [ "$in_base" = "1" ]; then
                            if [ "$was_l" = "1" ]; then
                                if [ "$qst" = "1" ] || [ "$qst" = "2" ] || [ "$MUTATED_APLIST" -eq 1 ]; then
                                    if [ "$aqrc" -eq 113 ]; then
                                        /bin/launchctl bootstrap "gui/${uid}" "$APLIST_DST" || restore_ok=0
                                        aqrc=0
                                        query_loaded "gui/${uid}/${AGENT_LABEL}" || aqrc=$?
                                        [ "$aqrc" -eq 0 ] || restore_ok=0
                                    fi
                                fi
                            else
                                if [ "$aqrc" -eq 0 ]; then
                                    bootout_and_confirm_absent "gui/${uid}/${AGENT_LABEL}" || restore_ok=0
                                fi
                            fi
                        else
                            if [ "$aqrc" -eq 113 ]; then
                                /bin/launchctl bootstrap "gui/${uid}" "$APLIST_DST" || restore_ok=0
                                aqrc=0
                                query_loaded "gui/${uid}/${AGENT_LABEL}" || aqrc=$?
                                [ "$aqrc" -eq 0 ] || restore_ok=0
                            fi
                        fi
                    done
                fi
            fi
        fi
    fi

    # Stage D.2: finish all stage checks under maintenance before any agent is released.
    if [ "$restore_ok" -eq 1 ]; then
        if ! cleanup_rollback_app_stage "$qhelper" ||
           ! remove_dir_checked "$ROOT_BIN_STAGE" || ! remove_dir_checked "$ROOT_PLIST_STAGE"; then
            echo "error: rollback stage cleanup failed before GUI release" >&2
            restore_ok=0
        elif [ "$HAD_PREEXISTING_MAINT" -eq 1 ]; then
            echo "note: preserving pre-existing maintenance sentinel after rollback" >&2
        elif ! remove_maintenance_sentinel 0 || ! reactivate_menubar_agents; then
            echo "error: reactivation failed after rollback" >&2
            restore_ok=0
        fi
        if [ "$restore_ok" -eq 1 ]; then
            remove_dir_checked "$BK" || restore_ok=0
        fi
        if [ "$restore_ok" -eq 1 ] && ! remove_dir_checked "$OPS_HELPER_DIR"; then
            echo "error: failed to clean rollback helper directory" >&2
            qhelper=$(helper_bin_for_ops) || qhelper=""
            restore_ok=0
        fi
        if [ "$restore_ok" -eq 0 ]; then
            recover_released_gui "$qhelper" "$ORIG_APP_DEV" "$ORIG_APP_INO" || restore_ok=0
        fi
    fi

    if [ "$restore_ok" -eq 0 ]; then
        echo "CRITICAL: rollback incomplete; inspect the maintenance and recovery paths below" >&2
        echo "  maintenance_sentinel=${MAINT_FILE}" >&2
        echo "  backup_dir=${BK}" >&2
        echo "  app_stage_dir=${APP_STAGE_DIR}" >&2
        [ -n "$ROOT_BIN_STAGE" ] && rm -rf -- "$ROOT_BIN_STAGE"
        [ -n "$ROOT_PLIST_STAGE" ] && rm -rf -- "$ROOT_PLIST_STAGE"
        [ -n "$OPS_HELPER_DIR" ] && rm -rf -- "$OPS_HELPER_DIR"
        [ "$rc" -ne 0 ] || rc=1
    fi
    exit "$rc"
}
trap rollback EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Step 1 (R3-M3 + R4-m1): Validate protected system dirs (read-only), then establish & capability-verify
# OPS_HELPER inside already-trusted /private/var/db BEFORE creating or chmodding ANY managed directories!
check_safe_dir /private
check_safe_dir /private/var
check_safe_dir /private/var/db
check_safe_dir /Library
check_safe_dir "$DPLIST_DIR"
check_safe_dir "$APLIST_DIR"
check_safe_applications_dir "$APPS_DIR"

# R3-M3 + R2 B5 + R4-m1: Stage & verify incoming OPS_HELPER FIRST (before touching managed dirs, .maintenance, or services!).
OPS_HELPER_DIR=$(mktemp -d /private/var/db/.sheng-di-ops.XXXXXX)
chown 0:0 "$OPS_HELPER_DIR"; chmod 0700 "$OPS_HELPER_DIR"
verify_exact_stat "$OPS_HELPER_DIR" "0:0:700"
OPS_HELPER="${OPS_HELPER_DIR}/sheng-dynamic-island"
install -o root -g wheel -m 0600 "${USER_STAGE}/sheng-dynamic-island" "$OPS_HELPER"
[ "$(shasum -a 256 "$OPS_HELPER" | awk '{print $1}')" = "$CLI_SHA" ] || { echo "error: CLI sha mismatch" >&2; exit 1; }
codesign --verify --strict "$OPS_HELPER"
chmod 0700 "$OPS_HELPER"
verify_exact_stat "$OPS_HELPER" "0:0:700"
check_helper_capabilities "$OPS_HELPER" || {
    echo "error: incoming CLI lacks required internal capability interface (sheng-di-internal-v4)" >&2
    exit 1
}
OPS_HELPER_VERIFIED=1

if [ -e "$UNIXNU_DIR" ] || [ -L "$UNIXNU_DIR" ]; then
    check_safe_dir "$UNIXNU_DIR"
    UX_MODE=$(stat -f%Lp "$UNIXNU_DIR")
    if [ "$((0$UX_MODE & 0005))" -ne 5 ]; then
        chmod 0755 "$UNIXNU_DIR"
    fi
else
    install -d -o root -g wheel -m 0755 "$UNIXNU_DIR"
fi
verify_exact_stat "$UNIXNU_DIR" "0:0:755"

for d in "$DATA_DIR" "$SOCK_DIR" "$NGPU_DIR" "$BIN_DIR"; do
    if [ -e "$d" ] || [ -L "$d" ]; then
        check_safe_dir "$d"
        chmod 0755 "$d"
    else
        install -d -o root -g wheel -m 0755 "$d"
    fi
    verify_exact_stat "$d" "0:0:755"
done

# R2 B4 + R3-M2: Record & validate whether a recovery .maintenance marker already existed BEFORE marking hierarchy trusted.
if [ -L "$MAINT_FILE" ]; then
    echo "error: maintenance sentinel is a symlink: $MAINT_FILE" >&2
    exit 1
elif [ -e "$MAINT_FILE" ]; then
    [ -f "$MAINT_FILE" ] || { echo "error: maintenance sentinel is not a regular file: $MAINT_FILE" >&2; exit 1; }
    verify_exact_stat "$MAINT_FILE" "0:0:644"
    HAD_PREEXISTING_MAINT=1
fi
DATA_HIERARCHY_TRUSTED=1

# Preserve existing valid dynamic-island/lock inode in place (Spec §4.3.2 Step 1 & §4.5).
if [ -L "$RUNTIME_LOCK" ]; then
    echo "error: runtime lock is a symlink: $RUNTIME_LOCK" >&2
    exit 1
elif [ -e "$RUNTIME_LOCK" ]; then
    [ -f "$RUNTIME_LOCK" ] || { echo "error: runtime lock is not a regular file: $RUNTIME_LOCK" >&2; exit 1; }
    RL_STAT=$(stat -f '%u:%g:%Lp:%l' "$RUNTIME_LOCK")
    [ "$RL_STAT" = "0:0:600:1" ] || { echo "error: existing runtime lock invalid ($RL_STAT != 0:0:600:1)" >&2; exit 1; }
else
    install -o root -g wheel -m 0600 /dev/null "$RUNTIME_LOCK"
    verify_exact_stat "$RUNTIME_LOCK" "0:0:600"
fi

CUID_TEST=$(stat -f%u /dev/console)
if validate_uid "$CUID_TEST"; then
    sudo -u "#${CUID_TEST}" -H env -i PATH="/usr/bin:/bin" test -x "$BIN_DIR" || {
        echo "error: uid=${CUID_TEST} cannot traverse $BIN_DIR" >&2; exit 1;
    }
    sudo -u "#${CUID_TEST}" -H env -i PATH="/usr/bin:/bin" test -x "$DATA_DIR" || {
        echo "error: uid=${CUID_TEST} cannot traverse $DATA_DIR" >&2; exit 1;
    }
fi

# Validate existing sentinel or create fresh .maintenance (kept active until Step 5 bootstraps succeed or rollback completes).
write_maintenance_sentinel

# Stage incoming artifacts into private 0700 root-owned staging directories & verify digests/signatures.
ROOT_BIN_STAGE=$(mktemp -d "${BIN_DIR}/.stage-di.XXXXXX")
chown 0:0 "$ROOT_BIN_STAGE"; chmod 0700 "$ROOT_BIN_STAGE"
verify_exact_stat "$ROOT_BIN_STAGE" "0:0:700"

ROOT_PLIST_STAGE=$(mktemp -d "${APLIST_DIR}/.stage-di.XXXXXX")
chown 0:0 "$ROOT_PLIST_STAGE"; chmod 0700 "$ROOT_PLIST_STAGE"
verify_exact_stat "$ROOT_PLIST_STAGE" "0:0:700"

APP_STAGE_DIR=$(mktemp -d "${APPS_DIR}/.stage-di.XXXXXX")
chown 0:0 "$APP_STAGE_DIR"; chmod 0700 "$APP_STAGE_DIR"
verify_exact_stat "$APP_STAGE_DIR" "0:0:700"

install -o root -g wheel -m 0600 "$OPS_HELPER" "${ROOT_BIN_STAGE}/sheng-dynamic-island"
install -o root -g wheel -m 0600 "${USER_STAGE}/sheng-dynamic-islandd" "${ROOT_BIN_STAGE}/sheng-dynamic-islandd"
install -o root -g wheel -m 0644 "${USER_STAGE}/${DAEMON_LABEL}.plist" "${ROOT_PLIST_STAGE}/${DAEMON_LABEL}.plist"
install -o root -g wheel -m 0644 "${USER_STAGE}/${AGENT_LABEL}.plist" "${ROOT_PLIST_STAGE}/${AGENT_LABEL}.plist"

[ "$(shasum -a 256 "${ROOT_BIN_STAGE}/sheng-dynamic-island" | awk '{print $1}')" = "$CLI_SHA" ] || { echo "error: CLI sha mismatch" >&2; exit 1; }
[ "$(shasum -a 256 "${ROOT_BIN_STAGE}/sheng-dynamic-islandd" | awk '{print $1}')" = "$DAEMON_SHA" ] || { echo "error: daemon sha mismatch" >&2; exit 1; }
[ "$(shasum -a 256 "${ROOT_PLIST_STAGE}/${DAEMON_LABEL}.plist" | awk '{print $1}')" = "$DPLIST_SHA" ] || { echo "error: daemon plist sha mismatch" >&2; exit 1; }
[ "$(shasum -a 256 "${ROOT_PLIST_STAGE}/${AGENT_LABEL}.plist" | awk '{print $1}')" = "$APLIST_SHA" ] || { echo "error: agent plist sha mismatch" >&2; exit 1; }

plutil -lint "${ROOT_PLIST_STAGE}/${DAEMON_LABEL}.plist" >/dev/null
plutil -lint "${ROOT_PLIST_STAGE}/${AGENT_LABEL}.plist" >/dev/null
codesign --verify --strict "${ROOT_BIN_STAGE}/sheng-dynamic-island"
codesign --verify --strict "${ROOT_BIN_STAGE}/sheng-dynamic-islandd"
chmod 0755 "${ROOT_BIN_STAGE}/sheng-dynamic-island" "${ROOT_BIN_STAGE}/sheng-dynamic-islandd"

# R3-M4: Copy application archive into private root-owned staging FIRST, verify SHA-256 of THAT private copy,
# extract THAT SAME private copy, then verify outer + inner CFBundleIdentifiers and bundle layout!
APP_TAR_PRIVATE="${APP_STAGE_DIR}/.app-bundle.tar"
install -o root -g wheel -m 0600 "${USER_STAGE}/${APP_TAR_BASE}" "$APP_TAR_PRIVATE"
[ "$(shasum -a 256 "$APP_TAR_PRIVATE" | awk '{print $1}')" = "$APP_TAR_SHA" ] || { echo "error: app tar sha mismatch" >&2; exit 1; }
tar -C "$APP_STAGE_DIR" -xf "$APP_TAR_PRIVATE"
rm -f -- "$APP_TAR_PRIVATE"

STAGED_APP="${APP_STAGE_DIR}/${APP_NAME}"
[ ! -L "$STAGED_APP" ] && [ -d "$STAGED_APP" ] || { echo "error: staged app missing" >&2; exit 1; }
STAGED_SYMS=""
STAGED_SYMS=$(find "$STAGED_APP" -type l) || { echo "error: symlink scan failed on staged app" >&2; exit 1; }
if [ -n "$STAGED_SYMS" ]; then
    echo "error: symlink found in staged app" >&2
    exit 1
fi
chown -R 0:0 "$STAGED_APP"
find "$STAGED_APP" -type d -exec chmod 0755 {} +
find "$STAGED_APP" -type f -exec chmod 0644 {} +
chmod 0755 "${STAGED_APP}/Contents/MacOS/DynamicIsland"
chmod 0755 "${STAGED_APP}/Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar"

STG_VID_OUT=$("$OPS_HELPER" --internal-verify-bundle-id "$APP_STAGE_DIR" "$APP_NAME" --verify-layout)
NEW_APP_DEV=$(printf '%s\n' "$STG_VID_OUT" | sed -n 's/.*bundle_dev=\([^ ]*\).*/\1/p')
NEW_APP_INO=$(printf '%s\n' "$STG_VID_OUT" | sed -n 's/.*bundle_ino=\([^ ]*\).*/\1/p')
if [[ ! "$NEW_APP_DEV" =~ ^-?[0-9]+$ ]] || [[ ! "$NEW_APP_INO" =~ ^[1-9][0-9]*$ ]]; then
    echo "error: malformed staged bundle identity output: $STG_VID_OUT" >&2
    exit 1
fi

verify_bundle_tree_perms "$APP_STAGE_DIR"
codesign --verify --deep --strict "$STAGED_APP"

# Step 2: Capture complete baseline & backups (binding verified bundle (dev, ino) ONCE before any mutation!),
# set BASELINE_CAPTURED=1, THEN quiesce prior services & GUI.
if [ -L "$APP_DST" ] || { [ -e "$APP_DST" ] && [ ! -d "$APP_DST" ]; }; then
    echo "error: unexpected non-directory at $APP_DST" >&2; exit 1
fi
if [ -d "$APP_DST" ]; then
    # R2 B1: Verify CFBundleIdentifier AND capture authoritative (APPS_DIR_DEV/INO, ORIG_APP_DEV/INO) from the SAME fd!
    VID_OUT=$("$OPS_HELPER" --internal-verify-bundle-id "$APPS_DIR" "$APP_NAME")
    APPS_DIR_DEV=$(printf '%s\n' "$VID_OUT" | sed -n 's/.*parent_dev=\([^ ]*\).*/\1/p')
    APPS_DIR_INO=$(printf '%s\n' "$VID_OUT" | sed -n 's/.*parent_ino=\([^ ]*\).*/\1/p')
    ORIG_APP_DEV=$(printf '%s\n' "$VID_OUT" | sed -n 's/.*bundle_dev=\([^ ]*\).*/\1/p')
    ORIG_APP_INO=$(printf '%s\n' "$VID_OUT" | sed -n 's/.*bundle_ino=\([^ ]*\).*/\1/p')
    if [[ ! "$APPS_DIR_DEV" =~ ^-?[0-9]+$ ]] || [[ ! "$APPS_DIR_INO" =~ ^[1-9][0-9]*$ ]] || \
       [[ ! "$ORIG_APP_DEV" =~ ^-?[0-9]+$ ]] || [[ ! "$ORIG_APP_INO" =~ ^[1-9][0-9]*$ ]]; then
        echo "error: malformed verified bundle identity output: $VID_OUT" >&2
        exit 1
    fi
    HAD_APP=1
else
    APPS_DIR_DEV=$(stat -f '%d' "$APPS_DIR")
    APPS_DIR_INO=$(stat -f '%i' "$APPS_DIR")
fi
for check_f in "$CLI_DST" "$DAEMON_DST" "$DPLIST_DST" "$APLIST_DST"; do
    if [ -L "$check_f" ] || { [ -e "$check_f" ] && [ ! -f "$check_f" ]; }; then
        echo "error: unexpected non-regular file at $check_f" >&2; exit 1
    fi
done
[ -f "$CLI_DST" ] && HAD_CLI=1
[ -f "$DAEMON_DST" ] && HAD_DAEMON=1
[ -f "$DPLIST_DST" ] && HAD_DPLIST=1
[ -f "$APLIST_DST" ] && HAD_APLIST=1

DQRC=0
query_loaded "system/${DAEMON_LABEL}" || DQRC=$?
if [ "$DQRC" -eq 2 ]; then exit 1; fi
[ "$DQRC" -eq 0 ] && WAS_DAEMON_LOADED=1

BASE_CANDS=$(collect_candidate_uids) || { echo "error: baseline user enumeration failed" >&2; exit 1; }
while IFS= read -r uid; do
    [ -n "$uid" ] || continue
    AQRC=0
    query_loaded "gui/${uid}/${AGENT_LABEL}" || AQRC=$?
    if [ "$AQRC" -eq 2 ]; then exit 1; fi
    if [ "$AQRC" -eq 112 ]; then continue; fi
    uid_set BASELINE_ENUM_UID "$uid" 1
    uid_set AGENT_QUIESCE_STATE "$uid" 0
    uid_set NEW_AGENT_BOOT_STATE "$uid" 0
    if [ "$AQRC" -eq 0 ]; then
        uid_set WAS_AGENT_LOADED "$uid" 1
    else
        uid_set WAS_AGENT_LOADED "$uid" 0
    fi
done <<< "$BASE_CANDS"

if [ "$WAS_DAEMON_LOADED" -eq 1 ] && { [ "$HAD_DAEMON" -ne 1 ] || [ "$HAD_DPLIST" -ne 1 ]; }; then
    echo "error: daemon loaded without complete backup files (daemon=$HAD_DAEMON dplist=$HAD_DPLIST)" >&2
    exit 1
fi
for uid in "${TRACKED_UIDS[@]+"${TRACKED_UIDS[@]}"}"; do
    if [ "$(uid_get WAS_AGENT_LOADED "$uid")" = "1" ] && { [ "$HAD_APP" -ne 1 ] || [ "$HAD_APLIST" -ne 1 ]; }; then
        echo "error: agent loaded for uid=${uid} without complete backup files (app=$HAD_APP aplist=$HAD_APLIST)" >&2
        exit 1
    fi
done

if [ "$HAD_CLI" -eq 1 ] || [ "$HAD_DAEMON" -eq 1 ] || [ "$HAD_DPLIST" -eq 1 ] || [ "$HAD_APLIST" -eq 1 ]; then
    BK=$(mktemp -d "${BIN_DIR}/.backup-di-$(date +%Y%m%d-%H%M%S).XXXXXX")
    chown 0:0 "$BK"; chmod 0700 "$BK"
    verify_exact_stat "$BK" "0:0:700"
    if [ "$HAD_CLI" -eq 1 ]; then
        cp -p "$CLI_DST" "${BK}/sheng-dynamic-island"
        ORIG_CLI_SHA=$(shasum -a 256 "${BK}/sheng-dynamic-island" | awk '{print $1}')
    fi
    if [ "$HAD_DAEMON" -eq 1 ]; then
        cp -p "$DAEMON_DST" "${BK}/sheng-dynamic-islandd"
        ORIG_DAEMON_SHA=$(shasum -a 256 "${BK}/sheng-dynamic-islandd" | awk '{print $1}')
    fi
    if [ "$HAD_DPLIST" -eq 1 ]; then
        cp -p "$DPLIST_DST" "${BK}/${DAEMON_LABEL}.plist"
        ORIG_DPLIST_SHA=$(shasum -a 256 "${BK}/${DAEMON_LABEL}.plist" | awk '{print $1}')
    fi
    if [ "$HAD_APLIST" -eq 1 ]; then
        cp -p "$APLIST_DST" "${BK}/${AGENT_LABEL}.plist"
        ORIG_APLIST_SHA=$(shasum -a 256 "${BK}/${AGENT_LABEL}.plist" | awk '{print $1}')
    fi
fi

BASELINE_CAPTURED=1

# Quiesce existing services while old .app is still on disk.
if [ "$WAS_DAEMON_LOADED" -eq 1 ]; then
    DAEMON_QUIESCE_STATE=2
    bootout_and_confirm_absent "system/${DAEMON_LABEL}"
    DAEMON_QUIESCE_STATE=1
fi
for uid in "${TRACKED_UIDS[@]+"${TRACKED_UIDS[@]}"}"; do
    if [ "$(uid_get WAS_AGENT_LOADED "$uid")" = "1" ]; then
        uid_set AGENT_QUIESCE_STATE "$uid" 2
        bootout_and_confirm_absent "gui/${uid}/${AGENT_LABEL}"
        uid_set AGENT_QUIESCE_STATE "$uid" 1
    fi
done
if [ "$HAD_APP" -eq 1 ]; then
    # R3-B3: Bind pre-swap quiescence strictly to Step-2 verified (ORIG_APP_DEV, ORIG_APP_INO) & CFBundleIdentifier!
    "$OPS_HELPER" --internal-quiesce-procs "$APPS_DIR" "$APP_NAME" \
        --expect-dev-ino "$ORIG_APP_DEV" "$ORIG_APP_INO"
fi

# Step 3: Atomic .app placement/swap via tri-state native helper (0 / 10 / 20),
# strictly using the Step-1/Step-2 verified (APPS_DIR_DEV/INO, NEW_APP_DEV/INO, ORIG_APP_DEV/INO) without re-sampling!

APP_STATE="uncertain"
SWAP_RC=0
if [ "$HAD_APP" -eq 1 ]; then
    "$OPS_HELPER" --internal-atomic-swap swap \
        "$APP_STAGE_DIR" "$APP_NAME" "$APPS_DIR" "$APP_NAME" \
        "$APPS_DIR_DEV" "$APPS_DIR_INO" \
        "$NEW_APP_DEV" "$NEW_APP_INO" "$ORIG_APP_DEV" "$ORIG_APP_INO" || SWAP_RC=$?
else
    "$OPS_HELPER" --internal-atomic-swap excl \
        "$APP_STAGE_DIR" "$APP_NAME" "$APPS_DIR" "$APP_NAME" \
        "$APPS_DIR_DEV" "$APPS_DIR_INO" \
        "$NEW_APP_DEV" "$NEW_APP_INO" || SWAP_RC=$?
fi

if [ "$SWAP_RC" -eq 0 ]; then
    APP_STATE="swapped"
elif [ "$SWAP_RC" -eq 10 ]; then
    APP_STATE="untouched"
    echo "error: atomic app swap aborted before mutation (rc=10)" >&2
    exit 1
elif [ "$SWAP_RC" -eq 20 ]; then
    APP_STATE="post_swap_verify_failed"
    echo "error: atomic app swap post-verification failed (rc=20)" >&2
    exit 1
else
    echo "error: atomic app swap exited unexpectedly (rc=$SWAP_RC); APP_STATE remains uncertain" >&2
    exit 1
fi

# Step 4: Atomically move CLI, daemon, and plists (setting MUTATED_* before each mv) + verify all.
MUTATED_CLI=1
mv -f "${ROOT_BIN_STAGE}/sheng-dynamic-island" "$CLI_DST"
MUTATED_DAEMON=1
mv -f "${ROOT_BIN_STAGE}/sheng-dynamic-islandd" "$DAEMON_DST"
MUTATED_DPLIST=1
mv -f "${ROOT_PLIST_STAGE}/${DAEMON_LABEL}.plist" "$DPLIST_DST"
MUTATED_APLIST=1
mv -f "${ROOT_PLIST_STAGE}/${AGENT_LABEL}.plist" "$APLIST_DST"

[ "$(shasum -a 256 "$CLI_DST" | awk '{print $1}')" = "$CLI_SHA" ] || { echo "error: installed CLI sha mismatch" >&2; exit 1; }
[ "$(shasum -a 256 "$DAEMON_DST" | awk '{print $1}')" = "$DAEMON_SHA" ] || { echo "error: installed daemon sha mismatch" >&2; exit 1; }
[ "$(shasum -a 256 "$DPLIST_DST" | awk '{print $1}')" = "$DPLIST_SHA" ] || { echo "error: installed daemon plist sha mismatch" >&2; exit 1; }
[ "$(shasum -a 256 "$APLIST_DST" | awk '{print $1}')" = "$APLIST_SHA" ] || { echo "error: installed agent plist sha mismatch" >&2; exit 1; }

verify_exact_stat "$CLI_DST" "0:0:755"
verify_exact_stat "$DAEMON_DST" "0:0:755"
verify_exact_stat "$DPLIST_DST" "0:0:644"
verify_exact_stat "$APLIST_DST" "0:0:644"
verify_exact_stat "$DEPLOY_LOCK" "0:0:600"
verify_exact_stat "$RUNTIME_LOCK" "0:0:600"
verify_bundle_tree_perms "$APPS_DIR"
codesign --verify --deep --strict "$APP_DST"

# Step 5: Bootstrap services while .maintenance stays active, then remove .maintenance & kickstart -k reactivate.
NEW_DAEMON_BOOT_STATE=2
/bin/launchctl bootstrap system "$DPLIST_DST"
DQRC=0
query_loaded "system/${DAEMON_LABEL}" || DQRC=$?
[ "$DQRC" -eq 0 ] || { echo "error: daemon not loaded after bootstrap (rc=$DQRC)" >&2; exit 1; }
NEW_DAEMON_BOOT_STATE=1

ACTIVE_NOW=$(collect_active_gui_uids) || { echo "error: active GUI user enumeration failed" >&2; exit 1; }
while IFS= read -r uid; do
    [ -n "$uid" ] || continue
    uid_set NEW_AGENT_BOOT_STATE "$uid" 2
    AQRC=0
    query_loaded "gui/${uid}/${AGENT_LABEL}" || AQRC=$?
    if [ "$AQRC" -eq 113 ]; then
        /bin/launchctl bootstrap "gui/${uid}" "$APLIST_DST"
    elif [ "$AQRC" -eq 112 ]; then
        continue
    elif [ "$AQRC" -ne 0 ]; then
        echo "error: indeterminate agent state before bootstrap for gui/${uid}" >&2
        exit 1
    fi
    AQRC=0
    query_loaded "gui/${uid}/${AGENT_LABEL}" || AQRC=$?
    if [ "$AQRC" -eq 112 ]; then
        continue
    fi
    [ "$AQRC" -eq 0 ] || { echo "error: agent not loaded after bootstrap for gui/${uid} (rc=$AQRC)" >&2; exit 1; }
    uid_set NEW_AGENT_BOOT_STATE "$uid" 1
done <<< "$ACTIVE_NOW"

# All bootstraps confirmed -> remove .maintenance and reactivate with kickstart -k + readiness check.
GUI_RELEASED=1
remove_maintenance_sentinel 1
reactivate_menubar_agents

# R3-B1 + R4-M1: Verify complete stage directory contents (strictly empty on fresh install,
# or strictly the single verified displaced bundle on upgrade) BEFORE setting COMMITTED=1!
verify_app_stage_contents "$OPS_HELPER" || {
    echo "error: stage directory verification failed before commit" >&2
    exit 1
}

COMMITTED=1

# R4-M1 + R5-M1: Perform checked post-commit cleanup BEFORE announcing a clean installation!
# Use rmdir for expected-empty stage; remove BK ONLY AFTER APP_STAGE_DIR removal succeeds!
COMMIT_CLEAN_OK=1
remove_dir_checked "$ROOT_BIN_STAGE" || { echo "error: failed to remove $ROOT_BIN_STAGE" >&2; COMMIT_CLEAN_OK=0; }
remove_dir_checked "$ROOT_PLIST_STAGE" || { echo "error: failed to remove $ROOT_PLIST_STAGE" >&2; COMMIT_CLEAN_OK=0; }
if remove_app_stage_committed "$OPS_HELPER"; then
    APP_STAGE_REMOVED=1
    remove_dir_checked "$BK" || { echo "error: failed to remove $BK" >&2; COMMIT_CLEAN_OK=0; }
else
    echo "error: failed to remove $APP_STAGE_DIR; preserving backup $BK" >&2
    APP_STAGE_REMOVE_FAILED=1
    COMMIT_CLEAN_OK=0
fi
if [ "$COMMIT_CLEAN_OK" -eq 1 ]; then
    remove_dir_checked "$OPS_HELPER_DIR" || { echo "error: failed to remove $OPS_HELPER_DIR" >&2; COMMIT_CLEAN_OK=0; }
fi
if [ "$COMMIT_CLEAN_OK" -ne 1 ]; then
    echo "error: installation committed but required post-commit cleanup was incomplete" >&2
    exit 1
fi
CLEANUP_DONE=1

echo "installed dynamic-island userland cleanly: cli_sha=${CLI_SHA} daemon_sha=${DAEMON_SHA}"
FINAL_STATUS_RC=0
"$CLI_DST" --status || FINAL_STATUS_RC=$?
echo "final_status_rc=${FINAL_STATUS_RC}"
LOCKED_INSTALL
ROOT_INSTALL
REMOTE_INSTALL
