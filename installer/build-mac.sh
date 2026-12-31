#!/bin/bash
# Builds installer/output/KontaktKompass-<version>-mac.pkg on a Mac, for Apple Silicon and Intel. Needs the .NET 11 SDK, Xcode or
# its command line tools, and Git. The package is not signed: that needs a paid Apple Developer account.
set -euo pipefail
cd "$(dirname "$0")/.."

[ "$(uname -s)" = "Darwin" ] || { echo "this needs a Mac" >&2; exit 1; }
version=$(sed -n 's:.*<Version>\(.*\)</Version>.*:\1:p' KontaktKompass.csproj)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
mkdir -p installer/output "$work/resources"
id=io.github.dragankoz.kontaktkompass

# The program, with .NET inside, once for each processor
for arch in arm64 x64; do
    payload="$work/$arch"
    dotnet publish KontaktKompass.csproj -c Release -r "osx-$arch" --self-contained -p:DebugType=none -o "$payload"
    find "$payload" \( -name '*.pdb' -o -name '*.dSYM' \) -prune -exec rm -rf {} +
    sed "s/{COMMIT}/$(git rev-parse HEAD)/" installer/THIRD-PARTY.txt > "$payload/THIRD-PARTY.txt"
    echo "This file marks an installed copy; see Installed.cs." > "$payload/installed.txt"
    codesign --verify "$payload/KontaktKompass"   # Apple Silicon starts only programs with at least a signature without a name
    pkgbuild --root "$payload" --install-location "/Library/Application Support/KontaktKompass/program" \
        --identifier "$id.program.$arch" --version "$version" "$work/program-$arch.pkg"
done

# The app: only a door to the program
app="$work/apps/KontaktKompass.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp installer/mac/KontaktKompass.icns "$app/Contents/Resources/"
sed "s/{VERSION}/$version/" installer/mac/Info.plist > "$app/Contents/Info.plist"
clang -Os -Wall -Werror -arch arm64 -arch x86_64 -mmacosx-version-min=14.0 -o "$app/Contents/MacOS/KontaktKompass" installer/mac/launcher.c
codesign --force --sign - "$app"
codesign --verify "$app"

# ~/Applications can be created by this package; macOS makes that folder private, so it is private here too.
chmod 700 "$work/apps"
pkgbuild --analyze --root "$work/apps" "$work/apps.plist"
/usr/libexec/PlistBuddy -c "Set :0:BundleIsRelocatable false" -c "Set :0:BundleIsVersionChecked false" "$work/apps.plist"
pkgbuild --root "$work/apps" --component-plist "$work/apps.plist" --install-location /Applications \
    --identifier "$id.app" --version "$version" "$work/app.pkg"

cp installer/mac/conclusion.txt installer/mac/background-*.png "$work/resources/"
sed "s/{VERSION}/$version/g" installer/mac/distribution.xml > "$work/distribution.xml"
productbuild --distribution "$work/distribution.xml" --package-path "$work" --resources "$work/resources" \
    "installer/output/KontaktKompass-$version-mac.pkg"
ls -l installer/output
