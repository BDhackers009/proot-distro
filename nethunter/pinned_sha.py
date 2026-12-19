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

"""Read the committed NetHunter rootfs SHA-256 pins.

The updater workflow refreshes nethunter/pinned-sha.json from Kali's
SHA256SUMS index. Consumers use a pinned digest when present; when a pin
is absent or malformed they fall back to the live SHA256SUMS lookup
rather than accept an unverified rootfs.
"""

import json
import re
from typing import Optional

__all__ = ("read_pinned_sha",)

_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")


def read_pinned_sha(path: str, arch: str) -> Optional[str]:
    """Return the pinned SHA-256 for *arch* from the JSON file at *path*.

    The file is a JSON object mapping architecture names to digests. A
    value is returned only when it is a string of exactly 64 hexadecimal
    characters. A missing or unreadable file, invalid JSON, a non-object
    top level, an unknown architecture, or a malformed digest all return
    None so the caller falls back to the live SHA256SUMS lookup.
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    value = data.get(arch)
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        return None
    return value
