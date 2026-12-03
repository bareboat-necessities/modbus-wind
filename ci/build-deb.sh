#!/bin/bash
set -euo pipefail

suite=${1:?Debian suite required}
arch=${2:?Debian architecture required}
export SOURCE_DATE_EPOCH=${3:?source commit timestamp required}
archive=${4:?source archive required}
output=${5:?artifact directory required}
export DEBIAN_FRONTEND=noninteractive
export DEB_BUILD_OPTIONS=noautodbgsym

case "$suite" in
    bookworm) revision=deb12u1 ;;
    trixie) revision=deb13u1 ;;
    *) echo "Unsupported Debian suite: $suite" >&2; exit 1 ;;
esac
case "$arch" in
    amd64|arm64|armhf) ;;
    *) echo "Unsupported Debian architecture: $arch" >&2; exit 1 ;;
esac
. /etc/os-release
test "$ID" = debian
test "$VERSION_CODENAME" = "$suite"
test "$(dpkg --print-architecture)" = "$arch"

apt-get update
apt-get install -y --no-install-recommends build-essential dpkg-dev

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
package=sen0658-pc
mkdir -p "$work/$package" "$output"
output=$(realpath "$output")
tar -xf "$archive" -C "$work/$package"
cd "$work/$package"
apt-get build-dep -y --no-install-recommends .

base_version=$(dpkg-parsechangelog -S Version)
maintainer=$(dpkg-parsechangelog -S Maintainer)
stamp=$(date -u -d "@$SOURCE_DATE_EPOCH" +%Y%m%d%H%M)
release_date=$(LC_ALL=C date -u -R -d "@$SOURCE_DATE_EPOCH")
version="$base_version+$revision+$stamp"
dpkg --validate-version "$version"
dpkg --compare-versions "$version" gt 0.3.2-1
{
    printf '%s (%s) %s; urgency=medium\n\n' "$package" "$version" "$suite"
    printf '  * Package the tagged source for Debian %s.\n\n' "$suite"
    printf ' -- %s  %s\n\n' "$maintainer" "$release_date"
    cat debian/changelog
} > debian/changelog.new
mv debian/changelog.new debian/changelog

# The amd64 build emits the canonical source archives and companion for this suite.
build=any
if [[ "$arch" = amd64 ]]; then
    build=full
fi
dpkg-buildpackage --build="$build" --no-sign
stem="$work/${package}_${version}_$arch"
install -m 0644 "$stem.deb" "$stem.buildinfo" "$stem.changes" "$output/"

if [[ "$arch" = amd64 ]]; then
    source_stem="$work/${package}_${version}"
    companion="$work/source-companion"
    install -d "$companion/DEBIAN" "$companion/usr/src/$package" "$companion/usr/share/doc/$package-src"
    install -m 0644 "$source_stem.dsc" "$source_stem.tar.xz" "$companion/usr/src/$package/"
    install -m 0644 debian/copyright "$companion/usr/share/doc/$package-src/"
    gzip -n -9 < debian/changelog > "$companion/usr/share/doc/$package-src/changelog.gz"
    size=$(du --apparent-size -sk "$companion/usr" | cut -f 1)
    cat > "$companion/DEBIAN/control" <<EOF
Package: $package-src
Source: $package
Version: $version
Architecture: all
Section: devel
Priority: optional
Installed-Size: $size
Maintainer: $maintainer
Homepage: https://github.com/bareboat-necessities/modbus-wind
Description: Debian source files for sen0658-pc
 This package contains the source description and archive for sen0658-pc
 under /usr/src/sen0658-pc for extraction with dpkg-source.
EOF
    (cd "$companion" && find usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums)
    dpkg-deb --root-owner-group --build "$companion" "$output/${package}-src_${version}_all.deb"
    install -m 0644 "$source_stem.dsc" "$source_stem.tar.xz" "$output/"
fi
