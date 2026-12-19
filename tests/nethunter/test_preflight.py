# Tests for nethunter.preflight - inspecting and normalizing the rootfs
# tarball before the image recipe hands it to ADD.
#
# The synthetic archives are built in tmp_path; no real NetHunter rootfs is
# needed. The main fixture mirrors the member kinds that matter: a setuid
# regular file, a hard link to it, a FIFO, a symlink and a directory.

import io
import posixpath
import tarfile

import pytest

from nethunter.preflight import TarReport, inspect_tarball, normalize_tarball

PAYLOAD = b"#!/bin/sh\necho nethunter\n"


def _add_bytes(tf, name, data, mode=0o644):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = mode
    tf.addfile(info, io.BytesIO(data))


def _build_rootfs_tar(path):
    with tarfile.open(str(path), "w:xz") as tf:
        directory = tarfile.TarInfo("usr")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        tf.addfile(directory)

        _add_bytes(tf, "usr/suid-tool", PAYLOAD, 0o4755)

        link = tarfile.TarInfo("usr/suid-tool-link")
        link.type = tarfile.LNKTYPE
        link.linkname = "usr/suid-tool"
        link.mode = 0o4755
        tf.addfile(link)

        fifo = tarfile.TarInfo("run/fifo")
        fifo.type = tarfile.FIFOTYPE
        fifo.mode = 0o640
        tf.addfile(fifo)

        symlink = tarfile.TarInfo("usr/suid-tool-sym")
        symlink.type = tarfile.SYMTYPE
        symlink.linkname = "suid-tool"
        symlink.mode = 0o777
        tf.addfile(symlink)
    return str(path)


def test_inspect_tarball_counts_hardlinks_special_and_setuid(tmp_path):
    src = _build_rootfs_tar(tmp_path / "rootfs.tar.xz")

    report = inspect_tarball(src)

    assert isinstance(report, TarReport)
    assert (report.hardlinks, report.special, report.setuid) == (1, 1, 1)
    assert isinstance(report.hardlinks, int)
    assert isinstance(report.special, int)
    assert isinstance(report.setuid, int)


def test_normalize_preserves_hardlink_content_and_modes(tmp_path):
    src = _build_rootfs_tar(tmp_path / "rootfs.tar.xz")
    dst = tmp_path / "rootfs.tar"

    assert normalize_tarball(src, str(dst)) == str(dst)

    # "r:" reads an uncompressed tar only, so opening it also proves the
    # output carries no compression that ADD would have to understand.
    with tarfile.open(str(dst), "r:") as tf:
        members = {member.name: member for member in tf.getmembers()}

        link = members["usr/suid-tool-link"]
        assert link.isreg()
        assert not link.islnk()
        assert link.mode == 0o4755
        assert link.linkname == ""
        assert tf.extractfile(link).read() == PAYLOAD

        original = members["usr/suid-tool"]
        assert original.isreg()
        assert original.mode == 0o4755
        assert tf.extractfile(original).read() == PAYLOAD

        symlink = members["usr/suid-tool-sym"]
        assert symlink.issym()
        assert symlink.linkname == "suid-tool"
        assert symlink.mode == 0o777

        directory = members["usr"]
        assert directory.isdir()
        assert directory.mode == 0o755

        assert "run/fifo" not in members
        assert not any(member.isfifo() for member in members.values())


def test_inspect_and_normalize_skip_devices_fifo_and_socket(tmp_path):
    src = tmp_path / "special.tar.xz"
    with tarfile.open(str(src), "w:xz") as tf:
        _add_bytes(tf, "keep", b"keep", 0o600)
        for name, kind in (
            ("dev/fifo", tarfile.FIFOTYPE),
            ("dev/char", tarfile.CHRTYPE),
            ("dev/block", tarfile.BLKTYPE),
            ("dev/socket", b"s"),
        ):
            info = tarfile.TarInfo(name)
            info.type = kind
            info.mode = 0o660
            tf.addfile(info)

    report = inspect_tarball(str(src))
    assert (report.hardlinks, report.special, report.setuid) == (0, 4, 0)

    dst = tmp_path / "normalized.tar"
    assert normalize_tarball(str(src), str(dst)) == str(dst)
    with tarfile.open(str(dst), "r:") as tf:
        assert [member.name for member in tf.getmembers()] == ["keep"]


