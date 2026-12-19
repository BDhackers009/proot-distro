# Tests for nethunter.theme - the display-only CLI identity: palette reuse,
# in-place apply on message.C, the canonical display name, and banner output.

import pytest

from nethunter import theme
from proot_distro import cli, constants, message
from proot_distro.commands import help as help_mod
from proot_distro.commands.help import pages, render


class _FakeStderr:
    def __init__(self, isatty):
        self._isatty = isatty
        self.written = ""

    def isatty(self):
        return self._isatty

    def write(self, text):
        self.written += text

    def flush(self):
        pass


@pytest.fixture(autouse=True)
def _restore_theme_globals():
    original_c = message.C
    original_colors = dict(message._COLORS)
    original_name = constants.CANONICAL_PROGRAM_NAME
    yield
    message.C = original_c
    message._COLORS.clear()
    message._COLORS.update(original_colors)
    constants.CANONICAL_PROGRAM_NAME = original_name


def test_palette_values_are_existing_color_sequences():
    known = set(message._COLORS.values())
    assert theme.PALETTE
    for key, sequence in theme.PALETTE.items():
        assert key in message._COLORS
        assert sequence in known
        assert sequence
        assert message._COLOR_RE.fullmatch(sequence)


def test_apply_remaps_enabled_colors_in_place_and_sets_name():
    colors = dict(message._COLORS)
    original_values = dict(colors)
    message.C = colors
    bound = message.C
    theme.apply()
    assert message.C is bound
    assert message.C is colors
    assert constants.CANONICAL_PROGRAM_NAME == theme.DISPLAY_NAME
    for key, sequence in theme.PALETTE.items():
        assert colors[key] == sequence
        assert colors[key] != original_values[key]
    for key in message._COLORS:
        if key not in theme.PALETTE:
            assert colors[key] == original_values[key]


def test_apply_permutes_canonical_colors_in_place():
    message.C = message._COLORS
    original_colors = dict(message._COLORS)
    theme.apply()
    assert message.C is message._COLORS
    for key, sequence in theme.PALETTE.items():
        assert message._COLORS[key] == sequence
        assert message._COLORS[key] != original_colors[key]
    for key in message._COLORS:
        if key not in theme.PALETTE:
            assert message._COLORS[key] == original_colors[key]


def test_help_rendering_uses_applied_display_name(monkeypatch, capsys):
    original_name = constants.CANONICAL_PROGRAM_NAME
    monkeypatch.setattr(render, "term_width", lambda: 92)
    monkeypatch.setattr(help_mod, "term_width", lambda: 92)
    theme.apply()
    for page_name in ("kill", "install", "login", "run"):
        render.render_page(pages.HELP_PAGES[page_name])
        rendered = capsys.readouterr().err
        assert theme.DISPLAY_NAME in rendered
        assert original_name not in rendered
    help_mod.command_help()
    rendered = capsys.readouterr().err
    assert theme.DISPLAY_NAME in rendered
    assert f"{original_name} version" not in rendered
    assert f"{theme.DISPLAY_NAME} is a wrapper utility" in rendered
    assert f"{original_name} is a wrapper utility" not in rendered
    assert f"If you enjoy using {theme.DISPLAY_NAME}," in rendered
    assert f"If you enjoy using {original_name}," not in rendered


def test_apply_leaves_disabled_colors_empty():
    message.C = dict(message._EMPTY)
    theme.apply()
    assert message.C == message._EMPTY
    assert all(value == "" for value in message.C.values())
    assert constants.CANONICAL_PROGRAM_NAME == theme.DISPLAY_NAME


def test_banner_is_original_and_contains_display_name():
    assert theme.DISPLAY_NAME in theme.BANNER
    assert "\x1b" not in theme.BANNER
    lowered = theme.BANNER.lower()
    for marker in (
        "kali nethunter",
        "nethunter pro",
        "kali linux",
        "termux",
        "proot-distro",
        "hack the planet",
        "dragon",
    ):
        assert marker not in lowered


def test_print_banner_silent_when_quiet(monkeypatch):
    message.set_quiet(True)
    fake = _FakeStderr(isatty=True)
    monkeypatch.setattr(theme.sys, "stderr", fake)
    theme.print_banner()
    assert fake.written == ""


def test_print_banner_silent_when_stderr_not_a_tty(monkeypatch):
    message.set_quiet(False)
    fake = _FakeStderr(isatty=False)
    monkeypatch.setattr(theme.sys, "stderr", fake)
    theme.print_banner()
    assert fake.written == ""


def test_print_banner_writes_banner_on_interactive_stderr(monkeypatch):
    message.set_quiet(False)
    fake = _FakeStderr(isatty=True)
    monkeypatch.setattr(theme.sys, "stderr", fake)
    theme.print_banner()
    assert fake.written == theme.BANNER + "\n"


def _run_cli(monkeypatch, argv, calls, command):
    monkeypatch.setattr(cli.sys, "argv", ["proot-distro"] + argv)
    monkeypatch.setattr(cli, "_refuse_nested_proot", lambda: None)
    monkeypatch.setattr(cli.shutil, "which", lambda _name: "/usr/bin/proot")
    monkeypatch.setattr(cli.os, "umask", lambda _value: None)
    monkeypatch.setitem(
        cli._COMMAND_HANDLERS,
        command,
        lambda _args: calls.append(("handler", message.is_quiet())),
    )
    monkeypatch.setattr(
        theme, "apply",
        lambda: calls.append(("apply", message.is_quiet())),
    )
    monkeypatch.setattr(
        theme, "print_banner",
        lambda: calls.append(("banner", message.is_quiet())),
    )
    cli.main()


def test_cli_main_applies_theme_then_banner_then_handler(monkeypatch):
    calls = []
    _run_cli(monkeypatch, ["list"], calls, "list")
    assert calls == [
        ("apply", False),
        ("banner", False),
        ("handler", False),
    ]


def test_cli_main_skips_banner_when_quiet_requested(monkeypatch):
    calls = []
    _run_cli(monkeypatch, ["list", "--quiet"], calls, "list")
    assert calls == [
        ("apply", False),
        ("handler", False),
    ]
