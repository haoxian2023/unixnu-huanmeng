#!/bin/bash
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Build arm64 CLI, privileged daemon, and nested "Dynamic Island.app" bundle.
set -euo pipefail

cd "$(dirname "$0")"

TARGET="arm64-apple-macos13.0"
BUILD_DIR="build"
OUTER_APP="${BUILD_DIR}/Dynamic Island.app"
INNER_APP="${OUTER_APP}/Contents/Helpers/DynamicIslandMenuBar.app"

command -v xcrun >/dev/null || { echo "error: xcrun not found" >&2; exit 1; }
command -v swiftc >/dev/null || { echo "error: swiftc not found" >&2; exit 1; }
command -v codesign >/dev/null || { echo "error: codesign not found" >&2; exit 1; }
command -v plutil >/dev/null || { echo "error: plutil not found" >&2; exit 1; }

# Validate all 4 source plists first.
plutil -lint org.unixnu.dynamic-islandd.plist >/dev/null
plutil -lint org.unixnu.dynamic-island-menubar.plist >/dev/null
plutil -lint gui/Info.plist >/dev/null
plutil -lint gui/MenuBarInfo.plist >/dev/null

# Verify outer Info.plist does NOT set LSMultipleInstancesProhibited (required for multi-user FUS).
if plutil -extract LSMultipleInstancesProhibited raw gui/Info.plist >/dev/null 2>&1; then
    echo "error: gui/Info.plist must NOT set LSMultipleInstancesProhibited" >&2
    exit 1
fi

rm -rf "${BUILD_DIR}"
mkdir -p "${BUILD_DIR}"
mkdir -p "${OUTER_APP}/Contents/MacOS" "${OUTER_APP}/Contents/Resources"
mkdir -p "${INNER_APP}/Contents/MacOS"

echo "[1/5] Generating capsule AppIcon.icns (pure Python stdlib)..."
python3 gui/make-icon.py "${BUILD_DIR}/AppIcon.icns"

echo "[2/5] Compiling arm64 C binaries (CLI + daemon)..."
xcrun clang -std=c11 -Wall -Wextra -Werror -O2 \
    -target "${TARGET}" \
    -framework CoreFoundation -framework IOKit \
    DynamicIslandCore.c sheng-dynamic-island.c \
    -o "${BUILD_DIR}/sheng-dynamic-island"

xcrun clang -std=c11 -Wall -Wextra -Werror -O2 \
    -target "${TARGET}" \
    -framework CoreFoundation -framework IOKit \
    DynamicIslandCore.c sheng-dynamic-islandd.c \
    -o "${BUILD_DIR}/sheng-dynamic-islandd"

echo "[3/5] Compiling arm64 Swift GUI executables (outer + nested menubar helper)..."
swiftc -swift-version 5 -target "${TARGET}" -O -parse-as-library \
    gui/Sources/SharedClient.swift gui/Sources/SettingsAppMain.swift \
    -framework AppKit -framework IOKit -framework Carbon \
    -o "${OUTER_APP}/Contents/MacOS/DynamicIsland"

swiftc -swift-version 5 -target "${TARGET}" -O -parse-as-library \
    gui/Sources/SharedClient.swift gui/Sources/MenuBarAgentMain.swift \
    -framework AppKit -framework IOKit -framework Carbon \
    -o "${INNER_APP}/Contents/MacOS/DynamicIslandMenuBar"

echo "[4/5] Assembling nested bundle and signing inside-out..."
cp gui/Info.plist "${OUTER_APP}/Contents/Info.plist"
cp gui/MenuBarInfo.plist "${INNER_APP}/Contents/Info.plist"
cp "${BUILD_DIR}/AppIcon.icns" "${OUTER_APP}/Contents/Resources/AppIcon.icns"
printf 'APPL????' > "${OUTER_APP}/Contents/PkgInfo"
printf 'APPL????' > "${INNER_APP}/Contents/PkgInfo"

# Normalize permissions before signing (0755 dirs/Mach-O execs, 0644 non-exec files).
find "${OUTER_APP}" -type d -exec chmod 0755 {} +
find "${OUTER_APP}" -type f -exec chmod 0644 {} +
chmod 0755 "${OUTER_APP}/Contents/MacOS/DynamicIsland"
chmod 0755 "${INNER_APP}/Contents/MacOS/DynamicIslandMenuBar"
chmod 0755 "${BUILD_DIR}/sheng-dynamic-island" "${BUILD_DIR}/sheng-dynamic-islandd"

