/*
 * Renderer, links, clipboard and pointer conveniences for the application's xterm pages.
 *
 * Shared by the native Linux terminal page (Qt WebChannel bridge) and the
 * Windows project terminal page (WebSocket bridge). The host supplies how a
 * link opens and how text reaches the clipboard; nothing here talks to a PTY
 * except through xterm's own paste(), which keeps bracketed paste intact.
 */
(function () {
  "use strict";

  const LINK_RE = /(?:https?:\/\/|www\.)[^\s"'<>`{}|\\^\u0000-\u001f\u007f]+/gi;
  const CLOSERS = { ")": "(", "]": "[", "}": "{", ">": "<" };

  function count(text, ch) {
    let total = 0;
    for (const value of text) if (value === ch) total += 1;
    return total;
  }

  /* Drop sentence punctuation and unbalanced closing brackets after a URL. */
  function trimLink(text) {
    let end = text.length;
    while (end > 0) {
      const ch = text[end - 1];
      if (".,;:!?'\"*".includes(ch)) { end -= 1; continue; }
      const opener = CLOSERS[ch];
      if (opener && count(text.slice(0, end), ch) > count(text.slice(0, end), opener)) { end -= 1; continue; }
      break;
    }
    return text.slice(0, end);
  }

  function target(text) {
    return /^www\./i.test(text) ? "https://" + text : text;
  }

  function isWebLink(url) {
    return /^https?:\/\/[^\s]+$/i.test(url);
  }

  function copyToBrowserClipboard(text) {
    if (!text) return;
    const fallback = () => {
      const previous = document.activeElement;
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      try { document.execCommand("copy"); } catch (error) {}
      area.remove();
      previous?.focus({ preventScroll: true });
    };
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).catch(fallback);
    } else {
      fallback();
    }
  }

  /*
   * One logical line (a row plus the rows it wraps onto) with the buffer cell
   * of every UTF-16 unit, so wide characters and wrapped URLs map exactly.
   */
  function logicalLine(buffer, row) {
    let first = row;
    while (first > 0) {
      const line = buffer.getLine(first);
      if (!line || !line.isWrapped) break;
      first -= 1;
    }
    let last = row;
    for (;;) {
      const next = buffer.getLine(last + 1);
      if (!next || !next.isWrapped) break;
      last += 1;
    }
    let text = "";
    const cells = [];
    for (let y = first; y <= last && y - first < 64; y += 1) {
      const line = buffer.getLine(y);
      if (!line) break;
      for (let x = 0; x < line.length; x += 1) {
        const cell = line.getCell(x);
        if (!cell) continue;
        const width = cell.getWidth();
        if (width === 0) continue;
        const chars = cell.getChars() || " ";
        for (let unit = 0; unit < chars.length; unit += 1) {
          cells.push({ x: x + 1, y: y + 1, width });
        }
        text += chars;
      }
    }
    return { text, cells };
  }

  function linksOnRow(term, bufferLineNumber) {
    const buffer = term.buffer.active;
    const row = bufferLineNumber - 1;
    const { text, cells } = logicalLine(buffer, row);
    const found = [];
    LINK_RE.lastIndex = 0;
    let match;
    while ((match = LINK_RE.exec(text)) !== null) {
      const raw = trimLink(match[0]);
      if (raw.length < 8) continue;
      const start = cells[match.index];
      const end = cells[match.index + raw.length - 1];
      if (!start || !end) continue;
      if (start.y > bufferLineNumber || end.y < bufferLineNumber) continue;
      found.push({ text: raw, url: target(raw),
        range: { start: { x: start.x, y: start.y }, end: { x: end.x + end.width - 1, y: end.y } } });
    }
    return found;
  }

  /*
   * host.openLink(url)    open an http(s) URL outside the terminal
   * host.copyText(text)   optional: override the browser clipboard
   * host.ctrlVPastes      optional: plain Ctrl+V pastes (Windows convention)
   * host.setPrimary(text) optional: X11/Wayland primary selection
   * host.pastePrimary()   optional: paste the primary selection (middle click)
   */
  window.mcuEnhanceTerminal = function (term, host) {
    if (!term || !host) return;
    let hovered = null;

    const open = (url) => {
      if (isWebLink(url)) host.openLink(url);
    };

    // OSC 8 hyperlinks written by programs: the same opener, never a prompt.
    term.options.linkHandler = {
      allowNonHttpProtocols: false,
      activate: (event, text) => open(text),
      hover: (event, text) => { hovered = text; term.element.title = "Open " + text; },
      leave: () => { hovered = null; term.element.title = ""; },
    };

    term.registerLinkProvider({
      provideLinks(bufferLineNumber, callback) {
        let links = [];
        try {
          links = linksOnRow(term, bufferLineNumber).map((link) => ({
            range: link.range,
            text: link.text,
            decorations: { pointerCursor: true, underline: true },
            activate: (event) => {
              if (event && event.button !== undefined && event.button !== 0) return;
              open(link.url);
            },
            hover: () => { hovered = link.url; term.element.title = "Open " + link.url; },
            leave: () => { hovered = null; term.element.title = ""; },
          }));
        } catch (error) {
          links = [];
        }
        callback(links.length ? links : undefined);
      },
    });

    const copySelection = () => {
      const text = term.getSelection();
      if (text) (host.copyText || copyToBrowserClipboard)(text);
      return Boolean(text);
    };

    // An input method (Windows text suggestions, a touch keyboard, an IME) can hand Enter over as keyCode 229
    // or commit the line break itself. xterm then sent a line feed, which assistants take as a new line, or
    // nothing, and Escape was lost. Outside a composition both keys keep their meaning.
    let entered = 0;
    const enter = (event) => {
      event.preventDefault();
      // A key and the line break it commits are one Enter: a second could confirm an assistant's next question.
      if (event.timeStamp - entered > 50) term.input("\r");
      entered = event.timeStamp;
    };
    term.textarea?.addEventListener("beforeinput", (event) => {
      if (/^insert(LineBreak|Paragraph)$/.test(event.inputType)
          || (event.inputType === "insertText" && event.data === "\n")) enter(event);
    });

    term.attachCustomKeyEventHandler((event) => {
      if (event.type !== "keydown") return true;
      if (event.keyCode === 229 && !event.isComposing) {
        if (event.code === "Enter" || event.code === "NumpadEnter") {
          enter(event);
          return false;
        }
        if (event.code === "Escape") {
          event.preventDefault();
          term.input("\x1b");
          return false;
        }
      }
      const key = (event.key || "").toLowerCase();
      const ctrl = event.ctrlKey || event.metaKey;
      if (ctrl && event.shiftKey && key === "c") {
        copySelection();
        event.preventDefault();
        return false;
      }
      if (ctrl && !event.shiftKey && !event.altKey && key === "c" && term.hasSelection()) {
        // With a selection Ctrl+C copies; without one it still interrupts.
        copySelection();
        term.clearSelection();
        event.preventDefault();
        return false;
      }
      // Ctrl+Shift+V and Shift+Insert paste everywhere. Plain Ctrl+V pastes only
      // where the host says so (Windows); on Linux it stays ^V for vim and nano.
      const paste = (event.shiftKey && !ctrl && key === "insert")
        || (ctrl && event.shiftKey && !event.altKey && key === "v")
        || (host.ctrlVPastes && ctrl && !event.shiftKey && !event.altKey && key === "v");
      if (paste) {
        // Let the browser deliver its native paste; xterm pastes it with
        // bracketed-paste markers when the program asked for them.
        return false;
      }
      if (ctrl && event.shiftKey && key === "a") {
        term.selectAll();
        event.preventDefault();
        return false;
      }
      // Ctrl+= (or +) and Ctrl+- zoom the text where the host can, Ctrl+0 resets it.
      const zoom = key === "=" || key === "+" ? 1 : key === "-" || key === "_" ? -1 : key === "0" ? 0 : null;
      if (ctrl && !event.altKey && zoom !== null && typeof host.zoom === "function") {
        host.zoom(zoom);
        event.preventDefault();
        return false;
      }
      return true;
    });

    if (typeof host.setPrimary === "function") {
      let pending = 0;
      term.onSelectionChange(() => {
        window.clearTimeout(pending);
        pending = window.setTimeout(() => {
          const text = term.getSelection();
          if (text) host.setPrimary(text);
        }, 120);
      });
    }

    if (typeof host.pastePrimary === "function" && term.element) {
      term.element.addEventListener("mousedown", (event) => {
        // Programs that track the mouse receive the middle button themselves.
        if (event.button !== 1 || (term.modes && term.modes.mouseTrackingMode !== "none")) return;
        event.preventDefault();
        event.stopPropagation();
        term.focus();
        host.pastePrimary();
      }, true);
    }

    window.mcuTerminalLinks = { linksOnRow: (row) => linksOnRow(term, row), trimLink };
    window.terminalContextState = () => ({
      selection: term.hasSelection(),
      link: hovered && isWebLink(hovered) ? hovered : "",
    });
    window.terminalCopy = () => copySelection();
    window.terminalPasteText = (text) => { if (text) term.paste(String(text)); term.focus(); };
    window.terminalSelectAll = () => term.selectAll();
    window.terminalOpenLink = (url) => open(url);
  };
  window.mcuCopyTerminalText = copyToBrowserClipboard;

  /*
   * WebGL without a graphics card runs on the processor (a PC without its driver, a
   * virtual machine). It paints a busy screen at 7 to 15 pictures a second there,
   * where the DOM renderer keeps 60.
   */
  let fastWebgl = null;
  function hasFastWebgl() {
    if (fastWebgl === null) {
      const probe = document.createElement("canvas").getContext("webgl2", {failIfMajorPerformanceCaveat: true});
      probe?.getExtension("WEBGL_lose_context")?.loseContext();
      fastWebgl = Boolean(probe);
    }
    return fastWebgl;
  }

  /*
   * VS Code's terminal engine: Unicode 11 cell widths, drawn with WebGL while the
   * GPU allows it. Without a graphics card for WebGL2, or once its context is lost,
   * xterm keeps its DOM renderer, as VS Code does. Call after term.open(); needs
   * allowProposedApi.
   */
  window.mcuTerminalEngine = function (term) {
    term.options.rescaleOverlappingGlyphs = true; // VS Code's default
    if (window.Unicode11Addon) {
      term.loadAddon(new window.Unicode11Addon.Unicode11Addon());
      term.unicode.activeVersion = "11";
    }
    let webgl = null;
    const useWebgl = () => {
      if (webgl || !window.WebglAddon || !hasFastWebgl()) return;
      try {
        const addon = new window.WebglAddon.WebglAddon();
        term.loadAddon(addon);
        addon.onContextLoss(() => { addon.dispose(); if (webgl === addon) webgl = null; });
        webgl = addon;
      } catch (error) {
        webgl?.dispose();
        webgl = null;
      }
    };
    const useNativeText = () => {
      if (!webgl) return;
      const addon = webgl;
      webgl = null;
      addon.dispose();
    };
    /*
     * Dark text on a light surface is the hard case on a low-resolution screen:
     * WebGL draws grayscale glyphs, which look thin and pale there. On such a
     * screen a light theme uses the browser's own text (ClearType on Windows,
     * subpixel or hinted text on Linux), as VS Code advises for blurry terminal
     * text, and every theme keeps WCAG AAA contrast (7:1) for light surfaces.
     */
    const readable = () => {
      const light = window.mcuLightSurface(term.options.theme?.background);
      term.options.minimumContrastRatio = light ? 7 : 4.5;
      if (light && (window.devicePixelRatio || 1) < 1.5) useNativeText();
      else useWebgl();
    };
    let resolution = null;
    const watchResolution = () => {
      resolution?.removeEventListener?.("change", watchResolution);
      resolution = matchMedia?.(`(resolution: ${window.devicePixelRatio || 1}dppx)`) || null;
      resolution?.addEventListener?.("change", watchResolution);
      readable();
    };
    term.mcuReadable = readable;
    watchResolution();
  };

  /* Whether a terminal background, in any CSS color form xterm takes, is a light surface. */
  window.mcuLightSurface = function (color) {
    const text = String(color || "").trim().toLowerCase();
    let channels = null;
    const hex = /^#([0-9a-f]{3,8})$/.exec(text);
    if (hex) {
      const digits = hex[1].length < 6 ? hex[1].slice(0, 3).replace(/./g, digit => digit + digit) : hex[1];
      channels = [0, 2, 4].map(index => parseInt(digits.slice(index, index + 2), 16));
    } else {
      const rgb = /^rgba?\(([^)]+)\)$/.exec(text);
      if (rgb) channels = rgb[1].split(/[\s,/]+/).slice(0, 3).map(Number);
    }
    if (!channels || channels.some(value => !Number.isFinite(value))) return false;
    const [red, green, blue] = channels.map(value => {
      const unit = Math.min(255, Math.max(0, value)) / 255;
      return unit <= 0.03928 ? unit / 12.92 : ((unit + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.4;
  };
})();
