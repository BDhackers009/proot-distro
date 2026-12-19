# Tests for nethunter.fetch_kali - obtaining the SHA-256, downloading the
# rootfs, falling back when aria2c fails, and publishing a normalized tar
# into the image build context.
#
# No test touches the network or runs aria2c: fetch and fallback are
# replaced with fakes, and the rootfs payload is a small synthetic xz tar
# built in memory.

import hashlib
import inspect
import io
import os
import tarfile

import pytest

from nethunter import fetch_kali
from nethunter.fastdownload import (
    Aria2Failure,
    ChecksumMismatch,
    download_verified,
    verify_sha256,
)
from nethunter.sums import ARCH_FILES, ChecksumNotFound
from proot_distro import message
from proot_distro.helpers.download import download_file

SUMS_URL = "https://kali.download/nethunter-images/current/rootfs/SHA256SUMS"
ROOTFS_URL_BASE = "https://kali.download/nethunter-images/current/rootfs/"
ROOTFS_DATA = b"#!/bin/sh\necho nethunter\n"


def _make_rootfs_payload():
    # Kali's NetHunter tarballs wrap the rootfs in a top-level directory;
    # the real aarch64 archive uses kali-arm64/.
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:xz") as tf:
        wrapper = tarfile.TarInfo("kali-arm64")
        wrapper.type = tarfile.DIRTYPE
        wrapper.mode = 0o755
        tf.addfile(wrapper)
        data_info = tarfile.TarInfo("kali-arm64/usr/bin/nethunter-tool")
        data_info.size = len(ROOTFS_DATA)
        data_info.mode = 0o755
        tf.addfile(data_info, io.BytesIO(ROOTFS_DATA))
        link = tarfile.TarInfo("kali-arm64/usr/bin/nethunter-tool-link")
        link.type = tarfile.LNKTYPE
        link.linkname = "kali-arm64/usr/bin/nethunter-tool"
        link.mode = 0o755
        tf.addfile(link)
    return buffer.getvalue()


ROOTFS_PAYLOAD = _make_rootfs_payload()
ROOTFS_PAYLOAD_SHA = hashlib.sha256(ROOTFS_PAYLOAD).hexdigest()
WRONG_SHA = "0" * 64


def _sums_text(digest):
    return "".join(
        f"{digest}  {filename}\n" for filename in ARCH_FILES.values()
    )


def _assert_normalized(path):
    with tarfile.open(path, "r:") as tf:
        members = {member.name: member for member in tf.getmembers()}
        assert not any(
            name == "kali-arm64" or name.startswith("kali-arm64/")
            for name in members
        )
        link = members["usr/bin/nethunter-tool-link"]
        assert link.isreg()
        assert not link.islnk()
        assert link.linkname == ""
        assert tf.extractfile(link).read() == ROOTFS_DATA
        original = members["usr/bin/nethunter-tool"]
        assert original.isreg()
        assert original.mode == 0o755
        assert tf.extractfile(original).read() == ROOTFS_DATA


class FakeFallback:
    """Stand-in for download_file that writes known bytes to dest."""

    def __init__(self, sums_url=SUMS_URL, *, sums_text=None,
                 tarball_payload=ROOTFS_PAYLOAD):
        self.sums_url = sums_url
        self.sums_text = sums_text
        self.tarball_payload = tarball_payload
        self.calls = []

    def __call__(self, url, dest):
        self.calls.append((url, dest))
        if url == self.sums_url:
            assert self.sums_text is not None
            data = self.sums_text.encode("utf-8")
        else:
            data = self.tarball_payload
        with open(dest, "wb") as fh:
            fh.write(data)


class FakeFetch:
    """Stand-in for download_verified with recordable failure modes."""

    def __init__(self, *, payload=ROOTFS_PAYLOAD, fail=None,
                 log_retry_event=False):
        self.payload = payload
        self.fail = fail
        self.log_retry_event = log_retry_event
        self.calls = []

    def __call__(self, url, dest, expected_sha256):
        self.calls.append((url, dest, expected_sha256))
        if self.fail is not None:
            if self.log_retry_event:
                # Mirrors what fastdownload.download_verified emits before
                # raising Aria2Failure, so duplicate retry events are visible.
                message.log_retry(
                    "aria2c exited with status 7; "
                    "retrying with the built-in downloader"
                )
            raise self.fail
        with open(dest, "wb") as fh:
            fh.write(self.payload)
        verify_sha256(dest, expected_sha256)
        return dest


def _context(tmp_path):
    return tmp_path / "context"


def _final_path(context_dir):
    return os.path.join(str(context_dir), "nethunter-rootfs.tar.xz")


def _names(directory):
    return sorted(path.name for path in directory.iterdir())


def test_fetch_rootfs_signature_and_defaults():
    params = inspect.signature(fetch_kali.fetch_rootfs).parameters
    assert list(params) == [
        "context_dir", "arch", "sums_url", "pinned_sha", "fetch", "fallback",
    ]
    for name in ("sums_url", "pinned_sha", "fetch", "fallback"):
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["sums_url"].default == SUMS_URL
    assert params["pinned_sha"].default is None
    assert params["fetch"].default is download_verified
    assert params["fallback"].default is download_file


