# NetHunter Port Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put our NetHunter rootfs, fast aria2 download and our own display identity on top of upstream PRoot-Distro v5.11.0 without breaking upstream behavior.

**Architecture:** Fork forward from v5.11.0 and keep all project-specific code in a `nethunter/` package plus a small image recipe. aria2 downloads a verified tarball into a local build context; the Dockerfile consumes it with `ADD <local tarball> /`, never `ADD <url>`. The identity is display-only: `PROGRAM_NAME`, packaging and user-state paths stay upstream-compatible.

**Tech Stack:** Python 3.9+ (stdlib only at runtime), pytest, upstream `build`/`install` commands, aria2c, OCI tarball, SSH to Termux for smoke tests.

**Spec:** `<repo>/docs/superpowers/specs/2026-12-19-nethunter-port-design.md`

## Global Constraints

- Python floor 3.9; no third-party runtime dependency. aria2c is optional and detected at run time.
- Display-only identity: never change `PROGRAM_NAME`, `pyproject.toml` scripts, completions, cache/runtime paths or guest env (`PD_IMAGE`, `PD_CONTAINER`, `container=proot-distro`).
- No official NetHunter or Termux logos, art, slogans or command branding; original banner, palette, prompt and MOTD.
- Use values from the spec verbatim: `-x6 -s6 -k1M --no-conf --console-log-level=warn`; SHA source `https://kali.download/nethunter-images/current/rootfs/SHA256SUMS`; file names `kali-nethunter-rootfs-minimal-arm64.tar.xz` (aarch64), `kali-nethunter-rootfs-nano-armhf.tar.xz` (arm), `kali-nethunter-rootfs-minimal-amd64.tar.xz` (x86_64), `kali-nethunter-rootfs-minimal-i386.tar.xz` (i686).
- Follow `AGENTS.md` in the fork: tests for every change, no raw tracebacks, no path escapes, commit only after tests pass, commit header `scope: brief description` plus body and `Co-Authored-By`. Push only if asked.
- Keep upstream's GPL-3 notices and attribution; the fork is a derivative work.
- Owner decided the project and CLI display name stays `PRoot-Distro`; `NetHunter Distro` is only the container-side theme name. The custom palette and container prompt/MOTD remain the distinct theme; `nethunter:local` is the local image tag; never copy official art.
- Never write the SSH password into a file, memory or source. Take it from an environment variable at test time.

## Review Focus

- A renamed or missing entry in `SHA256SUMS` must be a clear error, never an unverified install. Task 2 test `test_expected_sha256_missing_entry`; Task 4 fallback test asserts no install without a hash.
- A missing/failing aria2c must fall back to the upstream downloader and leave no partial cache file. Task 2 tests `test_aria2_missing`, `test_aria2_nonzero_removes_temp`, `test_aria2_checksum_mismatch_removes_temp`; Task 4 test `test_fetch_falls_back_to_urllib`.
- Hard links, setuid bits and special tar members must not vanish silently in `ADD`. Task 3 test `test_normalize_preserves_hardlink_content_and_modes`.
- `--quiet`, `PD_FORCE_NO_COLORS` and API log capture must still work. Task 2 test `test_quiet_passes_aria2_quiet_and_log_capture`; Task 6 test `test_apply_respects_no_color`.
- The recipe must never take the unchecked `ADD <url>` path, and the installed container must have a manifest so `reset`/`run` work. Task 5 test `test_recipe_uses_local_tarball_only`; Task 8 smoke test runs `reset` and `run`.

---

### Task 1: Bootstrap the forward fork

**Files:**
- Create: `nethunter-proot-distro/` (new checkout)
- Modify: none

**Interfaces:**
- Produces: repository root used by Tasks 2-7, at v5.11.0 with `origin` at `bdhackers009/proot-distro` and `upstream` at `termux/proot-distro`.

- [ ] **Step 1: Clone the fork locally and branch**

Run:
```bash
cd "<repo-parent>"
gh repo clone bdhackers009/proot-distro nethunter-proot-distro
cd nethunter-proot-distro
git remote add upstream https://github.com/termux/proot-distro.git
git fetch upstream --tags
git checkout v5.11.0
git switch -c kali/v5-port
```
Expected: clean tree on `kali/v5-port`, `git remote -v` shows `origin` at `bdhackers009/proot-distro` and `upstream` at `termux/proot-distro`.

