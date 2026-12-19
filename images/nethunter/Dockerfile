FROM scratch
# NetHunter PRoot-Distro - Kali container image recipe.
# Derived from Proot-Distro (created by Sylirre for the Termux project);
# distributed under the GNU General Public License version 3 or later.
#
# The build context is this directory (images/nethunter). Run fetch-kali
# first: it verifies the rootfs against Kali's SHA256SUMS and writes the
# normalized tar to context/nethunter-rootfs.tar.xz. The ADD below is
# local on purpose; never use ADD <url>, whose remote path has no
# checksum verification.

ADD context/nethunter-rootfs.tar.xz /

# Container setup carried over from the old kali.sh plugin.
ARG TIMEZONE=UTC
RUN sed -i 's#^root:\([^:]*:[^:]*:[^:]*:[^:]*:[^:]*:\)[^:]*$#root:\1/usr/bin/zsh#' /etc/passwd && mkdir -p /root/.cache && zsh -ic exit && install -d -o 100000 -g 100000 -m 0700 /home/kali/.cache && runuser -u kali -- env HOME=/home/kali zsh -ic exit && chown -R 100000:100000 /home/kali/.cache && printf 'kali ALL=(ALL:ALL) ALL\n' > /etc/sudoers.d/kali-user && chmod 0440 /etc/sudoers.d/kali-user
RUN echo "${TIMEZONE}" > /etc/timezone
RUN rm -rf /usr/bin/kali-motd
RUN echo "deb https://kali.download/kali kali-rolling main contrib  non-free" > /etc/apt/sources.list

# Original prompt and message of the day.
COPY theme/profile.d/00-nethunter-brand.sh /etc/profile.d/00-nethunter-brand.sh
COPY theme/motd /etc/motd