def test_normalize_drops_stale_pax_size_from_promoted_hardlink(tmp_path):
    src = tmp_path / "pax-size.tar.xz"
    with tarfile.open(str(src), "w:xz") as tf:
        _add_bytes(tf, "usr/suid-tool", PAYLOAD, 0o4755)
        link = tarfile.TarInfo("usr/suid-tool-link")
        link.type = tarfile.LNKTYPE
        link.linkname = "usr/suid-tool"
        link.mode = 0o4755
        link.pax_headers = {"size": "4096"}
        tf.addfile(link)

    dst = tmp_path / "normalized.tar"
    assert normalize_tarball(str(src), str(dst)) == str(dst)

    with tarfile.open(str(dst), "r:") as tf:
        link = tf.getmember("usr/suid-tool-link")
        assert link.isreg()
        assert link.size == len(PAYLOAD)
        assert "size" not in link.pax_headers
        assert tf.extractfile(link).read() == PAYLOAD


def test_normalize_drops_stale_pax_size_from_directory_and_symlink(tmp_path):
    src = tmp_path / "pax-size-links.tar.xz"
    with tarfile.open(str(src), "w:xz") as tf:
        directory = tarfile.TarInfo("usr")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        directory.pax_headers = {"size": "4096"}
        tf.addfile(directory)
        symlink = tarfile.TarInfo("usr/link")
        symlink.type = tarfile.SYMTYPE
        symlink.linkname = "target"
        symlink.mode = 0o777
        symlink.pax_headers = {"size": "4096"}
        tf.addfile(symlink)

    dst = tmp_path / "normalized.tar"
    assert normalize_tarball(str(src), str(dst)) == str(dst)

    with tarfile.open(str(dst), "r:") as tf:
        directory = tf.getmember("usr")
        assert directory.isdir()
        assert directory.size == 0
        assert "size" not in directory.pax_headers
        symlink = tf.getmember("usr/link")
        assert symlink.issym()
        assert symlink.linkname == "target"
        assert symlink.size == 0
        assert "size" not in symlink.pax_headers


def test_normalize_strips_wrapper_directory_and_stale_pax_path(tmp_path):
    src = tmp_path / "wrapped.tar.xz"
    with tarfile.open(
        str(src), "w:xz", format=tarfile.PAX_FORMAT,
    ) as tf:
        wrapper = tarfile.TarInfo("kali-arm64")
        wrapper.type = tarfile.DIRTYPE
        wrapper.mode = 0o755
        tf.addfile(wrapper)

        usr = tarfile.TarInfo("kali-arm64/usr")
        usr.type = tarfile.DIRTYPE
        usr.mode = 0o755
        tf.addfile(usr)

        directory = tarfile.TarInfo("kali-arm64/usr/bin")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        tf.addfile(directory)

        tool = tarfile.TarInfo("kali-arm64/usr/bin/tool")
        tool.size = len(PAYLOAD)
        tool.mode = 0o4755
        tool.pax_headers = {"path": "kali-arm64/usr/bin/tool"}
        tf.addfile(tool, io.BytesIO(PAYLOAD))

        link = tarfile.TarInfo("kali-arm64/usr/bin/tool-link")
        link.type = tarfile.LNKTYPE
        link.linkname = "kali-arm64/usr/bin/tool"
        link.mode = 0o4755
        tf.addfile(link)

        symlink = tarfile.TarInfo("kali-arm64/usr/bin/tool-sym")
        symlink.type = tarfile.SYMTYPE
        symlink.linkname = "tool"
        symlink.mode = 0o777
        tf.addfile(symlink)

    dst = tmp_path / "normalized.tar"
    assert normalize_tarball(
        str(src), str(dst), strip_components=1,
    ) == str(dst)

    with tarfile.open(str(dst), "r:") as tf:
        members = {member.name: member for member in tf.getmembers()}
        assert sorted(members) == [
            "usr",
            "usr/bin",
            "usr/bin/tool",
            "usr/bin/tool-link",
            "usr/bin/tool-sym",
        ]
        assert "path" not in members["usr/bin/tool"].pax_headers
        assert tf.extractfile(members["usr/bin/tool"]).read() == PAYLOAD
        link = members["usr/bin/tool-link"]
        assert link.isreg() and link.mode == 0o4755
        assert tf.extractfile(link).read() == PAYLOAD
        symlink = members["usr/bin/tool-sym"]
        assert symlink.issym()
        assert symlink.linkname == "tool"
        assert symlink.mode == 0o777