- [ ] **Step 2: Record the baseline**

Run: `python -m pytest tests/unit -q`
Expected: all tests pass before any change. Do not edit `AGENTS.md`.

- [ ] **Step 3: Commit the design artifacts into the fork**

Copy the approved spec and this plan into `docs/superpowers/` in the new checkout, then commit with a `docs:` header and a body explaining why the fork starts from v5.11.0.

---

### Task 2: SHA parsing and verified aria2 downloader

**Files:**
- Create: `nethunter/__init__.py`
- Create: `nethunter/sums.py`
- Create: `nethunter/fastdownload.py`
- Test: `tests/nethunter/test_sums.py`, `tests/nethunter/test_fastdownload.py`

**Interfaces:**
- Consumes: `proot_distro.message.log_info`, `log_retry`, `is_quiet`, `capture_log_events`.
- Produces:
  - `ARCH_FILES: dict[str, str]`
  - `expected_sha256(sums_text: str, filename: str) -> str`, raises `ChecksumNotFound(ValueError)`
  - `download_verified(url: str, dest: str, expected_sha256: str, *, aria2c: str = "aria2c", connections: int = 6, chunk: str = "1M") -> str` (returns `dest`), raises `Aria2Failure(RuntimeError)` or `ChecksumMismatch(ValueError)`
  - `verify_sha256(path: str, expected: str) -> None`

- [ ] **Step 1: Write failing tests for SHA parsing**

Assert `expected_sha256(EXACT_SUMS_TEXT, ARCH_FILES["aarch64"])` returns the 64-hex value from that line, that a missing filename raises `ChecksumNotFound`, and that a line whose second field differs is ignored.

- [ ] **Step 2: Run them**

Run: `python -m pytest tests/nethunter/test_sums.py -q`
Expected: FAIL with module not found.

- [ ] **Step 3: Implement `nethunter/sums.py`**

`ARCH_FILES` maps the four spec architectures to the spec file names. `expected_sha256` splits each line on whitespace, accepts a leading `*` before the filename, and returns the first 64-hex hash for an exact filename match.

- [ ] **Step 4: Run them**

Run: `python -m pytest tests/nethunter/test_sums.py -q`
Expected: PASS.

- [ ] **Step 5: Write failing tests for the downloader**

Monkeypatch `subprocess.run` so it writes payload bytes to the `-o` target inside the temp directory. Test: success writes `dest` and returns it; a checksum mismatch raises `ChecksumMismatch` and leaves no temp file; a non-zero return raises `Aria2Failure` and leaves no temp file; `FileNotFoundError` raises `Aria2Failure`; with `message.is_quiet` true the args contain `--quiet=true`; with `capture_log_events(sink)` active, `log_info` output appears in `sink`; assert the args contain `--no-conf`, `--console-log-level=warn`, `-x6`, `-s6`, `-k1M`.

- [ ] **Step 6: Run them**

Run: `python -m pytest tests/nethunter/test_fastdownload.py -q`
Expected: FAIL with module not found.

- [ ] **Step 7: Implement `nethunter/fastdownload.py`**

Use `tempfile.mkstemp` in `os.path.dirname(dest)` with suffix `.tmp`; build the aria2 command with the exact spec flags plus `--check-certificate=true` and the quiet flag from `message.is_quiet()`; run it via `subprocess.run(check=False)`; verify the temp file with `verify_sha256`; on success `os.replace(temp, dest)`; unlink the temp in a `finally` on every failure path. Log through `message.log_info` / `log_retry` only.

- [ ] **Step 8: Run them**

Run: `python -m pytest tests/nethunter/test_fastdownload.py -q`
Expected: PASS.

- [ ] **Step 9: Commit**

Commit `nethunter/` and `tests/nethunter/` with a `feat:` header and a body explaining why aria2 is opt-in and why checksum verification stays ours.

---

### Task 3: Tarball preflight and normalization

**Files:**
- Create: `nethunter/preflight.py`
- Test: `tests/nethunter/test_preflight.py`

