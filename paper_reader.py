"""Local reader for academic papers, notes and books (PDF, Markdown, EPUB, saved .html or article URL) -> speech (live + MP3).
pip install "kokoro>=0.9.4" soundfile sounddevice pymupdf requests beautifulsoup4   (+ docling for --vision)
usage: python paper_reader.py paper.pdf -o paper.mp3   |   python paper_reader.py https://www.nature.com/articles/... --dry
"""
import os
from pathlib import Path

REPO = "hexgrad/Kokoro-82M"
MODELS = Path(__file__).resolve().parent / "models" / "Kokoro-82M"  # model + voices, next to this script
TURKISH_REPO = "rhasspy/piper-voices"  # Kokoro has no Turkish
TURKISH = MODELS.parent / "piper"
SUPERTONIC = MODELS.parent / "supertonic"  # Turkish voices that sound more natural, but are slower than Piper
SUPERTONIC_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
                  "sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2")
SUPERTONIC_VOICES = [f"tr_{kind}_{n}" for kind in ("female", "male") for n in range(1, 6)]  # in the order of its voice file
PRONUNCIATIONS = Path.home() / ".paper_reader_words.txt"  # one "written = spoken" per line, shared by app, terminal and plugin
DOCLING_OK = MODELS.parent / ".docling_ok"  # written after docling's models are cached
DOCLING = MODELS.parent / "docling"  # filled by download_models.py, packed into the app


def _local():
    return bool(list(MODELS.glob("*.pth")) and list(MODELS.glob("voices/*.pt")) and list(TURKISH.rglob("tr_*.onnx"))
                and (SUPERTONIC / "voice.bin").exists())


# automatic: online only until everything is downloaded, then offline (no HF calls, no warning)
os.environ["HF_HUB_OFFLINE"] = "1" if _local() and DOCLING_OK.exists() else "0"
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

import argparse, base64, difflib, json, queue, re, sys, threading, unicodedata, warnings
from collections import Counter

import numpy as np
import sounddevice as sd
import soundfile as sf

SR = 24000
STOP = re.compile(r"^(references|methods|acknowledge?ments?|author contributions|competing interests|data availability|"
                  r"code availability|additional information|extended data|supplementary information|online content|reporting summary|"
                  r"kaynakça|kaynaklar|yöntem|yöntemler|teşekkür)\b", re.I)
CAPTION = re.compile(r"^(Extended Data |Supplementary )?(Fig\.?|Figure|Table|Şekil|Tablo|Çizelge)\s*\d+\s*[|.:]", re.I)
JUNK = re.compile(r"^(Article|Letter|Analysis|Resource|Brief Communication|Research Article|Original Article|This month|"
                  r"Check for updates|Received|Accepted|Revised|Published( online)?|e-mail|Correspondence|Open Access|"
                  r"Citation|Copyright|©|nature \w+)\b", re.I)
PAREN = r"(?:[^()]|\([^()]*\))*"
CITATION = r"\s*\([^()]*(?:et al\.|[A-Z][\w'’-]+,? (?:19|20)\d\d[a-z]?)[^()]*\)"  # (Smith et al., 2020)
SUBS = [
    (r"\s*•\s*", "\n"), (r"\xad\s*", ""), (r"(\w)-\s+([a-z])", r"\1\2"),
    (rf"\s*\({PAREN}\b(?:Figs?\.|Figures?|Tables?|Supplementary|Extended Data|Şekil|Tablo|Çizelge){PAREN}\)", ""),  # (Fig. 1a)
    (CITATION, ""),
    (r"\s*\[\d+(?:\s*[,–-]\s*\d+)*\]", ""), (r"https?://\S+|doi:\s*\S+", ""),  # [12], links
    (r"\b(?:Figs?\.|Figures?)\s*(\d+)[a-z]?(?:\([ivx]+\))?(?:\s*(?:[–,-]|and)\s*(?:(?:\d+[a-z]?|[a-z]\b)(?:\([ivx]+\))?|\([ivx]+\)))*", r"Figure \1"),
    (r"\bet al\.", "and colleagues"), (r"\be\.g\.,?", "for example"),
    (r"\bi\.e\.,?", "that is"), (r"\bvs\.", "versus"), (r"\bapprox\.", "approximately"), (r"\bca\.", "about"),
    (r"-?[µμ]m\b", " micrometres"), (r"[µμ]M\b", " micromolar"), (r"[µμ]l\b", " microlitres"), (r"[µμ]g\b", " micrograms"),
    (r"°C", " degrees Celsius"), (r"±", " plus or minus "), (r"~", "about "), (r"×", " times "), (r"−(?=\d)", "minus "),
    (r"≤", " less than or equal to "), (r"≥", " greater than or equal to "), (r"<", " less than "), (r">", " greater than "),
    (r"[^\S\n]+", " "), (r" ([,.;:)])", r"\1"),
]

