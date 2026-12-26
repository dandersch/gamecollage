#!/usr/bin/env bash
# Download a private sysroot. Run as a regular user, never install
# foreign packages or run their maintainer scripts on the host.
set -euo pipefail
dest=${1:-.cache/linux}
arch=${2:-riscv64}
case $arch in riscv64|amd64) ;; *) echo 'expected riscv64 or amd64' >&2; exit 1;; esac
mkdir -p "$dest"
cd "$dest"
if [[ -f arch && $(cat arch) != "$arch" ]]; then echo 'use a different sysroot' >&2; exit 1; fi
echo "$arch" >arch
mkdir -p apt/{state/lists/partial,cache/archives/partial,conf.d}
touch apt/status
# Keep host update hooks (including package cleanup) out of the guest cache.
export APT_CONFIG=$PWD/apt/guest.conf
printf 'Dir::Etc::parts "%s/apt/conf.d"; Dir::Etc::main "-";\n' "$PWD" >"$APT_CONFIG"
opts="[arch=$arch signed-by=/usr/share/keyrings/debian-archive-keyring.gpg]"
printf '%s %s https://deb.debian.org/debian trixie main\n' deb "$opts" deb-src "$opts" >apt/guest.list
if [[ $arch == amd64 ]]; then
  # The x86 builds don't export the data symbols used by the example checkpoints.
  echo "deb $opts https://deb.debian.org/debian-debug trixie-debug main" >>apt/guest.list
fi
apt=(apt-get -o APT::Architecture="$arch" -o Dir::Etc::sourceparts=-
  -o Dir::Etc::sourcelist="$PWD/apt/guest.list" -o Dir::State::status="$PWD/apt/status"
  -o Dir::Cache="$PWD/apt/cache" -o Dir::State="$PWD/apt/state"
  -o Acquire::Languages=none -o Acquire::Retries=3)
"${apt[@]}" update
games=(chocolate-doom=3.1.0-1 freedoom=0.13.0-2 sopwith=2.8.0-1)
sources=("${games[@]}")
extras=(libsdl2-dev)
if [[ $arch == amd64 ]]; then
  version=1.6.0+git20180603-3
  games+=(neverball=$version+b1 neverputt=$version+b1 openmrac=1.2-3 openmrac-data=1.1-5
          simutrans=124.3-2 simutrans-pak64=121.0-1 libgl1-mesa-dri libegl1)
  extras+=(libopenal-dev chocolate-doom-dbgsym=3.1.0-1 sopwith-dbgsym=2.8.0-1
           neverball-dbgsym=$version+b1 neverputt-dbgsym=$version+b1 simutrans-dbgsym=124.3-2 valgrind libc6-dbg)
  sources+=(neverball=$version openmrac=1.2-3 openmrac-data=1.1-5 simutrans=124.3-2 simutrans-pak64=121.0-1)
fi
"${apt[@]}" --download-only --no-install-recommends -y install "${games[@]}"
(cd apt/cache/archives && "${apt[@]}" download "${extras[@]}")
# Corresponding source for the download page only; never built or used as
# an input to the lifter. Keep it separate from the executable installation.
mkdir -p source
(cd source && "${apt[@]}" --download-only source "${sources[@]}")
for file in apt/cache/archives/*.deb; do dpkg-deb -x "$file" root; done
if [[ ! -e root/lib ]]; then ln -s usr/lib root/lib; fi
