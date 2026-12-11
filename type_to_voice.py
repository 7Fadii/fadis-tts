"""
Fadi's TTS
----------
Type a line, press Enter, and it is spoken with a Windows TTS voice into a
virtual microphone (e.g. VB-Audio "CABLE Input"), so Discord, games and any
other voice chat hear it. Optionally plays it on your headphones too.

Setup:
  1. Install VB-Audio Virtual Cable (https://vb-audio.com/Cable/).
  2. In Discord (or any app) set Input Device = "CABLE Output (VB-Audio Virtual Cable)".
  3. Run:  py type_to_voice.py

Keys:
  Enter      speak the text
  Up / Down  browse previously sent lines
  Esc        stop speaking and clear the queue
"""

import asyncio
import io
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from pathlib import Path
from tkinter import ttk

from xml.sax.saxutils import escape

import edge_tts
import numpy as np
import pythoncom
import sounddevice as sd
import soundfile as sf
import win32com.client

from abbreviations import expand, load_custom
from meme_voices import PRESETS, Chain

# Natural-sounding male neural voices (Microsoft Edge online TTS, needs internet).
NEURAL_VOICES = {
    "Christopher - deep narrator (US)": "en-US-ChristopherNeural",
    "Guy - upbeat narrator (US)": "en-US-GuyNeural",
    "Andrew - warm, casual (US)": "en-US-AndrewNeural",
    "Brian - chill, young (US)": "en-US-BrianNeural",
    "Eric - calm, clear (US)": "en-US-EricNeural",
    "Roger - older, mature (US)": "en-US-RogerNeural",
    "Steffan - friendly (US)": "en-US-SteffanNeural",
    "Ryan - British": "en-GB-RyanNeural",
    "Thomas - British": "en-GB-ThomasNeural",
    "William - Australian": "en-AU-WilliamMultilingualNeural",
    "Liam - Canadian": "en-CA-LiamNeural",
    "Connor - Irish": "en-IE-ConnorNeural",
}
OFFLINE_TAG = " (offline)"
VB_CABLE_URL = "https://vb-audio.com/Cable/"

SETTINGS_DIR = Path(os.environ.get("APPDATA", Path.home())) / "TypeToVoiceChat"
SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = SETTINGS_DIR / "settings.json"
SAMPLE_RATE = 22050            # SAPI format 22 = 22kHz 16-bit mono
SAPI_FORMAT_22K_16BIT_MONO = 22

# Discord-inspired dark palette
BG = "#313338"          # chat area
BG_DARK = "#2b2d31"     # header / side panels
BG_DARKER = "#232428"   # user panel
INPUT_BG = "#383a40"
HOVER = "#3f4147"
FG = "#dbdee1"
FG_BRIGHT = "#f2f3f5"
MUTED = "#949ba4"
BLURPLE = "#5865f2"
GREEN = "#23a55a"
RED = "#f23f42"

DEFAULTS = {
    "voice": "Christopher - deep narrator (US)",
    "rate": 0,                 # -10 .. 10
    "pitch": 0,                # -10 .. 10
    "volume": 100,             # 0 .. 100
    "output_device": "CABLE Input",
    "monitor_device": "",
    "monitor": True,
    "always_on_top": True,
}