def test_fetch_rootfs_returns_normalized_tar_and_passes_hash(tmp_path):
    context_dir = _context(tmp_path)
    fallback = FakeFallback(SUMS_URL, sums_text=_sums_text(ROOTFS_PAYLOAD_SHA))
    fetch = FakeFetch()

    result = fetch_kali.fetch_rootfs(
        str(context_dir), "aarch64",
        sums_url=SUMS_URL, fetch=fetch, fallback=fallback,
    )

    assert result == _final_path(context_dir)
    assert [url for url, _ in fallback.calls] == [SUMS_URL]
    assert len(fetch.calls) == 1
    url, raw_path, expected = fetch.calls[0]
    assert url == ROOTFS_URL_BASE + ARCH_FILES["aarch64"]
    assert expected == ROOTFS_PAYLOAD_SHA
    assert raw_path != result
    assert os.path.dirname(raw_path) == str(context_dir)
    _assert_normalized(result)
    assert _names(context_dir) == ["nethunter-rootfs.tar.xz"]


@pytest.mark.parametrize("arch", sorted(ARCH_FILES))
def test_fetch_rootfs_resolves_arch_filename(tmp_path, arch):
    context_dir = _context(tmp_path)
    fallback = FakeFallback(SUMS_URL, sums_text=_sums_text(ROOTFS_PAYLOAD_SHA))
    fetch = FakeFetch()

    result = fetch_kali.fetch_rootfs(
        str(context_dir), arch, fetch=fetch, fallback=fallback,
    )

    assert result == _final_path(context_dir)
    assert fetch.calls[0][0] == ROOTFS_URL_BASE + ARCH_FILES[arch]
    assert fetch.calls[0][2] == ROOTFS_PAYLOAD_SHA
    _assert_normalized(result)


def test_fetch_rootfs_rejects_unknown_arch_before_downloading(tmp_path):
    context_dir = _context(tmp_path)
    fallback = FakeFallback(SUMS_URL)
    fetch = FakeFetch()

    with pytest.raises(ValueError) as excinfo:
        fetch_kali.fetch_rootfs(
            str(context_dir), "riscv64", fetch=fetch, fallback=fallback,
        )

    assert "riscv64" in str(excinfo.value)
    assert fetch.calls == []
    assert fallback.calls == []
    assert not context_dir.exists()


def test_custom_sums_url_locates_tarball_beside_it(tmp_path):
    custom_url = "https://mirror.example/nethunter/rootfs/SHA256SUMS"
    context_dir = _context(tmp_path)
    fallback = FakeFallback(
        custom_url, sums_text=_sums_text(ROOTFS_PAYLOAD_SHA),
    )
    fetch = FakeFetch()

    fetch_kali.fetch_rootfs(
        str(context_dir), "aarch64",
        sums_url=custom_url, fetch=fetch, fallback=fallback,
    )

    assert [url for url, _ in fallback.calls] == [custom_url]
    assert fetch.calls[0][0] == (
        "https://mirror.example/nethunter/rootfs/"
        + ARCH_FILES["aarch64"]
    )


def test_pinned_sha_is_used_without_requesting_sums(tmp_path):
    context_dir = _context(tmp_path)
    fallback = FakeFallback(SUMS_URL)
    fetch = FakeFetch()

    result = fetch_kali.fetch_rootfs(
        str(context_dir), "x86_64",
        pinned_sha=ROOTFS_PAYLOAD_SHA, fetch=fetch, fallback=fallback,
    )

    assert result == _final_path(context_dir)
    assert fallback.calls == []
    assert len(fetch.calls) == 1
    assert fetch.calls[0][0] == ROOTFS_URL_BASE + ARCH_FILES["x86_64"]
    assert fetch.calls[0][2] == ROOTFS_PAYLOAD_SHA
    _assert_normalized(result)
    assert _names(context_dir) == ["nethunter-rootfs.tar.xz"]


def test_fetch_falls_back_to_urllib(tmp_path):
    context_dir = _context(tmp_path)
    fallback = FakeFallback(SUMS_URL, sums_text=_sums_text(ROOTFS_PAYLOAD_SHA))
    fetch = FakeFetch(
        fail=Aria2Failure("aria2c exited with status 7"),
        log_retry_event=True,
    )
    events = []

    with message.capture_log_events(
        lambda kind, text, phase, resource: events.append((kind, text))
    ):
        result = fetch_kali.fetch_rootfs(
            str(context_dir), "aarch64",
            fetch=fetch, fallback=fallback,
        )

    assert result == _final_path(context_dir)
    tarball_url = ROOTFS_URL_BASE + ARCH_FILES["aarch64"]
    assert [url for url, _ in fallback.calls] == [SUMS_URL, tarball_url]
    assert len(fetch.calls) == 1
    assert fetch.calls[0][0] == tarball_url
    assert fetch.calls[0][2] == ROOTFS_PAYLOAD_SHA
    assert all(dest != result for _, dest in fallback.calls)
    _assert_normalized(result)
    assert _names(context_dir) == ["nethunter-rootfs.tar.xz"]
    retries = [text for kind, text in events if kind == "retry"]
    warnings = [text for kind, text in events if kind == "warning"]
    assert len(retries) == 1
    assert len(warnings) == 1
    assert "falling back to the built-in downloader" in warnings[0]
    assert "retrying" not in warnings[0].lower()


