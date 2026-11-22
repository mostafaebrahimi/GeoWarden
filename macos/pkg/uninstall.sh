#!/bin/bash
# Removes GeoWarden completely. Run with: sudo "/Library/Application Support/GeoWarden/uninstall.sh"
if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo" >&2; exit 1; fi
SUPPORT="/Library/Application Support/GeoWarden"

launchctl bootout system/io.github.geowarden.daemon 2>/dev/null || true
user=$(stat -f %Su /dev/console)
if [ -n "$user" ] && [ "$user" != "root" ]; then
  launchctl bootout "gui/$(id -u "$user")/io.github.geowarden.menubar" 2>/dev/null || true
fi
pkill -x GeoWarden 2>/dev/null || true
# Belt and braces: lift any rule a crash could have left behind.
"$SUPPORT/bin/geowardend" --lift 2>/dev/null || true

rm -f /Library/LaunchDaemons/io.github.geowarden.daemon.plist \
      /Library/LaunchAgents/io.github.geowarden.menubar.plist \
      /usr/local/bin/geowarden
rm -rf /Applications/GeoWarden.app "$SUPPORT"
rm -f /Library/Logs/GeoWarden.log
pkgutil --forget io.github.geowarden.pkg >/dev/null 2>&1 || true
echo "GeoWarden removed."
