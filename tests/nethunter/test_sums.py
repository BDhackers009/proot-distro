# Tests for nethunter.sums - parsing the Kali NetHunter SHA256SUMS file.
#
# SHA256SUMS is published by Kali at
# https://kali.download/nethunter-images/current/rootfs/SHA256SUMS
# with one "<64-hex>  <filename>" line per rootfs tarball.

import pytest

from nethunter.sums import ARCH_FILES, ChecksumNotFound, expected_sha256


# Snapshot of the file format Kali publishes, using the four NetHunter
# rootfs tarballs named in the spec.
EXACT_SUMS_TEXT = (
    "96aeced81a857a987715a14417af05c2934e3e19052d6151c398a1c215448b60"
    "  kali-nethunter-rootfs-minimal-arm64.tar.xz\n"
    "d4e71533880119fb2a5d8ba98832b5c8c893ccc6865a1a6776ecf1ef494ba90a"
    "  kali-nethunter-rootfs-nano-armhf.tar.xz\n"
    "612e81433fe4adfaff96743ecdf6f0caea39a7e148808b5ededc34eca1c49c1a"
    "  kali-nethunter-rootfs-minimal-amd64.tar.xz\n"
    "13cbf6fbb7d3f37b843d95d810967f4af6087ee6ba303a3da429ee4f5cde8fb2"
    "  kali-nethunter-rootfs-minimal-i386.tar.xz\n"
)


def test_arch_files_map_to_spec_tarballs():
    assert ARCH_FILES == {
        "aarch64": "kali-nethunter-rootfs-minimal-arm64.tar.xz",
        "arm": "kali-nethunter-rootfs-nano-armhf.tar.xz",
        "x86_64": "kali-nethunter-rootfs-minimal-amd64.tar.xz",
        "i686": "kali-nethunter-rootfs-minimal-i386.tar.xz",
    }


def test_expected_sha256_returns_hex_from_exact_line():
    assert expected_sha256(EXACT_SUMS_TEXT, ARCH_FILES["aarch64"]) == (
        "96aeced81a857a987715a14417af05c2934e3e19052d6151c398a1c215448b60"
    )
    assert expected_sha256(EXACT_SUMS_TEXT, ARCH_FILES["i686"]) == (
        "13cbf6fbb7d3f37b843d95d810967f4af6087ee6ba303a3da429ee4f5cde8fb2"
    )


def test_expected_sha256_missing_entry():
    with pytest.raises(ChecksumNotFound):
        expected_sha256(EXACT_SUMS_TEXT, "kali-nethunter-rootfs-renamed.tar.xz")


def test_expected_sha256_ignores_line_whose_second_field_differs():
    text = (
        "96aeced81a857a987715a14417af05c2934e3e19052d6151c398a1c215448b60"
        "  kali-nethunter-rootfs-minimal-arm64.tar.xz.sig\n"
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        "  kali-nethunter-rootfs-minimal-arm64.tar.xz\n"
    )
    assert expected_sha256(text, "kali-nethunter-rootfs-minimal-arm64.tar.xz") == (
        "a" * 64
    )


def test_expected_sha256_accepts_binary_marker_star():
    digest = "b" * 64
    text = f"{digest} *kali-nethunter-rootfs-minimal-arm64.tar.xz\n"
    assert expected_sha256(
        text, "kali-nethunter-rootfs-minimal-arm64.tar.xz"
    ) == digest


def test_expected_sha256_skips_malformed_digest_and_returns_first_match():
    good = "c" * 64
    later = "d" * 64
    name = "kali-nethunter-rootfs-minimal-arm64.tar.xz"
    text = (
        f"not-a-sha {name}\n"
        f"{'e' * 63} {name}\n"
        f"{good}  {name}\n"
        f"{later}  {name}\n"
    )
    assert expected_sha256(text, name) == good


def test_checksum_not_found_is_value_error():
    assert issubclass(ChecksumNotFound, ValueError)
