# Tests for nethunter.fastdownload - the aria2c adapter that writes to a
# temp file, verifies SHA-256, and atomically replaces the destination.
#
# No test runs a real aria2c or touches the network: subprocess.run is
# replaced with a fake that writes payload bytes to the command's -o target.

import hashlib
import os
import subprocess

import pytest

from nethunter import fastdownload
from proot_distro import message

URL = "https://kali.download/nethunter-images/current/rootfs/example.tar.xz"
PAYLOAD = b"verified nethunter rootfs payload\n"
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()
WRONG_SHA = "0" * 64


def _install_fake_run(monkeypatch, calls, *, payload=PAYLOAD,
                      returncode=0, error=None, sidecar=False):
    """Monkeypatch subprocess.run; write *payload* to the -o target."""
    def fake_run(cmd, **kwargs):
        calls.append({"cmd": list(cmd), "kwargs": dict(kwargs)})
        if error is not None:
            raise error
        out_dir = cmd[cmd.index("-d") + 1]
        out_name = cmd[cmd.index("-o") + 1]
        target = out_name if os.path.isabs(out_name) else os.path.join(
            out_dir, out_name)
        if sidecar:
            # aria2c leaves <target>.aria2 when a run is interrupted.
            with open(target + ".aria2", "wb") as fh:
                fh.write(b"aria2 control data")
        if returncode == 0:
            with open(target, "wb") as fh:
                fh.write(payload)
        return subprocess.CompletedProcess(cmd, returncode)

    monkeypatch.setattr(subprocess, "run", fake_run)


def _dest(tmp_path):
    return str(tmp_path / "rootfs.tar.xz")


def _tmp_files(tmp_path):
    return [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_download_verified_success_writes_dest_and_returns_it(
        monkeypatch, tmp_path):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls)
    dest = _dest(tmp_path)

    result = fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    assert result == dest
    assert (tmp_path / "rootfs.tar.xz").read_bytes() == PAYLOAD
    assert _tmp_files(tmp_path) == []
    assert len(calls) == 1
    cmd = calls[0]["cmd"]
    assert calls[0]["kwargs"]["check"] is False
    assert cmd[0] == "aria2c"
    assert cmd[cmd.index("-d") + 1] == str(tmp_path)
    assert cmd[cmd.index("-o") + 1].endswith(".tmp")
    assert cmd[-1] == URL


def test_download_verified_builds_spec_args(monkeypatch, tmp_path):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls)
    dest = _dest(tmp_path)

    result = fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    assert result == dest
    cmd = calls[0]["cmd"]
    for flag in ("--no-conf", "--console-log-level=warn",
                 "--check-certificate=true", "-x6", "-s6", "-k1M"):
        assert flag in cmd
    assert "--quiet=true" not in cmd
    # The temp file is pre-created by mkstemp, so aria2c must be told to
    # overwrite it instead of auto-renaming the download.
    assert "--allow-overwrite=true" in cmd


def test_download_verified_custom_aria2c_options(monkeypatch, tmp_path):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls)
    dest = _dest(tmp_path)

    result = fastdownload.download_verified(
        URL, dest, PAYLOAD_SHA,
        aria2c="/data/data/com.termux/files/usr/bin/aria2c",
        connections=4, chunk="512K",
    )

    assert result == dest
    cmd = calls[0]["cmd"]
    assert cmd[0] == "/data/data/com.termux/files/usr/bin/aria2c"
    for flag in ("-x4", "-s4", "-k512K"):
        assert flag in cmd
    assert "-x6" not in cmd and "-s6" not in cmd and "-k1M" not in cmd


def test_aria2_checksum_mismatch_removes_temp(monkeypatch, tmp_path):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls, payload=b"tampered bytes")
    dest = _dest(tmp_path)

    with pytest.raises(fastdownload.ChecksumMismatch):
        fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    assert not os.path.exists(dest)
    assert _tmp_files(tmp_path) == []
    assert list(tmp_path.iterdir()) == []


def test_checksum_mismatch_keeps_existing_dest(monkeypatch, tmp_path):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls, payload=b"tampered bytes")
    dest = _dest(tmp_path)
    with open(dest, "wb") as fh:
        fh.write(b"previous good copy")

    with pytest.raises(fastdownload.ChecksumMismatch):
        fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    with open(dest, "rb") as fh:
        assert fh.read() == b"previous good copy"
    assert _tmp_files(tmp_path) == []


