"""Generate the GeoWarden icons (app icon + one tray icon per state)."""
import os
import sys

COLORS = {
    "protected": "#2e9e5b",
    "blocked": "#d64541",
    "attention": "#e59a1c",
    "unknown": "#e59a1c",
    "paused": "#8a9099",
    "starting": "#8a9099",
    "offline": "#8a9099",
}

def shield(color: str) -> str:
    """A shield with a map pin cut out of it: GeoWarden guards where you connect from."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
  <path fill="{color}" d="M32 3 L56 12 V30 C56 45 46 55 32 61 C18 55 8 45 8 30 V12 Z"/>
  <path fill="#ffffff" fill-opacity="0.92" d="M32 15 a11 11 0 0 1 11 11 c0 8 -11 20 -11 20 c0 0 -11 -12 -11 -20 a11 11 0 0 1 11 -11 Z"/>
  <circle cx="32" cy="26" r="4.2" fill="{color}"/>
</svg>
"""


out = sys.argv[1]
os.makedirs(out, exist_ok=True)
for state, color in COLORS.items():
    with open(os.path.join(out, f"geowarden-{state}.svg"), "w") as fh:
        fh.write(shield(color))
with open(os.path.join(out, "geowarden.svg"), "w") as fh:
    fh.write(shield("#3b6fd4"))