SENTENCE_PAUSE, CLAUSE_PAUSE, COMMA_PAUSE = 0.6, 0.4, 0.3  # seconds in Turkish speech, see doi.org/10.3389/fpsyg.2022.778018
SENTENCE_END = re.compile(r"""\n+|(?:(?<=[.!?…])|(?<=[.!?…]["”’»)]))  # also after a closing quote
    (?<!\b\w\.)(?<!\b(?:Mr|Dr|St|Hz|No|Av)\.)(?<!\bMrs\.)(?<!\bProf\.)  # "Mr. Lorry" goes on
    \s+(?![a-zçğıöşü])""", re.X)


def is_turkish(text):
    """More than one letter in a hundred is a letter that English does not have."""
    return 100 * len(re.findall("[ğışĞİŞ]", text)) > len(text)


def clean(text, is_book=False):
    turkish = is_turkish(text)
    for pat, rep in SUBS:
        if is_book and pat == CITATION:  # in a story, "(in June 1944)" is not a citation
            continue
        if turkish and re.search("[a-z]", rep):  # these rules write English words
            continue
        text = re.sub(pat, rep, text)
    return "\n".join(l.strip() for l in text.splitlines() if len(l.strip()) > 3)


def _xycut(blocks, gap):
    """Reading order from page geometry: split on wide empty rows, then on empty column gutters, recursively."""
    for axis, g in ((1, gap), (0, 6)):
        bs = sorted(blocks, key=lambda b: b[axis])
        groups, end = [[bs[0]]], bs[0][axis + 2]
        for b in bs[1:]:
            (groups.append([b]) if b[axis] - end > g else groups[-1].append(b))
            end = max(end, b[axis + 2])
        if len(groups) > 1:
            return [b for grp in groups for b in _xycut(grp, gap)]
    return sorted(blocks, key=lambda b: b[1])


def _line(line, body):
    out, base = "", max(s["origin"][1] for s in line["spans"])
    for s in line["spans"]:
        t = s["text"]
        raised = s["flags"] & 1 or (s["size"] < 0.8 * body and s["origin"][1] < base - 1)
        if raised:  # superscript: citation unless it is an exponent (10^-7, s^-1, cm^3)
            if out.endswith("10"):
                t = f" to the power {t} "
            elif out[-1:].isalpha() and t.strip() in ("−1", "-1"):
                out, t = re.sub(r"(\S+)$", r"per \1", out), ""
            elif out[-1:].isalpha() and t.strip() in ("2", "3"):
                t = " squared" if t.strip() == "2" else " cubed"
            else:
                continue
        out += t
    return out


def pdf_paragraphs(path):
    """[(text, [(page_index, line Rect, chars), ...]), ...] in reading order, main text only."""
    import pymupdf
    doc = pymupdf.open(path)
    sizes = Counter()
    for p in doc:
        for s in (s for b in p.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]):
            sizes[round(s["size"], 1)] += len(s["text"].strip())
    mode = max(range(4, 30), key=lambda k: sum(n for z, n in sizes.items() if abs(z - k) <= 0.5))
    near = {z: n for z, n in sizes.items() if abs(z - mode) <= 0.5}
    body = 0.94 * sum(z * n for z, n in near.items()) / sum(near.values())  # min size of body text
    out = []
    for pno, p in enumerate(doc):
        h = p.rect.height
        figs = [pymupdf.Rect(i["bbox"]) for i in p.get_image_info()] + p.cluster_drawings()
        figs = [r + (-4, -4, 4, 4) for r in figs if r.width > 40 and r.height > 40]
        blocks = []
        for b in p.get_text("dict")["blocks"]:
            spans = [s for l in b.get("lines", []) for s in l["spans"] if s["text"].strip()]
            if not spans:
                continue
            x0, y0, x1, y1 = b["bbox"]
            big = sum(len(s["text"]) for s in spans if s["size"] >= body) / sum(len(s["text"]) for s in spans)
            lines = [_line(l, body / 0.94).strip() for l in b["lines"] if l["spans"]]
            bold = 0  # leading all-bold lines = heading, read with a pause after it
            while bold < len(lines) - 1 and all(s["flags"] & 16 for s in b["lines"][bold]["spans"] if s["text"].strip()):
                bold += 1
            if any(s["flags"] & 16 for s in b["lines"][bold]["spans"] if s["text"].strip()):
                bold = 0  # all bold (title, abstract) or run-in heading: no split
            head = " ".join(lines[:bold] or lines[:1])
            text = (head + "\n" if bold else "") + " ".join(lines[bold:] if bold else lines)
            if JUNK.match(text) or not re.search(r"[A-Za-z]{3}", text):  # labels, panel letters
                continue
            rects = [(pymupdf.Rect(l["bbox"]), max(len(t), 1)) for l, t in zip([l for l in b["lines"] if l["spans"]], lines)]
            row = (x0, y0, x1, y1, head, text, rects)
            if y1 < 0.085 * h or y0 > 0.93 * h or big < 0.6 or CAPTION.match(text) \
                    or any(pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2) in r for r in figs):
                if len(head) < 40 and STOP.match(head):  # stop headings may be styled small
                    blocks.append(row)
                continue
            blocks.append(row)
        for *_, head, text, rects in (_xycut(blocks, 2 * body) if blocks else []):
            if len(head) < 40 and STOP.match(head):
                return out
            locs = [(pno, r, w) for r, w in rects]  # per text line: page, box, length (to follow the voice)
            if out and text[:1].islower() and not out[-1][0].rstrip().endswith((".", "?", "!", ":")):
                out[-1] = (out[-1][0] + " " + text, out[-1][1] + locs)  # continues across column or page
            else:
                out.append((text, locs))
    return out


