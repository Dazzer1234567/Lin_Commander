#!/bin/sh
# Adds Lin Commander to the desktop menu. User-local, no root needed.
set -e

APP_DIR=$(cd "$(dirname "$0")" && pwd)
APPS="$HOME/.local/share/applications"

chmod +x "$APP_DIR/lin-commander"

mkdir -p "$APPS"
sed "s|^Exec=.*|Exec=$APP_DIR/lin-commander %U|" \
    "$APP_DIR/lin-commander.desktop" > "$APPS/lin-commander.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS" || true
fi

echo "Installed. Look for 'Lin Commander' under System Tools,"
echo "or run it directly with: $APP_DIR/lin-commander"
