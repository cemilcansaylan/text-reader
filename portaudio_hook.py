"""Runs first in the packed Linux app: sounddevice looks for PortAudio only in system folders, so point it to the packed one."""
import ctypes.util
import sys
from pathlib import Path

system_search = ctypes.util.find_library


def find_library(name):
    if name == "portaudio":
        return str(Path(sys._MEIPASS) / "libportaudio.so.2")
    return system_search(name)


ctypes.util.find_library = find_library
