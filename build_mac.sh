#!/bin/bash
# Builds PaperReader.app from the code in this folder. Run: bash build_mac.sh
set -e
code_folder="$(cd "$(dirname "$0")" && pwd)"
# Models, build files and the app stay here, so this folder holds only the code
build_folder="$HOME/paper_reader_build"

mkdir -p "$build_folder"
cp "$code_folder"/{paper_reader.py,paper_reader_gui.py,download_models.py,portaudio_hook.py} "$build_folder"
cp "$code_folder"/{paper_reader.spec,environment.yml,requirements.txt} "$build_folder"
cd "$build_folder"

# A separate environment, so paper-reader stays as it is
conda env update --name paper-reader-build --file environment.yml
run="conda run --no-capture-output --name paper-reader-build"

$run python -m pip install pyinstaller
$run python download_models.py
$run pyinstaller paper_reader.spec --noconfirm

# Test the finished app: read a small page with the vision model, then speak it
program=dist/PaperReader.app/Contents/MacOS/paper-reader-cli
$run python -c "import pymupdf; d = pymupdf.open(); d.new_page().insert_text((72, 200), 'This page checks the packed reader.'); d.save('build/test.pdf')"
$program build/test.pdf --dry --vision | grep "packed reader"
$program build/test.pdf -o build/test.mp3
test -s build/test.mp3
$program --serve < /dev/null | grep '"voices"'

echo "Done. The app is $build_folder/dist/PaperReader.app"
