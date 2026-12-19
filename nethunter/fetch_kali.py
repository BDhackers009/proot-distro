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

"""Fetch, verify and normalize the Kali NetHunter rootfs for ADD.

The build recipe consumes a local tarball, never a remote URL, because
upstream's remote ADD path has no checksum verification. This module
produces that local tarball: it resolves the SHA-256 either from an
explicit pin or from Kali's SHA256SUMS index, downloads the rootfs with
aria2c through download_verified(), falls back to upstream's urllib
downloader when aria2c is unavailable or fails, verifies the fallback
bytes against the same digest, and finally normalizes the archive into
an uncompressed tar at context_dir/nethunter-rootfs.tar.xz with the
single top-level wrapper directory (for example `kali-arm64/`) stripped
so the build's ADD lands the rootfs at `/`.

The fallback contract is strict: download_file() does not verify digests,
so this module verifies its output itself before normalization. A wrong
digest or a missing SHA256SUMS entry raises ChecksumMismatch or
ChecksumNotFound and never publishes a final file. All downloads land in
mkstemp files inside the context directory and are removed on every
failure path.

The CLI accepts --pinned to read the committed pin for the requested
architecture from nethunter/pinned-sha.json. When that file is missing,
unreadable, or has no valid entry for the architecture, the command
falls back to the live SHA256SUMS lookup.
"""

import argparse
import os
import platform
import sys
import tempfile
from typing import Optional, Sequence
from urllib.parse import urljoin

from proot_distro import message
from proot_distro.helpers.download import download_file

from nethunter.fastdownload import (
    Aria2Failure,
    download_verified,
    verify_sha256,
)
from nethunter.pinned_sha import read_pinned_sha
from nethunter.preflight import normalize_tarball
from nethunter.sums import ARCH_FILES, expected_sha256

__all__ = ("fetch_rootfs",)

DEFAULT_SUMS_URL = (
    "https://kali.download/nethunter-images/current/rootfs/SHA256SUMS"
)
PINNED_SHA_PATH = "nethunter/pinned-sha.json"
ROOTFS_FILENAME = "nethunter-rootfs.tar.xz"


def _unlink_quiet(path: str) -> None:
    """Remove a temporary file, ignoring an already-missing one."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def fetch_rootfs(
    context_dir: str,
    arch: str,
    *,
    sums_url: str = DEFAULT_SUMS_URL,
    pinned_sha: Optional[str] = None,
    fetch=download_verified,
    fallback=download_file,
) -> str:
    """Download, verify and normalize the NetHunter rootfs for *arch*.

    The tarball name is resolved from ARCH_FILES[arch] and fetched from
    the directory containing *sums_url*. The expected digest is
    *pinned_sha* when supplied; otherwise SHA256SUMS is downloaded from
    *sums_url* with *fallback* into a temporary file and parsed with
    expected_sha256().

    *fetch* downloads and verifies the tarball into a raw temporary path.
    When it raises Aria2Failure, a factual warning is logged and the
    tarball is downloaded with *fallback* instead; because the fallback
    does not verify checksums, its bytes are checked with verify_sha256()
    before use. download_verified() already emits its own retry event for
    the failed aria2 attempt, so this module does not emit a second one.

    The verified raw archive is normalized into
    context_dir/nethunter-rootfs.tar.xz as an uncompressed tar with the
    rootfs wrapper directory stripped. Returns that path. Raises
    ValueError for an unsupported architecture,
    ChecksumNotFound when SHA256SUMS has no entry for the tarball,
    ChecksumMismatch when the bytes do not match the expected digest, and
    propagates download or tar errors. Temporary files are removed on
    every failure path and no final file is published on failure.
    """
    try:
        filename = ARCH_FILES[arch]
    except KeyError:
        supported = ", ".join(sorted(ARCH_FILES))
        raise ValueError(
            f"Unsupported architecture {arch!r}; expected one of: {supported}"
        ) from None

    os.makedirs(context_dir, exist_ok=True)

    if pinned_sha is not None:
        expected = pinned_sha
    else:
        fd, sums_path = tempfile.mkstemp(
            dir=context_dir, prefix=".sha256sums-", suffix=".tmp",
        )
        os.close(fd)
        try:
            fallback(sums_url, sums_path)
            with open(sums_path, "r", encoding="utf-8",
                      errors="replace") as sums_file:
                sums_text = sums_file.read()
        finally:
            _unlink_quiet(sums_path)
        expected = expected_sha256(sums_text, filename)

    tarball_url = urljoin(sums_url, filename)
    fd, raw_path = tempfile.mkstemp(
        dir=context_dir, prefix=".nethunter-rootfs-", suffix=".tmp",
    )
    os.close(fd)
    try:
        try:
            fetch(tarball_url, raw_path, expected)
        except Aria2Failure as exc:
            message.warn(
                f"aria2c download failed ({exc}); "
                "falling back to the built-in downloader"
            )
            fallback(tarball_url, raw_path)
            verify_sha256(raw_path, expected)
        destination = os.path.join(context_dir, ROOTFS_FILENAME)
        return normalize_tarball(raw_path, destination, strip_components=1)
    finally:
        _unlink_quiet(raw_path)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m nethunter.fetch_kali",
        description=(
            "Download, verify and normalize the Kali NetHunter rootfs "
            "into the image build context."
        ),
    )
    parser.add_argument(
        "--context",
        default="images/nethunter/context",
        help="build context directory (default: images/nethunter/context)",
    )
    parser.add_argument(
        "--arch",
        default=platform.machine(),
        help="target architecture (default: platform.machine())",
    )
    parser.add_argument(
        "--pinned",
        action="store_true",
        help=(
            "use the SHA-256 pinned in nethunter/pinned-sha.json when "
            "present, otherwise resolve it from live SHA256SUMS"
        ),
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the fetch-kali command line interface."""
    args = _build_parser().parse_args(argv)
    try:
        if args.pinned:
            pinned_sha = read_pinned_sha(PINNED_SHA_PATH, args.arch)
            output = fetch_rootfs(
                args.context, args.arch, pinned_sha=pinned_sha,
            )
        else:
            output = fetch_rootfs(args.context, args.arch)
    except KeyboardInterrupt:
        message.crit_error("Aborted by user.")
        return 130
    except Exception as exc:
        detail = str(exc) or type(exc).__name__
        message.crit_error(f"Could not fetch NetHunter rootfs: {detail}")
        return 1
    message.log_info(f"Rootfs ready at {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
