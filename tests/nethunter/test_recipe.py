# Tests for the Kali NetHunter image recipe, its original container theme
# files and the user instructions: local-only ADD, the old kali.sh setup
# steps, the theme COPY destinations, and the documented commands.
#
# No image build runs here: building the real image is the Task 8 smoke
# test on the Termux device. These tests parse the Dockerfile with the
# upstream parser and inspect the files the build consumes.

import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from nethunter import theme
from proot_distro import message
from proot_distro.helpers.build_engine import engine as build_engine
from proot_distro.helpers.dockerfile import parse_dockerfile

REPO_ROOT = Path(__file__).resolve().parents[2]
IMAGE_DIR = REPO_ROOT / "images" / "nethunter"
DOCKERFILE = IMAGE_DIR / "Dockerfile"
PROMPT_SCRIPT = (
    IMAGE_DIR / "theme" / "profile.d" / "00-nethunter-brand.sh"
)
MOTD = IMAGE_DIR / "theme" / "motd"
README = REPO_ROOT / "nethunter" / "README.md"

# The fetched, normalized rootfs that fetch_kali writes into this path.
FETCHED_TARBALL = IMAGE_DIR / "context" / "nethunter-rootfs.tar.xz"

SOURCES_LIST_LINE = (
    'echo "deb https://kali.download/kali kali-rolling main contrib  '
    'non-free" > /etc/apt/sources.list'
)

ROOT_ZSH_WARMUP = (
    "mkdir -p /root/.cache",
    "zsh -ic exit",
)
KALI_ZSH_WARMUP = (
    "install -d -o 100000 -g 100000 -m 0700 /home/kali/.cache",
    "runuser -u kali -- env HOME=/home/kali zsh -ic exit",
    "chown -R 100000:100000 /home/kali/.cache",
)
WARMUP_COMMANDS = ROOT_ZSH_WARMUP + KALI_ZSH_WARMUP
PASSWD_SED = (
    "sed -i "
    "'s#^root:\\([^:]*:[^:]*:[^:]*:[^:]*:[^:]*:\\)[^:]*$"
    "#root:\\1/usr/bin/zsh#' /etc/passwd"
)
SUDOERS_DROPIN = (
    "printf 'kali ALL=(ALL:ALL) ALL\\n' "
    "> /etc/sudoers.d/kali-user "
    "&& chmod 0440 /etc/sudoers.d/kali-user"
)

