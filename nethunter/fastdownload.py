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

"""Accelerated, checksum-verified downloading through aria2c.

aria2c is optional: a missing or failing binary raises Aria2Failure so the
caller can fall back to the standard library downloader. There is no
fallback here, because a download that skips verification must never be
published.

The download always lands in a mkstemp file next to the destination. aria2c
overwrites that pre-created file (--allow-overwrite=true), the SHA-256 is
checked with hashlib, and only a verified file is moved into place with
os.replace(). Any failure unlinks the temporary file, and aria2c's
`<temp>.aria2` control sidecar is unlinked on every exit path, so a partial
or tampered download can never be mistaken for a finished one.
"""

import hashlib
import os
import subprocess
import tempfile

from proot_distro import message

__all__ = (
    "Aria2Failure",
    "ChecksumMismatch",
    "download_verified",
    "verify_sha256",
)

_READ_BLOCK = 1 << 20


class Aria2Failure(RuntimeError):
    """aria2c is missing or exited unsuccessfully."""


class ChecksumMismatch(ValueError):
    """A file's SHA-256 digest differs from the expected one."""


def verify_sha256(path: str, expected: str) -> None:
    """Raise ChecksumMismatch unless *path* hashes to *expected*.

    The digest is streamed in blocks so large rootfs archives do not need
    to be loaded into memory. Hex comparison is case-insensitive.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(_READ_BLOCK), b""):
            digest.update(block)
    actual = digest.hexdigest()
    wanted = expected.strip().lower()
    if actual != wanted:
        raise ChecksumMismatch(
            f"SHA-256 mismatch for {os.path.basename(path)}: "
            f"expected {wanted}, got {actual}"
        )


def _unlink_quietly(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _aria2_command(aria2c, url, directory, filename, connections, chunk):
    cmd = [
        aria2c,
        "--no-conf",
        "--console-log-level=warn",
        # Known deviation: aria2c can still follow an HTTPS-to-HTTP redirect
        # with certificate checks on, and unlike upstream download_file()
        # this adapter cannot refuse the downgrade. SHA-256 verification
        # before publish keeps integrity intact, so the gap is recorded
        # rather than treated as an omission.
        "--check-certificate=true",
        "--allow-overwrite=true",
        f"-x{connections}",
        f"-s{connections}",
        f"-k{chunk}",
        "-d",
        directory,
        "-o",
        filename,
    ]
    if message.is_quiet():
        cmd.append("--quiet=true")
    cmd.append(url)
    return cmd


def download_verified(
    url: str,
    dest: str,
    expected_sha256: str,
    *,
    aria2c: str = "aria2c",
    connections: int = 6,
    chunk: str = "1M",
) -> str:
    """Download *url* with aria2c, verify SHA-256, and publish *dest*.

    The file is fetched into a temporary file with a '.tmp' suffix in the
    destination directory, verified against *expected_sha256*, and moved to
    *dest* with os.replace only after the digest matches. Returns *dest*.
    Raises Aria2Failure when aria2c cannot run or exits non-zero, and
    ChecksumMismatch when the downloaded bytes do not match. The temporary
    file is removed on every failure path, and aria2c's `<temp>.aria2`
    control sidecar is removed on every exit path.
    """
    directory = os.path.dirname(dest) or os.curdir
    fd, temp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    os.close(fd)
    published = False
    try:
        cmd = _aria2_command(
            aria2c, url, directory, os.path.basename(temp),
            connections, chunk,
        )
        message.log_info(f"Downloading {url} with aria2c")
        try:
            result = subprocess.run(cmd, check=False)
        except OSError as exc:
            message.log_retry(
                "aria2c is unavailable; retrying with the built-in downloader"
            )
            raise Aria2Failure(f"aria2c could not be started: {exc}") from exc
        if result.returncode != 0:
            message.log_retry(
                f"aria2c exited with status {result.returncode}; "
                "retrying with the built-in downloader"
            )
            raise Aria2Failure(
                f"aria2c exited with status {result.returncode}"
            )
        verify_sha256(temp, expected_sha256)
        os.replace(temp, dest)
        published = True
        return dest
    finally:
        _unlink_quietly(temp + ".aria2")
        if not published:
            _unlink_quietly(temp)
