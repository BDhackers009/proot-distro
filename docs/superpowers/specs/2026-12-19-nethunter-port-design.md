# NetHunter port onto upstream PRoot-Distro v5 — design

Date: 2026-12-19
Status: approved in conversation; implementation not started

## Intent

`bdhackers009/proot-distro` is a NetHunter-only Bash fork of
`termux/proot-distro` at v3.9.1 (2023-04-06). It is 54 commits ahead and
963 commits behind upstream v5.11.0 (2026-12-01). Upstream dropped the
shell `distro-plugins` system that our Kali work lives in, so a merge is
not possible. We want the upstream code base, our fast aria2 download,
our NetHunter image, and an identity that is clearly our own.

## Goals

- Install Kali NetHunter on upstream v5 with SHA256 verification and the
  aria2-accelerated download our users rely on.
- Give the tool and the installed container a distinct visual identity.
- Stay close enough to upstream to keep taking future fixes.

## Non-goals

- Do not restore or reimplement the old Bash plugin system.
- Do not reimplement OCI registry handling, sessions, or the build engine.
- Do not copy official NetHunter or Termux logos, artwork, slogans or
  command branding. "Not a copycat" is the point of the theme work.
- Do not make aria2 a hard dependency for anyone who does not want it.

## Constraints

- Upstream is Python 3.9+, standard library only at runtime. Its
  `helpers/download.py:download_file()` uses urllib with atomic writes,
  TLS/redirect policy, retries and a progress bar.
- Our aria2 download today is one call in the old `proot-distro.sh:641`:
  `aria2c --console-log-level=warn --no-conf -x6 -s6 -k1M -d CACHE -o FILE.tmp URL`,
  then SHA256 check against `TARBALL_SHA256`, then use of the cached file.
- Upstream has no theme hook: colors are a fixed map in
  `proot_distro/message.py`, help text is in `commands/help/pages.py`,
  and `PD_FORCE_NO_COLORS` disables color.
- A plain rootfs tarball install gets no `manifest.json`: `reset` and
  `run` do not work. An OCI image does get one.
- Upstream `build` supports `FROM scratch`, `ADD <local tarball> /` with
  automatic extraction, `RUN` through proot, `--tag`, `-o` OCI tarball
  and `--install-as NAME`.
- Kali SHA source: `https://kali.download/nethunter-images/current/rootfs/SHA256SUMS`;
  per-arch tarballs: `kali-nethunter-rootfs-minimal-arm64.tar.xz` (aarch64),
  `kali-nethunter-rootfs-nano-armhf.tar.xz` (arm),
  `kali-nethunter-rootfs-minimal-amd64.tar.xz` (x86_64),
  `kali-nethunter-rootfs-minimal-i386.tar.xz` (i686).
- Upstream is GPL-3; keep license notices and attribute upstream work.

## Approaches

1. **Fork forward with thin extension seams (chosen).** Branch
   `kali/v5-port` from upstream v5.11.0. Add an aria2 adapter, a Kali
   image recipe, and a theme layer. Cost: modest glue code. Benefit:
   upstream fixes and future releases remain mergeable.
2. Stay on the v3.9.1 Bash fork and backport fixes by hand. Rejected:
   hundreds of commits of manual work and an unsupported base.
3. Ship only an OCI image and theme package on top of stock upstream.
   Rejected: no aria2 in the install path and no CLI identity.

## How it gets built

### Repository

- New checkout `<repo>` (`<repo-parent>/nethunter-proot-distro`).
- `origin` remote points at `bdhackers009/proot-distro`; `upstream` at
  `termux/proot-distro`; branch from v5.11.0.
- Old `our-proot-distro` stays as a behavior reference only, read-only.
- Extensions live in a compact `nethunter/` area; changes to upstream
  files stay small and marked so merges are obvious.

### Downloader

- `nethunter/fastdownload.py` exposes an aria2 download that writes to a
  temporary file, checks the expected SHA256, and atomically renames the
  verified file into place. It removes the temp file on any failure.
- Canonical install path: a `fetch-kali` step downloads the verified
  tarball into the local build context, and the Dockerfile uses
  `ADD <local tarball> /`. Upstream's remote `ADD <url>` path
  (`copy_step.py:_copy_url`) has no checksum check and bypasses
  `download_file()`, so the recipe must not use it. A separate narrow
  hook in `helpers/download.py` may accelerate `install <url>`, but the
  recipe does not depend on that hook.
- The adapter must keep upstream's output plumbing: progress, log_info /
  log_retry, `--quiet`, and log capture for API callers. Tests cover this
  parity, not just the bytes on disk.