def test_aria2_nonzero_removes_temp(monkeypatch, tmp_path):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls, returncode=7)
    dest = _dest(tmp_path)
    events = []

    with message.capture_log_events(
        lambda kind, text, phase, resource: events.append((kind, text))
    ):
        with pytest.raises(fastdownload.Aria2Failure):
            fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    assert not os.path.exists(dest)
    assert _tmp_files(tmp_path) == []
    assert list(tmp_path.iterdir()) == []
    assert any(kind == "retry" for kind, _ in events)


@pytest.mark.parametrize(
    "returncode, payload, expected",
    [
        (0, PAYLOAD, None),
        (7, b"", fastdownload.Aria2Failure),
        (0, b"tampered bytes", fastdownload.ChecksumMismatch),
    ],
    ids=["success", "nonzero-exit", "checksum-mismatch"],
)
def test_download_verified_removes_aria2_sidecar(
        monkeypatch, tmp_path, returncode, payload, expected):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls, payload=payload,
                      returncode=returncode, sidecar=True)
    dest = _dest(tmp_path)

    if expected is None:
        assert fastdownload.download_verified(
            URL, dest, PAYLOAD_SHA) == dest
    else:
        with pytest.raises(expected):
            fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    assert not list(tmp_path.glob("*.aria2"))
    assert _tmp_files(tmp_path) == []
    remaining = sorted(p.name for p in tmp_path.iterdir())
    expected_remaining = [] if expected is not None else ["rootfs.tar.xz"]
    assert remaining == expected_remaining


def test_aria2_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls,
                      error=FileNotFoundError("aria2c"))
    dest = _dest(tmp_path)

    with pytest.raises(fastdownload.Aria2Failure):
        fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    assert not os.path.exists(dest)
    assert _tmp_files(tmp_path) == []
    assert list(tmp_path.iterdir()) == []


def test_aria2_permission_error_is_aria2_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls,
                      error=PermissionError("not executable"))
    dest = _dest(tmp_path)

    with pytest.raises(fastdownload.Aria2Failure):
        fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    assert _tmp_files(tmp_path) == []
    assert list(tmp_path.iterdir()) == []


def test_quiet_passes_aria2_quiet_and_log_capture(monkeypatch, tmp_path):
    monkeypatch.setattr(message, "is_quiet", lambda: True)
    calls = []
    _install_fake_run(monkeypatch, calls)
    dest = _dest(tmp_path)
    events = []

    with message.capture_log_events(
        lambda kind, text, phase, resource: events.append(
            (kind, text, phase, resource)
        )
    ):
        result = fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    assert result == dest
    assert (tmp_path / "rootfs.tar.xz").read_bytes() == PAYLOAD
    assert "--quiet=true" in calls[0]["cmd"]
    assert any(kind == "info" and URL in text for kind, text, _, _ in events)


def test_log_info_visible_when_not_quiet(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(message, "is_quiet", lambda: False)
    calls = []
    _install_fake_run(monkeypatch, calls)
    dest = _dest(tmp_path)

    result = fastdownload.download_verified(URL, dest, PAYLOAD_SHA)

    assert result == dest
    assert URL in capsys.readouterr().err


def test_verify_sha256_accepts_matching_file(tmp_path):
    path = tmp_path / "blob"
    path.write_bytes(PAYLOAD)
    fastdownload.verify_sha256(str(path), PAYLOAD_SHA)


def test_verify_sha256_rejects_wrong_or_malformed_digest(tmp_path):
    path = tmp_path / "blob"
    path.write_bytes(PAYLOAD)
    with pytest.raises(fastdownload.ChecksumMismatch):
        fastdownload.verify_sha256(str(path), WRONG_SHA)
    with pytest.raises(fastdownload.ChecksumMismatch):
        fastdownload.verify_sha256(str(path), "not-a-digest")
    assert issubclass(fastdownload.ChecksumMismatch, ValueError)
    assert issubclass(fastdownload.Aria2Failure, RuntimeError)