def pdf_paragraphs_vision(path):
    """Same output, but a vision layout model (docling) looks at each rendered page to label the regions."""
    import pymupdf
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling_core.types.doc import DocItemLabel as L
    opts = PdfPipelineOptions(do_ocr=False, do_table_structure=False,
                              artifacts_path=DOCLING if DOCLING.exists() else None)  # None: docling's own cache
    doc = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}).convert(path).document
    out = []
    for item, _ in doc.iterate_items():
        label, text = getattr(item, "label", None), getattr(item, "text", "").strip()
        if label == L.SECTION_HEADER and STOP.match(text):
            break
        if label in (L.TITLE, L.SECTION_HEADER, L.TEXT, L.PARAGRAPH, L.LIST_ITEM) and text and not JUNK.match(text):
            text = re.sub(r"(?<=[a-z)])\d+(?:[,–-]\d+)*(?=[\s.,;:)]|$)", "", text)  # glued citation numbers
            locs = [(pv.page_no - 1, pymupdf.Rect(*pv.bbox.to_top_left_origin(doc.pages[pv.page_no].size.height).as_tuple()),
                     len(text) / len(item.prov)) for pv in item.prov]
            out.append((text + "\n" if label in (L.TITLE, L.SECTION_HEADER) else text, locs))
    if not DOCLING_OK.exists():  # the packed app may sit in a read-only folder
        DOCLING_OK.parent.mkdir(parents=True, exist_ok=True)
        DOCLING_OK.touch()
    return out


def from_pdf(path, vision=False):
    return "\n".join(t for t, _ in (pdf_paragraphs_vision if vision else pdf_paragraphs)(path))


def from_html(src):
    from bs4 import BeautifulSoup
    if src.lower().endswith((".html", ".htm")):
        html = open(src, encoding="utf-8").read()
    else:
        import requests
        html = requests.get(src, headers={"User-Agent": "Mozilla/5.0"}, timeout=30).text
    soup = BeautifulSoup(html, "html.parser")
    for t in soup.select("sup, figure, table, script, style, .c-article-section__figure, .c-article-equation"):
        t.decompose()
    h1 = soup.select_one("h1")
    out = [h1.get_text(" ", strip=True)] if h1 else []
    for sec in soup.select("section[data-title]") or [soup.select_one("article") or soup.body]:
        name = sec.get("data-title", "")
        if STOP.match(name):
            break
        out += [name if name != "Main" else ""] + [p.get_text(" ", strip=True) for p in sec.find_all("p")]
    return "\n".join(filter(None, out))


OBSIDIAN = [  # Obsidian syntax that a normal Markdown parser does not know
    (r"\A---\n.*?\n---\n", ""), (r"%%.*?%%", ""), (r"!\[\[[^\]]*\]\]", ""),  # properties, comments, embeds
    (r"\[\[(?:[^\]|]*\|)?([^\]|]*)\]\]", r"\1"), (r"(?m)^(>\s*)\[!\w+\][+-]?[ \t]*(.*)$", r"\1\2\n>"),  # links, callouts
    (r"(?m)^\[\^[^\]]+\]:.*$", ""), (r"\[\^[^\]]+\]", ""), (r"==(.+?)==", r"\1"),  # footnotes, highlights
    (r"\$\$.*?\$\$", ""), (r"\$(?=\S)[^$\n]*\S\$(?!\d)|\$\S\$(?!\d)", ""),  # formulas
]


def own_text(tag, inner):
    """Text of a tag without the inner blocks, which are read on their own."""
    parts = [c for c in tag.children if c.name not in inner]
    return " ".join("".join(c.get_text() if c.name else str(c) for c in parts).split())


