#
# NetHunter container theme for PRoot-Distro - Kali NetHunter extension.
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

"""NetHunter container theme for PRoot-Distro.

DISPLAY_NAME is the CLI/project name (PRoot-Distro) and CONTAINER_NAME
is the separate container-side theme name (NetHunter Distro) used by the
image prompt and MOTD, not the CLI display name. This is
presentation only. The palette maps symbolic message.C keys to escaping
sequences that already exist in message._COLORS, so message._COLOR_RE
still recognizes them, and apply() writes them into the live message.C
mapping without replacing it. print_banner() highlights the word Kali in
the tagline with BGREEN when colors are enabled; BANNER itself carries no
escape sequences. CANONICAL_PROGRAM_NAME is the existing display-name
seam; PROGRAM_NAME, console scripts, completions, runtime/cache paths and
guest environment variables stay upstream-compatible.
"""

import sys

from proot_distro import constants, message

__all__ = (
    "BANNER",
    "CONTAINER_NAME",
    "DISPLAY_NAME",
    "PALETTE",
    "apply",
    "print_banner",
)

DISPLAY_NAME = "PRoot-Distro"
CONTAINER_NAME = "NetHunter Distro"

PALETTE = {
    "BLUE": message._COLORS["MAGENTA"],
    "GREEN": message._COLORS["CYAN"],
    "CYAN": message._COLORS["WHITE"],
    "BGREEN": message._COLORS["BMAGENTA"],
    "UGREEN": message._COLORS["UMAGENTA"],
    "UBCYAN": message._COLORS["UBMAGENTA"],
    "ICYAN": message._COLORS["IMAGENTA"],
}

BANNER = (
    f"[ {DISPLAY_NAME} ]\n"
    "  Kali tools in a proot container for a pocket-sized lab"
)


def apply() -> None:
    """Set the display name and install the palette on message.C.

    message.C is mutated in place because callers bind the dict object
    at import time. When colors are disabled message.C holds only empty
    strings, and those entries stay empty.
    """
    constants.CANONICAL_PROGRAM_NAME = DISPLAY_NAME
    for key, sequence in PALETTE.items():
        if message.C.get(key):
            message.C[key] = sequence


def print_banner() -> None:
    """Write the banner to an interactive stderr unless quiet mode is on.

    When colors are enabled, the word Kali in the tagline is wrapped in
    the active BGREEN and RST sequences; otherwise the plain BANNER is
    written.
    """
    if message.is_quiet():
        return
    try:
        if not sys.stderr.isatty():
            return
    except (AttributeError, OSError, ValueError):
        return
    banner = BANNER
    highlight = message.C.get("BGREEN", "")
    reset = message.C.get("RST", "")
    if highlight and reset:
        banner = banner.replace("Kali", f"{highlight}Kali{reset}")
    sys.stderr.write(banner + "\n")