**Interfaces:**
- Produces:
  - `inspect_tarball(path: str) -> TarReport` where `TarReport` has integer fields `hardlinks`, `special`, `setuid`
  - `normalize_tarball(src: str, dst: str) -> str` (returns `dst`)

- [ ] **Step 1: Write failing tests with a synthetic tar**

Build a tar in `tmp_path` containing a regular file with mode `0o4755`, a hard link to it, a FIFO, a symlink and a directory. Assert `inspect_tarball` counts 1 hardlink, 1 special, 1 setuid; assert `normalize_tarball` output contains the hardlink's bytes as a regular file with mode `0o4755`, still contains the symlink, and no FIFO.

- [ ] **Step 2: Run them**

Run: `python -m pytest tests/nethunter/test_preflight.py -q`
Expected: FAIL with module not found.

- [ ] **Step 3: Implement `nethunter/preflight.py`**

Use `tarfile` in `r:xz` mode for the source. Copy directories, symlinks and regular files with their original mode; write a hard link's target bytes as a new regular file with the same mode; skip device/FIFO/socket members and report the count. Write `dst` as an uncompressed tar so `ADD` extracts it without a compression dependency.

- [ ] **Step 4: Run them**

Run: `python -m pytest tests/nethunter/test_preflight.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

Commit with a `feat:` header and a body explaining that upstream's tar extractor has no hard-link or special-file branch.

---

### Task 4: `fetch-kali` orchestration

**Files:**
- Create: `nethunter/fetch_kali.py`
- Test: `tests/nethunter/test_fetch_kali.py`

**Interfaces:**
- Consumes: `expected_sha256`, `ARCH_FILES`, `download_verified`, `Aria2Failure`, `normalize_tarball`, `proot_distro.helpers.download.download_file`.
- Produces:
  - `fetch_rootfs(context_dir: str, arch: str, *, sums_url: str = "https://kali.download/nethunter-images/current/rootfs/SHA256SUMS", pinned_sha: Optional[str] = None  (`typing.Optional`, Python 3.9 floor), fetch=download_verified, fallback=download_file) -> str`
  - CLI: `python -m nethunter.fetch_kali [--context PATH] [--arch ARCH]`

- [ ] **Step 1: Write failing tests**

Fake `fallback` to write the SHA256SUMS text for the sums URL and a fake tarball payload for the tarball URL. Assert `fetch_rootfs` returns `context_dir/nethunter-rootfs.tar.xz`, passes the expected hash to `fetch`, and that the returned file is a normalized tar. Assert that a supplied `pinned_sha` is passed to `fetch` and that no SHA256SUMS request is made. Assert that when `fetch` raises `Aria2Failure`, `fallback` is called and the file is still verified. Assert that a wrong hash raises `ChecksumMismatch` and no final file is left.

- [ ] **Step 2: Run them**

Run: `python -m pytest tests/nethunter/test_fetch_kali.py -q`
Expected: FAIL with module not found.

- [ ] **Step 3: Implement `nethunter/fetch_kali.py`**

Resolve the filename from `ARCH_FILES[arch]`; use `pinned_sha` when supplied, otherwise fetch SHA256SUMS with `fallback` into a temp file and parse it with `expected_sha256`; call `fetch` for the tarball into a raw temp path; on `Aria2Failure` log a retry and download with `fallback`; normalize the raw file into `context_dir/nethunter-rootfs.tar.xz`. The CLI defaults `--context` to `images/nethunter/context`, `--arch` to `platform.machine()`, and accepts `--pinned` to read `nethunter/pinned-sha.json` (Task 7).

- [ ] **Step 4: Run them**

Run: `python -m pytest tests/nethunter/test_fetch_kali.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

Commit with a `feat:` header and a body describing the fallback contract.

---

### Task 5: Display identity

**Files:**
- Create: `nethunter/theme.py`
- Modify: `proot_distro/cli.py:242` (one-line optional hook at start of `main()`)
- Modify: `pyproject.toml:33-34` (add `"nethunter*"` to `packages.find.include`)
- Test: `tests/nethunter/test_theme.py`

