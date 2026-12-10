"""
Meme voices for Fadi's TTS: a neural voice plus speed/pitch tweaks and audio effects.

Every effect is stateful and works on streamed chunks, so audio still starts
playing before the whole sentence has arrived.
"""

import numpy as np

# rate / pitch are in the same units as the settings sliders (rate x5 = %, pitch x5 = Hz)
# and are added on top of the user's sliders.
PRESETS = {
    "Meme: Chipmunk": dict(voice="en-US-GuyNeural", rate=2, pitch=4, speed=1.45),
    "Meme: Helium": dict(voice="en-US-BrianNeural", rate=0, pitch=10, speed=1.75),
    "Meme: Squeaky Cartoon": dict(voice="en-US-BrianNeural", rate=3, pitch=14, speed=1.2,
                                  fx=["wobble"]),
    "Meme: Demon": dict(voice="en-US-ChristopherNeural", rate=-2, pitch=-6, speed=0.7,
                        fx=["distort_soft", "echo_short"]),
    "Meme: Giant": dict(voice="en-US-RogerNeural", rate=-2, pitch=-4, speed=0.75),
    "Meme: Robot": dict(voice="en-US-EricNeural", rate=-1, pitch=0, fx=["robot"]),
    "Meme: Walkie-Talkie": dict(voice="en-US-AndrewNeural", rate=1, pitch=0,
                                fx=["radio", "distort_soft"]),
    "Meme: Cave Echo": dict(voice="en-US-ChristopherNeural", rate=0, pitch=0, fx=["echo_long"]),
    "Meme: Hype Announcer": dict(voice="en-US-GuyNeural", rate=-1, pitch=-2, fx=["echo_short"]),
    "Meme: Old Man": dict(voice="en-US-RogerNeural", rate=-5, pitch=-3, fx=["tremolo"]),
    "Meme: Slowed + Reverb": dict(voice="en-US-AndrewNeural", rate=-1, pitch=-2, speed=0.85,
                                  fx=["echo_long"]),
    "Meme: Deep Fried": dict(voice="en-US-GuyNeural", rate=2, pitch=2, fx=["deep_fried"]),
}


class Speed:
    """Plays faster/slower (pitch moves with it, like speeding up a tape)."""

    def __init__(self, factor):
        self.f = factor
        self.buf = np.zeros(0, np.float32)
        self.pos = 0.0

    def __call__(self, x, sr):
        self.buf = np.concatenate([self.buf, x])
        if len(self.buf) < 2:
            return np.zeros(0, np.float32)
        idx = np.arange(self.pos, len(self.buf) - 1, self.f)
        out = np.interp(idx, np.arange(len(self.buf)), self.buf).astype(np.float32)
        nxt = self.pos + len(idx) * self.f
        drop = int(nxt)
        self.buf = self.buf[drop:]
        self.pos = nxt - drop
        return out

    def flush(self, sr):
        return np.zeros(0, np.float32)


class Echo:
    """Multi-tap echo; keeps a tail so the last word rings out."""

    def __init__(self, taps):
        self.taps = taps          # [(seconds, gain), ...]
        self.hist = None

    def __call__(self, x, sr):
        d = [(int(t * sr), g) for t, g in self.taps]
        maxd = max(n for n, _ in d)
        if self.hist is None:
            self.hist = np.zeros(maxd, np.float32)
        full = np.concatenate([self.hist, x])
        out = x.copy()
        for n, g in d:
            out += g * full[maxd - n: maxd - n + len(x)]
        self.hist = full[-maxd:]
        return out / (1 + sum(g for _, g in d) * 0.5)

    def flush(self, sr):
        if self.hist is None:
            return np.zeros(0, np.float32)
        return self(np.zeros(len(self.hist), np.float32), sr)


class Osc:
    """Base for effects that need a phase-continuous sine."""

    def __init__(self):
        self.t = 0

    def sine(self, n, freq, sr):
        ph = 2 * np.pi * freq * (self.t + np.arange(n)) / sr
        self.t += n
        return np.sin(ph).astype(np.float32)

    def flush(self, sr):
        return np.zeros(0, np.float32)


class Robot(Osc):
    def __call__(self, x, sr):
        y = x * self.sine(len(x), 55, sr) * 1.3
        return np.round(y * 24) / 24          # light bit-crush


class Tremolo(Osc):
    def __init__(self, rate=5.5, depth=0.35):
        super().__init__()
        self.rate, self.depth = rate, depth

    def __call__(self, x, sr):
        return x * (1 - self.depth + self.depth * self.sine(len(x), self.rate, sr))


class Fir:
    """Band-pass FIR filter with state across chunks."""

    def __init__(self, lo, hi, taps=101):
        self.lo, self.hi, self.taps = lo, hi, taps
        self.h = None
        self.hist = None

    def __call__(self, x, sr):
        if self.h is None:
            n = np.arange(self.taps) - (self.taps - 1) / 2
            def lp(fc):
                return 2 * fc / sr * np.sinc(2 * fc / sr * n)
            self.h = ((lp(self.hi) - lp(self.lo)) * np.hamming(self.taps)).astype(np.float32)
            self.hist = np.zeros(self.taps - 1, np.float32)
        full = np.concatenate([self.hist, x])
        self.hist = full[-(self.taps - 1):]
        return np.convolve(full, self.h, mode="valid").astype(np.float32) * 2.0

    def flush(self, sr):
        return np.zeros(0, np.float32)


class Distort:
    def __init__(self, gain, out=0.9):
        self.gain, self.out = gain, out

    def __call__(self, x, sr):
        return (np.tanh(x * self.gain) / np.tanh(self.gain) * self.out).astype(np.float32)

    def flush(self, sr):
        return np.zeros(0, np.float32)


class DeepFried:
    def __init__(self):
        self.bass = Fir(30, 250)

    def __call__(self, x, sr):
        y = x + self.bass(x, sr) * 2.5
        y = np.clip(y * 6, -1, 1)
        return (np.round(y * 10) / 10 * 0.8).astype(np.float32)

    def flush(self, sr):
        return np.zeros(0, np.float32)


def make_effect(name):
    return {
        "echo_short": lambda: Echo([(0.09, 0.35), (0.18, 0.18)]),
        "echo_long": lambda: Echo([(0.21, 0.5), (0.42, 0.3), (0.63, 0.18), (0.84, 0.1)]),
        "robot": Robot,
        "tremolo": Tremolo,
        "wobble": lambda: Tremolo(rate=9, depth=0.18),
        "radio": lambda: Fir(400, 3200),
        "distort_soft": lambda: Distort(3),
        "deep_fried": DeepFried,
    }[name]()


class Chain:
    """Effect chain for one preset; call per chunk, then flush() for the tail."""

    def __init__(self, preset):
        self.stages = []
        if preset.get("speed", 1) != 1:
            self.stages.append(Speed(preset["speed"]))
        self.stages += [make_effect(n) for n in preset.get("fx", [])]

    def __call__(self, x, sr):
        for st in self.stages:
            x = st(x, sr)
        return np.clip(x, -1, 1).astype(np.float32)

    def flush(self, sr):
        # each stage processes the tails of the stages before it, then adds its own
        out = np.zeros(0, np.float32)
        for st in self.stages:
            if len(out):
                out = st(out, sr)
            out = np.concatenate([out, st.flush(sr)])
        return np.clip(out, -1, 1).astype(np.float32)
