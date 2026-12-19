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

"""Inspect and normalize the Kali NetHunter rootfs tarball for ADD.

Upstream's build engine extracts an ADD tarball with its own reader
(proot_distro.helpers.build_engine.copy_step._extract_tar_into_dest),
which records directories, symlinks and regular files only. Hard-link
members and device/FIFO/socket members have no branch there and are
dropped silently, so the NetHunter recipe must check the tarball before
ADD and rewrite anything the extractor would lose.

inspect_tarball() reports how many hard links, special files and setuid
regular files an xz-compressed rootfs tarball contains. normalize_tarball()
rewrites it as an uncompressed tar (so ADD needs no decompressor): hard
links become regular files carrying the target's bytes, special members
are skipped, every kept member retains its original mode, and an optional
number of leading path components can be stripped (Kali's archives wrap
the rootfs in a directory such as `kali-arm64/`, which must not end up
under `/`).
"""

import copy
import os
import stat
import tarfile
import tempfile
from dataclasses import dataclass

__all__ = (
    "TarReport",
    "inspect_tarball",
    "normalize_tarball",
)


@dataclass(frozen=True)
class TarReport:
    """Counts of member kinds worth reporting before a rootfs is built.

    hardlinks is the number of hard-link members (symlinks are not counted).
    special is the number of device, FIFO, socket and other non-regular
    members. setuid is the number of regular files carrying the setuid bit;
    a hard link to such a file is not counted a second time.
    """

    hardlinks: int = 0
    special: int = 0
    setuid: int = 0


def _is_special(member: tarfile.TarInfo) -> bool:
    """Return True for member types that are neither files, links nor dirs."""
    return not (
        member.isreg()
        or member.islnk()
        or member.issym()
        or member.isdir()
    )


def inspect_tarball(path: str) -> TarReport:
    """Count hard links, special files and setuid files in *path*.

    *path* is an xz-compressed tar such as the Kali NetHunter rootfs.
    """
    hardlinks = 0
    special = 0
    setuid = 0
    with tarfile.open(path, mode="r:xz") as tf:
        for member in tf:
            if member.islnk():
                hardlinks += 1
            elif _is_special(member):
                special += 1
            elif member.isreg() and member.mode & stat.S_ISUID:
                setuid += 1
    return TarReport(
        hardlinks=hardlinks,
        special=special,
        setuid=setuid,
    )


def _drop_pax_keys(info, *keys):
    """Remove stale PAX overrides from *info* after rewriting its header."""
    pax_headers = dict(info.pax_headers)
    for key in keys:
        pax_headers.pop(key, None)
    info.pax_headers = pax_headers


def _strip_member_name(name: str, count: int) -> str:
    """Remove the first *count* path components from tar member *name*.

    Leading `./` components and empty separators are ignored when counting
    components. Returns an empty string when *name* has fewer components.
    """
    parts = name.split("/")
    index = 0
    removed = 0
    while index < len(parts) and removed < count:
        part = parts[index]
        index += 1
        if part in ("", "."):
            continue
        removed += 1
    if removed < count:
        return ""
    return "/".join(part for part in parts[index:] if part not in ("", "."))


def _rewritten_info(info, name):
    """Return a copy of *info* with a new member *name* and no stale PAX path."""
    renamed = copy.copy(info)
    renamed.name = name
    _drop_pax_keys(renamed, "path")
    return renamed


def _promote_hardlink(tf, member):
    """Return a regular-file TarInfo and source for hard-link *member*.

    The source file object holds the target's bytes; the new TarInfo keeps
    the link member's original mode but is a plain regular file with the
    target's size and no link target, including in PAX headers.
    """
    try:
        source = tf.extractfile(member)
    except KeyError as exc:
        raise tarfile.ReadError(
            f"Hard link {member.name!r} points to missing target "
            f"{member.linkname!r}"
        ) from exc
    if source is None:
        raise tarfile.ReadError(
            f"Hard link {member.name!r} has no readable target "
            f"{member.linkname!r}"
        )
    size = source.seek(0, os.SEEK_END)
    source.seek(0)
    info = copy.copy(member)
    info.type = tarfile.REGTYPE
    info.linkname = ""
    info.size = size
    _drop_pax_keys(info, "linkpath", "size")
    return info, source


def normalize_tarball(src: str, dst: str, *,
                      strip_components: int = 0) -> str:
    """Rewrite rootfs tarball *src* as an uncompressed tar at *dst*.

    Directories, symlinks and regular files are copied with their original
    mode. Hard links are written as regular files containing the target's
    bytes with the link's original mode, since ADD's extractor has no
    hard-link branch. Device, FIFO and socket members are skipped. Stale
    PAX `size` or `linkpath` overrides are dropped wherever the rewritten
    header disagrees with them, so the output cannot be corrupted by a
    crafted extended header.

    *strip_components* removes that many leading path components from each
    member name, so a rootfs wrapped in a directory such as `kali-arm64/`
    unpacks at `/`. Members that become empty, including the wrapper
    directory itself, are skipped. A rewritten member drops any stale PAX
    `path` header. Raises ValueError when *strip_components* is negative
    or not an integer.

    The output is written to a temporary file beside *dst* and moved into
    place with os.replace only when complete, so a failure never leaves a
    partial tarball or removes an existing *dst*. Returns *dst*.
    """
    if (
        isinstance(strip_components, bool)
        or not isinstance(strip_components, int)
        or strip_components < 0
    ):
        raise ValueError("strip_components must be a non-negative integer")
    directory = os.path.dirname(dst) or os.curdir
    with tarfile.open(src, mode="r:xz") as source_tar:
        fd, temp = tempfile.mkstemp(dir=directory, suffix=".tmp")
        os.close(fd)
        published = False
        try:
            with tarfile.open(temp, mode="w") as out:
                for member in source_tar:
                    output_name = None
                    if strip_components:
                        output_name = _strip_member_name(
                            member.name, strip_components,
                        )
                        if not output_name:
                            continue
                    if member.isdir() or member.issym():
                        info = copy.copy(member)
                        if output_name is not None:
                            info.name = output_name
                            _drop_pax_keys(info, "path")
                        info.size = 0
                        _drop_pax_keys(info, "size")
                        out.addfile(info)
                    elif member.isreg():
                        source = source_tar.extractfile(member)
                        if source is None:
                            continue
                        info = (
                            _rewritten_info(member, output_name)
                            if output_name is not None else member
                        )
                        with source:
                            out.addfile(info, source)
                    elif member.islnk():
                        info, source = _promote_hardlink(
                            source_tar, member
                        )
                        if output_name is not None:
                            info.name = output_name
                            _drop_pax_keys(info, "path")
                        with source:
                            out.addfile(info, source)
                    else:
                        continue
            os.replace(temp, dst)
            published = True
            return dst
        finally:
            if not published:
                try:
                    os.unlink(temp)
                except FileNotFoundError:
                    pass