# Sign strictly inside-out (NEVER use deprecated codesign --deep for signing).
codesign --force --sign - "${BUILD_DIR}/sheng-dynamic-island"
codesign --force --sign - "${BUILD_DIR}/sheng-dynamic-islandd"
codesign --force --sign - "${INNER_APP}"
codesign --verify --strict "${INNER_APP}"
codesign --force --sign - "${OUTER_APP}"

# Verify all signatures strictly.
codesign --verify --strict "${BUILD_DIR}/sheng-dynamic-island"
codesign --verify --strict "${BUILD_DIR}/sheng-dynamic-islandd"
codesign --verify --deep --strict --verbose=2 "${OUTER_APP}"

echo "[5/5] Scanning production binaries and Swift sources for zero test hooks/secrets..."
PROD_BINS=(
    "${BUILD_DIR}/sheng-dynamic-island"
    "${BUILD_DIR}/sheng-dynamic-islandd"
    "${OUTER_APP}/Contents/MacOS/DynamicIsland"
    "${INNER_APP}/Contents/MacOS/DynamicIslandMenuBar"
)

# R3-M10: Explicitly capture find/grep exit codes (rc=1 means no match; rc>=2 or failed find aborts build!).
KEY_FOUND=""
KEY_FOUND=$(find "${OUTER_APP}" \( -iname '*.pem' -o -iname '*.key' \)) || {
    echo "error: find key scan failed on ${OUTER_APP}" >&2
    exit 1
}
if [ -n "${KEY_FOUND}" ]; then
    echo "error: key material found inside app bundle" >&2
    exit 1
fi

SYM_FOUND=""
SYM_FOUND=$(find "${OUTER_APP}" -type l) || {
    echo "error: find symlink scan failed on ${OUTER_APP}" >&2
    exit 1
}
if [ -n "${SYM_FOUND}" ]; then
    echo "error: symlink found inside app bundle" >&2
    exit 1
fi

assert_grep_no_match() {
    local label="$1"; shift
    local rc=0
    "$@" >/dev/null || rc=$?
    if [ "${rc}" -eq 0 ]; then
        echo "error: ${label}" >&2
        exit 1
    elif [ "${rc}" -ne 1 ]; then
        echo "error: scan command failed (rc=${rc}) while checking: ${label}" >&2
        exit 1
    fi
}

FORBIDDEN_RE='PRIVATE KEY|BEGIN .* PRIVATE KEY|SHENG_DI_USERLAND_TEST|SHENG_DI_DAEMON_IDLE_MS|sheng_di_set_test_ops|sheng_di_test_ops|TEST_HOOK|SYNTHETIC_TEST|unique_chip_id='
FORBIDDEN_ICASE_RE='co-authored-by:|generated with claude'
SYM_FORBIDDEN_RE='sheng_di_set_test_ops|g_test_ops|test_hook|post_fsync_tmp_hook|post_quarantine_chmod_hook|pre_quarantine_rmdir_hook|quiesce_inject_inspect_err|quiesce_pidpath_hook|quiesce_phase_inspect_err'

for bin in "${PROD_BINS[@]}"; do
    # m5 + R3-M10: Capture full nm output BEFORE matching and reject grep execution errors (rc > 1).
    NM_OUT=$(nm -a "${bin}")
    rc=0
    printf '%s\n' "${NM_OUT}" | grep -E "${SYM_FORBIDDEN_RE}" >/dev/null || rc=$?
    if [ "${rc}" -eq 0 ]; then
        echo "error: test-hook symbol found in production binary ${bin}" >&2
        exit 1
    elif [ "${rc}" -ne 1 ]; then
        echo "error: symbol scan failed (rc=${rc}) on ${bin}" >&2
        exit 1
    fi
    assert_grep_no_match "forbidden marker found in production binary ${bin}" \
        env LC_ALL=C grep -aE "${FORBIDDEN_RE}" "${bin}"
    assert_grep_no_match "forbidden attribution marker found in production binary ${bin}" \
        env LC_ALL=C grep -aEi "${FORBIDDEN_ICASE_RE}" "${bin}"
done

assert_grep_no_match "forbidden marker found in GUI sources or plists" \
    env LC_ALL=C grep -rE "${FORBIDDEN_RE}" gui/Sources "${OUTER_APP}/Contents/Info.plist" "${INNER_APP}/Contents/Info.plist"
assert_grep_no_match "forbidden attribution marker found in GUI sources or plists" \
    env LC_ALL=C grep -rEi "${FORBIDDEN_ICASE_RE}" gui/Sources "${OUTER_APP}/Contents/Info.plist" "${INNER_APP}/Contents/Info.plist"

file "${PROD_BINS[@]}"
echo "[OK] Built and verified dynamic-island userland artifacts in $(pwd)/${BUILD_DIR}"
