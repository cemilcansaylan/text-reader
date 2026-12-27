# Text Reader

Paper Reader is a desktop app that reads academic papers and Markdown notes aloud on your own computer. It marks the paragraph, the line and the word that is being spoken. The voice is [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M).

![Paper Reader with a PDF](images/app_light.png)

## Features

- Opens PDF files, Markdown notes, saved web pages and article URLs
- Leaves out citations, figure references, captions, page headers and reference lists
- Reads units as words, so `5 µm` becomes "5 micrometres"
- Small control panel that you can drag to any place in the window
- Section list, time left, zoom, highlight colours and dark mode
- Remembers the last position, voice and speed for each paper
- Saves the speech as MP3
- Works offline after the models are downloaded. Only article URLs need internet.

| Dark pages | Markdown note |
|---|---|
| ![Dark pages](images/app_dark.png) | ![Markdown note](images/app_markdown.png) |

## Run from source

You need [conda](https://docs.conda.io). On Linux, also install PortAudio, for example with `sudo apt install libportaudio2`.

```bash
git clone https://github.com/cemilcansaylan/text-reader.git
cd text-reader
conda env create --file environment.yml
conda activate paper-reader
python download_models.py
python paper_reader_gui.py samples/sample_paper.pdf
```

In the terminal, without a window

```bash
python paper_reader.py paper.pdf -o paper.mp3
python paper_reader.py note.md --dry        # only print the cleaned text
```

## Build an app that needs no Python

**Mac.** This makes `~/paper_reader_build/dist/PaperReader.app`. Move it to Applications.

```bash
bash build_mac.sh
```

**Linux.** This makes the folder `dist/PaperReader`. Start `PaperReader` inside it.

```bash
conda activate paper-reader
pip install pyinstaller
python download_models.py
pyinstaller paper_reader.spec
```

An app runs only on the system type it was built on.

## Obsidian plugin

The plugin reads the open note aloud in Reading view. It works on desktop only and uses the app for the speech.

![Obsidian plugin](images/obsidian_plugin.png)

1. Build the app and move it to Applications.
2. Copy the files of `obsidian_plugin` to `.obsidian/plugins/paper-reader-notes` in your vault.
3. Restart Obsidian and turn on **Paper Reader for notes** under Community plugins.
4. If the app is in another place, set the path to `paper-reader-cli` in the plugin settings.

Code, tables and formulas are skipped. Sections such as Methods and References are skipped too, and you can change this in the settings.

## Keys

| Key | Action |
|---|---|
| Space | Play or pause |
| Left, Right | Previous or next paragraph |
| Up, Down, Page Up, Page Down | Scroll |
| Ctrl or Cmd with `+`, `-`, `0` | Zoom |
| Ctrl or Cmd with `O` | Open |

## Files

| File | Purpose |
|---|---|
| `paper_reader.py` | Text cleaning, speech and the terminal program |
| `paper_reader_gui.py` | The window |
| `download_models.py` | Downloads the voice and layout models once |
| `paper_reader.spec`, `portaudio_hook.py`, `build_mac.sh` | Build the app |
| `obsidian_plugin` | The Obsidian plugin |

## Built with

| Project | Licence |
|---|---|
| [Kokoro](https://github.com/hexgrad/kokoro) | Apache 2.0 |
| [PyMuPDF](https://github.com/pymupdf/PyMuPDF) | AGPL 3.0 or commercial |
| [Docling](https://github.com/docling-project/docling) | MIT |
| [PyTorch](https://github.com/pytorch/pytorch) | BSD style |

The models are downloaded from Hugging Face and are not part of this repository.

## Licence

No licence has been chosen for this repository yet.
