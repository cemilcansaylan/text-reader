# Packs the app with Python and all models. Run download_models.py first, then: pyinstaller paper_reader.spec
import sys

from PyInstaller.utils.hooks import collect_all, copy_metadata

datas = copy_metadata("docling-slim")  # docling finds its own plugins by this metadata
binaries, hiddenimports = [], []
for package in ("kokoro", "misaki", "en_core_web_sm", "language_tags", "espeakng_loader", "docling", "docling_parse",
                "latex2mathml", "kernels", "torchvision"):  # these load files that PyInstaller cannot see
    package_datas, package_binaries, package_imports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports

analysis = Analysis(["paper_reader_gui.py", "paper_reader.py"], datas=datas, binaries=binaries, hiddenimports=hiddenimports,
                    runtime_hooks=["portaudio_hook.py"] if sys.platform == "linux" else [],
                    excludes=["triton"])  # 1 GB compiler, only for torch.compile
analysis.binaries = [b for b in analysis.binaries if not b[0].startswith("libasound")]  # must match the user's sound system
pyz = PYZ(analysis.pure)


def program(name, other_script, console):
    scripts = [s for s in analysis.scripts if s[0] != other_script]
    return EXE(pyz, scripts, name=name, console=console, exclude_binaries=True)


window = program("PaperReader", "paper_reader", console=False)
terminal = program("paper-reader-cli", "paper_reader_gui", console=True)
models = Tree("models", prefix="models", excludes=[".cache", ".DS_Store", "._*"])
folder = COLLECT(window, terminal, analysis.binaries, analysis.datas, models, name="PaperReader")
if sys.platform == "darwin":
    BUNDLE(folder, name="PaperReader.app",
           info_plist={"LSBackgroundOnly": False, "NSHighResolutionCapable": True})  # the terminal program would hide the window