def markdown_paragraphs(path):
    """[(text, is_heading), ...] of a note. Code, tables, formulas and sections such as References are left out."""
    from bs4 import BeautifulSoup
    from marko.ext.gfm import gfm
    source = Path(path).read_text(encoding="utf-8")
    code = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.S | re.M)
    source = code.sub("", source)  # first, so the rules below cannot match inside code
    for pattern, replacement in OBSIDIAN:
        source = re.sub(pattern, replacement, source, flags=re.S if ".*?" in pattern else 0)
    soup = BeautifulSoup(gfm(source), "html.parser")
    for tag in soup.select("pre, table, sup, img, script, style"):
        tag.decompose()
    out, skipped_level = [], None
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li"]):
        # list items hold their text directly, inner lists and paragraphs come later in the loop
        text = clean(own_text(tag, ("ul", "ol", "p", "input")))
        is_heading = tag.name[0] == "h"
        if is_heading:
            level = int(tag.name[1])
            if skipped_level is None or level <= skipped_level:
                skipped_level = level if STOP.match(text) else None
        if text and skipped_level is None and not CAPTION.match(text):
            out.append((text, is_heading))
    return out


def is_markdown(path):
    return path.lower().endswith((".md", ".markdown"))


BOOK_HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
BOOK_BLOCKS = BOOK_HEADINGS + ["body", "main", "section", "article", "header", "footer", "hgroup", "nav", "div", "center", "blockquote",
                               "figure", "figcaption", "address", "p", "ul", "ol", "li", "dl", "dt", "dd"]


def epub_book(path):
    """(title, paragraphs, [(first paragraph, chapter title), ...]) of an EPUB file, in reading order."""
    import posixpath
    from urllib.parse import unquote
    from zipfile import ZipFile
    from bs4 import BeautifulSoup, Comment, XMLParsedAsHTMLWarning
    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)  # the simple parser is enough and always installed
    with ZipFile(path) as book:
        def load(name):
            return BeautifulSoup(book.read(name).decode("utf-8-sig", errors="replace"), "html.parser")

        def load_xml(name):
            source = book.read(name).decode("utf-8-sig", errors="replace")
            return BeautifulSoup(re.sub(r"<(/?)[\w-]+:", r"<\1", source), "html.parser")  # <opf:item> and <item> are the same

        def full_name(link, base):
            name, _, place = unquote(link).partition("#")
            return posixpath.normpath(posixpath.join(posixpath.dirname(base), name)), place

        package_name = load_xml("META-INF/container.xml").find("rootfile")["full-path"]
        package = load_xml(package_name)
        files = {item["id"]: item for item in package.find_all("item")}
        order = [files[ref["idref"]] for ref in package.find_all("itemref") if ref["idref"] in files and ref.get("linear") != "no"]
        names = [full_name(item["href"], package_name)[0] for item in order if "nav" not in item.get("properties", "").split()]
        if "META-INF/encryption.xml" in book.namelist():
            locked = {unquote(tag["uri"]) for tag in load_xml("META-INF/encryption.xml").find_all("cipherreference")}
            if locked & set(names):  # locked fonts alone do not matter
                raise ValueError("This book is copy protected (DRM), so its text cannot be read.")

        titles = {}  # (file, place in the file) -> chapter title, from the table of contents
        for item in files.values():
            is_contents = "nav" in item.get("properties", "").split()  # EPUB 3
            if not is_contents and item.get("media-type") != "application/x-dtbncx+xml":  # EPUB 2
                continue
            name = full_name(item["href"], package_name)[0]
            contents = load(name) if is_contents else load_xml(name)
            if is_contents:
                nav = contents.find("nav", attrs={"epub:type": "toc"}) or contents
                links = [(a["href"], a.get_text(" ")) for a in nav.find_all("a", href=True)]
            else:
                links = [(point.find("content")["src"], point.find("text").get_text()) for point in contents.find_all("navpoint")]
            for link, title in links:
                titles.setdefault(full_name(link, name), " ".join(title.split()))

        paragraphs, chapters = [], []
        for name in names:
            page = load(name)
            for tag in page.select("table, pre, img, svg, math, script, style, head, aside, [role=doc-noteref], [role=doc-pagebreak]"):
                tag.decompose()
            for tag in page.find_all(attrs={"epub:type": re.compile("noteref|pagebreak|footnote|endnote")}):
                tag.decompose()
            for sup in page.find_all("sup"):
                if sup.find("a") or re.fullmatch(r"[\d*†‡,\s]*", sup.get_text()):  # note marks, but not the "th" of 19th
                    sup.decompose()
            for comment in page.find_all(string=lambda string: isinstance(string, Comment)):
                comment.extract()
            for line_break in page.find_all("br"):
                line_break.replace_with(" ")
            chapter, last_block = titles.get((name, "")), None
            for tag in page.find_all(True):
                title = titles.get((name, tag.get("id") or tag.get("name")))
                if title and last_block and tag.find_parent(BOOK_BLOCKS) is last_block:
                    chapters.append((len(paragraphs) - 1, title))  # the mark is inside a heading that was just read
                    continue
                chapter = title or chapter
                if tag.name not in BOOK_BLOCKS:
                    continue
                raw = own_text(tag, BOOK_BLOCKS)
                if not re.search(r"\w", raw):
                    continue
                if not chapter and not titles and tag.name in BOOK_HEADINGS:  # no table of contents
                    chapter = raw
                if chapter:
                    chapters.append((len(paragraphs), chapter))
                    chapter = None
                paragraphs.append(" ".join(clean(raw, is_book=True).split()) or raw)  # keeps short speech such as "No."
                last_block = tag
        title = package.find("title")
        return " ".join(title.get_text().split()) if title else Path(path).stem, paragraphs, chapters


