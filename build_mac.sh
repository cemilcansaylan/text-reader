#!/bin/bash
# Builds PaperReader.app next to this script. Run: bash build_mac.sh
set -e
cd "$(dirname "$0")"

# On some external drives macOS adds hidden ._ files, and builds and the app fail when they read them.
# So the build runs in a temporary folder on the Mac's own disk.
build_folder="$(mktemp -d)"
trap 'rm -rf "$build_folder"' EXIT
find . -path ./PaperReader.app -prune -o -name "._*" -type f -exec rm -f {} +

# A separate environment, so paper-reader stays as it is
conda env update --name paper-reader-build --file environment.yml
run="conda run --no-capture-output --name paper-reader-build"

$run python -m pip install pyinstaller
$run python download_models.py
$run pyinstaller paper_reader.spec --noconfirm --distpath "$build_folder/dist" --workpath "$build_folder/build"

# Test the finished app: read a small page with the vision model, then speak it
program="$build_folder/dist/PaperReader.app/Contents/MacOS/paper-reader-cli"
page="$build_folder/test.pdf"
$run python -c "import pymupdf; d = pymupdf.open(); d.new_page().insert_text((72, 200), 'This page checks the packed reader.'); d.save('$page')"
"$program" "$page" --dry --vision | grep "packed reader"
"$program" "$page" -o "$build_folder/test.mp3"
test -s "$build_folder/test.mp3"
"$program" --serve < /dev/null | grep '"voices"'

# Replace the old app only after the tests passed
rm -rf PaperReader.app
mv "$build_folder/dist/PaperReader.app" .
find PaperReader.app -name "._*" -delete

echo "Done. The app is $PWD/PaperReader.app"
