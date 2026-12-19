# Tests for nethunter.install_oci - OCI-first installation of a published
# NetHunter image tarball: architecture mapping, asset/URL construction,
# SHA256SUMS lookup, aria2 with checksum verification, fallback, temporary
# file cleanup, runner invocation, the CLI error contract, and the release
# workflow/README contracts as text.
#
# No test touches the network or starts aria2c or proot-distro.py: fetch,
# fallback and runner are replaced with fakes and the OCI payload is a
# small in-memory byte string.

import hashlib
import inspect
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from nethunter import install_oci
from nethunter.fastdownload import (
    Aria2Failure,
    ChecksumMismatch,
    download_verified,
)
from nethunter.sums import ChecksumNotFound
from proot_distro import message
from proot_distro.helpers.download import download_file

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "build-oci.yml"
README = REPO_ROOT / "nethunter" / "README.md"
DESIGN_SPEC = (
    REPO_ROOT / "docs" / "superpowers" / "specs"
    / "2026-12-19-nethunter-port-design.md"
)

RELEASE_BASE = (
    "https://github.com/BDhackers009/proot-distro/releases/latest/download"
)
SUMS_URL = RELEASE_BASE + "/SHA256SUMS"
ARCHES = ("aarch64", "arm", "i686", "x86_64")

PAYLOAD = b"verified nethunter OCI image tarball\n"
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()
WRONG_SHA = "0" * 64


def _sums_text(digest):
    return "".join(
        f"{digest}  {install_oci.asset_name(arch)}\n" for arch in ARCHES
    )


class FakeFallback:
    """Stand-in for download_file that writes known bytes to dest."""

    def __init__(self, sums_url=SUMS_URL, *, sums_text=None,
                 tarball_payload=PAYLOAD, fail_on=None):
        self.sums_url = sums_url
        self.sums_text = sums_text
        self.tarball_payload = tarball_payload
        self.fail_on = fail_on
        self.calls = []

    def __call__(self, url, dest):
        self.calls.append((url, dest))
        if self.fail_on is not None and url == self.fail_on:
            raise OSError("simulated fallback failure")
        if url == self.sums_url:
            data = (self.sums_text or "").encode("utf-8")
        else:
            data = self.tarball_payload
        with open(dest, "wb") as fh:
            fh.write(data)


class FakeFetch:
    """Stand-in for download_verified with a recordable failure mode."""

    def __init__(self, *, payload=PAYLOAD, fail=None):
        self.payload = payload
        self.fail = fail
        self.calls = []

    def __call__(self, url, dest, expected_sha256):
        self.calls.append((url, dest, expected_sha256))
        if self.fail is not None:
            raise self.fail
        with open(dest, "wb") as fh:
            fh.write(self.payload)
        return dest


class FakeRunner:
    """Stand-in for subprocess.run that records every invocation.

    ``list -q`` answers from *installed* so the existing-container preflight
    sees a realistic listing; *fail* is raised only for the install call.
    """

    def __init__(self, fail=None, installed=()):
        self.fail = fail
        self.installed = tuple(installed)
        self.calls = []

    def __call__(self, cmd, **kwargs):
        argv = list(cmd)
        self.calls.append((argv, dict(kwargs)))
        if argv[1:] == ["proot-distro.py", "list", "-q"]:
            stdout = "".join(f"{name}\n" for name in self.installed)
            return subprocess.CompletedProcess(
                argv, 0, stdout=stdout, stderr="",
            )
        if self.fail is not None:
            raise self.fail
        return subprocess.CompletedProcess(argv, 0)

    @property
    def preflight_calls(self):
        return [
            call for call in self.calls
            if call[0][1:] == ["proot-distro.py", "list", "-q"]
        ]

    @property
    def install_calls(self):
        return [
            call for call in self.calls
            if call[0][1:3] == ["proot-distro.py", "install"]
        ]


def _dest_dir(tmp_path):
    return tmp_path / "oci-download"


def _final_path(dest_dir, arch="aarch64"):
    return os.path.abspath(
        os.path.join(str(dest_dir), install_oci.asset_name(arch))
    )


def _names(directory):
    return sorted(path.name for path in Path(directory).iterdir())


def _tmp_files(directory):
    return sorted(
        path.name for path in Path(directory).iterdir()
        if path.name.endswith(".tmp")
    )