def is_epub(path):
    return path.lower().endswith(".epub")


def read_text(source, vision=False):
    """Cleaned text of any supported source."""
    if source.lower().endswith(".pdf"):
        return clean(from_pdf(source, vision))
    if is_markdown(source):
        return "\n".join(text for text, _ in markdown_paragraphs(source))
    if is_epub(source):
        return "\n".join(epub_book(source)[1])
    return clean(from_html(source))


def local_voices(default=()):
    turkish = SUPERTONIC_VOICES if (SUPERTONIC / "voice.bin").exists() else []
    turkish = turkish + sorted("tr_" + p.stem.split("-")[1] for p in TURKISH.rglob("tr_*.onnx"))
    return sorted(p.stem for p in (MODELS / "voices").glob("[ab][fm]_*.pt")) + turkish or list(default)


def matching_voice(voice, text):
    """The chosen voice, or the first voice of the right language if it cannot speak this text."""
    if is_turkish(text) == voice.startswith("tr_"):
        return voice
    return "tr_female_5" if is_turkish(text) else "af_heart"


def fetch_supertonic():
    import io, tarfile
    import requests
    answer = requests.get(SUPERTONIC_URL, timeout=600)
    answer.raise_for_status()
    SUPERTONIC.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(answer.content)) as archive:
        files = [file for file in archive.getmembers() if file.isfile()]
        for file in sorted(files, key=lambda file: file.name.endswith("voice.bin")):  # voice.bin last, it marks a full download
            (SUPERTONIC / Path(file.name).name).write_bytes(archive.extractfile(file).read())


def fetch_models():
    """Download the Kokoro model and all voices into ./models once. Later runs read the local files."""
    if not _local() or not (MODELS / "config.json").exists():
        from huggingface_hub import snapshot_download
        snapshot_download(REPO, local_dir=MODELS, allow_patterns=["config.json", "*.pth", "voices/*.pt"])
        snapshot_download(TURKISH_REPO, local_dir=TURKISH, allow_patterns=["tr/tr_TR/fahrettin/*", "tr/tr_TR/fettah/*"])
        if not (SUPERTONIC / "voice.bin").exists():
            fetch_supertonic()
    return local_voices()


_kmodel, _pipes, _turkish = None, {}, {}


def get_pipeline(lang):
    """lang 'a' American or 'b' British. One shared model loaded from ./models (NVIDIA or Apple GPU when available)."""
    global _kmodel
    if lang not in _pipes:
        import torch
        from kokoro import KModel, KPipeline
        if _kmodel is None:
            fetch_models()
            _kmodel = KModel(repo_id=REPO, config=str(MODELS / "config.json"), model=str(next(MODELS.glob("*.pth")))).eval()
            if torch.cuda.is_available():
                _kmodel.to("cuda")
            elif torch.backends.mps.is_available():
                _kmodel.to("mps")
        _pipes[lang] = KPipeline(lang_code=lang, repo_id=REPO, model=_kmodel)
    return _pipes[lang]


def use_cpu():
    _kmodel is not None and _kmodel.to("cpu")


def get_piper(voice):
    """(speech model, its settings, text to phonemes) of a Piper voice."""
    if voice not in _turkish:
        import onnxruntime
        import misaki.espeak  # tells phonemizer where the packed eSpeak library is
        from phonemizer.backend import EspeakBackend
        file = next(TURKISH.rglob(f"tr_TR-{voice[3:]}-*.onnx"))
        settings = json.loads(Path(f"{file}.json").read_text(encoding="utf-8"))
        phonemes = EspeakBackend("tr", preserve_punctuation=True, with_stress=True, language_switch="remove-flags")
        _turkish[voice] = onnxruntime.InferenceSession(str(file), providers=["CPUExecutionProvider"]), settings, phonemes
    return _turkish[voice]


