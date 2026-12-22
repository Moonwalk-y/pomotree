# -*- coding: utf-8 -*-
"""Generate the notification chime WAV files (no external dependencies)."""
import math
import os
import struct
import wave

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "assets")
SR = 44100


def note(freq, t, decay=3.2, harmonics=((1, 1.0), (2, 0.32), (3, 0.12), (4.2, 0.05))):
    s = 0.0
    for h, amp in harmonics:
        s += amp * math.sin(2 * math.pi * freq * h * t)
    env = math.exp(-decay * t) * (1 - math.exp(-t * 900))  # fast attack
    return s * env


def build(sequence, path, length=2.4, gain=0.5):
    buf = [0.0] * int(SR * length)
    for freq, start, dur in sequence:
        i0 = int(start * SR)
        n = int(dur * SR)
        for i in range(min(n, len(buf) - i0)):
            buf[i0 + i] += note(freq, i / SR) * gain
    # simple feedback delay for a soft tail
    delay = int(0.11 * SR)
    out = list(buf)
    for i in range(delay, len(out)):
        out[i] += out[i - delay] * 0.23
    peak = max(1e-9, max(abs(x) for x in out))
    scale = min(1.0, 0.92 / peak)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, x * scale)) * 32767)) for x in out))
    print("wrote", path, f"{os.path.getsize(path) // 1024} KB")


def main():
    os.makedirs(OUT, exist_ok=True)
    # focus finished: warm rising triad (C5 - E5 - G5)
    build([(523.25, 0.00, 1.2), (659.25, 0.16, 1.2), (783.99, 0.32, 1.6)], os.path.join(OUT, "chime.wav"), length=2.6)
    # break finished: gentle two-note call back (G5 - C6)
    build([(783.99, 0.00, 1.0), (1046.5, 0.18, 1.4)], os.path.join(OUT, "chime_break.wav"), length=2.2, gain=0.42)


if __name__ == "__main__":
    main()
