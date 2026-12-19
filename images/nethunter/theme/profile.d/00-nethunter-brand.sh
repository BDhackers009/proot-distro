# NetHunter Distro - original interactive shell prompt for the container.
# Copyright (C) 2026 the NetHunter Distro contributors.
# Distributed under the GNU General Public License version 3 or later.
#
# Sourced from /etc/profile.d by interactive login shells. Keep this file
# POSIX sh compatible; the prompt uses the container-side theme name from
# nethunter.theme.CONTAINER_NAME, not the CLI display name DISPLAY_NAME.

case "$-" in
    *i*) ;;
    *) return 0 2>/dev/null || exit 0 ;;
esac

# Container-side branding from CONTAINER_NAME in theme.py. This is the
# separate "NetHunter Distro" theme name, not the CLI display name.
NH_DISPLAY_NAME="NetHunter Distro"

# Colors are opt-out: NO_COLOR, the CLI's PD_FORCE_NO_COLORS switch and
# a dumb terminal all get a plain prompt.
nh_use_color=1
if [ -n "${NO_COLOR-}" ] || [ -n "${PD_FORCE_NO_COLORS-}" ]; then
    nh_use_color=0
elif [ "${TERM:-dumb}" = "dumb" ]; then
    nh_use_color=0
fi

if [ -n "${BASH_VERSION-}" ]; then
    if [ "$nh_use_color" -eq 1 ]; then
        # \[ and \] mark non-printing sequences so readline measures the
        # prompt width by the visible text only.
        PS1='\[\033[1;35m\]'"${NH_DISPLAY_NAME}"'\[\033[0m\]:\[\033[1;36m\]\w\[\033[0m\]\$ '
    else
        PS1="${NH_DISPLAY_NAME}:\w\$ "
    fi
else
    if [ "$(id -u 2>/dev/null)" = "0" ]; then
        _nh_sign='#'
    else
        _nh_sign='$'
    fi
    if [ "$nh_use_color" -eq 1 ]; then
        _nh_accent=$(printf '\033[1;35m')
        _nh_reset=$(printf '\033[0m')
        PS1="${_nh_accent}${NH_DISPLAY_NAME}${_nh_reset}: ${_nh_sign} "
    else
        PS1="${NH_DISPLAY_NAME}: ${_nh_sign} "
    fi
    unset _nh_accent _nh_reset _nh_sign
fi

unset NH_DISPLAY_NAME nh_use_color
