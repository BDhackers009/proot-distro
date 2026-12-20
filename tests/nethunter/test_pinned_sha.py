# Tests for nethunter.pinned_sha - reading the committed rootfs SHA-256
# pins and checking the updater workflow contract.
#
# No test touches the network or runs the workflow: the updater workflow
# is read as text and checked for the safety properties it must keep.

import json
import re
from pathlib import Path

import pytest

from nethunter import fetch_kali
from nethunter.pinned_sha import read_pinned_sha
from nethunter.sums import ARCH_FILES

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = (
    REPO_ROOT / ".github" / "workflows" / "update-nethunter-sha.yml"
)
PINNED_JSON_PATH = REPO_ROOT / "nethunter" / "pinned-sha.json"
SUMS_URL = "https://kali.download/nethunter-images/current/rootfs/SHA256SUMS"
SAMPLE_SHA = (
    "96aeced81a857a987715a14417af05c2934e3e19052d6151c398a1c215448b60"
)


def _write_json(tmp_path, payload):
    path = tmp_path / "pinned-sha.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def _workflow_text():
    return WORKFLOW_PATH.read_text(encoding="utf-8")


def test_read_pinned_sha_returns_value_for_known_arch(tmp_path):
    path = _write_json(
        tmp_path, {"aarch64": SAMPLE_SHA, "i686": "b" * 64},
    )

    assert read_pinned_sha(path, "aarch64") == SAMPLE_SHA
    assert read_pinned_sha(path, "i686") == "b" * 64


def test_read_pinned_sha_unknown_arch_returns_none(tmp_path):
    path = _write_json(tmp_path, {"aarch64": SAMPLE_SHA})

    assert read_pinned_sha(path, "riscv64") is None


@pytest.mark.parametrize(
    "value",
    [
        "",
        "abc",
        "0" * 63,
        "0" * 65,
        "g" * 64,
        " " + SAMPLE_SHA,
        SAMPLE_SHA + "\n",
        SAMPLE_SHA.upper().replace("96AE", "g" * 4),
        123,
        None,
        [SAMPLE_SHA],
    ],
)
def test_read_pinned_sha_rejects_malformed_values(tmp_path, value):
    path = _write_json(tmp_path, {"aarch64": value})

    assert read_pinned_sha(path, "aarch64") is None


def test_read_pinned_sha_missing_or_invalid_file_returns_none(tmp_path):
    missing = str(tmp_path / "does-not-exist.json")
    assert read_pinned_sha(missing, "aarch64") is None

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert read_pinned_sha(str(broken), "aarch64") is None

    array = tmp_path / "array.json"
    array.write_text(json.dumps([SAMPLE_SHA]), encoding="utf-8")
    assert read_pinned_sha(str(array), "aarch64") is None


def test_committed_pins_cover_every_supported_arch():
    data = json.loads(PINNED_JSON_PATH.read_text(encoding="utf-8"))

    assert set(data) == set(ARCH_FILES)
    for arch in ARCH_FILES:
        value = read_pinned_sha(str(PINNED_JSON_PATH), arch)
        assert value is not None
        assert re.fullmatch(r"[0-9a-f]{64}", value)


def test_workflow_has_daily_schedule_and_https_sums_fetch():
    text = _workflow_text()

    assert "schedule:" in text
    assert re.search(
        r"cron:\s*['\"]?\d+\s+\d+\s+\*\s+\*\s+\*['\"]?", text,
    )
    assert SUMS_URL in text
    assert "curl -fsSL" in text
    assert "nethunter/pinned-sha.json" in text
    assert "http://" not in text
    assert "set -x" not in text
    assert "secrets." not in text


def test_workflow_validates_each_arch_hash_before_writing():
    text = _workflow_text()

    assert "awk" in text
    assert text.count("[0-9a-f]{64}") >= len(ARCH_FILES)
    guard_ends = []
    for filename in ARCH_FILES.values():
        assert filename in text
        match = re.search(
            re.escape(filename) + r".{0,400}\[0-9a-f\]\{64\}",
            text,
            re.DOTALL,
        )
        assert match, filename
        check_end = match.end()
        line_start = text.rfind("\n", 0, check_end) + 1
        closing = re.search(r"\bfi\b", text[check_end:])
        assert closing, filename
        guard = text[line_start:check_end + closing.end()]
        assert re.search(r"\bexit\s+1\b", guard), (
            f"hash check for {filename} must exit 1"
        )
        guard_ends.append(check_end + closing.end())

    write = re.search(r"\bmktemp\b.{0,400}?\bmv\b", text, re.DOTALL)
    assert write, "workflow must write pins via mktemp then mv"
    assert all(end < write.start() for end in guard_ends), (
        "mktemp/mv write block must appear only after all four hash guards"
    )


def test_workflow_checkout_drops_persisted_credentials():
    text = _workflow_text()

    checkout = re.search(
        r"uses:\s*actions/checkout@v7\b.{0,200}?"
        r"persist-credentials:\s*['\"]?false['\"]?\s*$",
        text,
        re.M | re.S,
    )
    assert checkout, (
        "checkout must use @v7 with persist-credentials: false so no "
        "extraheader conflicts with the pull request action"
    )


def test_workflow_opens_pull_request_against_master():
    text = _workflow_text()

    assert "peter-evans/create-pull-request@v7" in text
    assert "@v6" not in text
    assert re.search(r"^\s*base:\s*['\"]?master['\"]?\s*$", text, re.M)


def test_cli_without_pinned_flag_uses_live_sums(monkeypatch):
    calls = []

    def fail_read(path, arch):
        raise AssertionError("pins must not be read without --pinned")

    def fake_fetch(context_dir, arch, **kwargs):
        calls.append((context_dir, arch, kwargs))
        return "context/nethunter-rootfs.tar.xz"

    monkeypatch.setattr(fetch_kali, "read_pinned_sha", fail_read)
    monkeypatch.setattr(fetch_kali, "fetch_rootfs", fake_fetch)

    assert fetch_kali.main(["--arch", "aarch64"]) == 0
    assert calls == [("images/nethunter/context", "aarch64", {})]


def test_cli_pinned_flag_passes_pin_from_json(monkeypatch):
    read_calls = []
    fetch_calls = []

    def fake_read(path, arch):
        read_calls.append((path, arch))
        return SAMPLE_SHA

    def fake_fetch(context_dir, arch, *, pinned_sha=None):
        fetch_calls.append((context_dir, arch, pinned_sha))
        return "context/nethunter-rootfs.tar.xz"

    monkeypatch.setattr(fetch_kali, "read_pinned_sha", fake_read)
    monkeypatch.setattr(fetch_kali, "fetch_rootfs", fake_fetch)

    assert fetch_kali.main(["--arch", "aarch64", "--pinned"]) == 0
    assert read_calls == [("nethunter/pinned-sha.json", "aarch64")]
    assert fetch_calls == [("images/nethunter/context", "aarch64", SAMPLE_SHA)]


def test_cli_pinned_flag_without_pin_falls_back_to_live_sums(monkeypatch):
    fetch_calls = []

    def fake_read(path, arch):
        return None

    def fake_fetch(context_dir, arch, *, pinned_sha=None):
        fetch_calls.append((context_dir, arch, pinned_sha))
        return "context/nethunter-rootfs.tar.xz"

    monkeypatch.setattr(fetch_kali, "read_pinned_sha", fake_read)
    monkeypatch.setattr(fetch_kali, "fetch_rootfs", fake_fetch)

    assert fetch_kali.main(["--arch", "arm", "--pinned"]) == 0
    assert fetch_calls == [("images/nethunter/context", "arm", None)]
