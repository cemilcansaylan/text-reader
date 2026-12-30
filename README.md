# Text Reader

Paper Reader is a desktop app that reads academic papers, books and Markdown notes aloud on your own computer. It marks the paragraph, the line and the word that is being spoken. It speaks English with [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) and Turkish with [Supertonic 3](https://github.com/supertone-inc/supertonic) or [Piper voices](https://huggingface.co/rhasspy/piper-voices).

![Paper Reader with a PDF](images/app_light.png)

## Features

- Opens PDF files, EPUB books, Markdown notes, saved web pages and article URLs
- Leaves out citations, figure references, captions, page headers and reference lists
- Reads units as words, so `5 µm` becomes "5 micrometres"
- Small control panel that you can drag to any place in the window
- Section list, time left, zoom, highlight colours and dark mode
- Remembers the last position, voice and speed for each paper
- Sees if a text is English or Turkish and picks a fitting voice
- Saves the speech as MP3, for books as one file or one file per chapter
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
python paper_reader.py paper.pdf                # read aloud
python paper_reader.py paper.pdf -o paper.mp3   # save an MP3, do not play
python paper_reader.py book.epub -o book.mp3
python paper_reader.py note.md --dry        # only print the cleaned text
```

## Change how a word is spoken

In the window, open the menu with the three dots and choose **Pronunciation**. Write one word per line, for example `Lorry = Lori`. The words are kept in `.paper_reader_words.txt` in your home folder. The terminal and the Obsidian plugin use them too.

## Build an app that needs no Python

**Mac.** This makes `PaperReader.app` in this folder. Move it to Applications.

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

The plugin reads the open note aloud in Reading view. It also reads an open PDF and marks the words on its pages. It works on desktop only and uses the app for the speech.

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

## Books

EPUB books show their chapters in the section list. Copy protected (DRM) books cannot be opened. The Turkish voices `tr_female_1` to `tr_male_5` sound more natural, and `tr_fahrettin` and `tr_fettah` are faster. They give no exact word times, so the marked word can be slightly early or late.

## Models

The model files are not in this repository. They are downloaded from their official pages, without an account.

| Model | Downloaded from | Downloaded by | Saved in | Licence |
|---|---|---|---|---|
| Kokoro-82M with voices | [hexgrad/Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) on Hugging Face | `download_models.py` or the first start | `models/Kokoro-82M` | Apache 2.0 |
| Docling layout model (heron) | [docling-project/docling-layout-heron](https://huggingface.co/docling-project/docling-layout-heron) on Hugging Face | `download_models.py` | `models/docling` | Apache 2.0 |
| Supertonic 3, ten Turkish voices | [sherpa-onnx releases](https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models) on GitHub | `download_models.py` or the first start | `models/supertonic` | Model Open RAIL-M, code MIT |
| Turkish Piper voices fahrettin and fettah | [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices) on Hugging Face | `download_models.py` or the first start | `models/piper` | Collection MIT, voice recordings CC0 |
| en_core_web_sm 3.8.0 | [explosion/spacy-models](https://github.com/explosion/spacy-models/releases/tag/en_core_web_sm-3.8.0) on GitHub | `requirements.txt` | The conda environment | MIT |

**Limits of the Supertonic model.** The [BigScience Open RAIL-M licence](https://www.licenses.ai/blog/2022/8/26/bigscience-open-rail-m-license) is free of charge, but it forbids some uses. For example, you may not imitate a person without consent, and you may not share machine-made speech without saying so. If you pass the model on, also inside an app, you must pass on these limits. The makers have ended the project, so there are no updates.

**Credits.** The Kokoro authors list two Creative Commons datasets in their training data, [Koniwa](https://github.com/koniwa/koniwa) (CC BY 3.0) and SIWIS (CC BY 4.0). See the [model page](https://huggingface.co/hexgrad/Kokoro-82M) and its [voice list](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md).

## Licence

Copyright (C) 2026 cemilcansaylan

This project is free software under the [GNU Affero General Public License, version 3](LICENSE). You may use, change and share it, also commercially. If you share it or a changed version, you must share the source code under the same licence. There is no warranty.

This repository contains only its own source code. The software and models below are installed or downloaded separately and keep their own licences.

| Software or model | Used for | Licence |
|---|---|---|
| [PyMuPDF](https://github.com/pymupdf/PyMuPDF) | Reading and drawing PDFs | AGPL 3.0 or commercial |
| [eSpeak NG](https://github.com/espeak-ng/espeak-ng) and phonemizer-fork | Pronunciation of rare words | GPL 3.0 or later |
| [espeakng-loader](https://github.com/thewh1teagle/espeakng-loader) | Loading eSpeak NG | MIT |
| [Kokoro](https://github.com/hexgrad/kokoro), Misaki and the [Kokoro-82M model](https://huggingface.co/hexgrad/Kokoro-82M) | Voice | Apache 2.0 |
| [Docling](https://github.com/docling-project/docling) | Vision layout | MIT |
| [Docling layout model](https://huggingface.co/docling-project/docling-layout-heron) | Vision layout | Apache 2.0 |
| [PyTorch](https://github.com/pytorch/pytorch) | Running the models | BSD style |
| [spaCy](https://github.com/explosion/spaCy) and en_core_web_sm | Text analysis | MIT |
| Marko, Beautiful Soup, sounddevice | Markdown, web pages, sound | MIT |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | Running the Turkish voices | MIT |
| [Supertonic](https://github.com/supertone-inc/supertonic) | The way its model is run follows this code | MIT, Copyright (c) 2025 Supertone Inc. |
| NumPy, SciPy, SoundFile | Audio data | BSD |

An app that you build contains these packages. If you share such an app, follow their licences too. On Linux, a build with the NVIDIA version of PyTorch also contains proprietary NVIDIA libraries, so do not share that build without checking the NVIDIA terms.
