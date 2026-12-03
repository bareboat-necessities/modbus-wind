#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

suite=${1:?Debian suite required}
arch=${2:?Debian architecture required}
directory=$(realpath "${3:?artifact directory required}")
. /etc/os-release
test "$ID" = debian
test "$VERSION_CODENAME" = "$suite"
test "$(dpkg --print-architecture)" = "$arch"

shopt -s nullglob
packages=("$directory"/sen0658-pc_*_"$arch".deb)
test "${#packages[@]}" -eq 1
runtime=${packages[0]}
test "$(dpkg-deb -f "$runtime" Package)" = sen0658-pc
test "$(dpkg-deb -f "$runtime" Architecture)" = "$arch"
version=$(dpkg-deb -f "$runtime" Version)

apt-get update
apt-get install -y --no-install-recommends python3 "$runtime"
test "$(dpkg-query -W -f='${Version}' sen0658-pc)" = "$version"
sen0658_poll --help | grep -Fq -- '--nmea-tcp-bind'
python3 "$(dirname "$0")/test_sensor.py" /usr/bin/sen0658_poll

if [[ "$arch" = amd64 ]]; then
    apt-get install -y --no-install-recommends dpkg-dev "$directory/sen0658-pc-src_${version}_all.deb"
    test "$(dpkg-query -W -f='${Architecture} ${Version}' sen0658-pc-src)" = "all $version"
    source_stem="/usr/src/sen0658-pc/sen0658-pc_$version"
    cmp "$source_stem.dsc" "$directory/sen0658-pc_$version.dsc"
    cmp "$source_stem.tar.xz" "$directory/sen0658-pc_$version.tar.xz"
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    dpkg-source --require-strong-checksums -x "$source_stem.dsc" "$work/source"
    test -s "$work/source/apps/sen0658_poll.cpp"
    test "$(dpkg-parsechangelog -l "$work/source/debian/changelog" -S Version)" = "$version"
fi
