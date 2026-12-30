"""Paper Reader GUI: scroll through the PDF itself, the line being spoken is highlighted and followed.
Keep paper_reader.py in the same folder.   run: python paper_reader_gui.py [paper.pdf]
"""
import paper_reader as pr  # first: it sets offline mode before any model library loads
import bisect, json, math, queue, re, sys, threading, time, tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, font, messagebox
from tkinter.scrolledtext import ScrolledText

import numpy as np
import pymupdf
import sounddevice as sd
import soundfile as sf

from paper_reader import (SR, clean, epub_book, from_html, is_epub, is_markdown, markdown_paragraphs, matching_voice,
                          pdf_paragraphs, pdf_paragraphs_vision, word_times)

VOICES = ["af_heart", "af_bella", "af_nicole", "am_michael", "am_fenrir", "bf_emma", "bm_george"]
SPEEDS = [0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5]
GAP = np.zeros(int(SR * 0.4), np.float32)  # pause between paragraphs
PAD = 14  # pixels around and between pages
PANEL_WIDTH, PANEL_HEIGHT = 380, 118
PARTS_AHEAD = 4  # audio parts prepared before they are needed
CHARACTERS_PER_SECOND = 14  # measured with Kokoro at speed 1.0, for the time estimates
STATE_FILE = Path.home() / ".paper_reader.json"  # last position of each paper, theme and highlight colour

FONT = "Helvetica"
THEMES = {
    "Light": dict(bar="#ffffff", side="#f7f9fb", back="#e2e7ee", text="#1a2330", soft="#536173", button="#eef2f7",
                  hover="#dfe6ef", accent="#1d56a8", accent_hover="#174788", on_accent="#ffffff", chosen="#dbe7f7", track="#d5dce5"),
    "Dark": dict(bar="#19202a", side="#19202a", back="#10151c", text="#e6ebf2", soft="#a9b5c4", button="#283241",
                 hover="#344154", accent="#9cc2ff", accent_hover="#c4dbff", on_accent="#0e1a2b", chosen="#2a3950", track="#303b4a"),
}
THEMES["Dark pages"] = THEMES["Dark"]  # dark window, and the pages are inverted too
HIGHLIGHTS = {  # paragraph and spoken line
    "Yellow": ((1, 0.96, 0.78), (1, 0.84, 0.36)), "Green": ((0.88, 0.97, 0.86), (0.63, 0.88, 0.58)),
    "Blue": ((0.87, 0.94, 1), (0.6, 0.8, 1)), "Pink": ((1, 0.9, 0.94), (1, 0.7, 0.82)),
}
WORD = "#d9480f"  # underline of the spoken word


def as_hex(color):
    return "#" + "".join(f"{round(c * 255):02x}" for c in color)


def minutes(characters, speed):
    m = characters / CHARACTERS_PER_SECOND / speed / 60
    if round(m) >= 60:
        return f"{round(m) // 60} h {round(m) % 60} min"
    return "< 1 min" if m < 1 else f"{round(m)} min"


class RoundButton(tk.Canvas):
    """Tk has no round buttons, so this one is drawn."""

    def __init__(self, parent, text, action, hint="", width=None, height=36, radius=10, accent=False, surface="bar", flat=False):
        self.text, self.hint, self.radius, self.accent, self.surface, self.flat = text, hint, radius, accent, surface, flat
        self.size = 20 if height > 50 else 15 if text in "−+" else 13
        width = width or font.Font(family=FONT, size=self.size).measure(text) + 28
        super().__init__(parent, width=width, height=height, highlightthickness=0, cursor="hand2")
        self.bind("<Button-1>", lambda _: (self.winfo_toplevel().show_hint(None), action()))
        self.bind("<Enter>", lambda _: (self.draw(True), self.winfo_toplevel().show_hint(self)))
        self.bind("<Leave>", lambda _: (self.draw(), self.winfo_toplevel().show_hint(None)))

    def set_text(self, text):
        self.text = text
        self.draw()

    def draw(self, hover=False):
        colors = self.winfo_toplevel().colors
        fill = colors[("accent_hover" if hover else "accent") if self.accent else ("hover" if hover else "bar" if self.flat else "button")]
        ink = colors["on_accent" if self.accent else "text"]
        w, h, r = int(self["width"]), int(self["height"]), self.radius
        self.delete("all")
        self.configure(background=colors[self.surface])
        for x, y in ((0, 0), (w - 2 * r - 1, 0), (0, h - 2 * r - 1), (w - 2 * r - 1, h - 2 * r - 1)):
            self.create_oval(x, y, x + 2 * r, y + 2 * r, fill=fill, outline=fill)
        self.create_rectangle(r, 0, w - r - 1, h - 1, fill=fill, outline=fill)
        self.create_rectangle(0, r, w - 1, h - r - 1, fill=fill, outline=fill)
        x, y, s = w / 2, h / 2, h / 8
        if self.text == "play":
            self.create_polygon(x - s, y - 1.4 * s, x - s, y + 1.4 * s, x + 1.5 * s, y, fill=ink)
        elif self.text == "pause":
            self.create_rectangle(x - 1.2 * s, y - 1.3 * s, x - 0.4 * s, y + 1.3 * s, fill=ink, outline=ink)
            self.create_rectangle(x + 0.4 * s, y - 1.3 * s, x + 1.2 * s, y + 1.3 * s, fill=ink, outline=ink)
        elif self.text == "stop":
            self.create_rectangle(x - 1.2 * s, y - 1.2 * s, x + 1.2 * s, y + 1.2 * s, fill=ink, outline=ink)
        elif self.text == "more":
            for dot in (x - 1.5 * s, x, x + 1.5 * s):
                self.create_oval(dot - 2, y - 2, dot + 2, y + 2, fill=ink, outline=ink)
        elif self.text in ("previous", "next"):
            d = 1 if self.text == "next" else -1
            self.create_polygon(x - d * s, y - 1.2 * s, x - d * s, y + 1.2 * s, x + d * s, y, fill=ink)
            self.create_line(x + d * 1.3 * s, y - 1.2 * s, x + d * 1.3 * s, y + 1.2 * s, width=2, fill=ink)
        else:
            self.create_text(x, y, text=self.text, fill=ink, font=(FONT, self.size))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Paper Reader")
        self.geometry("1280x820")
        self.minsize(900, 560)
        self.lock = threading.Lock()  # the voice model speaks one part at a time
        self.ui, self.stop, self.pause = queue.Queue(), threading.Event(), threading.Event()
        self.stop.set()
        self.source, self.items, self.sections, self.doc = "", [], [], None
        self.cur, self.now, self.line, self.geo = 0, None, None, {}
        self.zoom, self.scale, self.offs, self.imgs, self.drawn, self.pending = 1.0, 1.0, [], {}, None, False
        self.follow = True
        self.state_file = self.read_state()
        self.voices = pr.local_voices(VOICES)
        self.voice, self.speed = VOICES[0], 1.0
        self.theme = self.state_file.get("theme", "Light")
        self.color = self.state_file.get("highlight", "Yellow")
        self.colors = THEMES[self.theme]
        self.vision = tk.BooleanVar()

        self.build_top_bar()
        self.build_body()
        self.build_player()
        self.hint = tk.Label(self, font=(FONT, 12), padx=8, pady=4)
        self.back = RoundButton(self.area, "Back to reading", self.back_to_reading, accent=True, surface="back")
        self.apply_theme()
        self.bind_keys()
        self.protocol("WM_DELETE_WINDOW", lambda: (self.halt(), self.destroy()))
        self.poll()
        threading.Thread(target=self.warmup, daemon=True).start()  # load voices at start, no PDF needed

    # --- window --------------------------------------------------------------
    def build_top_bar(self):
        self.top = tk.Frame(self, padx=16, pady=10)
        self.top.pack(fill="x")
        RoundButton(self.top, "Open paper", self.open_dialog, "Open a PDF, an EPUB book, a Markdown note, a saved page or a URL", accent=True).pack(side="left")
        self.theme_button = RoundButton(self.top, self.theme, self.next_theme, "Light, dark, or dark with dark pages", width=100)
        self.theme_button.pack(side="right")
        self.color_button = RoundButton(self.top, self.color, self.next_color, "Highlight colour", width=74)
        self.color_button.pack(side="right", padx=8)
        RoundButton(self.top, "+", lambda: self.set_zoom(self.zoom + 0.1), "Zoom in", width=36).pack(side="right")
        self.zoom_label = tk.Label(self.top, text="100%", width=5, font=(FONT, 13))
        self.zoom_label.pack(side="right")
        RoundButton(self.top, "−", lambda: self.set_zoom(self.zoom - 0.1), "Zoom out", width=36).pack(side="right")
        self.name = tk.Label(self.top, text="Paper Reader", anchor="w", font=(FONT, 14, "bold"))
        self.name.pack(side="left", fill="x", expand=True, padx=14)

    def build_body(self):
        self.body = tk.Frame(self)
        self.body.pack(fill="both", expand=True)
        self.side = tk.Text(self.body, width=30, wrap="word", borderwidth=0, highlightthickness=0, padx=0, pady=12,
                            cursor="arrow", font=(FONT, 13), state="disabled")
        self.side.pack(side="left", fill="y")
        self.area = tk.Frame(self.body)
        self.area.pack(side="left", fill="both", expand=True)
        self.view = tk.Canvas(self.area, highlightthickness=0, xscrollincrement=10, yscrollincrement=10)
        self.sb = ttk.Scrollbar(self.area, command=self.scrollbar)
        self.view.configure(yscrollcommand=lambda a, b: (self.sb.set(a, b), self.schedule()))
        self.view.pack(side="left", fill="both", expand=True)
        self.text = ScrolledText(self.area, wrap="word", font=("Georgia", 15), padx=48, pady=24, spacing3=12, borderwidth=0,
                                 highlightthickness=0)
        self.view.bind("<Button-1>", self.click)
        self.view.bind("<MouseWheel>", self.wheel)
        self.view.bind("<Shift-MouseWheel>", lambda ev: self.view.xview_scroll(-1 if ev.delta > 0 else 1, "units"))
        if self.tk.call("tk", "windowingsystem") == "x11":  # Linux sends the wheel as buttons 4 and 5
            self.view.bind("<Button-4>", lambda _: self.page_scroll(-0.1))
            self.view.bind("<Button-5>", lambda _: self.page_scroll(0.1))
        self.view.bind("<Configure>", lambda _: self.after_idle(self.layout))
        self.text.bind("<Button-1>", lambda ev: self.play(int(self.text.index(f"@{ev.x},{ev.y}").split(".")[0]) - 1))

    def build_player(self):
        """Small panel above the page. Drag it by any free place."""
        self.player = tk.Canvas(self, width=PANEL_WIDTH, height=PANEL_HEIGHT, highlightthickness=0, cursor="fleur")
        self.speed_button = RoundButton(self.player, "1.0×", self.choose_speed, "Reading speed", 56, 44, flat=True)
        self.play_button = RoundButton(self.player, "play", self.toggle, "Play or pause (Space)", 48, 44, flat=True)
        self.more_button = RoundButton(self.player, "more", self.show_more, "Voice, pronunciation and Save MP3", 48, 44, flat=True)
        buttons = [self.speed_button,
                   RoundButton(self.player, "previous", lambda: self.step(-1), "Previous paragraph", 48, 44, flat=True),
                   self.play_button,
                   RoundButton(self.player, "stop", self.halt, "Stop", 48, 44, flat=True),
                   RoundButton(self.player, "next", lambda: self.step(1), "Next paragraph", 48, 44, flat=True),
                   self.more_button]
        for n, button in enumerate(buttons):
            button.place(x=PANEL_WIDTH * (n + 0.5) / len(buttons), y=PANEL_HEIGHT - 36, anchor="center")
        self.title_text, self.status_text = "No paper open", ""
        self.panel_place = self.state_file.get("panel", [0.5, 0.96])  # share of the free width and height
        self.player.bind("<Button-1>", lambda ev: setattr(self, "grip", (ev.x, ev.y)))
        self.player.bind("<B1-Motion>", self.drag_panel)
        self.player.bind("<ButtonRelease-1>", lambda _: self.write_state())
        self.bind("<Configure>", lambda ev: self.put_panel() if ev.widget is self else None)

    def panel_room(self):
        """Free width and height for the panel, below the top bar."""
        top = self.top.winfo_height()
        return max(self.winfo_width() - PANEL_WIDTH, 1), max(self.winfo_height() - top - PANEL_HEIGHT, 1), top

    def put_panel(self):
        width, height, top = self.panel_room()
        self.player.place(x=round(self.panel_place[0] * width), y=round(top + self.panel_place[1] * height))
        tk.Misc.lift(self.player)
        self.draw_panel()

    def drag_panel(self, ev):
        width, height, top = self.panel_room()
        x = self.player.winfo_x() + ev.x - self.grip[0]
        y = self.player.winfo_y() + ev.y - self.grip[1] - top
        self.panel_place = [min(max(x / width, 0), 1), min(max(y / height, 0), 1)]
        self.put_panel()

    def color_below(self, x, y):
        """Colour of the page under a window position. Tk has no transparent corners, so they are painted with it."""
        x, y = x + self.winfo_rootx() - self.area.winfo_rootx(), y + self.winfo_rooty() - self.area.winfo_rooty()
        if x < 0:
            return self.colors["side"]
        if not self.doc:
            return self.colors["bar" if self.text.winfo_ismapped() else "back"]
        x, y = self.view.canvasx(x), self.view.canvasy(y)
        for n, (image, _) in self.imgs.items():
            column, row = int(x - self.left(n)), int(y - self.offs[n])
            if 0 <= column < image.width() and 0 <= row < image.height():
                return as_hex(c / 255 for c in image.get(column, row))
        return self.colors["back"]

    def draw_panel(self):
        panel, c, w, h, r = self.player, self.colors, PANEL_WIDTH, PANEL_HEIGHT, 18
        panel.delete("all")
        panel.configure(background=c["bar"])
        for x, y in ((0, 0), (w - r, 0), (0, h - r), (w - r, h - r)):
            below = self.color_below(panel.winfo_x() + min(x, w - 1) + (r - 1) * (x > 0), panel.winfo_y() + y + (r - 1) * (y > 0))
            panel.create_rectangle(x, y, x + r, y + r, fill=below, outline=below)
        centers = ((w - r - 1, h - r - 1, 0), (r, h - r - 1, 90), (r, r, 180), (w - r - 1, r, 270))
        outline = [(x + r * math.cos(math.radians(start + turn)), y + r * math.sin(math.radians(start + turn)))
                   for x, y, start in centers for turn in range(0, 91, 10)]
        panel.create_polygon(outline, fill=c["bar"], outline=c["track"])
        panel.create_text(w / 2, 22, text=self.title_text, fill=c["text"], font=(FONT, 14, "bold"))
        panel.create_text(w / 2, 42, text=self.status_text, fill=c["soft"], font=(FONT, 12))
        total = sum(len(t) for t, _ in self.items)
        done = sum(len(t) for t, _ in self.items[:self.cur]) / total if total else 0
        panel.create_line(24, 58, w - 24, 58, width=3, fill=c["track"], capstyle="round")
        if done:
            panel.create_line(24, 58, 24 + done * (w - 48), 58, width=3, fill=c["accent"], capstyle="round")

    def show_more(self):
        menu, voices = tk.Menu(self, tearoff=False), tk.Menu(self, tearoff=False)
        for name in self.voices:
            mark = "✓ " if name == self.voice else "    "
            voices.add_command(label=mark + name, command=lambda name=name: self.set_voice(name, self.speed))
        menu.add_cascade(label="Voice", menu=voices)
        menu.add_command(label="Pronunciation", command=self.edit_pronunciations)
        menu.add_command(label="Save MP3", command=self.save)
        menu.tk_popup(self.more_button.winfo_rootx(), self.more_button.winfo_rooty())

    def bind_keys(self):
        for key, act in (("<space>", self.toggle), ("<Next>", lambda: self.page_scroll(1)), ("<Prior>", lambda: self.page_scroll(-1)),
                         ("<Down>", lambda: self.page_scroll(0.1)), ("<Up>", lambda: self.page_scroll(-0.1)),
                         ("<Left>", lambda: self.step(-1)), ("<Right>", lambda: self.step(1))):
            self.bind_all(key, lambda ev, act=act: act() if self.in_window(ev.widget) else None)
        for modifier in ("Command", "Control") if sys.platform == "darwin" else ("Control",):
            self.bind_all(f"<{modifier}-o>", lambda _: self.open_dialog())
            self.bind_all(f"<{modifier}-equal>", lambda _: self.set_zoom(self.zoom + 0.1))
            self.bind_all(f"<{modifier}-plus>", lambda _: self.set_zoom(self.zoom + 0.1))
            self.bind_all(f"<{modifier}-minus>", lambda _: self.set_zoom(self.zoom - 0.1))
            self.bind_all(f"<{modifier}-Key-0>", lambda _: self.set_zoom(1.0))

    def in_window(self, widget):
        """False in the dialogs, where these keys are for typing."""
        return isinstance(widget, tk.Misc) and widget.winfo_toplevel() is self

    def show_hint(self, button):
        self.hint.place_forget()
        if button and button.hint:
            self.hint.config(text=button.hint, background=self.colors["text"], foreground=self.colors["bar"])
            x = button.winfo_rootx() - self.winfo_rootx() + button.winfo_width() / 2
            y = button.winfo_rooty() - self.winfo_rooty()
            y = y + button.winfo_height() + 4 if y < self.winfo_height() / 2 else y - 32
            half = self.hint.winfo_reqwidth() / 2
            self.hint.place(x=min(max(x, half + 8), self.winfo_width() - half - 8), y=y, anchor="n")
            self.hint.lift()

    def apply_theme(self):
        c = self.colors = THEMES[self.theme]
        self.top.configure(background=c["bar"])
        for label in (self.name, self.zoom_label):
            label.configure(background=c["bar"], foreground=c["text"])
        self.configure(background=c["back"])
        self.view.configure(background=c["back"])
        self.text.configure(background=c["bar"], foreground=c["text"])
        self.text.tag_config("heading", font=("Georgia", 20, "bold"), spacing1=14)
        self.text.tag_config("now", background=as_hex(self.marks()[0]))
        self.text.tag_config("word", background=as_hex(self.marks()[1]), underline=True)
        self.text.tag_raise("word")
        self.side.configure(background=c["side"], foreground=c["text"])
        for button in self.all_buttons(self):
            button.draw()
        self.show_sections()
        self.drawn = None
        self.layout()
        self.draw_panel()

    def all_buttons(self, parent):
        for child in parent.winfo_children():
            if isinstance(child, RoundButton):
                yield child
            yield from self.all_buttons(child)

    def marks(self):
        """Paragraph and line colour. Dark versions are used where the text is light."""
        if self.theme == "Light" or (self.theme == "Dark" and self.doc):
            return HIGHLIGHTS[self.color]
        return [tuple(c * share for c in color) for color, share in zip(HIGHLIGHTS[self.color], (0.25, 0.42))]

    def next_theme(self):
        names = list(THEMES)
        self.theme = names[(names.index(self.theme) + 1) % len(names)]
        self.theme_button.set_text(self.theme)
        self.apply_theme()
        self.write_state()

    def next_color(self):
        names = list(HIGHLIGHTS)
        self.color = names[(names.index(self.color) + 1) % len(names)]
        self.color_button.set_text(self.color)
        self.apply_theme()
        self.write_state()

    # --- remembered settings -------------------------------------------------
    def read_state(self):
        try:
            return json.loads(STATE_FILE.read_text())
        except (OSError, ValueError):  # first start or damaged file
            return {}

    def write_state(self):
        self.state_file.update(theme=self.theme, highlight=self.color, panel=self.panel_place)
        if self.items:
            papers = self.state_file.setdefault("papers", {})
            papers[self.source] = {"paragraph": self.cur, "voice": self.voice, "speed": self.speed}
        STATE_FILE.write_text(json.dumps(self.state_file, indent=1))

    # --- voice ---------------------------------------------------------------
    def warmup(self):
        try:
            if not pr.local_voices():
                self.ui.put((self.status, "First start, downloading model and voices…"))
            self.voices = pr.fetch_models()
            self.ui.put((self.status, "Loading voice model…"))
            with self.lock:
                pr.warm_up(VOICES[0])
            self.ui.put((self.status, self.place() if self.items else f"{len(self.voices)} voices ready"))
        except Exception as e:
            self.ui.put((messagebox.showerror, "Voice setup failed", f"{e}\n\nThe first start needs internet."))

    def parts(self, text, voice, speed):
        """Speech of one paragraph part by part. The lock is free between parts, so a new Play waits for one part only."""
        parts = pr.say_parts(text, voice, speed)
        while True:
            with self.lock:
                part = next(parts, None)
            if part is None:
                return
            yield part

    def choose_speed(self):
        menu = tk.Menu(self, tearoff=False)
        for speed in SPEEDS:
            menu.add_command(label=f"{speed}×", command=lambda speed=speed: self.set_voice(self.voice, speed))
        menu.tk_popup(self.speed_button.winfo_rootx(), self.speed_button.winfo_rooty())

    def set_voice(self, voice, speed):
        self.voice, self.speed = voice, speed
        self.speed_button.set_text(f"{speed}×")
        self.show_sections()
        if not self.stop.is_set():  # continue this paragraph with the new voice
            self.play(self.cur)
        elif self.items:
            self.status(self.place())

    # --- helpers -------------------------------------------------------------
    def poll(self):
        while not self.ui.empty():
            f, *a = self.ui.get()
            f(*a)
        self.after(30, self.poll)

    def status(self, s):
        self.status_text = s
        self.draw_panel()

    def place(self):
        left = sum(len(t) for t, _ in self.items[self.cur:])
        return f"Paragraph {self.cur + 1} of {len(self.items)}, {minutes(left, self.speed)} left"

    def show_place(self):
        titles = [title for first, title in self.sections if first <= self.cur]
        title = (titles or ["Start"])[-1]
        self.title_text = title if len(title) < 42 else title[:40] + "…"
        self.status(self.place())
        self.show_sections()

    def show_sections(self):
        c, side = self.colors, self.side
        side.configure(state="normal")
        side.delete("1.0", "end")
        chosen = max([n for n, (first, _) in enumerate(self.sections) if first <= self.cur], default=None)
        ends = [first for first, _ in self.sections[1:]] + [len(self.items)]
        for n, ((first, title), end) in enumerate(zip(self.sections, ends)):
            tag, length = f"section{n}", sum(len(t) for t, _ in self.items[first:end])
            side.insert("end", title + "\n", (tag, "title"))
            side.insert("end", minutes(length, self.speed) + "\n", (tag, "time"))
            side.tag_config(tag, background=c["chosen"] if n == chosen else c["side"])
            side.tag_bind(tag, "<Button-1>", lambda _, first=first: self.play(first))
            side.tag_bind(tag, "<Enter>", lambda _: side.configure(cursor="hand2"))
            side.tag_bind(tag, "<Leave>", lambda _: side.configure(cursor="arrow"))
        side.tag_config("title", lmargin1=16, lmargin2=16, rmargin=12, spacing1=8)
        side.tag_config("time", lmargin1=16, font=(FONT, 11), foreground=c["soft"], spacing3=8)
        if chosen is not None:
            side.see(f"{2 * chosen + 2}.0")
        side.configure(state="disabled")

    # --- continuous page view ------------------------------------------------
    def set_zoom(self, zoom):
        self.zoom = min(max(round(zoom, 1), 0.4), 3.0)
        self.zoom_label.config(text=f"{round(self.zoom * 100)}%")
        self.layout()

    def left(self, n):
        """Left edge of page n. Pages narrower than the window are centred."""
        return max(PAD, (self.view.winfo_width() - self.doc[n].rect.width * self.scale) / 2)

    def layout(self):
        """Stack all pages vertically, 100 % is the window width. Pages are drawn only when near the view."""
        if not self.doc:
            return
        w = self.view.winfo_width()
        if self.drawn == (w, self.zoom):
            return self.schedule()
        self.drawn = (w, self.zoom)
        height = float((self.view.cget("scrollregion").split() or [0, 0, 0, 1])[3])
        place = self.view.canvasy(0) / height
        self.scale = self.zoom * max(w - 2 * PAD, 300) / max(p.rect.width for p in self.doc)
        self.view.delete("all")
        self.imgs.clear()
        self.offs, y = [], PAD
        for n, p in enumerate(self.doc):
            h, x = p.rect.height * self.scale, self.left(n)
            page = "#000000" if self.theme == "Dark pages" else "white"
            self.view.create_rectangle(x, y, x + p.rect.width * self.scale, y + h, fill=page, outline="")
            self.offs.append(y)
            y += h + PAD
        widest = max(p.rect.width for p in self.doc) * self.scale + 2 * PAD
        self.view.configure(scrollregion=(0, 0, max(w, widest), y))
        self.view.yview_moveto(place)  # keep the same place after a zoom
        self.schedule()

    def schedule(self):
        if not self.pending:
            self.pending = True
            self.after(20, self.refresh)

    def refresh(self):
        self.pending = False
        if not self.doc or not self.offs:
            return
        top, h = self.view.canvasy(0), self.view.winfo_height()
        near = {n for n, y in enumerate(self.offs) if y < top + 2 * h and y + self.doc[n].rect.height * self.scale > top - h}
        for n in set(self.imgs) - near:  # free pages far away
            self.view.delete(self.imgs.pop(n)[1])
        for n in near - set(self.imgs):
            self.render(n)
        self.draw_panel()  # the page moved below its corners

    def render(self, n):
        p, marks, inverted = self.doc[n], [], self.theme == "Dark pages"
        for k, (pg, r) in enumerate(self.geom(self.now)["lines"] if self.now is not None else []):
            if pg == n:
                color = self.marks()[k == self.line]
                a = p.add_highlight_annot(r)
                a.set_colors(stroke=[1 - c for c in color] if inverted else color)  # the page is inverted afterwards
                a.update()
                marks.append(a)
        pix = p.get_pixmap(matrix=pymupdf.Matrix(self.scale, self.scale))
        for a in marks:
            p.delete_annot(a)
        if inverted:
            pix.invert_irect()
        img = tk.PhotoImage(data=pix.tobytes("ppm"))  # no PNG compression, much faster
        if n in self.imgs:
            self.view.itemconfig(self.imgs[n][1], image=img)
            self.imgs[n] = (img, self.imgs[n][1])
        else:
            self.imgs[n] = (img, self.view.create_image(self.left(n), self.offs[n], anchor="nw", image=img))
        self.view.tag_raise("word")

    def geom(self, i):
        """Word and line boxes of paragraph i, read from the PDF page itself (works for both layout engines)."""
        if i not in self.geo:
            words, wline, lines, keys, seen = [], [], [], {}, set()
            for li, (pg, r, _) in enumerate(self.items[i][1]):
                for x0, y0, x1, y1, w, b, ln, _ in self.doc[pg].get_text("words", clip=r + (-1, -1, 1, 1), sort=False):
                    box = pymupdf.Rect(x0, y0, x1, y1)
                    if (pg, tuple(box)) in seen or pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2) not in r + (-1, -1, 1, 1):
                        continue
                    seen.add((pg, tuple(box)))
                    k = keys.setdefault((li, b, ln), len(lines))  # PDF's own line numbers within each box
                    if k == len(lines):
                        lines.append((pg, pymupdf.Rect(box)))
                    else:
                        lines[k] = (pg, lines[k][1] | box)
                    words.append((pg, box, w))
                    wline.append(k)
            self.geo[i] = {"words": words, "wline": wline, "lines": lines or [(pg, r) for pg, r, _ in self.items[i][1]], "times": []}
        return self.geo[i]

    def highlight(self, i, line):
        pages = {pg for pg, _ in (self.geom(self.now)["lines"] if self.now is not None else [])}
        self.now, self.line = i, line
        pages |= {pg for pg, _ in (self.geom(i)["lines"] if i is not None else [])}
        for n in pages & set(self.imgs):  # redraw visible pages, others are drawn when scrolled to
            self.render(n)

    def show_line(self, n, r):
        if not self.follow:
            return
        y, top, h = self.offs[n] + r.y0 * self.scale, self.view.canvasy(0), self.view.winfo_height()
        if not top + 0.15 * h < y < top + 0.75 * h:
            self.view.yview_moveto(max(0, y - 0.3 * h) / float(self.view.cget("scrollregion").split()[3]))

    def scrolled_away(self):
        """You scrolled yourself, so stop following the voice until you ask for it."""
        if not self.stop.is_set() and self.doc:
            self.follow = False
            self.back.place(relx=0.5, y=16, anchor="n")
            tk.Misc.lift(self.back)

    def back_to_reading(self):
        self.follow = True
        self.back.place_forget()
        if self.now is not None:
            self.show_line(*self.geom(self.now)["lines"][self.line])

    def wheel(self, ev):
        self.scrolled_away()
        self.view.yview_scroll(-ev.delta if abs(ev.delta) < 120 else -3 * ev.delta // 120, "units")

    def scrollbar(self, *args):
        self.scrolled_away()
        self.view.yview(*args)

    def page_scroll(self, pages):
        self.scrolled_away()
        self.view.yview_scroll(round(pages * self.view.winfo_height() / 10), "units")

    def click(self, ev):
        if not self.doc or not self.offs:
            return
        x, y = self.view.canvasx(ev.x), self.view.canvasy(ev.y)
        n = max([k for k, o in enumerate(self.offs) if o <= y] or [0])
        pt = pymupdf.Point((x - self.left(n)) / self.scale, (y - self.offs[n]) / self.scale)
        hit = [i for i, (_, locs) in enumerate(self.items) if any(pg == n and pt in r + (-2, -3, 2, 3) for pg, r, _ in locs)]
        if hit:
            self.play(hit[0])

    # --- open a paper --------------------------------------------------------
    def open_dialog(self):
        c = self.colors
        box = tk.Toplevel(self, background=c["bar"], padx=20, pady=18)
        box.title("Open paper")
        box.colors, box.show_hint = c, lambda _: None  # the drawn buttons ask their window for these
        box.transient(self)
        box.geometry(f"+{self.winfo_rootx() + 60}+{self.winfo_rooty() + 70}")
        src = tk.StringVar(value=self.source)

        def browse():
            name = filedialog.askopenfilename(parent=box, filetypes=[("Papers, books and notes", "*.pdf *.epub *.md *.markdown *.html *.htm")])
            if name:
                src.set(name)

        def read():
            box.destroy()
            self.load(src.get().strip())

        tk.Label(box, text="PDF, EPUB book, Markdown note, saved page or article URL", background=c["bar"], foreground=c["text"], font=(FONT, 13)).grid(sticky="w")
        entry = tk.Entry(box, textvariable=src, width=56, font=(FONT, 13), background=c["side"], foreground=c["text"],
                         insertbackground=c["text"])
        entry.grid(row=1, column=0, pady=8, ipady=5)
        entry.bind("<Return>", lambda _: read())
        entry.focus()
        browse_button = RoundButton(box, "Choose file", browse)
        browse_button.grid(row=1, column=1, padx=(8, 0))
        tk.Checkbutton(box, text="Read the layout with the vision model (slower, for difficult PDFs)", variable=self.vision,
                       background=c["bar"], foreground=c["text"], activebackground=c["bar"], activeforeground=c["text"],
                       selectcolor=c["side"], highlightthickness=0, font=(FONT, 12)).grid(row=2, column=0, sticky="w")
        read_button = RoundButton(box, "Open", read, accent=True)
        read_button.grid(row=2, column=1, sticky="e", pady=(8, 0))
        browse_button.draw()
        read_button.draw()

    def edit_pronunciations(self):
        c = self.colors
        box = tk.Toplevel(self, background=c["bar"], padx=20, pady=18)
        box.title("Pronunciation")
        box.colors, box.show_hint = c, lambda _: None  # the drawn buttons ask their window for these
        box.transient(self)
        box.geometry(f"+{self.winfo_rootx() + 60}+{self.winfo_rooty() + 70}")

        def save():
            pr.PRONUNCIATIONS.write_text(words.get("1.0", "end-1c"), encoding="utf-8")
            box.destroy()
            self.set_voice(self.voice, self.speed)  # speaks the current paragraph again if it is playing

        tk.Label(box, text="One word per line, first as written, then as spoken. Example\nLorry = Lori", justify="left",
                 background=c["bar"], foreground=c["text"], font=(FONT, 13)).pack(anchor="w")
        words = tk.Text(box, width=48, height=14, font=(FONT, 13), background=c["side"], foreground=c["text"],
                        insertbackground=c["text"])
        words.pack(pady=10)
        if pr.PRONUNCIATIONS.exists():
            words.insert("1.0", pr.PRONUNCIATIONS.read_text(encoding="utf-8"))
        words.focus()
        save_button = RoundButton(box, "Save", save, accent=True)
        save_button.pack(anchor="e")
        save_button.draw()

    def load(self, source):
        if not source:
            return
        self.halt()
        self.status("Reading the page layout…")
        vision = self.vision.get()

        def job():
            try:
                if source.lower().endswith(".pdf"):
                    raw = (pdf_paragraphs_vision if vision else pdf_paragraphs)(source)
                    pairs = [(t, clean(t), locs) for t, locs in raw]
                    pairs = [pair for pair in pairs if pair[1]]
                    items = [(text, locs) for _, text, locs in pairs]
                    # a heading is the first line of a paragraph, the paper title at the start is not a section
                    sections = [(i, clean(t.split("\n")[0])) for i, (t, _, _) in enumerate(pairs) if "\n" in t and i > 1]
                    self.ui.put((self.show, source, items, sections, pymupdf.open(source)))
                elif is_epub(source):
                    title, paragraphs, chapters = epub_book(source)
                    self.ui.put((self.show, source, [(text, []) for text in paragraphs], chapters, None, title))
                elif is_markdown(source):
                    paragraphs = markdown_paragraphs(source)
                    sections = [(i, text) for i, (text, is_heading) in enumerate(paragraphs) if is_heading]
                    self.ui.put((self.show, source, [(text, []) for text, _ in paragraphs], sections, None))
                else:
                    self.ui.put((self.show, source, [(p, []) for p in clean(from_html(source)).splitlines()], [], None))
            except Exception as e:
                self.ui.put((messagebox.showerror, "Load failed", str(e)))
        threading.Thread(target=job, daemon=True).start()

    def show(self, source, items, sections, doc, title=None):
        self.source, self.items, self.doc, self.now, self.line, self.drawn, self.geo = source, items, doc, None, None, None, {}
        self.sections = ([] if sections and sections[0][0] == 0 else [(0, "Start")]) + sections
        last = self.state_file.get("papers", {}).get(source, {})
        self.cur = min(last.get("paragraph", 0), max(len(items) - 1, 0))
        self.name.config(text=(title or (items[0][0].splitlines()[0] if items else Path(source).name))[:110])
        sample = " ".join(text for text, _ in items[:200])
        self.set_voice(matching_voice(last.get("voice", self.voice), sample), last.get("speed", self.speed))
        for w in self.area.winfo_children():
            w.pack_forget()
        if doc:
            self.sb.pack(side="right", fill="y")
            self.view.pack(side="left", fill="both", expand=True)
            self.view.yview_moveto(0)
            self.update_idletasks()
            self.layout()
            if self.cur and items[self.cur][1]:
                self.follow = True
                self.show_line(*items[self.cur][1][0][:2])
        else:
            self.text.pack(fill="both", expand=True)
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.insert("1.0", "\n".join(t for t, _ in items))
            for i, _ in sections:
                self.text.tag_add("heading", f"{i + 1}.0", f"{i + 1}.end")
            self.text.configure(state="disabled")
            self.text.see(f"{self.cur + 1}.0")
        self.show_place()

    # --- play ----------------------------------------------------------------
    def mark(self, i, run):
        """Paragraph i starts now. None means the reading ended."""
        if run is not self.stop:
            return
        if i is None:
            run.set()
            self.view.delete("word")
            self.back.place_forget()
            self.play_button.set_text("play")
            self.highlight(None, None) if self.doc else self.clear_text_marks()
            return
        self.cur = i
        if not self.doc:
            self.clear_text_marks()
            self.text.tag_add("now", f"{i + 1}.0", f"{i + 1}.end")
            self.text.see(f"{i + 1}.0")
        self.show_place()
        self.write_state()

    def clear_text_marks(self):
        self.text.tag_remove("now", "1.0", "end")
        self.text.tag_remove("word", "1.0", "end")

    def learn_times(self, i, run, spoken, duration):
        if run is not self.stop:
            return
        if not self.doc:
            self.geo[i] = word_times(self.items[i][0].split(), spoken, duration)
        elif self.items[i][1]:
            words = [w for *_, w in self.geom(i)["words"]]
            self.geom(i)["times"] = word_times(words, spoken, duration) if words else []

    def at(self, i, t, run):
        """Follow the voice word by word: t = seconds of this paragraph already heard."""
        if run is not self.stop or run.is_set():
            return
        if not self.doc:
            return self.mark_text_word(i, t)
        if not self.items[i][1]:
            return
        g = self.geom(i)
        if not g["times"]:
            return self.highlight(i, 0) if (i, 0) != (self.now, self.line) else None
        j = max(0, bisect.bisect_right(g["times"], t) - 1)
        line = g["wline"][j]
        if (i, line) != (self.now, self.line):
            self.highlight(i, line)
            self.show_line(*g["lines"][line])
        pg, r, _ = g["words"][j]
        self.view.delete("word")
        if pg in self.imgs:
            x, y = self.left(pg), self.offs[pg] + r.y1 * self.scale + 2
            self.view.create_line(x + r.x0 * self.scale, y, x + r.x1 * self.scale, y, width=3, fill=WORD, tags="word")

    def mark_text_word(self, i, t):
        words = list(re.finditer(r"\S+", self.items[i][0]))
        word = words[max(0, bisect.bisect_right(self.geo.get(i, []), t) - 1)]
        self.text.tag_remove("word", "1.0", "end")
        self.text.tag_add("word", f"{i + 1}.{word.start()}", f"{i + 1}.{word.end()}")
        if self.follow:
            self.text.see(f"{i + 1}.{word.end()}")

    def play(self, start=0):
        if not self.items:
            return self.open_dialog()
        self.halt()
        run = self.stop = threading.Event()
        self.follow = True
        self.back.place_forget()
        self.cur = start
        self.play_button.set_text("pause")
        if not self.doc:
            self.text.yview(f"{start + 1}.0")
        self.show_place()
        texts, voice, speed, ready = [t for t, _ in self.items], self.voice, self.speed, queue.Queue(maxsize=PARTS_AHEAD)

        def hand_over(part):
            while not run.is_set():
                try:
                    return ready.put(part, timeout=0.2)
                except queue.Full:  # enough prepared, wait for the player
                    pass

        def gen():
            try:
                for i in range(start, len(texts)):
                    spoken, length = [], 0.0
                    for audio, words in self.parts(texts[i], voice, speed):
                        if run.is_set():
                            return
                        spoken = spoken + [(word, length + t) for word, t in words]
                        hand_over((i, audio, spoken, length))
                        length += len(audio) / SR
                    hand_over((i, GAP, spoken, length))
            except Exception as e:
                self.ui.put((messagebox.showerror, "Speech error", str(e)))
            hand_over(None)

        def out():
            try:
                with sd.OutputStream(samplerate=SR, channels=1, dtype="float32", latency="low") as s:
                    lag = getattr(s, "latency", 0.05) or 0.05  # seconds between writing and hearing
                    while not run.is_set():
                        try:
                            part = ready.get(timeout=0.2)
                        except queue.Empty:
                            continue
                        if part is None:
                            break
                        i, a, spoken, offset = part
                        if offset == 0:
                            self.ui.put((self.mark, i, run))
                        if a is not GAP:
                            self.ui.put((self.learn_times, i, run, spoken, offset + len(a) / SR))
                        for k in range(0, len(a), 2400):
                            while self.pause.is_set() and not run.is_set():
                                time.sleep(0.05)
                            if run.is_set():
                                break
                            s.write(a[k:k + 2400].reshape(-1, 1))
                            self.ui.put((self.at, i, offset + (k + 2400) / SR - lag, run))
            except sd.PortAudioError as e:
                self.ui.put((messagebox.showerror, "No sound", str(e)))
            self.ui.put((self.mark, None, run))

        threading.Thread(target=gen, daemon=True).start()
        threading.Thread(target=out, daemon=True).start()

    def step(self, direction):
        if self.items:
            self.play(min(max(self.cur + direction, 0), len(self.items) - 1))

    def toggle(self):
        if self.stop.is_set():
            return self.play(self.cur)
        (self.pause.clear if self.pause.is_set() else self.pause.set)()
        self.play_button.set_text("play" if self.pause.is_set() else "pause")

    def halt(self):
        self.stop.set()
        self.pause.clear()
        if self.items:
            self.write_state()

    def mp3_files(self):
        """[(file, first paragraph, end), ...] to save. For a book you choose between one file and one file per chapter."""
        by_chapter = is_epub(self.source) and messagebox.askyesnocancel(
            "Save MP3", "Save one MP3 per chapter?\n\nYes saves one file per chapter.\nNo saves the whole book in one file.")
        if by_chapter is None:  # cancelled
            return []
        if not by_chapter:
            path = filedialog.asksaveasfilename(defaultextension=".mp3", filetypes=[("MP3", "*.mp3")])
            return [(Path(path), 0, len(self.items))] if path else []
        parent = filedialog.askdirectory(title="Folder for the chapter files")
        if not parent:
            return []
        folder = Path(parent) / re.sub(r"\W+", "_", Path(self.source).stem)
        folder.mkdir(exist_ok=True)
        ends = [first for first, _ in self.sections[1:]] + [len(self.items)]
        return [(folder / f"{n:03}_{re.sub(r'\W+', '_', title)[:60]}.mp3", first, end)
                for n, ((first, title), end) in enumerate(zip(self.sections, ends), 1)]

    def save(self):
        texts = [t for t, _ in self.items]
        files = self.mp3_files() if texts else []
        if not files:
            return
        voice, speed = self.voice, self.speed

        def job():
            try:
                for path, first, end in files:
                    unfinished = path.with_suffix(".part")  # so a stopped chapter is not taken for a finished one
                    with sf.SoundFile(unfinished, "w", SR, 1, format="MP3") as mp3:
                        for k in range(first, end):
                            self.ui.put((self.status, f"Saving {k + 1} of {len(texts)}"))
                            for audio, _ in self.parts(texts[k], voice, speed):
                                mp3.write(audio)
                            mp3.write(GAP)
                    unfinished.replace(path)
                self.ui.put((self.status, f"Saved {files[0][0].name if len(files) == 1 else f'{len(files)} chapters'}"))
            except Exception as e:
                self.ui.put((messagebox.showerror, "Save failed", str(e)))
        threading.Thread(target=job, daemon=True).start()


if __name__ == "__main__":
    app = App()
    if len(sys.argv) > 1:
        app.after(300, app.load, sys.argv[1])
    app.mainloop()
