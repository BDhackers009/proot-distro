# NetHunter Distro image recipe

Build the Kali-based NetHunter Distro image as a local OCI image and install
it as the container named `kali`.

## Requirements

- Python 3.9 or newer, with this checkout on `sys.path` (or the package
  installed).
- `proot` and the `proot-distro` command available on `PATH`.
- `aria2c` is optional. When it is present `fetch_kali` uses it with
  checksum verification; when it is missing or fails, the built-in
  downloader is used and its bytes are still verified before the tarball
  is accepted.

## Build and install

Run these commands from the repository root:

```bash
python -m nethunter.fetch_kali --context images/nethunter/context --arch aarch64
cd images/nethunter && proot-distro build -f Dockerfile . --tag nethunter:local --install-as kali
proot-distro login kali
```

`--arch` selects the rootfs for the device: `aarch64` (the command above),
`arm`, `x86_64` or `i686`. Pass `--pinned` to verify against the digest in
`nethunter/pinned-sha.json` when one is pinned for that architecture;
without a valid pin the command resolves the digest from live `SHA256SUMS`.
The build defaults to `TIMEZONE=UTC`; pass `--build-arg TIMEZONE=Area/City`
to `proot-distro build` to change the container timezone.

## Smoke test prerequisites

The end-to-end smoke script at `tests/nethunter/smoke_vps.sh` builds and
checks the image on a remote host over SSH. It connects through the `hermes`
SSH alias using key-based authentication and stores no password. The remote
host needs:

- `aria2c` on `PATH`, so the smoke exercises the aria2 download path.
- A `proot` binary that actually runs on the host kernel. Ubuntu's packaged
  `5.1.0` segfaulted on the test kernel; a current `termux/proot` build was
  required.

## Why an OCI image instead of a plain tarball

The recipe is built with `proot-distro build` into an OCI image tagged
`nethunter:local`, then installed as `kali`. A plain rootfs tarball unpacked
directly has no `manifest.json`, so `proot-distro reset` and
`proot-distro run` cannot manage that container. Keeping the image format
preserves the manifest and container lifecycle commands.

`fetch_kali` downloads the rootfs, verifies its SHA-256 against Kali's
`SHA256SUMS`, and normalizes the archive for extraction into
`images/nethunter/context/`: the top-level directory in Kali's archive
(for example `kali-arm64/`) is stripped so the tarball unpacks at `/`.
The Dockerfile only uses a local `ADD` from
that directory. It never uses a remote `ADD <url>`, because the build
engine's remote `ADD` path has no checksum verification.

The image adds the container theme files: the interactive prompt at
`/etc/profile.d/00-nethunter-brand.sh` and the login message at `/etc/motd`.
Both use original wording authored for this project.