def number_as_words(number, kind="cardinal"):
    from num2words import num2words
    words = num2words(number, lang="tr", to=kind)  # written together, but the voices say single words more clearly
    words = re.sub(r"(?<=\w)(milyar|milyon|bin|yüz)", r" \1", words)
    return re.sub(r"(milyar|milyon|bin|yüz|on|yirmi|otuz|kırk|elli|altmış|yetmiş|seksen|doksan)(?=\w)(?![ıiuü]?nc[ıiuü])", r"\1 ", words)


def numbers_as_words(text):
    """The Turkish voices often say digits and Roman numbers wrongly."""
    text = re.sub(r"(?<=\d)\.(?=\d{3}\b)", "", text)  # 12.500
    text = re.sub(r"% ?(?=\d)", "yüzde ", text)
    text = re.sub(r"\b([IVX]+)\. (?=\w)|^([IVX]+) (?=[A-ZÇĞİÖŞÜ])",
                  lambda match: number_as_words(roman_number(match[1] or match[2]), "ordinal") + " ", text, flags=re.M)
    text = re.sub(r"\b(\d\d?)\. (?=[A-ZÇĞİÖŞÜ])", lambda match: number_as_words(int(match[1]), "ordinal") + " ", text)
    return re.sub(r"\d+", lambda match: number_as_words(int(match[0])), text)


def roman_number(letters):
    values = [{"I": 1, "V": 5, "X": 10}[letter] for letter in letters]
    return sum(-value if value < following else value for value, following in zip(values, values[1:] + [0]))


def turkish_phrases(text):
    """[(phrase, pause after it in seconds), ...]. The Turkish voices hardly pause by themselves, so each phrase is spoken alone."""
    text = numbers_as_words(text)
    text = re.sub(r"(?<=\w)(?: *[–—] *| - )(?=\w)|(?<=\w) *[–—] +(?=[\"“(])", ", ", text)  # a dash between two parts of a sentence
    text = re.sub("[–—]", "", text)
    phrases = []
    for sentence in SENTENCE_END.split(text):
        for part in re.split(r"(?<=[;:])\s+", sentence):
            for piece in re.split(r"(?<=,)\s+", part):
                previous, pause = phrases[-1] if phrases else ("", 0)
                too_short = min(len(previous), len(piece)) < 15 or len(previous) + len(piece) < 60
                if pause == COMMA_PAUSE and too_short:  # a pause at every comma of a list sounds broken
                    phrases.pop()
                    piece = f"{previous} {piece}"
                phrases.append((piece, COMMA_PAUSE))
            phrases[-1] = phrases[-1][0], CLAUSE_PAUSE
        phrases[-1] = phrases[-1][0], SENTENCE_PAUSE
    return [(phrase, pause) for phrase, pause in phrases if re.search(r"\w", phrase)]


