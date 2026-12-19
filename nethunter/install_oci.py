#
# NetHunter PRoot-Distro - Kali NetHunter extension for Proot-Distro.
#
# Proot-Distro was created by Sylirre <sylirre@termux.dev> for the Termux
# project. This package is a derivative work distributed under the terms of
# the GNU General Public License version 3 or later.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
#

"""Install a published NetHunter OCI tarball as a container.

OCI-first delivery exists because an on-device no-cache image build took
388 seconds in the owner's measurement while installing an already built
local OCI tarball took 26 seconds. The phone now downloads a verified
per-architecture OCI tarball (about 242 MB) from the repository's latest
GitHub release instead of rebuilding the image. The fetch_kali + build
recipe stays in the tree for rebuilding the image from source.

The download flow mirrors nethunter.fetch_kali's verification contract:

0. Before anything is downloaded, ``proot-distro.py list -q`` is run from
   the checkout root to check whether ``name`` is already installed. An
   existing container raises ContainerExists so the CLI fails fast with
   removal/reset or ``--name`` guidance and never touches an existing
   container or the network.
1. Download ``SHA256SUMS`` beside the release assets with the built-in
   downloader and read the exact digest for ``nethunter-<arch>.oci.tar``
   through nethunter.sums.expected_sha256(). A missing or malformed entry
   raises before the tarball is requested.
2. Download the tarball with nethunter.fastdownload.download_verified()
   (aria2c). On Aria2Failure, warn and fall back to the built-in downloader.
3. Verify the tarball's SHA-256 again with hashlib, including after the
   fallback because that downloader does not verify digests. Downloads land
   in mkstemp files inside dest_dir; only a verified file is renamed to its
   final path, and every temporary file is removed on failure.
4. Run ``python proot-distro.py install <tarball> --name <name>`` with the
   repository root as the working directory, so it uses the checkout next
   to this package.

The command line interface detects the device architecture with
platform.machine() through ARCH_MAP, accepts overrides for architecture,
container name and release base URL, and reports every failure through
message.crit_error() without a traceback.
"""

import argparse
import os
import platform
import subprocess
import sys
import tempfile
from typing import Optional, Sequence

from proot_distro import message
from proot_distro.helpers.download import download_file

from nethunter.fastdownload import (
    Aria2Failure,
    download_verified,
    verify_sha256,
)
from nethunter.sums import expected_sha256

__all__ = (
    "ARCH_MAP",
    "ContainerExists",
    "DEFAULT_DEST_DIR",
    "DEFAULT_NAME",
    "RELEASE_BASE",
    "REPO_ROOT",
    "SUPPORTED_ARCHES",
    "asset_name",
    "install_oci",
    "main",
    "pd_arch",
)

# uname -m values (and the common aliases that appear in practice) mapped to
# the architecture names used by the published OCI tarball asset names.
ARCH_MAP = {
    "aarch64": "aarch64",
    "arm64": "aarch64",
    "armv7l": "arm",
    "armv6l": "arm",
    "i686": "i686",
    "i386": "i686",
    "x86_64": "x86_64",
    "amd64": "x86_64",
}

# Canonical architecture names accepted by install_oci and the release
# matrix; these are also the architecture part of asset_name().
SUPPORTED_ARCHES = ("aarch64", "arm", "i686", "x86_64")

RELEASE_BASE = (
    "https://github.com/BDhackers009/proot-distro/releases/latest/download"
)
SUMS_FILENAME = "SHA256SUMS"
DEFAULT_NAME = "kali"
DEFAULT_DEST_DIR = "."

# The checkout root next to the nethunter/ package, used as the working
# directory for proot-distro.py so a checkout launched from another cwd
# still finds the launcher.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ContainerExists(Exception):
    """Raised when the requested container name is already installed."""

    def __init__(self, name: str):
        self.name = name
        super().__init__(
            f"Container {name!r} already exists. Choose another name with "
            f"--name NAME, or remove it with 'proot-distro remove {name}' "
            f"or reset it with 'proot-distro reset {name}'."
        )


def _check_container_absent(name: str, runner) -> None:
    """Raise ContainerExists when *name* is already installed.

    Runs ``proot-distro.py list -q`` through *runner* from the checkout
    root and compares the returned container names exactly. Any runner
    failure is reported without echoing the raw argv list.
    """
    try:
        result = runner(
            [sys.executable, "proot-distro.py", "list", "-q"],
            check=True,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            "Could not list installed containers to check whether "
            f"{name!r} already exists"
        ) from exc
    stdout = getattr(result, "stdout", "") or ""
    if isinstance(stdout, bytes):
        stdout = stdout.decode("utf-8", errors="replace")
    installed = {line for line in stdout.splitlines() if line}
    if name in installed:
        raise ContainerExists(name)


def pd_arch() -> str:
    """Return the nethunter architecture name for platform.machine()."""
    machine = platform.machine()
    key = (machine or "").strip().lower()
    try:
        return ARCH_MAP[key]
    except KeyError:
        supported = ", ".join(SUPPORTED_ARCHES)
        raise ValueError(
            f"Unsupported machine architecture {machine!r}; "
            f"expected one of: {supported}"
        ) from None


