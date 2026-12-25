#!/usr/bin/env bash
# Download a private RISC-V sysroot. Run as a regular user, never install
# foreign packages or run their maintainer scripts on the host.
set -euo pipefail
dest=${1:-.cache/linux}
mkdir -p "$dest"
cd "$dest"
mkdir -p apt/{state/lists/partial,cache/archives/partial,conf.d}
touch apt/status
# Keep host update hooks (including package cleanup) out of the guest cache.
export APT_CONFIG=$PWD/apt/guest.conf
printf 'Dir::Etc::parts "%s/apt/conf.d"; Dir::Etc::main "-";\n' "$PWD" >"$APT_CONFIG"
echo 'deb [arch=riscv64 signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://deb.debian.org/debian trixie main' >apt/guest.list
apt=(apt-get -o APT::Architecture=riscv64 -o Dir::Etc::sourceparts=-
  -o Dir::Etc::sourcelist="$PWD/apt/guest.list" -o Dir::State::status="$PWD/apt/status"
  -o Dir::Cache="$PWD/apt/cache" -o Dir::State="$PWD/apt/state"
  -o Acquire::Languages=none -o Acquire::Retries=3)
"${apt[@]}" update
"${apt[@]}" --download-only --no-install-recommends -y install \
  chocolate-doom=3.1.0-1 freedoom=0.13.0-2 sopwith=2.8.0-1
(cd apt/cache/archives && "${apt[@]}" download libsdl2-dev)
for file in apt/cache/archives/*.deb; do dpkg-deb -x "$file" root; done
if [[ ! -e root/lib ]]; then ln -s usr/lib root/lib; fi