# ---------------------------------------------------------------- settings
def load_settings():
    s = dict(DEFAULTS)
    try:
        s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s):
    try:
        SETTINGS_FILE.write_text(json.dumps(s, indent=2), encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------- audio devices
def output_devices():
    """Output device names from the MME host API (handles any sample rate)."""
    try:
        mme = next(i for i, h in enumerate(sd.query_hostapis()) if h["name"] == "MME")
    except StopIteration:
        mme = None
    names = []
    for d in sd.query_devices():
        if d["max_output_channels"] > 0 and (mme is None or d["hostapi"] == mme):
            if d["name"] not in names and "Sound Mapper" not in d["name"]:
                names.append(d["name"])
    return names


def find_device(name):
    """Output device indexes whose name contains `name`, MME first.
    An empty name means the system default output.
    (WASAPI garbles audio sent to VB-Cable on some PCs, so it is only a last resort.)"""
    hostapis = sd.query_hostapis()
    order = {"MME": 0, "Windows DirectSound": 1, "Windows WASAPI": 2}
    if not name:
        cands = [h["default_output_device"] for h in hostapis
                 if h["name"] in order and h["default_output_device"] >= 0]
        return sorted(cands, key=lambda i: order[hostapis[sd.query_devices(i)["hostapi"]]["name"]]) or None
    matches = [
        i for i, d in enumerate(sd.query_devices())
        if d["max_output_channels"] > 0 and name.lower() in d["name"].lower()
        and hostapis[d["hostapi"]]["name"] in order
    ]
    matches.sort(key=lambda i: order[hostapis[sd.query_devices(i)["hostapi"]]["name"]])
    return matches or None


# ---------------------------------------------------------------- audio output
class Sink:
    """One open output stream fed from a queue, so audio can start playing
    while the rest of the sentence is still arriving."""

    def __init__(self, devices, stop_flag, sr):
        self.stop_flag = stop_flag
        self.q = queue.Queue()
        self.out = None
        for dev in devices or [None]:
            try:
                api = sd.query_hostapis(sd.query_devices(dev, "output")["hostapi"])["name"]
                # MME/DirectSound convert any rate cleanly; WASAPI needs the device's own rate
                self.sr = int(sd.query_devices(dev, "output")["default_samplerate"]) \
                    if api == "Windows WASAPI" else int(sr)
                self.out = sd.OutputStream(samplerate=self.sr, channels=1, dtype="float32",
                                           device=dev, latency="low")
                self.out.start()
                break
            except Exception as e:
                print(f"Could not open device {dev}:", e)
                self.out = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def write(self, audio, sr):
        if sr != self.sr and len(audio) > 1:
            n = max(2, round(len(audio) * self.sr / sr))
            audio = np.interp(np.linspace(0, len(audio) - 1, n),
                              np.arange(len(audio)), audio).astype(np.float32)
        self.q.put(audio)

    def finish(self):
        self.q.put(None)
        self.thread.join()

    def _run(self):
        try:
            while True:
                audio = self.q.get()
                if audio is None or self.stop_flag.is_set():
                    break
                if self.out is None:
                    continue
                for i in range(0, len(audio), 1024):
                    if self.stop_flag.is_set():
                        break
                    self.out.write(audio[i:i + 1024].reshape(-1, 1))
        except Exception as e:
            print("Playback error:", e)
        finally:
            if self.out is not None:
                try:
                    if self.stop_flag.is_set():
                        self.out.abort()
                    else:
                        self.out.stop()   # waits for the last buffer to play
                    self.out.close()
                except Exception:
                    pass


# ---------------------------------------------------------------- TTS engine
class Speaker:
    """Background worker: synthesizes speech and streams it to one or two devices."""

    def __init__(self, on_state):
        self.q = queue.Queue()
        self.on_state = on_state      # callback(bool speaking)
        self.stop_flag = threading.Event()
        self.settings = dict(DEFAULTS)
        # online + meme voices are known up front; the offline Windows voices are added by the worker
        self.voices = list(NEURAL_VOICES) + list(PRESETS)
        self._ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(15)

    def say(self, text):
        self.q.put(text)

    def stop(self):
        self.stop_flag.set()
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    def _run(self):
        pythoncom.CoInitialize()
        self.loop = asyncio.new_event_loop()
        voice = win32com.client.Dispatch("SAPI.SpVoice")
        tokens = {t.GetDescription() + OFFLINE_TAG: t for t in voice.GetVoices()}
        self.voices = list(NEURAL_VOICES) + list(PRESETS) + list(tokens)
        self._ready.set()

        # warm up DNS / TLS so the first real message is not slower than the rest
        try:
            self.loop.run_until_complete(self._neural(".", DEFAULTS, NEURAL_VOICES[DEFAULTS["voice"]],
                                                      lambda a, sr: None))
        except Exception:
            pass

        def sapi(text, s, name, emit):
            if name in tokens:
                voice.Voice = tokens[name]
            voice.Rate = max(-10, min(10, int(s["rate"])))
            voice.Volume = int(s["volume"])
            stream = win32com.client.Dispatch("SAPI.SpMemoryStream")
            fmt = win32com.client.Dispatch("SAPI.SpAudioFormat")
            fmt.Type = SAPI_FORMAT_22K_16BIT_MONO
            stream.Format = fmt
            voice.AudioOutputStream = stream
            xml = f'<pitch absmiddle="{max(-10, min(10, int(s["pitch"])))}">{escape(text)}</pitch>'
            voice.Speak(xml, 8)  # 8 = SVSFIsXML
            pcm = np.frombuffer(bytes(stream.GetData()), dtype=np.int16)
            emit(pcm.astype(np.float32) / 32768.0, SAMPLE_RATE)

        while True:
            text = self.q.get()
            self.stop_flag.clear()
            s = self.settings
            sinks = []
            started = [False]
            name = s["voice"]
            preset = PRESETS.get(name)
            if preset:
                # a meme voice = a neural voice + extra rate/pitch + an effect chain
                s = dict(s, rate=s["rate"] + preset.get("rate", 0),
                         pitch=s["pitch"] + preset.get("pitch", 0))
                fx = Chain(preset)
            else:
                fx = None

            last_sr = [SAMPLE_RATE]

            def emit(audio, sr):
                last_sr[0] = sr
                if fx is not None and len(audio):
                    audio = fx(audio.astype(np.float32), sr)
                play(audio, sr)

            def play(audio, sr):
                if self.stop_flag.is_set() or len(audio) == 0:
                    return
                if not started[0]:
                    # skip the silence at the start of the clip
                    loud = np.flatnonzero(np.abs(audio) > 0.01)
                    if loud.size == 0:
                        return
                    audio = audio[max(0, loud[0] - int(0.02 * sr)):]
                    targets = [find_device(s["output_device"])]
                    if s["monitor"]:
                        targets.append(find_device(s["monitor_device"]))
                    seen = []
                    for t in targets:
                        key = t[0] if t else None
                        if key not in seen:
                            seen.append(key)
                            sinks.append(Sink(t, self.stop_flag, sr))
                    started[0] = True
                    self.on_state(True)
                for sink in sinks:
                    sink.write(audio, sr)

            try:
                short = preset["voice"] if preset else NEURAL_VOICES.get(name)
                if short:
                    err = None
                    # the online service drops a connection now and then: try a fresh one before
                    # giving up, so the chosen voice is used instead of silently switching to David
                    for _ in range(3):
                        try:
                            self.loop.run_until_complete(self._neural(text, s, short, emit))
                            err = None
                            break
                        except Exception as e:
                            err = e
                            if started[0] or self.stop_flag.is_set():
                                break   # audio already playing (or stopped): don't repeat it
                    if err is not None:  # offline / service down -> local voice
                        print("Neural voice failed, using offline voice:", err)
                        if not started[0] and not self.stop_flag.is_set():
                            male = [v for v in tokens if "David" in v] or list(tokens)
                            sapi(text, s, male[0], emit)
                else:
                    sapi(text, s, name, emit)
                if fx is not None and started[0]:
                    play(fx.flush(last_sr[0]), last_sr[0])  # echo tails etc.
            except Exception as e:  # keep the worker alive whatever happens
                print("TTS error:", e)
            finally:
                for sink in sinks:
                    sink.finish()
                if self.q.empty():
                    self.on_state(False)

    async def _neural(self, text, s, short_name, emit):
        """Stream from the online voice, decoding and playing as chunks arrive."""
        rate = f"{int(s['rate']) * 5:+d}%"       # -10..10 -> -50%..+50%
        pitch = f"{int(s['pitch']) * 5:+d}Hz"    # -10..10 -> -50Hz..+50Hz
        volume = f"{int(s['volume']) - 100:+d}%"
        # fail fast (one quick retry) so the offline fallback kicks in instead of a long wait
        comm = edge_tts.Communicate(text, short_name, rate=rate, pitch=pitch, volume=volume,
                                    connect_timeout=4, max_retries=1, retry_delay=0.3)
        buf = bytearray()
        played = 0
        sr = 24000
        async for chunk in comm.stream():
            if self.stop_flag.is_set():
                return
            if chunk["type"] != "audio":
                continue
            buf += chunk["data"]
            try:
                audio, sr = sf.read(io.BytesIO(bytes(buf)), dtype="float32")
            except Exception:
                continue
            safe = len(audio) - 1152      # hold back the last frame until it is complete
            if safe > played:
                emit(audio[played:safe], sr)
                played = safe
        if buf:
            audio, sr = sf.read(io.BytesIO(bytes(buf)), dtype="float32")
            emit(audio[played:], sr)


# ---------------------------------------------------------------- UI

def resource(name):
    """Path to a bundled file (works both as a script and inside the .exe)."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / name


GLYPH = {
    "speaker": "", "mute": "", "gear": "", "send": "",
    "stop": "", "pin": "", "pinned": "", "voice": "",
}


def dark_title_bar(win):
    """Windows 10/11 dark title bar."""
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), 4) == 0:
                break
    except Exception:
        pass


def set_icon(win):
    try:
        win.iconbitmap(default=str(resource("icon.ico")))
    except tk.TclError:
        pass


class IconButton(tk.Label):
    """Flat icon button with Discord-style hover."""

    def __init__(self, parent, glyph, command, bg, fg=MUTED, size=13, tip=None):
        super().__init__(parent, text=glyph, font=(App.ICON_FONT, size), bg=bg, fg=fg,
                         width=2, cursor="hand2", padx=4, pady=4)
        self.base_bg, self.fg = bg, fg
        self.bind("<Button-1>", lambda e: command())
        self.bind("<Enter>", lambda e: self.config(bg=HOVER, fg=FG_BRIGHT if self.fg == MUTED else self.fg))
        self.bind("<Leave>", lambda e: self.config(bg=self.base_bg, fg=self.fg))

    def set(self, glyph=None, fg=None):
        if glyph:
            self.config(text=glyph)
        if fg:
            self.fg = fg
            self.config(fg=fg)


class FlatButton(tk.Label):
    def __init__(self, parent, text, command, bg=BLURPLE, hover="#4752c4", fg="white"):
        super().__init__(parent, text=text, bg=bg, fg=fg, cursor="hand2",
                         font=(App.FONT, 10, "bold"), padx=18, pady=7)
        self.bind("<Button-1>", lambda e: command())
        self.bind("<Enter>", lambda e: self.config(bg=hover))
        self.bind("<Leave>", lambda e: self.config(bg=bg))


class Slider(tk.Canvas):
    """Discord-style slider: grey track, blurple fill, white knob, value on the right."""

    def __init__(self, parent, lo, hi, value, width=250, bg=BG):
        super().__init__(parent, width=width + 40, height=26, bg=bg, highlightthickness=0,
                         cursor="hand2")
        self.lo, self.hi, self.w = lo, hi, width
        self.value = value
        self.bind("<Button-1>", self._drag)
        self.bind("<B1-Motion>", self._drag)
        self._draw()

    def _x(self, v):
        return 8 + (v - self.lo) / (self.hi - self.lo) * (self.w - 16)

    def _drag(self, e):
        frac = min(1, max(0, (e.x - 8) / (self.w - 16)))
        self.value = round(self.lo + frac * (self.hi - self.lo))
        self._draw()

    def _draw(self):
        self.delete("all")
        x = self._x(self.value)
        self.create_line(8, 13, self.w - 8, 13, fill="#4e5058", width=6, capstyle="round")
        self.create_line(8, 13, x, 13, fill=BLURPLE, width=6, capstyle="round")
        self.create_oval(x - 7, 6, x + 7, 20, fill="white", outline="")
        self.create_text(self.w + 30, 13, text=str(self.value), fill=FG, anchor="e",
                         font=(App.FONT, 9))

    def get(self):
        return self.value


class App:
    FONT = "Segoe UI"
    ICON_FONT = "Segoe MDL2 Assets"

    def __init__(self, root):
        self.root = root
        fams = set(tkfont.families(root))
        App.FONT = "Segoe UI Variable Text" if "Segoe UI Variable Text" in fams else "Segoe UI"
        App.ICON_FONT = "Segoe Fluent Icons" if "Segoe Fluent Icons" in fams else "Segoe MDL2 Assets"

        self.settings = load_settings()
        self.history, self.hist_pos = [], 0
        self.words = load_custom(SETTINGS_DIR / "abbreviations.json")

        root.title("Fadi's TTS")
        root.configure(bg=BG)
        root.geometry("320x110")
        root.minsize(240, 90)
        root.attributes("-topmost", self.settings["always_on_top"])
        set_icon(root)
        dark_title_bar(root)

        self.speaker = Speaker(lambda on: root.after(0, self._set_speaking, on))
        if self.settings["voice"] not in self.speaker.voices:
            self.settings["voice"] = DEFAULTS["voice"]
        self.speaker.settings = self.settings

        row = tk.Frame(root, bg=BG)
        row.pack(expand=True, fill="x", padx=10)

        # mic: lights up green while speaking, click for settings
        self.mic_btn = IconButton(row, GLYPH["voice"], self._open_settings, BG, size=14)
        self.mic_btn.pack(side="left")

        self._build_input(row)

        # speaker: hear it yourself on/off
        self.mon_btn = IconButton(row, GLYPH["speaker"], self._toggle_monitor, BG, size=14)
        self.mon_btn.pack(side="left")
        self._update_monitor()

        root.bind("<Escape>", lambda e: self.speaker.stop())
        root.protocol("WM_DELETE_WINDOW", self._quit)
        self.entry.focus_set()

        if find_device(self.settings["output_device"]) is None:
            root.after(300, self._open_settings)

    def _build_input(self, parent):
        self.input_canvas = tk.Canvas(parent, bg=BG, width=1, height=38, highlightthickness=0, bd=0)
        self.input_canvas.pack(side="left", fill="x", expand=True, padx=6)

        inner = tk.Frame(self.input_canvas, bg=INPUT_BG)
        self.entry = tk.Entry(inner, bg=INPUT_BG, fg=FG, insertbackground=FG, relief="flat",
                              font=(App.FONT, 11), highlightthickness=0, bd=0)
        self.entry.pack(fill="x")
        self._inner = self.input_canvas.create_window(12, 19, window=inner, anchor="w")

        def redraw(e):
            c = self.input_canvas
            c.delete("bg")
            self._round_rect(c, 0, 0, e.width, 38, 8, fill=INPUT_BG, tags="bg")
            c.tag_lower("bg")
            c.itemconfigure(self._inner, width=e.width - 24)
        self.input_canvas.bind("<Configure>", redraw)

        self.entry.bind("<Return>", self._send)
        self.entry.bind("<Up>", lambda e: self._browse(-1))
        self.entry.bind("<Down>", lambda e: self._browse(1))

    @staticmethod
    def _round_rect(c, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
               x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return c.create_polygon(pts, smooth=True, **kw)

    # ------------------------------------------------------------ actions
    def _send(self, _=None):
        text = self.entry.get().strip()
        if not text:
            return
        self.speaker.say(expand(text, self.words))
        self.history.append(text)
        self.hist_pos = len(self.history)
        self.entry.delete(0, "end")

    def _browse(self, step):
        if not self.history:
            return "break"
        self.hist_pos = max(0, min(len(self.history), self.hist_pos + step))
        self.entry.delete(0, "end")
        if self.hist_pos < len(self.history):
            self.entry.insert(0, self.history[self.hist_pos])
        return "break"

    def _set_speaking(self, on):
        self.mic_btn.set(fg=GREEN if on else MUTED)

    def _toggle_monitor(self):
        self.settings["monitor"] = not self.settings["monitor"]
        self._update_monitor()
        save_settings(self.settings)

    def _update_monitor(self):
        on = self.settings["monitor"]
        self.mon_btn.set(GLYPH["speaker"] if on else GLYPH["mute"], MUTED if on else RED)

    def _update_pin(self):
        pass

    def _update_status(self):
        pass

    def _quit(self):
        save_settings(self.settings)
        self.root.destroy()

    # ------------------------------------------------------------ settings
    def _style(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure("Dark.TCombobox", fieldbackground=BG_DARKER, background=BG_DARKER,
                     foreground=FG, arrowcolor=FG, bordercolor=BG_DARKER, lightcolor=BG_DARKER,
                     darkcolor=BG_DARKER, selectbackground=BG_DARKER, selectforeground=FG,
                     padding=6)
        st.map("Dark.TCombobox", fieldbackground=[("readonly", BG_DARKER)],
               foreground=[("readonly", FG)], background=[("active", HOVER)])
        st.configure("Dark.TCheckbutton", background=BG, foreground=FG, font=(App.FONT, 10),
                     indicatorbackground=BG_DARKER, indicatorforeground=FG_BRIGHT,
                     focuscolor=BG)
        st.map("Dark.TCheckbutton", background=[("active", BG)],
               indicatorbackground=[("selected", BLURPLE)])
        self.root.option_add("*TCombobox*Listbox.background", BG_DARKER)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", BLURPLE)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "white")
        self.root.option_add("*TCombobox*Listbox.font", (App.FONT, 10))
        self.root.option_add("*TCombobox*Listbox.relief", "flat")

    def _open_settings(self):
        if getattr(self, "settings_win", None) and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        self._style()
        win = self.settings_win = tk.Toplevel(self.root, bg=BG)
        win.title("Settings")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.transient(self.root)
        dark_title_bar(win)
        s = self.settings
        devices = output_devices()
        body = tk.Frame(win, bg=BG)
        body.pack(padx=20, pady=16, fill="both")

        def heading(text):
            tk.Label(body, text=text.upper(), font=(App.FONT, 8, "bold"), bg=BG, fg=MUTED
                     ).pack(anchor="w", pady=(10, 4))

        def combo(values, current, readonly=True):
            cb = ttk.Combobox(body, values=values, width=46, style="Dark.TCombobox",
                              state="readonly" if readonly else "normal", font=(App.FONT, 10))
            cb.set(current)
            cb.pack(anchor="w", fill="x")
            return cb

        def slider(text, lo, hi, value):
            row = tk.Frame(body, bg=BG)
            row.pack(fill="x", pady=(6, 0))
            tk.Label(row, text=text, font=(App.FONT, 10), bg=BG, fg=FG, width=8, anchor="w"
                     ).pack(side="left")
            sc = Slider(row, lo, hi, value, width=270)
            sc.pack(side="left")
            return sc

        heading("Voice")
        voice = combo(self.speaker.voices, s["voice"])
        rate = slider("Speed", -10, 10, s["rate"])
        pitch = slider("Pitch", -10, 10, s.get("pitch", 0))
        vol = slider("Volume", 0, 100, s["volume"])

        heading("Send to (virtual mic)")
        match = next((d for d in devices if s["output_device"].lower() in d.lower()), s["output_device"])
        out = combo(devices if match in devices else devices + [match], match)

        heading("Hear it on")
        mon = combo(["(system default)"] + devices, s["monitor_device"] or "(system default)")

        top = tk.BooleanVar(value=s["always_on_top"])
        ttk.Checkbutton(body, text="Keep window on top", variable=top, style="Dark.TCheckbutton"
                        ).pack(anchor="w", pady=(12, 0))

        heading("Setup")
        if find_device(out.get()) is None:
            tk.Label(body, text="No virtual cable found - do step 1 first.", font=(App.FONT, 9, "bold"),
                     bg=BG, fg=RED).pack(anchor="w", pady=(0, 4))
        steps = tk.Frame(body, bg=BG)
        steps.pack(anchor="w", fill="x")

        def step(n, parts):
            row = tk.Frame(steps, bg=BG)
            row.pack(anchor="w", pady=1)
            tk.Label(row, text=f"{n}.", font=(App.FONT, 9, "bold"), bg=BG, fg=MUTED, width=2,
                     anchor="nw").pack(side="left", anchor="n")
            for text, url in parts:
                lbl = tk.Label(row, text=text, font=(App.FONT, 9, "underline" if url else ""),
                               bg=BG, fg="#00a8fc" if url else FG, cursor="hand2" if url else "",
                               wraplength=340, justify="left", padx=0, bd=0)
                lbl.pack(side="left", anchor="n")
                if url:
                    lbl.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))

        step(1, [("Install ", None), ("VB-Audio Virtual Cable (free)", VB_CABLE_URL),
                 (", then restart your PC.", None)])
        step(2, [("In Discord > User Settings > Voice & Video, set Input Device to "
                  "\"CABLE Output (VB-Audio Virtual Cable)\".", None)])
        step(3, [("Turn off Krisp noise suppression and lower input sensitivity.", None)])
        step(4, [("Type in the box and press Enter.", None)])

        def apply():
            s.update(voice=voice.get(), rate=rate.get(), pitch=pitch.get(), volume=vol.get(),
                     output_device=out.get(),
                     monitor_device="" if mon.get() == "(system default)" else mon.get(),
                     always_on_top=top.get())
            self.root.attributes("-topmost", s["always_on_top"])
            self._update_pin()
            self._update_status()
            save_settings(s)

        def test():
            apply()
            self.speaker.say("Testing, one two three.")

        # changes take effect straight away, and closing the window with X keeps them
        for cb in (voice, out, mon):
            cb.bind("<<ComboboxSelected>>", lambda e: apply())
        for sl in (rate, pitch, vol):
            sl.bind("<ButtonRelease-1>", lambda e: apply(), add="+")
        win.protocol("WM_DELETE_WINDOW", lambda: (apply(), win.destroy()))

        footer = tk.Frame(win, bg=BG_DARK)
        footer.pack(fill="x", side="bottom")
        FlatButton(footer, "Save", lambda: (apply(), win.destroy())).pack(side="right", padx=(6, 16), pady=12)
        FlatButton(footer, "Test", test, bg="#4e5058", hover="#6d6f78").pack(side="right", pady=12)


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