def asset_name(arch: str) -> str:
    """Return the release asset file name for *arch*."""
    return f"nethunter-{arch}.oci.tar"


def _check_arch(arch: str) -> None:
    if arch not in SUPPORTED_ARCHES:
        supported = ", ".join(SUPPORTED_ARCHES)
        raise ValueError(
            f"Unsupported architecture {arch!r}; expected one of: "
            f"{supported}"
        )


def _unlink_quietly(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def install_oci(
    dest_dir: str,
    arch: str,
    *,
    name: str = DEFAULT_NAME,
    base_url: str = RELEASE_BASE,
    fetch=download_verified,
    fallback=download_file,
    runner=subprocess.run,
) -> None:
    """Download, verify and install the NetHunter OCI tarball for *arch*.

    Before downloading anything, ``proot-distro.py list -q`` is run through
    *runner* and ContainerExists is raised when *name* is already
    installed, leaving the existing container untouched and *dest_dir*
    uncreated. Otherwise ``SHA256SUMS`` is fetched into *dest_dir* with
    *fallback*, parsed with expected_sha256(), and the tarball is fetched
    from ``<base_url>/nethunter-<arch>.oci.tar`` with *fetch*. When *fetch*
    raises Aria2Failure, a warning is logged and *fallback* downloads the
    tarball instead; its bytes are verified with verify_sha256() before the
    verified temporary file is atomically renamed to its final name in
    *dest_dir*. Afterwards *runner* is called as
    ``[sys.executable, "proot-distro.py", "install", <path>, "--name",
    <name>]`` with ``check=True`` and the checkout root as ``cwd``.

    Raises ContainerExists when *name* is already installed, ValueError for
    an unsupported *arch*, ChecksumNotFound when the sums index has no
    valid entry for the asset, ChecksumMismatch when the downloaded bytes
    do not match, and propagates download, filesystem or runner errors. No
    partial or unverified file is left in *dest_dir* on failure.
    """
    _check_arch(arch)
    _check_container_absent(name, runner)
    os.makedirs(dest_dir, exist_ok=True)

    base = base_url.rstrip("/")
    sums_url = f"{base}/{SUMS_FILENAME}"
    asset = asset_name(arch)
    asset_url = f"{base}/{asset}"

    fd, sums_path = tempfile.mkstemp(
        dir=dest_dir, prefix=".nethunter-sums-", suffix=".tmp",
    )
    os.close(fd)
    try:
        fallback(sums_url, sums_path)
        with open(sums_path, "r", encoding="utf-8",
                  errors="replace") as sums_file:
            sums_text = sums_file.read()
    finally:
        _unlink_quietly(sums_path)
    expected = expected_sha256(sums_text, asset)

    fd, temp_path = tempfile.mkstemp(
        dir=dest_dir, prefix=".nethunter-oci-", suffix=".tmp",
    )
    os.close(fd)
    final_path = os.path.abspath(os.path.join(dest_dir, asset))
    published = False
    try:
        try:
            fetch(asset_url, temp_path, expected)
        except Aria2Failure as exc:
            message.warn(
                f"aria2c download failed ({exc}); "
                "falling back to the built-in downloader"
            )
            fallback(asset_url, temp_path)
        verify_sha256(temp_path, expected)
        os.replace(temp_path, final_path)
        published = True
    finally:
        if not published:
            _unlink_quietly(temp_path)

    runner(
        [
            sys.executable,
            "proot-distro.py",
            "install",
            final_path,
            "--name",
            name,
        ],
        check=True,
        cwd=REPO_ROOT,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m nethunter.install_oci",
        description=(
            "Download a verified NetHunter OCI tarball from the latest "
            "release and install it as a container."
        ),
    )
    parser.add_argument(
        "--arch",
        default=None,
        help=(
            "target architecture (aarch64, arm, i686 or x86_64); "
            "defaults to the detected machine architecture"
        ),
    )
    parser.add_argument(
        "--name",
        default=DEFAULT_NAME,
        help=f"container name to install (default: {DEFAULT_NAME})",
    )
    parser.add_argument(
        "--base-url",
        default=RELEASE_BASE,
        help="base URL hosting SHA256SUMS and the OCI tarball",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the install-oci command line interface."""
    args = _build_parser().parse_args(argv)
    try:
        arch = args.arch if args.arch is not None else pd_arch()
        install_oci(
            DEFAULT_DEST_DIR,
            arch,
            name=args.name,
            base_url=args.base_url,
        )
    except KeyboardInterrupt:
        message.crit_error("Aborted by user.")
        return 130
    except ContainerExists as exc:
        message.crit_error(str(exc))
        return 1
    except Exception as exc:
        detail = str(exc) or type(exc).__name__
        message.crit_error(f"Could not install NetHunter image: {detail}")
        return 1
    message.log_info(
        f"Installed NetHunter container {args.name!r} ({arch})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
