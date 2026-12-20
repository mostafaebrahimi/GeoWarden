#!/usr/bin/env bash
# Build dist/geowarden_<version>_all.deb without needing root.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=$(python3 -c 'import geowarden; print(geowarden.__version__)')
MAINTAINER="${DEB_MAINTAINER:-GeoWarden maintainers <geowarden@localhost>}"
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
ROOT="$STAGE/geowarden_${VERSION}_all"

install -d "$ROOT/DEBIAN" "$ROOT/usr/bin" "$ROOT/usr/lib/geowarden" \
  "$ROOT/lib/systemd/system" "$ROOT/usr/share/applications" "$ROOT/etc/xdg/autostart" \
  "$ROOT/usr/share/geowarden/icons" "$ROOT/usr/share/icons/hicolor/scalable/apps" \
  "$ROOT/usr/share/doc/geowarden"

python3 scripts/make_icons.py data/icons
( cd . && find geowarden -name '__pycache__' -prune -o -type f \( -name '*.py' -o -name '*.json' -o -name '*.tab' -o -name '*.sh' \) -print ) |
  while read -r f; do install -D -m 0644 "$f" "$ROOT/usr/lib/geowarden/$f"; done
install -m 0755 data/bin/geowarden data/bin/geowardend "$ROOT/usr/bin/"
install -m 0644 data/geowarden.service "$ROOT/lib/systemd/system/"
install -m 0644 data/geowarden.desktop "$ROOT/usr/share/applications/"
install -m 0644 data/geowarden-tray.desktop "$ROOT/etc/xdg/autostart/"
install -m 0644 data/icons/geowarden-*.svg "$ROOT/usr/share/geowarden/icons/"
install -m 0644 data/icons/geowarden.svg "$ROOT/usr/share/icons/hicolor/scalable/apps/"
install -m 0644 README.md "$ROOT/usr/share/doc/geowarden/"
install -m 0755 packaging/debian/postinst packaging/debian/prerm packaging/debian/postrm "$ROOT/DEBIAN/"
echo "/etc/xdg/autostart/geowarden-tray.desktop" > "$ROOT/DEBIAN/conffiles"

SIZE=$(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)
sed -e "s/@VERSION@/$VERSION/" -e "s/@SIZE@/$SIZE/" -e "s|@MAINTAINER@|$MAINTAINER|" \
  packaging/debian/control.in > "$ROOT/DEBIAN/control"

mkdir -p dist
dpkg-deb --root-owner-group --build "$ROOT" "dist/geowarden_${VERSION}_all.deb" >/dev/null
echo "dist/geowarden_${VERSION}_all.deb"