def test_arch_map_covers_device_machine_names():
    assert install_oci.ARCH_MAP == {
        "aarch64": "aarch64",
        "arm64": "aarch64",
        "armv7l": "arm",
        "armv6l": "arm",
        "i686": "i686",
        "i386": "i686",
        "x86_64": "x86_64",
        "amd64": "x86_64",
    }


@pytest.mark.parametrize(
    "machine, expected",
    [
        ("aarch64", "aarch64"),
        ("arm64", "aarch64"),
        ("armv7l", "arm"),
        ("armv6l", "arm"),
        ("i686", "i686"),
        ("i386", "i686"),
        ("x86_64", "x86_64"),
        ("amd64", "x86_64"),
    ],
)
def test_pd_arch_maps_platform_machine(monkeypatch, machine, expected):
    monkeypatch.setattr(install_oci.platform, "machine", lambda: machine)
    assert install_oci.pd_arch() == expected


def test_pd_arch_rejects_unsupported_machine(monkeypatch):
    monkeypatch.setattr(install_oci.platform, "machine", lambda: "riscv64")

    with pytest.raises(ValueError) as excinfo:
        install_oci.pd_arch()

    text = str(excinfo.value)
    assert "riscv64" in text
    for arch in ARCHES:
        assert arch in text


@pytest.mark.parametrize("arch", ARCHES)
def test_asset_name_and_release_url(arch):
    assert install_oci.asset_name(arch) == f"nethunter-{arch}.oci.tar"
    assert install_oci.RELEASE_BASE == RELEASE_BASE
    assert (
        f"{install_oci.RELEASE_BASE}/{install_oci.asset_name(arch)}"
        == f"{RELEASE_BASE}/nethunter-{arch}.oci.tar"
    )


def test_install_oci_signature_and_defaults():
    params = inspect.signature(install_oci.install_oci).parameters
    assert list(params) == [
        "dest_dir", "arch", "name", "base_url", "fetch", "fallback",
        "runner",
    ]
    for name in ("name", "base_url", "fetch", "fallback", "runner"):
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["name"].default == "kali"
    assert params["base_url"].default == install_oci.RELEASE_BASE
    assert params["fetch"].default is download_verified
    assert params["fallback"].default is download_file
    assert params["runner"].default is subprocess.run


