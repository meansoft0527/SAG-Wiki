#!/bin/sh
# Executed inside the final Flatpak, where the package must resolve its libs.
set -eu
test "$FLATPAK_ID" = com.sag.desktop
test "$(uname -m)" = x86_64
test -x /app/bin/sag-desktop
test -x '/app/lib/SAG Wiki/bin/sag'
test -x '/app/lib/SAG Wiki/bin/qpdf/bin/qpdf'
test -d '/app/lib/SAG Wiki/clipper'
test -d '/app/lib/SAG Wiki/licenses'
for executable in /app/bin/sag-desktop '/app/lib/SAG Wiki/bin/sag' '/app/lib/SAG Wiki/bin/qpdf/bin/qpdf'; do
  linked=$(ldd "$executable" 2>&1)
  if printf '%s\n' "$linked" | grep -q 'not found'; then
    printf '%s\n' "$linked" >&2
    exit 1
  fi
done
sag-cli --build-info
'/app/lib/SAG Wiki/bin/qpdf/bin/qpdf' --version
command -v xdg-open
command -v gio
echo 'Final Flatpak binaries and runtime dependencies passed.'