def with_word_times(audio, text, pause):
    """The Turkish models give no word times, so they are spread by word length."""
    loud = np.flatnonzero(np.abs(audio) > 0.03 * np.abs(audio).max())
    audio = audio[max(loud[0] - SR // 50, 0):loud[-1] + SR // 20]  # the model's own silence differs every time
    words = text.split()
    starts = np.cumsum([0] + [len(word) + 1 for word in words]) / (len(text) + 1) * len(audio) / SR
    loudness = min(0.11 / np.sqrt((audio ** 2).mean()), 0.95 / np.abs(audio).max())  # every phrase about as loud as Kokoro
    audio = (loudness * audio).astype(np.float32)
    return np.concatenate([audio, np.zeros(int(pause * SR), np.float32)]), list(zip(words, starts.tolist()))


def say_piper(text, voice, speed):
    """Same output as say_parts, one phrase at a time."""
    from scipy.signal import resample_poly
    model, settings, phonemes = get_piper(voice)
    ids, scales = settings["phoneme_id_map"], settings["inference"]
    for phrase, pause in turkish_phrases(text):
        sounds = unicodedata.normalize("NFD", phonemes.phonemize([phrase], strip=True)[0])
        numbers = ids["^"] + ids["_"]  # start mark, and an empty sound after every sound
        for sound in sounds:
            if sound in ids:
                numbers = numbers + ids[sound] + ids["_"]
        numbers = np.array([numbers + ids["$"]], dtype=np.int64)
        audio = model.run(None, {
            "input": numbers, "input_lengths": np.array([numbers.shape[1]], dtype=np.int64),
            "scales": np.array([scales["noise_scale"], scales["length_scale"] / speed, scales["noise_w"]], dtype=np.float32),
        })[0].squeeze()
        yield with_word_times(resample_poly(audio, 160, 147), phrase, pause / speed)  # from 22050 to 24000 samples a second


def get_supertonic():
    """(models, number of every letter, voice styles for the sound, voice styles for the length)"""
    if "supertonic" not in _turkish:
        import onnxruntime
        models = {name: onnxruntime.InferenceSession(str(SUPERTONIC / f"{name}.int8.onnx"), providers=["CPUExecutionProvider"])
                  for name in ("duration_predictor", "text_encoder", "vector_estimator", "vocoder")}
        letters = np.fromfile(SUPERTONIC / "unicode_indexer.bin", dtype=np.int32)
        styles = np.fromfile(SUPERTONIC / "voice.bin", dtype=np.float32, offset=48)  # after six numbers with the shapes
        _turkish["supertonic"] = models, letters, styles[:128000].reshape(10, 50, 256), styles[128000:].reshape(10, 8, 16)
    return _turkish["supertonic"]


def say_supertonic(text, voice, speed, steps=10):
    """Same output as say_parts, one phrase at a time. More steps sound better and take longer."""
    from scipy.signal import resample_poly
    models, letters, sound_styles, length_styles = get_supertonic()
    n = SUPERTONIC_VOICES.index(voice)
    sound_style, length_style = sound_styles[n:n + 1], length_styles[n:n + 1]
    for phrase, pause in turkish_phrases(text):
        spoken = re.sub("[–—‑]", "-", phrase)
        spoken = re.sub("[“”«»]", '"', re.sub("[‘’`´]", "'", re.sub(r"[_|/#\[\]<>]", " ", spoken)))
        spoken = unicodedata.normalize("NFKD", " ".join(spoken.split()))
        if spoken[-1] not in ".!?;:,'\")…":
            spoken += "."
        numbers = [int(letters[ord(c)]) for c in f"<tr>{spoken}</tr>" if ord(c) < len(letters)]
        numbers = np.array([[number for number in numbers if number >= 0]], dtype=np.int64)
        text_mask = np.ones((1, 1, numbers.shape[1]), dtype=np.float32)
        seconds = models["duration_predictor"].run(None, {
            "text_ids": numbers, "style_dp": length_style, "text_mask": text_mask})[0].item() / speed
        meaning = models["text_encoder"].run(None, {"text_ids": numbers, "style_ttl": sound_style, "text_mask": text_mask})[0]
        frames = int(np.ceil(seconds * 44100 / 3072))  # the model makes 3072 samples at a time
        sound = np.random.randn(1, 144, frames).astype(np.float32)
        for step in range(steps):  # from noise to speech
            sound = models["vector_estimator"].run(None, {
                "noisy_latent": sound, "text_emb": meaning, "style_ttl": sound_style, "text_mask": text_mask,
                "latent_mask": np.ones((1, 1, frames), dtype=np.float32),
                "current_step": np.array([step], dtype=np.float32), "total_step": np.array([steps], dtype=np.float32)})[0]
        audio = models["vocoder"].run(None, {"latent": sound})[0].squeeze()[:int(seconds * 44100)]
        yield with_word_times(resample_poly(audio, 80, 147), phrase, pause / speed)  # from 44100 to 24000 samples a second


def with_pronunciations(text):
    if not PRONUNCIATIONS.exists():
        return text
    for line in PRONUNCIATIONS.read_text(encoding="utf-8").splitlines():
        written, _, spoken = (part.strip() for part in line.partition("="))
        if written and spoken:
            text = re.sub(rf"(?<!\w){re.escape(written)}(?!\w)", lambda _: spoken, text)
    return text


def say_parts(text, voice, speed=1.0):
    """Yield (audio, [(word, start_seconds), ...]) part by part, so playing can start before a long paragraph is finished."""
    text = with_pronunciations(text)
    if voice.startswith("tr_"):
        yield from (say_supertonic if voice in SUPERTONIC_VOICES else say_piper)(text, voice, speed)
        return
    f = MODELS / "voices" / f"{voice}.pt"
    for part in get_pipeline(voice[0])(text, voice=str(f) if f.exists() else voice, speed=speed, split_pattern=r"\n+"):
        if part.audio is not None:
            words = [(token.text, token.start_ts) for token in part.tokens or [] if token.start_ts is not None]
            yield part.audio.cpu().numpy().astype(np.float32), words


def norm(w):
    return re.sub(r"(?<=[a-z])\d+$", "", re.sub(r"[^a-z0-9]", "", w.lower()))  # drop glued citation digits


def word_times(page_words, spoken, duration):
    """Start time of every word on the page, from the words spoken so far. Words not reached yet get infinity."""
    times = [None] * len(page_words)
    spoken = [(norm(w), t) for w, t in spoken if norm(w)]
    matcher = difflib.SequenceMatcher(None, [w for w, _ in spoken], [norm(w) for w in page_words], autojunk=False)
    for m in matcher.get_matching_blocks():
        for k in range(m.size):
            times[m.b + k] = spoken[m.a + k][1]
    known = [k for k, t in enumerate(times) if t is not None]
    if not known:  # no timestamps: spread by word length
        n = np.cumsum([0] + [len(w) + 1 for w in page_words])
        return list(duration * n[:-1] / n[-1])
    if times[0] is None:  # the first word is spoken differently than written
        known, times[0] = [0] + known, spoken[0][1]
    xs = np.interp(range(len(times)), known, [times[k] for k in known], right=np.inf)  # unmatched: between neighbours
    return list(np.maximum.accumulate(xs))


def warm_up(voice):
    """Load the model and say one word. If the GPU cannot run it, continue on the CPU."""
    try:
        list(say_parts("Ready.", voice))
    except Exception:
        use_cpu()
        list(say_parts("Ready.", voice))


def speak(text, voice, speed):
    warm_up(voice)
    q = queue.Queue()

    def play():
        with sd.OutputStream(samplerate=SR, channels=1, dtype="float32") as s:
            while (a := q.get()) is not None:
                s.write(a.reshape(-1, 1))

    t = threading.Thread(target=play, daemon=True)
    t.start()
    try:
        for a, _ in say_parts(text, voice, speed):
            q.put(a)
    except KeyboardInterrupt:
        with q.mutex:
            q.queue.clear()
    finally:
        q.put(None)
        t.join()


def save_mp3(text, out, voice, speed):
    warm_up(voice)
    paragraphs = text.splitlines()
    unfinished = Path(out).with_suffix(".part")  # so a stopped file is not taken for a finished one
    with sf.SoundFile(unfinished, "w", SR, 1, format="MP3") as mp3:
        for number, paragraph in enumerate(paragraphs, 1):
            print(f"\rSaving {number} of {len(paragraphs)}", end="", flush=True)
            for audio, _ in say_parts(paragraph, voice, speed):
                mp3.write(audio)
            mp3.write(np.zeros(int(0.4 * SR), np.float32))  # a longer pause after a paragraph
    unfinished.replace(out)
    print(f"\nSaved {out}")


def serve():
    """Speech for the Obsidian plugin: one JSON request per input line, one JSON answer per audio part."""
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)  # library messages must not mix with the answers
    requests, newest = queue.Queue(), 0

    def read():
        nonlocal newest
        for line in sys.stdin:
            request = json.loads(line)
            newest = request["play"]  # a newer play cancels the older one
            requests.put(request)
        requests.put(None)

    def answer(**fields):
        print(json.dumps(fields), file=answers, flush=True)

    warm_up("af_heart")
    answer(voices=local_voices(), skipped_headings=STOP.pattern)
    threading.Thread(target=read, daemon=True).start()
    while (request := requests.get()) is not None:
        play, block, text = request["play"], request["block"], request["text"]
        voice = matching_voice(request["voice"], request.get("sample", text)) if text else ""
        spoken, length = [], 0.0
        speech = "" if CAPTION.match(text) else clean(text)
        try:
            for audio, words in say_parts(speech, voice, request["speed"]) if speech else []:
                if play != newest:
                    break
                spoken += [(word, length + start) for word, start in words]
                offset, length = length, length + len(audio) / SR
                times = [round(t, 3) if np.isfinite(t) else None for t in word_times(text.split(), spoken, length)]
                samples = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
                answer(play=play, block=block, offset=offset, times=times, audio=base64.b64encode(samples).decode())
            answer(play=play, block=block, finished=True)
        except Exception as error:
            answer(play=play, block=block, error=str(error))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="?", help="PDF, Markdown, EPUB or saved .html path, or article URL")
    ap.add_argument("-o", "--out", help="save an MP3 file and do not play")
    ap.add_argument("--voice", help="default: af_heart, or tr_female_5 for Turkish text")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--vision", action="store_true", help="PDF layout by vision model (docling)")
    ap.add_argument("--dry", action="store_true", help="print cleaned text only")
    ap.add_argument("--serve", action="store_true", help="speech for the Obsidian plugin")
    a = ap.parse_args()
    if a.serve:
        sys.exit(serve())
    if not a.src:
        ap.error("give a PDF, a Markdown file, an EPUB book, an .html file or a URL")
    text = read_text(a.src, a.vision)
    voice = a.voice or matching_voice("af_heart", text)
    if a.dry:
        print(text)
    elif a.out:
        save_mp3(text, a.out, voice, a.speed)
    else:
        speak(text, voice, a.speed)