def test_fallback_download_is_checksum_verified(tmp_path):
    context_dir = _context(tmp_path)
    fallback = FakeFallback(
        SUMS_URL,
        sums_text=_sums_text(ROOTFS_PAYLOAD_SHA),
        tarball_payload=b"tampered rootfs bytes",
    )
    fetch = FakeFetch(fail=Aria2Failure("aria2c is not installed"))

    with pytest.raises(ChecksumMismatch):
        fetch_kali.fetch_rootfs(
            str(context_dir), "aarch64", fetch=fetch, fallback=fallback,
        )

    assert not os.path.exists(_final_path(context_dir))
    assert _names(context_dir) == []


def test_wrong_sums_hash_raises_checksum_mismatch_and_leaves_nothing(
        tmp_path):
    context_dir = _context(tmp_path)
    fallback = FakeFallback(SUMS_URL, sums_text=_sums_text(WRONG_SHA))
    fetch = FakeFetch()

    with pytest.raises(ChecksumMismatch):
        fetch_kali.fetch_rootfs(
            str(context_dir), "aarch64", fetch=fetch, fallback=fallback,
        )

    assert len(fetch.calls) == 1
    assert fetch.calls[0][2] == WRONG_SHA
    assert not os.path.exists(_final_path(context_dir))
    assert _names(context_dir) == []


def test_wrong_pinned_hash_raises_checksum_mismatch_and_leaves_nothing(
        tmp_path):
    context_dir = _context(tmp_path)
    fallback = FakeFallback(SUMS_URL)
    fetch = FakeFetch()

    with pytest.raises(ChecksumMismatch):
        fetch_kali.fetch_rootfs(
            str(context_dir), "arm",
            pinned_sha=WRONG_SHA, fetch=fetch, fallback=fallback,
        )

    assert fallback.calls == []
    assert fetch.calls[0][2] == WRONG_SHA
    assert not os.path.exists(_final_path(context_dir))
    assert _names(context_dir) == []


def test_missing_sums_entry_never_downloads_tarball(tmp_path):
    context_dir = _context(tmp_path)
    other_entry = f"{ROOTFS_PAYLOAD_SHA}  {ARCH_FILES['arm']}\n"
    fallback = FakeFallback(SUMS_URL, sums_text=other_entry)
    fetch = FakeFetch()

    with pytest.raises(ChecksumNotFound):
        fetch_kali.fetch_rootfs(
            str(context_dir), "aarch64", fetch=fetch, fallback=fallback,
        )

    assert [url for url, _ in fallback.calls] == [SUMS_URL]
    assert fetch.calls == []
    assert not os.path.exists(_final_path(context_dir))
    assert _names(context_dir) == []


def test_cli_defaults_context_and_arch(monkeypatch):
    monkeypatch.setattr(fetch_kali.platform, "machine", lambda: "x86_64")
    calls = []

    def fake_fetch(context_dir, arch):
        calls.append((context_dir, arch))
        return _final_path(context_dir)

    monkeypatch.setattr(fetch_kali, "fetch_rootfs", fake_fetch)

    assert fetch_kali.main([]) == 0
    assert calls == [("images/nethunter/context", "x86_64")]


def test_cli_accepts_context_and_arch(monkeypatch, tmp_path):
    calls = []

    def fake_fetch(context_dir, arch):
        calls.append((context_dir, arch))
        return _final_path(context_dir)

    monkeypatch.setattr(fetch_kali, "fetch_rootfs", fake_fetch)

    assert fetch_kali.main(
        ["--context", str(tmp_path), "--arch", "aarch64"]
    ) == 0
    assert calls == [(str(tmp_path), "aarch64")]


def test_cli_reports_error_without_traceback(monkeypatch, capsys):
    def fake_fetch(context_dir, arch):
        raise ChecksumMismatch("SHA-256 mismatch for rootfs")

    monkeypatch.setattr(fetch_kali, "fetch_rootfs", fake_fetch)

    assert fetch_kali.main(["--arch", "aarch64"]) == 1
    err = capsys.readouterr().err
    assert "SHA-256 mismatch for rootfs" in err
    assert "Traceback" not in err


def test_cli_keyboard_interrupt_is_reported_cleanly(monkeypatch, capsys):
    def fake_fetch(context_dir, arch):
        raise KeyboardInterrupt

    monkeypatch.setattr(fetch_kali, "fetch_rootfs", fake_fetch)

    assert fetch_kali.main(["--arch", "aarch64"]) == 130
    err = capsys.readouterr().err
    assert "Aborted" in err
    assert "Traceback" not in err