def test_install_downloads_verifies_and_runs_installer(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch()
    runner = FakeRunner()

    result = install_oci.install_oci(
        str(dest_dir), "aarch64",
        fetch=fetch, fallback=fallback, runner=runner,
    )

    assert result is None
    final_path = _final_path(dest_dir)
    assert Path(final_path).read_bytes() == PAYLOAD
    assert _names(dest_dir) == ["nethunter-aarch64.oci.tar"]

    assert [url for url, _ in fallback.calls] == [SUMS_URL]
    sums_dest = fallback.calls[0][1]
    assert os.path.dirname(sums_dest) == str(dest_dir)
    assert not os.path.exists(sums_dest)

    assert len(fetch.calls) == 1
    url, temp_path, expected = fetch.calls[0]
    assert url == f"{RELEASE_BASE}/nethunter-aarch64.oci.tar"
    assert expected == PAYLOAD_SHA
    assert temp_path != final_path
    assert os.path.dirname(temp_path) == str(dest_dir)
    assert temp_path.endswith(".tmp")
    assert not os.path.exists(temp_path)

    assert len(runner.preflight_calls) == 1
    cmd, kwargs = runner.preflight_calls[0]
    assert cmd == [
        sys.executable, "proot-distro.py", "list", "-q",
    ]
    assert kwargs == {
        "check": True,
        "cwd": install_oci.REPO_ROOT,
        "capture_output": True,
        "text": True,
    }

    assert len(runner.install_calls) == 1
    cmd, kwargs = runner.install_calls[0]
    assert cmd == [
        sys.executable, "proot-distro.py", "install", final_path,
        "--name", "kali",
    ]
    assert kwargs == {"check": True, "cwd": install_oci.REPO_ROOT}
    assert Path(install_oci.REPO_ROOT) == REPO_ROOT
    assert (Path(install_oci.REPO_ROOT) / "proot-distro.py").is_file()


@pytest.mark.parametrize("arch", ARCHES)
def test_install_uses_arch_specific_asset(tmp_path, arch):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch()
    runner = FakeRunner()

    install_oci.install_oci(
        str(dest_dir), arch, fetch=fetch, fallback=fallback, runner=runner,
    )

    asset = f"nethunter-{arch}.oci.tar"
    assert fetch.calls[0][0] == f"{RELEASE_BASE}/{asset}"
    assert _names(dest_dir) == [asset]
    assert runner.install_calls[0][0][3] == _final_path(dest_dir, arch)


def test_install_accepts_custom_name_and_base_url(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    base_url = "https://mirror.example/nethunter/releases/"
    sums_url = "https://mirror.example/nethunter/releases/SHA256SUMS"
    fallback = FakeFallback(sums_url=sums_url, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch()
    runner = FakeRunner()

    install_oci.install_oci(
        str(dest_dir), "x86_64",
        name="hunter", base_url=base_url,
        fetch=fetch, fallback=fallback, runner=runner,
    )

    assert [url for url, _ in fallback.calls] == [sums_url]
    assert fetch.calls[0][0] == (
        "https://mirror.example/nethunter/releases/"
        "nethunter-x86_64.oci.tar"
    )
    cmd, _kwargs = runner.install_calls[0]
    assert cmd[-2:] == ["--name", "hunter"]


def test_existing_container_raises_before_any_download(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch()
    runner = FakeRunner(installed=("ubuntu", "kali"))

    with pytest.raises(install_oci.ContainerExists) as excinfo:
        install_oci.install_oci(
            str(dest_dir), "aarch64",
            fetch=fetch, fallback=fallback, runner=runner,
        )

    text = str(excinfo.value)
    assert "kali" in text
    assert "already exists" in text
    assert "--name" in text
    assert "proot-distro remove kali" in text
    assert "proot-distro reset kali" in text
    assert "proot-distro.py" not in text
    assert fallback.calls == []
    assert fetch.calls == []
    assert runner.install_calls == []
    assert len(runner.preflight_calls) == 1
    assert not dest_dir.exists()


def test_existing_other_name_does_not_block_custom_name(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch()
    runner = FakeRunner(installed=("kali", "kali2", "mykali"))

    install_oci.install_oci(
        str(dest_dir), "aarch64", name="hunter",
        fetch=fetch, fallback=fallback, runner=runner,
    )

    assert len(runner.preflight_calls) == 1
    assert len(runner.install_calls) == 1
    assert runner.install_calls[0][0][-2:] == ["--name", "hunter"]
    assert _names(dest_dir) == ["nethunter-aarch64.oci.tar"]


def test_preflight_only_matches_exact_container_name(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch()
    runner = FakeRunner(installed=("kali2", "mykali"))

    install_oci.install_oci(
        str(dest_dir), "aarch64",
        fetch=fetch, fallback=fallback, runner=runner,
    )

    assert len(runner.install_calls) == 1
    assert len(fetch.calls) == 1
    assert _names(dest_dir) == ["nethunter-aarch64.oci.tar"]


def test_wrong_sums_hash_raises_and_leaves_nothing(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(WRONG_SHA))
    fetch = FakeFetch()
    runner = FakeRunner()

    with pytest.raises(ChecksumMismatch):
        install_oci.install_oci(
            str(dest_dir), "aarch64",
            fetch=fetch, fallback=fallback, runner=runner,
        )

    assert len(fetch.calls) == 1
    assert fetch.calls[0][2] == WRONG_SHA
    assert runner.install_calls == []
    assert _names(dest_dir) == []
    assert _tmp_files(dest_dir) == []


def test_tampered_fetch_payload_raises_and_leaves_nothing(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch(payload=b"tampered OCI bytes")
    runner = FakeRunner()

    with pytest.raises(ChecksumMismatch):
        install_oci.install_oci(
            str(dest_dir), "aarch64",
            fetch=fetch, fallback=fallback, runner=runner,
        )

    assert runner.install_calls == []
    assert _names(dest_dir) == []
    assert _tmp_files(dest_dir) == []


def test_missing_sums_entry_never_downloads_tarball(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    other_entry = f"{PAYLOAD_SHA}  {install_oci.asset_name('arm')}\n"
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=other_entry)
    fetch = FakeFetch()
    runner = FakeRunner()

    with pytest.raises(ChecksumNotFound):
        install_oci.install_oci(
            str(dest_dir), "aarch64",
            fetch=fetch, fallback=fallback, runner=runner,
        )

    assert [url for url, _ in fallback.calls] == [SUMS_URL]
    assert fetch.calls == []
    assert runner.install_calls == []
    assert _names(dest_dir) == []


def test_aria2_failure_falls_back_and_verifies(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch(fail=Aria2Failure("aria2c exited with status 7"))
    runner = FakeRunner()
    events = []

    with message.capture_log_events(
        lambda kind, text, phase, resource: events.append((kind, text))
    ):
        install_oci.install_oci(
            str(dest_dir), "aarch64",
            fetch=fetch, fallback=fallback, runner=runner,
        )

    asset_url = f"{RELEASE_BASE}/nethunter-aarch64.oci.tar"
    assert [url for url, _ in fallback.calls] == [SUMS_URL, asset_url]
    assert len(fetch.calls) == 1
    assert fetch.calls[0][0] == asset_url
    assert fetch.calls[0][2] == PAYLOAD_SHA
    assert Path(_final_path(dest_dir)).read_bytes() == PAYLOAD
    assert _names(dest_dir) == ["nethunter-aarch64.oci.tar"]
    assert len(runner.install_calls) == 1
    warnings = [text for kind, text in events if kind == "warning"]
    assert len(warnings) == 1
    assert "falling back to the built-in downloader" in warnings[0]


def test_aria2_failure_fallback_is_checksum_verified(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(
        sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA),
        tarball_payload=b"tampered fallback bytes",
    )
    fetch = FakeFetch(fail=Aria2Failure("aria2c is not installed"))
    runner = FakeRunner()

    with pytest.raises(ChecksumMismatch):
        install_oci.install_oci(
            str(dest_dir), "aarch64",
            fetch=fetch, fallback=fallback, runner=runner,
        )

    assert runner.install_calls == []
    assert _names(dest_dir) == []
    assert _tmp_files(dest_dir) == []


def test_sums_download_failure_cleans_up_temp_file(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, fail_on=SUMS_URL)
    fetch = FakeFetch()
    runner = FakeRunner()

    with pytest.raises(OSError):
        install_oci.install_oci(
            str(dest_dir), "aarch64",
            fetch=fetch, fallback=fallback, runner=runner,
        )

    assert fetch.calls == []
    assert runner.install_calls == []
    assert len(runner.preflight_calls) == 1
    assert _names(dest_dir) == []


def test_runner_failure_propagates_after_verified_download(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch()
    runner = FakeRunner(fail=subprocess.CalledProcessError(7, "proot-distro.py"))

    with pytest.raises(subprocess.CalledProcessError):
        install_oci.install_oci(
            str(dest_dir), "aarch64",
            fetch=fetch, fallback=fallback, runner=runner,
        )

    assert Path(_final_path(dest_dir)).read_bytes() == PAYLOAD
    assert _tmp_files(dest_dir) == []


def test_unsupported_arch_raises_before_creating_or_downloading(tmp_path):
    dest_dir = _dest_dir(tmp_path)
    fallback = FakeFallback(sums_url=SUMS_URL, sums_text=_sums_text(PAYLOAD_SHA))
    fetch = FakeFetch()
    runner = FakeRunner()

    with pytest.raises(ValueError) as excinfo:
        install_oci.install_oci(
            str(dest_dir), "riscv64",
            fetch=fetch, fallback=fallback, runner=runner,
        )

    assert "riscv64" in str(excinfo.value)
    assert not dest_dir.exists()
    assert fetch.calls == []
    assert fallback.calls == []
    assert runner.calls == []


def test_cli_defaults_to_detected_arch_and_defaults(monkeypatch):
    calls = []
    monkeypatch.setattr(install_oci, "pd_arch", lambda: "aarch64")

    def fake_install(dest_dir, arch, *, name, base_url):
        calls.append((dest_dir, arch, name, base_url))

    monkeypatch.setattr(install_oci, "install_oci", fake_install)

    assert install_oci.main([]) == 0
    assert calls == [(
        install_oci.DEFAULT_DEST_DIR, "aarch64", "kali", RELEASE_BASE,
    )]


def test_cli_accepts_overrides(monkeypatch):
    calls = []

    def fake_pd_arch():
        raise AssertionError("pd_arch must not run when --arch is given")

    def fake_install(dest_dir, arch, *, name, base_url):
        calls.append((dest_dir, arch, name, base_url))

    monkeypatch.setattr(install_oci, "pd_arch", fake_pd_arch)
    monkeypatch.setattr(install_oci, "install_oci", fake_install)

    assert install_oci.main([
        "--arch", "x86_64", "--name", "hunter",
        "--base-url", "https://mirror.example/oci",
    ]) == 0
    assert calls == [(
        install_oci.DEFAULT_DEST_DIR, "x86_64", "hunter",
        "https://mirror.example/oci",
    )]


def test_cli_reports_existing_container_actionably(monkeypatch, capsys):
    def fake_install(dest_dir, arch, *, name, base_url):
        raise install_oci.ContainerExists(name)

    monkeypatch.setattr(install_oci, "install_oci", fake_install)

    assert install_oci.main(["--arch", "aarch64"]) == 1
    err = capsys.readouterr().err
    assert "kali" in err
    assert "already exists" in err
    assert "--name" in err
    assert "proot-distro remove kali" in err
    assert "proot-distro reset kali" in err
    assert "proot-distro.py" not in err
    assert "Could not install NetHunter image" not in err
    assert "Traceback" not in err


def test_cli_reports_errors_without_traceback(monkeypatch, capsys):
    def fake_install(dest_dir, arch, *, name, base_url):
        raise ChecksumMismatch("SHA-256 mismatch for nethunter-aarch64.oci.tar")

    monkeypatch.setattr(install_oci, "install_oci", fake_install)

    assert install_oci.main(["--arch", "aarch64"]) == 1
    err = capsys.readouterr().err
    assert "SHA-256 mismatch for nethunter-aarch64.oci.tar" in err
    assert "Traceback" not in err


def test_cli_reports_detected_arch_error_without_traceback(
        monkeypatch, capsys):
    def fake_pd_arch():
        raise ValueError("Unsupported machine architecture 'riscv64'")

    monkeypatch.setattr(install_oci, "pd_arch", fake_pd_arch)

    assert install_oci.main([]) == 1
    err = capsys.readouterr().err
    assert "Unsupported machine architecture 'riscv64'" in err
    assert "Traceback" not in err


def test_cli_keyboard_interrupt_is_reported_cleanly(monkeypatch, capsys):
    def fake_install(dest_dir, arch, *, name, base_url):
        raise KeyboardInterrupt

    monkeypatch.setattr(install_oci, "install_oci", fake_install)

    assert install_oci.main(["--arch", "aarch64"]) == 130
    err = capsys.readouterr().err
    assert "Aborted" in err
    assert "Traceback" not in err


def _read_workflow():
    return WORKFLOW.read_text(encoding="utf-8")


def _job_block(name):
    text = _read_workflow()
    match = re.search(
        rf"^  {re.escape(name)}:\n(.*?)(?=^  \S|\Z)",
        text, re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"job {name!r} not found in workflow"
    return match.group(0)


PROOT_COMMIT = "968ae1be84c69a607dbcd43ee514ab04753d60c5"


def test_workflow_triggers_and_permissions():
    text = _read_workflow()
    assert "workflow_dispatch:" in text
    assert re.search(r"^  push:\n    tags:\n      - ['\"]?oci-\*['\"]?$",
                     text, re.MULTILINE)
    assert "permissions:\n  contents: read" in text
    assert "contents: write" in text


def test_workflow_matrix_matches_arches_and_qemu_targets():
    text = _read_workflow()
    expected = {
        "aarch64": "aarch64",
        "arm": "arm",
        "i686": "i386",
        "x86_64": "",
    }
    for arch in ARCHES:
        assert f"- arch: {arch}\n" in text
        target = expected[arch]
        if target:
            assert f"qemu: {target}\n" in text
        else:
            assert "qemu: ''\n" in text


def test_workflow_installs_tools_and_builds_oci_tarball():
    text = _read_workflow()
    assert "aria2 qemu-user libtalloc2\n" in text
    assert "qemu-user-static" not in text
    assert "python-version: '3.11'" in text
    assert (
        "python -m nethunter.fetch_kali --context images/nethunter/context "
        "--arch" in text
    )
    assert "proot-distro.py build" in text
    assert "-f images/nethunter/Dockerfile images/nethunter" in text
    assert '--tag "nethunter:${ARCH}"' in text
    assert '--architecture "${ARCH}"' in text
    assert 'emulator=(--emulator "/usr/bin/qemu-${QEMU}")' in text
    assert "${QEMU}-static" not in text
    assert '-o "nethunter-${ARCH}.oci.tar"' in text
    assert "actions/upload-artifact@" in text
    assert "path: nethunter-${{ matrix.arch }}.oci.tar" in text


def test_workflow_builds_proot_from_pinned_source_job():
    text = _read_workflow()
    proot = _job_block("proot")
    assert "runs-on: ubuntu-26.04" in proot
    assert "PROOT_REPO: https://github.com/termux/proot.git" in proot
    assert f"PROOT_COMMIT: {PROOT_COMMIT}" in proot
    for package in ("build-essential", "gcc-multilib", "libtalloc-dev"):
        assert package in proot
    assert "git init" in proot
    fetch = [line for line in proot.splitlines() if "fetch" in line]
    assert fetch, "proot job must fetch the pinned commit"
    assert any(
        "--depth 1" in line
        and '"${PROOT_REPO}"' in line
        and '"${PROOT_COMMIT}"' in line
        for line in fetch
    )
    assert "--detach FETCH_HEAD" in proot
    assert re.search(
        r'make\b[^\n]*\$\{src\}/src[^\n]*-j[^\n]*nproc[^\n]*\bproot\b',
        proot,
    )
    assert "${RUNNER_TEMP}/proot-bin/proot" in proot
    assert '"${RUNNER_TEMP}/proot-bin/proot" --version' in proot
    assert "actions/upload-artifact@" in proot
    assert "name: proot\n" in proot
    assert "path: ${{ runner.temp }}/proot-bin/proot" in proot
    assert "if-no-files-found: error" in proot
    assert text.index("\n  proot:\n") < text.index("\n  build:\n")


def test_workflow_build_job_uses_source_built_proot():
    build = _job_block("build")
    assert "needs: proot" in build
    assert "runs-on: ubuntu-26.04" in build
    assert "runs-on: ubuntu-latest" not in build
    assert "actions/download-artifact@" in build
    assert "name: proot\n" in build
    assert "path: ${{ runner.temp }}/proot/bin" in build
    assert "chmod 0755" in build
    assert 'echo "${RUNNER_TEMP}/proot/bin" >> "${GITHUB_PATH}"' in build
    assert 'test "$(command -v proot)" = "${RUNNER_TEMP}/proot/bin/proot"' in build
    assert "proot --version" in build
    assert "libtalloc2" in build
    assert build.index("Retrieve proot") < build.index("command -v proot")


def test_workflow_does_not_install_distro_proot():
    text = _read_workflow()
    installs = re.findall(r"apt-get install[^\n]*", text)
    assert installs
    for line in installs:
        assert "proot" not in line


def test_workflow_release_job_publishes_tarballs_and_sums():
    text = _read_workflow()
    assert re.search(r"^  release:\n", text, re.MULTILINE)
    assert "needs: build" in text
    assert "actions/download-artifact@" in text
    assert re.search(r"^\s+merge-multiple: true$", text, re.MULTILINE)
    assert "sha256sum" in text
    assert "> SHA256SUMS" in text
    assert "softprops/action-gh-release@v3" in text
    files_block = text.split("files: |", 1)[1]
    for arch in ARCHES:
        assert install_oci.asset_name(arch) in files_block
    assert "SHA256SUMS" in files_block
    assert "GITHUB_TOKEN" in text


def test_workflow_has_no_extra_secrets_or_shell_tracing():
    text = _read_workflow()
    assert "set -x" not in text
    assert "password" not in text.lower()
    secrets = set(re.findall(r"secrets\.([A-Za-z_][A-Za-z0-9_]*)", text))
    assert secrets == {"GITHUB_TOKEN"}


def test_readme_documents_oci_first_quick_start():
    text = README.read_text(encoding="utf-8")
    for command in (
        "pkg install -y python proot git aria2",
        "git clone https://github.com/BDhackers009/proot-distro.git",
        "python -m nethunter.install_oci",
        "python proot-distro.py login kali",
    ):
        assert command in text
    assert (
        "python -m nethunter.install_oci\npython proot-distro.py login kali"
        in text
    )
    assert "242 MB" in text
    assert "1.2 GB" in text
    assert "fetch_kali" in text
    assert "rebuild" in text.lower()
    assert "proot-distro remove kali" in text
    assert "proot-distro reset kali" in text


def test_design_spec_records_oci_first_decision_and_benchmark():
    text = DESIGN_SPEC.read_text(encoding="utf-8")
    assert "OCI-first" in text
    assert "388" in text
    assert "26" in text
    assert "install_oci" in text