- Keep aria2 on TLS with normal CA verification and refuse plaintext
  redirects; opt-in insecure behavior only where upstream already allows
  it. If aria2 fails, warn and fall back to the upstream downloader so a
  missing or broken optional tool cannot break installation.
- Multi-connection speed assumes the server supports range requests;
  degrade gracefully to a single connection if it does not.

### Kali NetHunter image

- Preflight the tarball: inspect member types for hard links, setuid bits,
  device/FIFO/socket entries, xattrs and capabilities. If anything the
  upstream tar extractor drops is essential, normalize the tarball into
  the build context before `ADD`. Do not patch upstream's build engine
  unless that normalization proves impossible.
- `images/nethunter/Dockerfile`: `FROM scratch`, `ADD <rootfs tarball> /`
  (automatic extraction), then the setup steps from our old `kali.sh`
  (shell, timezone, apt sources, remove `kali-motd`).
- Build with `proot-distro build --tag <our tag> --install-as kali`, or
  emit an OCI tarball with `-o` for distribution. OCI rather than a plain
  tarball so `reset` and `run` keep working.
- Port the SHA updater workflow: read `SHA256SUMS`, patch the expected
  hash used by the build (a Dockerfile `ARG` or a small checksum file),
  verify with `sha256sum`, and open a PR when it changes.

### Theme

- CLI: `nethunter/theme.py` supplies our palette and banner; the CLI
  display name stays `PRoot-Distro`. Small hooks in `message.py` and
  `commands/help/pages.py` apply our palette and help text.
  `PD_FORCE_NO_COLORS` must still work. Original artwork and wording only;
  no official NetHunter or Termux assets.
- Container: our own `/etc/profile.d/` prompt and MOTD use the
  container-side theme name `NetHunter Distro`; `theme.CONTAINER_NAME`
  records it. They are authored for this project, not copied from
  official NetHunter.

### Verification

- Unit tests for the aria2 adapter: success, checksum mismatch, missing
  aria2c, non-zero exit, temp-file cleanup, fallback to urllib, and
  output/quiet/event parity with `download_file()`.
- Smoke test runs on the owner's Termux device over SSH: Android 15
  aarch64, Python 3.14.10, with `proot`, `aria2c` and `proot-distro`
  installed and network access to kali.download. Build the image, install
  as `kali`, confirm `login`, `reset` and `run` work and the theme files
  are present. This workspace is Windows, so no local proot test is
  possible. Use a dedicated smoke script: upstream's conftest refuses to
  run under Termux, and its live tests are opt-in with `RUN_LIVE_TESTS=1`.
- Theme test: CLI output snapshot with color enabled and disabled.
- Run upstream's test suites after every change to a shared file.

## Settled by the builder check

- aria2 speeds the `fetch-kali` prefetch; the Dockerfile consumes a local
  tarball, never `ADD <url>`. A separate `download_file()` hook is
  optional and not on the critical path.
- Output plumbing parity with upstream is required, not optional.
- Hard links, setuid bits and special files are checked before the build;
  normalize the tarball rather than patching upstream's build engine.
- End-to-end verification runs on the owner's Termux device over SSH.
- The identity is display-only. `PROGRAM_NAME`, packaging, console
  scripts, completions and user-state paths stay upstream-compatible.
  Owner decided the project and CLI display name stays `PRoot-Distro`;
  `NetHunter Distro` is only the container-side theme name used by the
  prompt and MOTD. Our palette and container prompt/MOTD remain the
  distinct theme.

## OCI-first delivery (owner decision)

Measured on the owner's Termux device: a full no-cache image build takes
388 seconds, while installing a local OCI tarball takes 26 seconds. The
primary distribution path is therefore per-architecture OCI tarballs
(about 242 MB each for `aarch64`, `arm`, `i686` and `x86_64`) built by
`.github/workflows/build-oci.yml` on ubuntu runners with `proot`, `aria2`
and `qemu-user-static`, then published to GitHub Releases with a
`SHA256SUMS` index.

On devices, `python -m nethunter.install_oci` downloads `SHA256SUMS` and
the matching `nethunter-<arch>.oci.tar` from the repository's
`releases/latest/download` URL with aria2c (falling back to the built-in
downloader), verifies SHA-256 before publishing to its final path, and
installs the image as `kali` with `proot-distro.py install <tarball>
--name kali`. It needs about 1.2 GB free storage and no root; OCI manifest
support keeps `login`, `reset` and `run` working. The on-device
`fetch_kali` + `build` recipe remains for rebuilding from source.

## Open decisions (owner)

- Image tag / registry and whether the built image is published or built
  locally by users. Resolved for distribution: publish per-arch OCI
  tarballs as GitHub release assets (`nethunter-<arch>.oci.tar` plus
  `SHA256SUMS`); the local `nethunter:local` build recipe stays for
  rebuilding.