**Interfaces:**
- Consumes: `proot_distro.message.C`, `message.is_quiet`, `proot_distro.constants.CANONICAL_PROGRAM_NAME`.
- Produces: `DISPLAY_NAME: str` (`PRoot-Distro`), `CONTAINER_NAME: str` (`NetHunter Distro`), `BANNER: str`, `PALETTE: dict[str, str]`, `apply() -> None`, `print_banner() -> None`.

- [ ] **Step 1: Write failing tests**

Assert `DISPLAY_NAME` is `PRoot-Distro`, `CONTAINER_NAME` is `NetHunter Distro`, and every `PALETTE` value is one of the existing `message._COLORS.values()` (so `_COLOR_RE` still matches). With `message.C = dict(message._COLORS)`, `apply()` changes the mapped keys and sets `constants.CANONICAL_PROGRAM_NAME = DISPLAY_NAME`; with `message.C = dict(message._EMPTY)`, `apply()` leaves all values empty. Assert CLI help renders `DISPLAY_NAME` and not `CONTAINER_NAME`, `BANNER` contains `DISPLAY_NAME` and does not contain "NetHunter" official-art markers, and `print_banner()` writes nothing when `message.is_quiet()` is true or stderr is not a TTY.

- [ ] **Step 2: Run them**

Run: `python -m pytest tests/nethunter/test_theme.py -q`
Expected: FAIL with module not found.

- [ ] **Step 3: Implement `nethunter/theme.py`**

Write original banner text and a palette that reuses only sequences already present in `message._COLORS.values()`. Keep `DISPLAY_NAME` as `PRoot-Distro`, export `CONTAINER_NAME` as `NetHunter Distro` for the container-side theme files, and derive `BANNER` from `DISPLAY_NAME`. `apply()` mutates `message.C` in place (never replaces the object used by callers) and assigns `CANONICAL_PROGRAM_NAME`. `print_banner()` writes to stderr only on a TTY and when not quiet.

- [ ] **Step 4: Add the hook**

At the start of `cli.main()`, after quiet handling, add an optional import of `nethunter.theme`, call `apply()` and `print_banner()`, guarded by `except ImportError: pass` so stock upstream still runs without the extension.

- [ ] **Step 5: Run the tests and upstream help tests**

Run: `python -m pytest tests/nethunter/test_theme.py tests/unit/test_message.py tests/unit/test_help_overview.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

Commit with a `feat:` header and a body stating the identity is display-only and why `PROGRAM_NAME` is untouched.

---

### Task 6: Kali OCI image recipe and docs

**Files:**
- Create: `images/nethunter/Dockerfile`
- Create: `images/nethunter/theme/profile.d/00-nethunter-brand.sh`
- Create: `images/nethunter/theme/motd`
- Create: `nethunter/README.md`
- Test: `tests/nethunter/test_recipe.py`

**Interfaces:**
- Consumes: Task 5 theme files, `images/nethunter/context/nethunter-rootfs.tar.xz` from Task 4.
- Produces: image tag `nethunter:local`, container name `kali`, documented build/install commands.

- [ ] **Step 1: Write failing tests**

Assert the Dockerfile starts with `FROM scratch`, contains `ADD nethunter-rootfs.tar.xz /`, contains no remote URL in an `ADD`/`COPY` line, contains `ARG TIMEZONE=UTC` and `RUN echo "${TIMEZONE}" > /etc/timezone`, contains the `sources.list` line from `kali.sh`, removes `kali-motd`, and COPYs both theme files into `/etc/profile.d/00-nethunter-brand.sh` and `/etc/motd`. Assert the prompt, MOTD and rendered prompt output contain `theme.CONTAINER_NAME`, not `theme.DISPLAY_NAME`.

- [ ] **Step 2: Run them**

Run: `python -m pytest tests/nethunter/test_recipe.py -q`
Expected: FAIL with file not found.

- [ ] **Step 3: Write the recipe**

Create the Dockerfile with `FROM scratch`, local `ADD`, the `RUN` steps from our old `kali.sh`, and `COPY` of our own prompt and MOTD. Create original prompt/MOTD content only, using the container-side theme name `NetHunter Distro`.

- [ ] **Step 4: Write the user instructions**

`nethunter/README.md` documents exactly:
```bash
python -m nethunter.fetch_kali --context images/nethunter/context --arch aarch64
cd images/nethunter && proot-distro build -f Dockerfile . --tag nethunter:local --install-as kali
proot-distro login kali
```

- [ ] **Step 5: Run the tests**

Run: `python -m pytest tests/nethunter/test_recipe.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

