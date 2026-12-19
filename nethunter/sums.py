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

"""Parse the Kali NetHunter SHA256SUMS index.

Kali publishes one line per rootfs tarball in the usual sha256sum format:
a 64-hex digest, whitespace, and the file name. A leading '*' marks binary
mode and is accepted. A name that is renamed or absent from the file must
fail loudly: silently skipping verification would install an unverified
rootfs.
"""

import re

__all__ = (
    "ARCH_FILES",
    "ChecksumNotFound",
    "expected_sha256",
)

# Architecture names as reported by platform.machine() and used by the
# NetHunter rootfs filenames.
ARCH_FILES = {
    "aarch64": "kali-nethunter-rootfs-minimal-arm64.tar.xz",
    "arm": "kali-nethunter-rootfs-nano-armhf.tar.xz",
    "x86_64": "kali-nethunter-rootfs-minimal-amd64.tar.xz",
    "i686": "kali-nethunter-rootfs-minimal-i386.tar.xz",
}

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class ChecksumNotFound(ValueError):
    """SHA256SUMS has no valid digest line for the requested file name."""


def expected_sha256(sums_text: str, filename: str) -> str:
    """Return the first valid SHA-256 digest for *filename* in *sums_text*.

    Each line is split on whitespace; the digest is the first field and the
    file name the second, after stripping an optional leading '*'. Lines for
    other files and lines whose first field is not 64 hex characters are
    skipped. Raises ChecksumNotFound when no matching line exists, so a
    renamed or missing entry never produces an empty or wrong digest.
    """
    for line in sums_text.splitlines():
        fields = line.split()
        if len(fields) < 2:
            continue
        digest = fields[0]
        name = fields[1]
        if name.startswith("*"):
            name = name[1:]
        if name != filename:
            continue
        if not _SHA256_RE.fullmatch(digest):
            continue
        return digest
    raise ChecksumNotFound(
        f"No SHA-256 entry for {filename!r} in SHA256SUMS"
    )
