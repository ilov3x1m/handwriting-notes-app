#!/bin/sh
# Adds Handwritten Notes to your applications menu. Run it again if you move this folder.
here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
menu="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$menu"
cat > "$menu/handwritten-notes.desktop" <<END
[Desktop Entry]
Type=Application
Name=Handwritten Notes
Comment=Turn slides and text into notes in your own handwriting
Exec="$here/handwritten-notes.sh"
Icon=$here/app/icon.png
Categories=Education;Office;
END
echo "Done. Look for Handwritten Notes in your applications menu."