def test_strip_wrapper_leaves_symlink_linknames_verbatim(tmp_path):
    # Stripping rewrites symlink member names only; link targets are copied
    # verbatim. A relative target stays relative so it resolves next to the
    # moved symlink, while an absolute target stays absolute and resolves
    # from `/`, even when it carries the stripped wrapper prefix. Rewriting
    # targets with the same strip rule would silently redirect these links.
    src = tmp_path / "wrapped-symlinks.tar.xz"
    with tarfile.open(str(src), "w:xz") as tf:
        for name in ("kali-arm64", "kali-arm64/usr", "kali-arm64/usr/bin"):
            directory = tarfile.TarInfo(name)
            directory.type = tarfile.DIRTYPE
            directory.mode = 0o755
            tf.addfile(directory)

        tool = tarfile.TarInfo("kali-arm64/usr/bin/tool")
        tool.size = len(PAYLOAD)
        tool.mode = 0o755
        tf.addfile(tool, io.BytesIO(PAYLOAD))

        targets = {
            "kali-arm64/usr/bin/rel-sym": "tool",
            "kali-arm64/usr/bin/abs-sym": "/usr/bin/tool",
            "kali-arm64/usr/bin/prefixed-abs-sym": (
                "/kali-arm64/usr/bin/tool"
            ),
            "kali-arm64/usr/bin/prefixed-rel-sym": (
                "kali-arm64/usr/bin/tool"
            ),
        }
        for name, target in targets.items():
            symlink = tarfile.TarInfo(name)
            symlink.type = tarfile.SYMTYPE
            symlink.linkname = target
            symlink.mode = 0o777
            tf.addfile(symlink)

    dst = tmp_path / "normalized.tar"
    assert normalize_tarball(
        str(src), str(dst), strip_components=1,
    ) == str(dst)

    with tarfile.open(str(dst), "r:") as tf:
        members = {member.name: member for member in tf.getmembers()}

    assert sorted(members) == [
        "usr",
        "usr/bin",
        "usr/bin/abs-sym",
        "usr/bin/prefixed-abs-sym",
        "usr/bin/prefixed-rel-sym",
        "usr/bin/rel-sym",
        "usr/bin/tool",
    ]
    for name, target in (
        ("usr/bin/rel-sym", "tool"),
        ("usr/bin/abs-sym", "/usr/bin/tool"),
        ("usr/bin/prefixed-abs-sym", "/kali-arm64/usr/bin/tool"),
        ("usr/bin/prefixed-rel-sym", "kali-arm64/usr/bin/tool"),
    ):
        symlink = members[name]
        assert symlink.issym()
        assert symlink.linkname == target

    rel_target = members["usr/bin/rel-sym"].linkname
    assert not posixpath.isabs(rel_target)
    assert posixpath.normpath(posixpath.join(
        "/usr/bin", rel_target,
    )) == "/usr/bin/tool"

    for name, resolved in (
        ("usr/bin/abs-sym", "/usr/bin/tool"),
        ("usr/bin/prefixed-abs-sym", "/kali-arm64/usr/bin/tool"),
    ):
        abs_target = members[name].linkname
        assert posixpath.isabs(abs_target)
        assert posixpath.normpath(posixpath.join("/", abs_target)) == resolved


@pytest.mark.parametrize("value", [-1, True, "1", 1.5])
def test_normalize_rejects_invalid_strip_components(tmp_path, value):
    src = _build_rootfs_tar(tmp_path / "rootfs.tar.xz")
    dst = tmp_path / "normalized.tar"

    with pytest.raises(ValueError):
        normalize_tarball(src, str(dst), strip_components=value)

    assert not dst.exists()


def test_normalize_failure_keeps_existing_dst_and_removes_temp(tmp_path):
    src = tmp_path / "dangling.tar.xz"
    with tarfile.open(str(src), "w:xz") as tf:
        link = tarfile.TarInfo("dangling")
        link.type = tarfile.LNKTYPE
        link.linkname = "missing"
        link.mode = 0o644
        tf.addfile(link)

    dst = tmp_path / "rootfs.tar"
    dst.write_bytes(b"previous")

    with pytest.raises(tarfile.TarError):
        normalize_tarball(str(src), str(dst))

    assert dst.read_bytes() == b"previous"
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []
