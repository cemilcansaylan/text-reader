// Reads the open Markdown note or PDF paper aloud. The Paper Reader app cleans the text and makes the speech.
const { FileView, MarkdownRenderer, MarkdownView, Notice, Plugin, PluginSettingTab, Setting, Component, Menu, loadPdfJs, setIcon } = require("obsidian");
const { execFile, spawn } = require("child_process");
const { existsSync } = require("fs");
const { homedir } = require("os");
const { createInterface } = require("readline");

const SAMPLE_RATE = 24000;
const PAUSE_BETWEEN_BLOCKS = 0.4; // seconds
const SECONDS_AHEAD = 60; // speech prepared before it is needed
const CHARACTERS_PER_SECOND = 14; // measured with Kokoro at speed 1.0
const SPEEDS = [0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5];
const READABLE_BLOCKS = ["heading", "paragraph", "list", "blockquote", "callout"];
const NOT_SPOKEN = "sup, table, pre, script, style, figure, button, mjx-container, .math, .internal-embed, .image-embed, .callout-icon";
const LONGEST_HEADING = 150; // characters
const SHORTEST_PHRASE = 20; // letters that are enough to find a place in a PDF
const DEFAULT_SETTINGS = {
  program: "/Applications/PaperReader.app/Contents/MacOS/paper-reader-cli",
  voice: "af_heart",
  speed: 1.0,
  skipSections: true,
  panel: [0.5, 0.94],
};

/** Every visible word below an element, with its place in the document. */
function findWords(element) {
  const words = [];
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT, (node) =>
    node.parentElement.closest(NOT_SPOKEN) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT
  );
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const line = node.parentElement.closest("li, p, h1, h2, h3, h4, h5, h6, .callout-title") ?? element;
    for (const match of node.data.matchAll(/\S+/g)) {
      const end = match.index + match[0].length;
      const last = words[words.length - 1];
      const continues = match.index === 0 && last?.line === line && last.end === last.endNode.length;
      if (continues) {
        // One word split by formatting, such as **bo**ld
        last.text += match[0];
        last.endNode = node;
        last.end = end;
      } else {
        words.push({ node, endNode: node, line, text: match[0], start: match.index, end });
      }
    }
  }
  return words;
}

function wordRange(first, last = first) {
  const range = document.createRange();
  range.setStart(first.node, first.start);
  range.setEnd(last.endNode, last.end);
  return range;
}

/** Only letters and digits, because the app changes spaces, hyphens and signs in the text of a PDF. */
function lettersOf(text) {
  return text.normalize("NFKD").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
}

/** The letters of every page in one string, and the place in it where each page starts. */
async function readPdfLetters(data) {
  const pdfjs = await loadPdfJs();
  const pdf = await pdfjs.getDocument({ data }).promise;
  const pageStarts = [];
  let letters = "";
  for (let number = 1; number <= pdf.numPages; number++) {
    const page = await pdf.getPage(number);
    const content = await page.getTextContent();
    pageStarts.push(letters.length);
    letters += lettersOf(content.items.map((item) => item.str ?? "").join(" "));
  }
  await pdf.destroy();
  return { letters, pageStarts };
}

/** Only a phrase of several words may jump over a caption or to another page. One word must be near. */
function findWord(word, phrase, letters, position) {
  const near = letters.slice(position, position + 13 * word.length).indexOf(word);
  const next = near === 0 || (word.length >= 5 && near > 0 && near <= 12); // only a citation number lies between
  if (next) return position + near;
  if (phrase.length >= SHORTEST_PHRASE) {
    const ahead = letters.indexOf(phrase, position);
    const place = ahead < 0 ? letters.indexOf(phrase) : ahead;
    if (place >= 0) return place;
  }
  return near < 0 ? -1 : position + near;
}

/** Finds each word in the letters of the PDF. A word that the app changed, such as a unit, gets null. */
function placeWords(words, letters, from) {
  const places = [];
  let position = from;
  words.map(lettersOf).forEach((word, i, all) => {
    const start = word ? findWord(word, all.slice(i, i + 8).join(""), letters, position) : -1;
    places.push(start < 0 ? null : { start, end: start + word.length });
    if (start >= 0) position = start + word.length;
  });
  return places;
}

/** The place in the document of every letter below an element. */
function findLetters(element) {
  const found = [];
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    let offset = 0;
    for (const character of node.data) {
      const end = offset + character.length;
      for (const letter of lettersOf(character)) found.push({ node, letter, start: offset, end });
      offset = end;
    }
  }
  return found;
}

/** The Paper Reader program, running in the background. It sends one JSON answer per line. */
class SpeechProgram {
  constructor(path, onAnswer, onExit) {
    this.onAnswer = onAnswer;
    this.lastMessage = "";
    this.process = spawn(path, ["--serve"]);
    this.ready = new Promise((resolve, reject) => {
      createInterface({ input: this.process.stdout }).on("line", (line) => {
        const answer = JSON.parse(line);
        answer.voices ? resolve(answer) : this.onAnswer(answer);
      });
      this.process.on("error", reject);
      this.process.on("exit", () => {
        reject(new Error(this.lastMessage || "Paper Reader stopped"));
        onExit();
      });
    });
    this.process.stderr.on("data", (data) => (this.lastMessage = String(data).trim().split("\n").pop()));
    this.process.stdin.on("error", () => {}); // the exit event reports a stopped program
  }

  ask(request) {
    this.process.stdin.write(JSON.stringify(request) + "\n");
  }

  quit() {
    this.process.kill();
  }
}

/** Reads one note: asks for speech, plays it and marks the words. */
class NoteReader extends Component {
  constructor(plugin, view) {
    super();
    this.plugin = plugin;
    this.view = view;
    this.blocks = [];
    this.current = 0;
    this.play = 0;
    this.playing = false;
    this.follow = true;
  }

  async open() {
    await this.prepareView();
    this.buildPlayer();
    this.registerDomEvent(this.view.contentEl, "wheel", () => this.setFollow(false));
    this.setStatus("Loading voice…");
    const program = await this.plugin.startProgram();
    this.skipped = new RegExp(program.skipped_headings, "i");
    this.blocks = await this.readBlocks();
    if (this.plugin.reader !== this) return; // closed while the text was prepared
    if (!this.blocks.length) {
      this.setStatus("No text to read in this note");
      return;
    }
    this.sample = this.blocks.map((block) => block.text).join(" ").slice(0, 5000); // shows the language of the text
    this.start(Math.max(this.firstVisibleBlock(), 0));
  }

  async prepareView() {
    const state = this.view.getState();
    if (state.mode !== "preview") {
      await this.view.setState({ ...state, mode: "preview" }, { history: false });
    }
  }

  firstVisibleBlock() {
    const firstVisibleLine = Math.floor(this.view.previewMode.getScroll());
    return this.blocks.findIndex((block) => block.lastLine >= firstVisibleLine);
  }

  // --- text of the note ---
  async readBlocks() {
    const source = this.view.getViewData();
    const cache = this.plugin.app.metadataCache.getFileCache(this.view.file);
    const blocks = [];
    let section = "Start";
    let skippedLevel = null;
    for (const { type, position } of cache?.sections ?? []) {
      if (!READABLE_BLOCKS.includes(type)) continue;
      const markdown = source.slice(position.start.offset, position.end.offset).replace(/\[\^[^\]]+\]/g, "");
      const words = await this.renderWords(markdown);
      if (type === "heading") {
        const title = words.map((word) => word.text).join(" ");
        const level = markdown.match(/^#*/)[0].length || 1;
        if (skippedLevel !== null && level <= skippedLevel) skippedLevel = null;
        if (this.plugin.settings.skipSections && skippedLevel === null && this.skipped.test(title)) skippedLevel = level;
        section = title;
      }
      if (skippedLevel !== null || !words.length) continue;
      const text = words.map((word, i) => (i && word.line !== words[i - 1].line ? "\n" : i ? " " : "") + word.text).join("");
      blocks.push({ line: position.start.line, lastLine: position.end.line, section, text });
    }
    return blocks;
  }

  /** Obsidian draws only the visible part of a long note, so every block is rendered once off screen. */
  async renderWords(markdown) {
    const holder = document.createElement("div");
    await MarkdownRenderer.render(this.plugin.app, markdown, holder, this.view.file.path, this);
    return findWords(holder);
  }

  // --- speech ---
  start(index) {
    this.stopSound();
    this.current = index;
    this.requested = index;
    this.play = this.plugin.nextPlay();
    this.sound = new AudioContext({ sampleRate: SAMPLE_RATE });
    this.soundEnd = 0;
    this.parts = [];
    this.times = new Map();
    this.finished = false;
    this.playing = true;
    this.setFollow(true);
    setIcon(this.playButton, "pause");
    this.askNext();
    this.showBlock();
    this.setStatus("Preparing speech…");
    this.frame = requestAnimationFrame(() => this.update());
  }

  askNext() {
    if (this.requested >= this.blocks.length) {
      this.finished = true;
      return;
    }
    const { voice, speed } = this.plugin.settings;
    this.waiting = true;
    this.plugin.program.ask({ play: this.play, block: this.requested, text: this.blocks[this.requested].text, voice, speed, sample: this.sample });
  }

  receive(answer) {
    if (answer.play !== this.play || !this.playing) return;
    if (answer.error) {
      new Notice(`Paper Reader: ${answer.error}`);
      this.stop();
    } else if (answer.finished) {
      this.soundEnd += PAUSE_BETWEEN_BLOCKS;
      this.requested += 1;
      this.waiting = false;
    } else {
      this.times.set(answer.block, answer.times);
      this.addSound(answer);
    }
  }

  addSound({ block, offset, audio }) {
    if (!this.soundEnd) this.showPlace(); // the first speech is ready
    const bytes = Buffer.from(audio, "base64");
    const buffer = this.sound.createBuffer(1, bytes.length / 2, SAMPLE_RATE);
    const samples = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) samples[i] = bytes.readInt16LE(2 * i) / 32768;
    const player = this.sound.createBufferSource();
    player.buffer = buffer;
    player.connect(this.sound.destination);
    const start = Math.max(this.soundEnd, this.sound.currentTime + 0.05);
    player.start(start);
    this.parts.push({ block, offset, start });
    this.soundEnd = start + buffer.duration;
  }

  /** Runs on every screen refresh while playing. */
  update() {
    if (!this.playing) return;
    const now = this.sound.currentTime - (this.sound.outputLatency || 0);
    if (!this.waiting && !this.finished && this.soundEnd - now < SECONDS_AHEAD) this.askNext();
    while (this.parts.length > 1 && this.parts[1].start <= now) this.parts.shift();
    const part = this.parts[0];
    if (part && part.start <= now) {
      if (part.block !== this.current || !this.element) {
        this.current = part.block;
        this.showBlock();
      }
      this.showWord(part.offset + now - part.start);
    }
    if (this.finished && now > this.soundEnd) return this.stop();
    this.frame = requestAnimationFrame(() => this.update());
  }

  toggle() {
    if (!this.playing) return this.blocks.length && this.start(this.current);
    const paused = this.sound.state === "suspended";
    paused ? this.sound.resume() : this.sound.suspend();
    setIcon(this.playButton, paused ? "pause" : "play");
  }

  step(direction) {
    if (this.blocks.length) this.start(Math.min(Math.max(this.current + direction, 0), this.blocks.length - 1));
  }

  stopSound() {
    cancelAnimationFrame(this.frame);
    if (this.sound && this.sound.state !== "closed") this.sound.close();
    this.playing = false;
    this.clearMarks();
  }

  stop() {
    this.stopSound();
    this.plugin.program?.ask({ play: this.plugin.nextPlay(), block: -1, text: "", voice: "", speed: 1 }); // cancels waiting speech
    setIcon(this.playButton, "play");
    this.backButton.hide();
  }

  // --- marks in the note ---
  findBlock() {
    return this.view.previewMode.containerEl.querySelector(`[data-paper-reader-line="${this.blocks[this.current].line}"]`);
  }

  showBlock() {
    this.clearMarks();
    this.showPlace();
    this.element = this.findBlock();
    if (!this.element) {
      if (this.follow) this.view.previewMode.applyScroll(this.blocks[this.current].line); // draws this part of the note
      return;
    }
    this.element.addClass("paper-reader-block");
    this.words = findWords(this.element);
  }

  showWord(seconds) {
    if (!this.element?.isConnected) {
      this.element = null; // Obsidian removed it while scrolling, look for it again
      return;
    }
    this.markWord(this.words[this.spokenIndex(seconds)]);
  }

  spokenIndex(seconds) {
    const times = this.times.get(this.current) ?? [];
    let index = -1;
    while (index + 1 < times.length && times[index + 1] !== null && times[index + 1] <= seconds) index++;
    return Math.max(index, 0);
  }

  markWord(word) {
    if (!word || word === this.word) return;
    this.word = word;
    const range = wordRange(word);
    const top = range.getBoundingClientRect().top;
    const line = this.words.filter((other) => other && Math.abs(wordRange(other).getBoundingClientRect().top - top) < 8);
    CSS.highlights.set("paper-reader-line", new Highlight(wordRange(line[0], line[line.length - 1])));
    CSS.highlights.set("paper-reader-word", new Highlight(range));
    if (this.follow) this.scrollTo(range);
  }

  scrollTo(range) {
    const scroller = this.view.previewMode.containerEl.querySelector(".markdown-preview-view") ?? this.view.previewMode.containerEl;
    const box = scroller.getBoundingClientRect();
    const top = range.getBoundingClientRect().top - box.top;
    if (top < 0.1 * box.height || top > 0.75 * box.height) scroller.scrollBy({ top: top - 0.3 * box.height, behavior: "smooth" });
  }

  clearMarks() {
    this.element?.removeClass("paper-reader-block");
    this.element = null;
    this.word = null;
    CSS.highlights.delete("paper-reader-line");
    CSS.highlights.delete("paper-reader-word");
  }

  setFollow(follow) {
    this.follow = follow;
    this.backButton.toggle(!follow && this.playing);
  }

  // --- player ---
  buildPlayer() {
    this.view.containerEl.addClass("paper-reader-host");
    this.bar = this.view.containerEl.createDiv({ cls: "paper-reader-panel" });
    this.title = this.bar.createDiv({ cls: "paper-reader-title" });
    this.status = this.bar.createDiv({ cls: "paper-reader-status" });
    this.progress = this.bar.createDiv({ cls: "paper-reader-track" }).createDiv({ cls: "paper-reader-progress" });

    const controls = this.bar.createDiv({ cls: "paper-reader-controls" });
    this.speedButton = controls.createEl("button", { text: `${this.plugin.settings.speed}×`, attr: { "aria-label": "Reading speed" } });
    this.speedButton.onclick = (event) => this.choose(event, SPEEDS, "speed");
    this.addButton(controls, "skip-back", "Previous paragraph", () => this.step(-1));
    this.playButton = this.addButton(controls, "play", "Play or pause", () => this.toggle());
    this.addButton(controls, "square", "Stop and close", () => this.plugin.closeReader());
    this.addButton(controls, "skip-forward", "Next paragraph", () => this.step(1));
    this.addButton(controls, "list", "Sections", (event) => this.chooseSection(event));
    this.addButton(controls, "audio-lines", "Voice", (event) => this.choose(event, this.plugin.voices, "voice"));

    this.backButton = this.view.containerEl.createEl("button", { text: "Back to reading", cls: "mod-cta paper-reader-back" });
    this.backButton.onclick = () => {
      this.setFollow(true);
      this.showBlock();
    };
    this.backButton.hide();
    this.placePanel(this.plugin.settings.panel);
    this.makeMovable();
  }

  /** The place is a share of the free width and height, so the panel stays visible when the note is resized. */
  placePanel(place) {
    this.plugin.settings.panel = place;
    this.bar.style.setProperty("--panel-x", place[0]);
    this.bar.style.setProperty("--panel-y", place[1]);
  }

  makeMovable() {
    let grip = null;
    this.bar.addEventListener("pointerdown", (event) => {
      if (event.target.closest("button")) return;
      const box = this.bar.getBoundingClientRect();
      grip = { x: event.clientX - box.left, y: event.clientY - box.top };
      this.bar.setPointerCapture(event.pointerId);
    });
    this.bar.addEventListener("pointermove", (event) => {
      if (!grip) return;
      const host = this.view.containerEl.getBoundingClientRect();
      const share = (position, room) => Math.min(Math.max(position / Math.max(room, 1), 0), 1);
      this.placePanel([
        share(event.clientX - grip.x - host.left, host.width - this.bar.offsetWidth),
        share(event.clientY - grip.y - host.top, host.height - this.bar.offsetHeight),
      ]);
    });
    this.bar.addEventListener("lostpointercapture", () => {
      grip = null;
      this.plugin.saveSettings();
    });
  }

  addButton(parent, icon, label, action) {
    const button = parent.createEl("button", { attr: { "aria-label": label } });
    setIcon(button, icon);
    button.onclick = action;
    return button;
  }

  choose(event, names, setting) {
    const menu = new Menu();
    for (const name of names) {
      menu.addItem((item) =>
        item.setTitle(String(name)).setChecked(name === this.plugin.settings[setting]).onClick(async () => {
          this.plugin.settings[setting] = name;
          await this.plugin.saveSettings();
          this.speedButton.setText(`${this.plugin.settings.speed}×`);
          if (this.playing) this.start(this.current);
        })
      );
    }
    menu.showAtMouseEvent(event);
  }

  chooseSection(event) {
    const menu = new Menu();
    this.blocks.forEach((block, i) => {
      if (i && block.section === this.blocks[i - 1].section) return;
      menu.addItem((item) => item.setTitle(block.section).onClick(() => this.start(i)));
    });
    menu.showAtMouseEvent(event);
  }

  setStatus(text) {
    this.status.setText(text);
  }

  showPlace() {
    const length = (blocks) => blocks.reduce((sum, block) => sum + block.text.length, 0);
    const left = length(this.blocks.slice(this.current));
    const minutes = Math.round(left / CHARACTERS_PER_SECOND / this.plugin.settings.speed / 60);
    this.title.setText(this.blocks[this.current].section);
    this.setStatus(`Paragraph ${this.current + 1} of ${this.blocks.length}, ${minutes || "< 1"} min left`);
    this.progress.style.width = `${100 * (1 - left / length(this.blocks))}%`;
  }

  onunload() {
    if (this.sound) this.stopSound();
    this.bar?.remove();
    this.backButton?.remove();
    this.view.containerEl.removeClass("paper-reader-host");
  }
}

/** Reads one PDF: the app finds the main text, and the plugin marks it on the pages. */
class PdfReader extends NoteReader {
  async prepareView() {} // a PDF has only one mode

  async readBlocks() {
    this.setStatus("Reading the PDF…");
    const { app } = this.plugin;
    const { letters, pageStarts } = await readPdfLetters(await app.vault.readBinary(this.view.file));
    if (!letters) throw new Error("This PDF has no text, only images.");
    this.letters = letters;
    this.pageStarts = pageStarts;
    const text = await this.readMainText(app.vault.adapter.getFullPath(this.view.file.path));
    let section = "Start";
    let position = 0;
    return text.split("\n").filter((line) => line.trim()).map((line) => {
      if (line.length < LONGEST_HEADING && !/[.!?:;,]$/.test(line)) section = line;
      const places = placeWords(line.split(/\s+/), letters, position);
      const found = places.filter(Boolean);
      if (found.length) position = found[found.length - 1].end;
      return { section, text: line, places, page: this.pageOf(found[0]?.start ?? position) };
    });
  }

  /** The same cleaned text that the app reads, one paragraph per line. */
  readMainText(path) {
    return new Promise((resolve, reject) => {
      const options = { maxBuffer: Infinity };
      const program = execFile(this.plugin.programPath(), [path, "--dry"], options, (error, output, messages) =>
        error ? reject(new Error(messages.trim().split("\n").pop() || error.message)) : resolve(output)
      );
      this.register(() => program.kill());
    });
  }

  pageOf(position) {
    return this.pageStarts.findLastIndex((start) => start <= position);
  }

  pageElement(page) {
    return this.view.contentEl.querySelector(`.page[data-page-number="${page + 1}"]`);
  }

  firstVisibleBlock() {
    const top = this.view.contentEl.getBoundingClientRect().top;
    const pages = [...this.view.contentEl.querySelectorAll(".page[data-page-number]")];
    const visible = pages.findIndex((page) => page.getBoundingClientRect().bottom > top + 100);
    return this.blocks.findIndex((block) => block.page >= visible);
  }

  showBlock() {
    this.clearMarks();
    this.showPlace();
    this.scrolledPage = null;
    this.checkedParts = null;
    this.showPage(this.blocks[this.current].page);
  }

  /** Obsidian draws only the pages near the visible one, so a far page is first scrolled into view. */
  showPage(page) {
    this.page = page;
    this.words = [];
    this.element = this.pageElement(page)?.querySelector(".textLayer");
    const parts = this.element?.childElementCount ?? 0;
    if (parts && parts === this.checkedParts) {
      this.element = null; // nothing new was drawn since the last screen refresh
      return;
    }
    this.checkedParts = parts;
    const letters = this.element ? findLetters(this.element) : [];
    const pageStart = this.pageStarts[page];
    const pageLetters = this.letters.slice(pageStart, this.pageStarts[page + 1]);
    if (!pageLetters || letters.map(({ letter }) => letter).join("") !== pageLetters) {
      this.element = null; // the page is not drawn completely yet
      if (this.follow && this.scrolledPage !== page) this.pageElement(page)?.scrollIntoView();
      this.scrolledPage = page;
      return;
    }
    this.checkedParts = null;
    this.words = this.blocks[this.current].places.map((place) => {
      if (!place || this.pageOf(place.start) !== page) return null;
      const first = letters[place.start - pageStart];
      const last = letters[place.end - 1 - pageStart];
      return first && last && { node: first.node, start: first.start, endNode: last.node, end: last.end };
    });
  }

  showWord(seconds) {
    const index = this.spokenIndex(seconds);
    const place = this.blocks[this.current].places[index];
    if (!place) return;
    const page = this.pageOf(place.start);
    if (page !== this.page || !this.element?.isConnected) this.showPage(page);
    this.markWord(this.words[index]);
  }

  scrollTo(range) {
    const box = this.view.contentEl.getBoundingClientRect();
    const top = range.getBoundingClientRect().top - box.top;
    if (top < 0.1 * box.height || top > 0.75 * box.height) {
      range.startContainer.parentElement.scrollIntoView({ block: "center", inline: "nearest", behavior: "smooth" });
    }
  }
}

class PaperReaderSettings extends PluginSettingTab {
  constructor(app, plugin) {
    super(app, plugin);
    this.plugin = plugin;
  }

  display() {
    const { containerEl, plugin } = this;
    containerEl.empty();
    new Setting(containerEl)
      .setName("Paper Reader program")
      .setDesc("The file paper-reader-cli inside PaperReader.app")
      .addText((text) =>
        text.setValue(plugin.settings.program).onChange(async (value) => {
          plugin.settings.program = value.trim();
          await plugin.saveSettings();
        })
      );
    new Setting(containerEl)
      .setName("Skip reference sections")
      .setDesc("Skips Methods, References, Acknowledgements and similar sections, like the app does for papers.")
      .addToggle((toggle) =>
        toggle.setValue(plugin.settings.skipSections).onChange(async (value) => {
          plugin.settings.skipSections = value;
          await plugin.saveSettings();
        })
      );
  }
}

module.exports = class PaperReaderPlugin extends Plugin {
  async onload() {
    this.settings = { ...DEFAULT_SETTINGS, ...(await this.loadData()) };
    this.voices = [this.settings.voice];
    this.playCount = 0;
    this.addSettingTab(new PaperReaderSettings(this.app, this));
    this.addRibbonIcon("volume-2", "Read this note or PDF aloud", () => this.readNote());
    this.addCommand({
      id: "read-note",
      name: "Read this note or PDF aloud",
      checkCallback: (checking) => {
        const view = this.readableView();
        if (view && !checking) this.readNote();
        return Boolean(view);
      },
    });
    this.addCommand({
      id: "play-pause",
      name: "Play or pause",
      checkCallback: (checking) => {
        if (this.reader && !checking) this.reader.toggle();
        return Boolean(this.reader);
      },
    });
    // Remember which line of the note each drawn block comes from
    this.registerMarkdownPostProcessor((element, context) => {
      const lines = context.getSectionInfo(element);
      if (lines) element.dataset.paperReaderLine = lines.lineStart;
    });
    // Notes that were open before the plugin started have no line numbers yet
    this.app.workspace.onLayoutReady(() => {
      for (const leaf of this.app.workspace.getLeavesOfType("markdown")) leaf.view.previewMode?.rerender(true);
    });
    this.registerEvent(this.app.workspace.on("layout-change", () => this.closeIfNoteChanged()));
    this.registerEvent(this.app.workspace.on("file-open", () => this.closeIfNoteChanged()));
  }

  readableView() {
    const view = this.app.workspace.getActiveViewOfType(FileView);
    return view instanceof MarkdownView || view?.getViewType() === "pdf" ? view : null;
  }

  programPath() {
    const path = this.settings.program.replace(/^~/, homedir());
    if (!existsSync(path)) throw new Error("Check the program path in the plugin settings.");
    return path;
  }

  async readNote() {
    const view = this.readableView();
    if (!view) return new Notice("Open a note or a PDF first");
    this.closeReader();
    const reader = (this.reader = this.addChild(view instanceof MarkdownView ? new NoteReader(this, view) : new PdfReader(this, view)));
    this.readerFile = view.file;
    try {
      await reader.open();
    } catch (error) {
      new Notice(`Paper Reader could not start. ${error.message}`, 10000);
      if (this.reader === reader) this.closeReader();
    }
  }

  async startProgram() {
    if (!this.program) {
      const program = (this.program = new SpeechProgram(
        this.programPath(),
        (answer) => this.reader?.receive(answer),
        () => {
          if (this.program === program) this.program = null;
        }
      ));
    }
    const greeting = await this.program.ready;
    this.voices = greeting.voices;
    return greeting;
  }

  nextPlay() {
    return ++this.playCount;
  }

  closeIfNoteChanged() {
    if (!this.reader) return;
    const { view } = this.reader;
    if (!view.containerEl.isConnected || view.file !== this.readerFile) this.closeReader();
  }

  /** Also ends the background program, which uses a lot of memory. */
  closeReader() {
    if (this.reader) this.removeChild(this.reader);
    this.reader = null;
    this.program?.quit();
    this.program = null;
  }

  onunload() {
    this.closeReader();
  }

  saveSettings() {
    return this.saveData(this.settings);
  }
};