DOCUMENTED_COMMANDS = (
    "python -m nethunter.fetch_kali "
    "--context images/nethunter/context --arch aarch64",
    "cd images/nethunter && proot-distro build -f Dockerfile . "
    "--tag nethunter:local --install-as kali",
    "proot-distro login kali",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _instructions():
    _directives, instructions = parse_dockerfile(_read(DOCKERFILE))
    return instructions


def _operands(instr):
    return shlex.split(instr["value"])


def test_dockerfile_starts_with_from_scratch():
    text = _read(DOCKERFILE)
    assert text.lstrip("\ufeff").splitlines()[0] == "FROM scratch"
    instructions = _instructions()
    assert instructions[0]["name"] == "FROM"
    assert instructions[0]["value"].strip() == "scratch"


def test_recipe_uses_local_tarball_only():
    instructions = _instructions()
    local_ops = [
        instr for instr in instructions
        if instr["name"] in ("ADD", "COPY")
    ]
    assert local_ops
    for instr in local_ops:
        assert "://" not in instr["value"]
        for token in _operands(instr):
            assert "://" not in token
            assert not token.startswith("http:")
            assert not token.startswith("https:")

    adds = [
        instr for instr in instructions if instr["name"] == "ADD"
    ]
    assert len(adds) == 1
    operands = _operands(adds[0])
    assert len(operands) == 2
    source, destination = operands
    assert destination == "/"
    # The documented build context is images/nethunter (the Dockerfile's
    # own directory), while fetch_kali writes the verified tarball to
    # images/nethunter/context/nethunter-rootfs.tar.xz. The ADD source is
    # therefore relative to that context.
    assert source == "context/nethunter-rootfs.tar.xz"
    assert (IMAGE_DIR / source).resolve() == FETCHED_TARBALL.resolve()


def test_recipe_has_configurable_timezone():
    text = _read(DOCKERFILE)
    assert "ARG TIMEZONE=UTC" in text
    assert 'RUN echo "${TIMEZONE}" > /etc/timezone' in text

    instructions = _instructions()
    arg_index = next(
        index for index, instr in enumerate(instructions)
        if instr["name"] == "ARG" and instr["value"] == "TIMEZONE=UTC"
    )
    run_index = next(
        index for index, instr in enumerate(instructions)
        if instr["name"] == "RUN"
        and instr["value"] == 'echo "${TIMEZONE}" > /etc/timezone'
    )
    assert arg_index < run_index


def test_recipe_applies_kali_sh_setup_steps():
    instructions = _instructions()
    runs = [
        instr["value"] for instr in instructions
        if instr["name"] == "RUN"
    ]
    # chsh needs an NSS lookup that the CI runner's proot rejects, so
    # root's login shell is rewritten in /etc/passwd directly. The sudo
    # drop-in follows the cache warm-ups because proot-distro does not
    # pass the guest sudo group to the kali user.
    shell_line = (
        PASSWD_SED + " && "
        + " && ".join(WARMUP_COMMANDS + (SUDOERS_DROPIN,))
    )
    assert shell_line in runs
    assert not any("chsh" in run for run in runs)
    assert any(SOURCES_LIST_LINE in run for run in runs)
    assert any("rm -rf /usr/bin/kali-motd" in run for run in runs)
    # The apt entry carries the double space from the old kali.sh line.
    assert (
        "deb https://kali.download/kali kali-rolling main contrib  "
        "non-free"
    ) in _read(DOCKERFILE)


def test_recipe_sets_root_login_shell_in_passwd():
    sed = shutil.which("sed")
    if sed is None:
        pytest.skip("no sed available")
    line = "root:x:0:0:root:/root:/bin/bash"
    other = "daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin"
    runs = [
        instr["value"] for instr in _instructions()
        if instr["name"] == "RUN"
    ]
    shell_run = next(
        run for run in runs
        if run.startswith("sed -i ") and "/etc/passwd" in run
        and "/usr/bin/zsh" in run
    )
    # The cache warm-up runs after the passwd edit and the sudo drop-in
    # runs after the warm-ups in the same step.
    sed_command, setup = shell_run.split(" && ", 1)
    expected_setup = " && ".join(
        WARMUP_COMMANDS + (SUDOERS_DROPIN,)
    )
    assert setup == expected_setup
    assert PASSWD_SED == sed_command
    args = shlex.split(sed_command)
    assert args[-1] == "/etc/passwd"
    with tempfile.TemporaryDirectory() as tmp:
        passwd = Path(tmp) / "passwd"
        passwd.write_text(f"{line}\n{other}\n", encoding="utf-8")
        result = subprocess.run(
            [sed, *args[1:-1], str(passwd)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        updated = passwd.read_text(encoding="utf-8").splitlines()
    assert updated == [
        "root:x:0:0:root:/root:/usr/bin/zsh",
        other,
    ]


def test_recipe_sets_password_sudo_dropin_for_kali_user():
    text = _read(DOCKERFILE)
    assert SUDOERS_DROPIN in text
    assert (
        "printf 'kali ALL=(ALL:ALL) ALL\\n' > /etc/sudoers.d/kali-user"
    ) in text
    assert "chmod 0440 /etc/sudoers.d/kali-user" in text
    assert "NOPASSWD" not in text

    runs = [
        instr["value"] for instr in _instructions()
        if instr["name"] == "RUN"
    ]
    setup_run = next(
        run for run in runs
        if run.startswith("sed -i ") and "/etc/passwd" in run
    )
    assert setup_run.endswith(" && " + SUDOERS_DROPIN)


def test_recipe_copies_theme_files():
    copied = {}
    for instr in _instructions():
        if instr["name"] != "COPY":
            continue
        operands = _operands(instr)
        assert len(operands) == 2
        copied[operands[0]] = operands[1]

    assert copied == {
        "theme/profile.d/00-nethunter-brand.sh":
            "/etc/profile.d/00-nethunter-brand.sh",
        "theme/motd": "/etc/motd",
    }
    for source in copied:
        assert (IMAGE_DIR / source).is_file()


def test_readme_documents_build_and_install_commands():
    text = _read(README)
    block = "```bash\n" + "\n".join(DOCUMENTED_COMMANDS) + "\n```"
    assert block in text


def test_theme_files_use_container_name_and_original_wording():
    prompt = _read(PROMPT_SCRIPT)
    motd = _read(MOTD)

    assert theme.CONTAINER_NAME in prompt
    assert theme.CONTAINER_NAME in motd
    for content in (prompt, motd):
        assert "\x1b" not in content
        lowered = content.lower()
        for marker in (
            "kali nethunter",
            "nethunter pro",
            "kali linux",
            "termux",
            "hack the planet",
            "dragon",
            "offsec",
        ):
            assert marker not in lowered
    assert "proot-distro --help" in motd


def test_prompt_script_is_posix_shell_syntax():
    sh = shutil.which("sh")
    if sh is None:
        pytest.skip("no POSIX sh available")
    result = subprocess.run(
        [sh, "-n", str(PROMPT_SCRIPT)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def _render_prompt(env_overrides):
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("no bash available")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/root",
        "TERM": "xterm-256color",
    }
    env.update(env_overrides)
    result = subprocess.run(
        [
            bash, "--noprofile", "--norc", "-i", "-c",
            'source "$1" >/dev/null 2>&1; printf "%s" "$PS1"',
            "bash", str(PROMPT_SCRIPT),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_prompt_script_colors_by_default():
    rendered = _render_prompt({})
    assert theme.CONTAINER_NAME in rendered
    # Bash prompt strings spell the escape as \033 so readline can measure
    # the \[ \] non-printing spans at display time.
    assert "\\033[" in rendered


def test_build_step_banner_has_no_literal_escape_text(monkeypatch, capsys):
    monkeypatch.setattr(message, "C", message._COLORS)
    monkeypatch.setattr(message, "_quiet", False)
    # The engine module binds C at import time, which happens when pytest
    # captures stderr (non-TTY), so enable its copy as well.
    monkeypatch.setattr(
        build_engine, "C", message._COLORS, raising=False,
    )
    engine = SimpleNamespace(quiet=False, _step_no=1, _step_total=2)

    build_engine.BuildEngine._announce(engine, {"raw": "FROM scratch"})

    err = capsys.readouterr().err
    assert "Step 1/2: FROM scratch" in err
    assert "\\e" not in err


def test_prompt_script_respects_no_color_switches():
    for variable in ("NO_COLOR", "PD_FORCE_NO_COLORS"):
        rendered = _render_prompt({variable: "1"})
        assert theme.CONTAINER_NAME in rendered
        assert "\x1b[" not in rendered
        assert "\\033[" not in rendered

    rendered = _render_prompt({"TERM": "dumb"})
    assert theme.CONTAINER_NAME in rendered
    assert "\x1b[" not in rendered
    assert "\\033[" not in rendered
