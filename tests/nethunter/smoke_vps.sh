#!/usr/bin/env bash
# End-to-end smoke test on the VPS.
#
# Stages this checkout to ~/kaliport/nethunter-proot-distro over the
# key-based `hermes` SSH alias, runs the unit and nethunter suites, fetches
# and verifies the Kali NetHunter rootfs, builds and installs the image as
# container `kali`, verifies a non-interactive login, exercises `reset` and
# `run`, and checks that the container theme files exist. Prints SMOKE_OK
# only when every step succeeds; otherwise reports the failing step.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
REMOTE_HOST="hermes"
REMOTE_DIR="~/kaliport/nethunter-proot-distro"
SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=20)

fail() {
    echo "SMOKE_FAILED: $1" >&2
    exit 1
}

run_step() {
    local step="$1"
    local command="$2"
    echo "==> $step"
    if ! ssh "${SSH_OPTS[@]}" "$REMOTE_HOST" "$command"; then
        fail "$step"
    fi
}

echo "==> stage checkout"
if ! tar -C "$REPO_ROOT" --exclude=.git --exclude=.superpowers -czf - . \
    | ssh "${SSH_OPTS[@]}" "$REMOTE_HOST" \
        "mkdir -p $REMOTE_DIR && find $REMOTE_DIR -mindepth 1 -maxdepth 1 -exec rm -rf {} + && tar -xzf - -C $REMOTE_DIR"; then
    fail "stage checkout"
fi

run_step "pytest unit and nethunter" \
    "cd $REMOTE_DIR && python3 -m pytest tests/unit tests/nethunter -q"
run_step "check aria2c is available" \
    "command -v aria2c"
run_step "fetch Kali NetHunter rootfs" \
    "cd $REMOTE_DIR && python3 -m nethunter.fetch_kali --context images/nethunter/context --arch aarch64"
run_step "remove previous kali container" \
    "cd $REMOTE_DIR && if python3 proot-distro.py list -q | grep -qx kali; then python3 proot-distro.py remove kali; fi"
run_step "build image and install container" \
    "cd $REMOTE_DIR/images/nethunter && python3 ../../proot-distro.py build -f Dockerfile . --tag nethunter:local --install-as kali"
run_step "login check bash exists" \
    "cd $REMOTE_DIR && python3 proot-distro.py login kali -- command -v bash"
run_step "reset kali" \
    "cd $REMOTE_DIR && python3 proot-distro.py reset kali"
run_step "run kali" \
    "cd $REMOTE_DIR && python3 proot-distro.py run kali -- bash -c true"
run_step "check prompt theme file" \
    "cd $REMOTE_DIR && python3 proot-distro.py login kali -- test -f /etc/profile.d/00-nethunter-brand.sh"
run_step "check motd theme file" \
    "cd $REMOTE_DIR && python3 proot-distro.py login kali -- test -f /etc/motd"

echo "SMOKE_OK"