Commit with a `feat:` header and a body explaining why OCI is used instead of a plain tarball install.

---

### Task 7: Pinned SHA updater workflow

**Files:**
- Create: `nethunter/pinned_sha.py`
- Create: `nethunter/pinned-sha.json`
- Create: `.github/workflows/update-nethunter-sha.yml`
- Test: `tests/nethunter/test_pinned_sha.py`

**Interfaces:**
- Consumes: `ARCH_FILES` from Task 2 and the SHA256SUMS URL from the spec.
- Produces: `read_pinned_sha(path: str, arch: str) -> Optional[str]`; the JSON file read by `fetch_kali --pinned` in Task 4.

- [ ] **Step 1: Write failing tests**

Assert `read_pinned_sha` returns the 64-hex value for `aarch64` from a sample JSON and `None` for an unknown arch. Read the workflow as text and assert it contains a daily `cron`, the exact SHA256SUMS URL, all four spec file names, a `[0-9a-f]{64}` check for each, and `peter-evans/create-pull-request@v6` with `base: master`.

- [ ] **Step 2: Run them**

Run: `python -m pytest tests/nethunter/test_pinned_sha.py -q`
Expected: FAIL with module not found.

- [ ] **Step 3: Implement the reader and the workflow**

`read_pinned_sha` loads JSON and returns the entry for `arch` only when it is a 64-character hex string. The workflow downloads SHA256SUMS with `curl -fsSL`, extracts each of the four hashes with `awk` by exact filename, refuses to write the file if any hash is missing or malformed, writes `nethunter/pinned-sha.json`, and opens a PR with `peter-evans/create-pull-request@v6`.

- [ ] **Step 4: Run them**

Run: `python -m pytest tests/nethunter/test_pinned_sha.py -q`
Expected: PASS.

- [ ] **Step 5: Wire the CLI flag**

In `nethunter/fetch_kali.py`, make `--pinned` read `read_pinned_sha("nethunter/pinned-sha.json", arch)` and pass it as `pinned_sha` to `fetch_rootfs`.

- [ ] **Step 6: Run the affected suites**

Run: `python -m pytest tests/nethunter -q`
Expected: PASS.

- [ ] **Step 7: Commit**

Commit with a `chore:` header and a body explaining why live SHA lookup remains the fallback when no pin exists.

---

### Task 8: Verification on the Termux device

**Files:**
- Create: `tests/nethunter/smoke_termux.py`
- Modify: none

**Interfaces:**
- Consumes: test-device SSH endpoint and user supplied through environment variables. No host, username or password is stored in the repository; image/container from Task 6.

- [ ] **Step 1: Write the smoke script**

Write a paramiko script that reads host, port, username and password from environment variables (defaults for host/port/user only), connects with `AutoAddPolicy`, stages the checkout into `~/nethunter-proot-distro` on the device over SFTP, and runs there: `python -m pytest -q` for the unit suite; `python -m nethunter.fetch_kali --context images/nethunter/context --arch aarch64`; the documented build command; `proot-distro login kali -- command -v bash`; `proot-distro reset kali`; `proot-distro run kali`; and a check that `/etc/profile.d/00-nethunter-brand.sh` and `/etc/motd` exist in the container. It must print a single `SMOKE_OK` line only when every command exits zero.

- [ ] **Step 2: Run the local suites**

Run: `python -m pytest tests/unit tests/nethunter -q`
Expected: PASS on the Windows checkout.

- [ ] **Step 3: Run the device smoke test**

Run with `PDNH_SSH_PASSWORD` set in the environment:
```bash
python tests/nethunter/smoke_termux.py
```
Expected: `SMOKE_OK`. No password in stdout, logs or files.

- [ ] **Step 4: Commit only after both runs pass**

Commit the script with a `test:` header and a body explaining that upstream's conftest refuses Termux and live tests require `RUN_LIVE_TESTS=1`, hence a dedicated smoke script.

- [ ] **Step 5: Stop**

Do not push. Report results and ask the owner before any GitHub-side changes.
