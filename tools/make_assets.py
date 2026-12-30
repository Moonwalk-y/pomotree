# -*- coding: utf-8 -*-
"""Generate the notification chime WAV files (no external dependencies).

三种可选音色（settings.sound_style）：
  wood  木琴   —— 圆润、短促的木质敲击（基音 + 很弱的高次泛音，3.5ms 软起音）
  harp  竖琴   —— Karplus-Strong 拨弦合成的分解和弦，温暖自然
  wind  风铃   —— 空灵的钟管泛音 + 大厅混响，音量更轻
每种都有一对文件：
  chime_<style>.wav         专注结束（向上收束）
  chime_<style>_break.wav   休息结束（向下收束，提醒回到专注）

相比旧版（强 2/3/4.2 次泛音 + 0.23 回声反馈 + 0.9 归一化），这里：
  - 去掉回声反馈（那是最“电子”的部分），改成低通后的 Schroeder 混响；
  - 起音用 3–6ms 余弦软起音，没有咔哒声；
  - 归一化峰值降到 0.5–0.62，不炸耳。
"""
import math
import os
import random
import struct
import wave

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "assets")
SR = 44100


# ---------------------------------------------------------------------------
# basic helpers
# ---------------------------------------------------------------------------

def _attack(t, a):
    """Raised-cosine attack, no click."""
    if a <= 0 or t >= a:
        return 1.0
    return 0.5 - 0.5 * math.cos(math.pi * t / a)


def _add(buf, start, samples, gain=1.0):
    i0 = int(start * SR)
    end = min(len(buf), i0 + len(samples))
    for j in range(i0, end):
        buf[j] += samples[j - i0] * gain


def _lowpass(buf, cutoff):
    """One-pole low-pass (warmth / soften the highs)."""
    dt = 1.0 / SR
    rc = 1.0 / (2 * math.pi * cutoff)
    a = dt / (rc + dt)
    y = 0.0
    out = [0.0] * len(buf)
    for i, x in enumerate(buf):
        y += a * (x - y)
        out[i] = y
    return out


def _comb(x, d, g):
    buf = [0.0] * d
    out = [0.0] * len(x)
    i = 0
    for n, v in enumerate(x):
        y = buf[i]
        buf[i] = v + y * g
        out[n] = y
        i += 1
        if i == d:
            i = 0
    return out


def _allpass(x, d, g):
    buf = [0.0] * d
    out = [0.0] * len(x)
    i = 0
    for n, v in enumerate(x):
        b = buf[i]
        y = -v * g + b
        buf[i] = v + b * g
        out[n] = y
        i += 1
        if i == d:
            i = 0
    return out


def _reverb(x, wet=0.18, room=1.0, cutoff=3200.0):
    """Cheap Schroeder hall (4 combs + 2 allpass), wet mixed on top of dry."""
    if wet <= 0:
        return list(x)
    src = _lowpass(x, cutoff)  # keep the tail soft, never bright/metallic
    combs = [(1116, 0.80), (1188, 0.78), (1277, 0.82), (1356, 0.76)]
    acc = [0.0] * len(src)
    for d, g in combs:
        c = _comb(src, max(1, int(d * room)), g)
        for i, v in enumerate(c):
            acc[i] += v * 0.25
    for d, g in ((556, 0.5), (441, 0.5)):
        acc = _allpass(acc, max(1, int(d * room)), g)
    return [x[i] + acc[i] * wet for i in range(len(x))]


def _finish(buf, path, peak=0.6):
    """Fade edges, normalize to `peak`, write 16-bit mono WAV."""
    n = len(buf)
    fi = int(0.004 * SR)
    fo = int(0.04 * SR)
    for i in range(min(fi, n)):
        buf[i] *= i / fi
    for i in range(min(fo, n)):
        buf[n - 1 - i] *= i / fo
    mx = max(1e-9, max(abs(v) for v in buf))
    s = peak / mx
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(
            struct.pack("<h", int(max(-1.0, min(1.0, v * s)) * 32767)) for v in buf))
    print("wrote", os.path.basename(path), f"{os.path.getsize(path) // 1024} KB")


# ---------------------------------------------------------------------------
# timbres
# ---------------------------------------------------------------------------

def marimba(freq, dur):
    """木琴：基音（带一点失谐做厚度）+ 很弱的 4 次/9 次泛音，衰减较快。"""
    n = int(dur * SR)
    out = [0.0] * n
    f2 = freq * 1.0025
    for i in range(n):
        t = i / SR
        v = 0.5 * (math.sin(2 * math.pi * freq * t) * math.exp(-5.2 * t)
                   + 0.5 * math.sin(2 * math.pi * f2 * t) * math.exp(-5.6 * t))
        v += 0.07 * math.sin(2 * math.pi * freq * 3.93 * t) * math.exp(-26.0 * t)
        v += 0.01 * math.sin(2 * math.pi * freq * 9.2 * t) * math.exp(-70.0 * t)
        if t > 0.35:  # shorten the tail computation once it's inaudible
            v *= math.exp(-18.0 * (t - 0.35))
        out[i] = v * _attack(t, 0.0035)
    return out


def harp_string(freq, dur, seed=1, decay=0.9968, bright=0.075):
    """Karplus-Strong plucked string —— 软拨弦（低通噪声激励 + 低通环路）。"""
    rng = random.Random(seed)
    N = max(2, int(round(SR / freq)))
    exc = []
    prev = 0.0
    for _ in range(N):
        nz = rng.uniform(-1.0, 1.0)
        prev += bright * (nz - prev)
        exc.append(prev)
    m = sum(exc) / N
    exc = [v - m for v in exc]
    buf = list(exc)
    n = int(dur * SR)
    out = [0.0] * n
    idx = 0
    for i in range(n):
        v = buf[idx]
        nxt = buf[(idx + 1) % N]
        buf[idx] = 0.5 * (v + nxt) * decay
        out[i] = v
        idx += 1
        if idx == N:
            idx = 0
    # normalize excitation energy so different pitches have similar loudness
    pk = max(1e-9, max(abs(x) for x in out))
    a = int(0.004 * SR)
    return [(out[i] / pk) * _attack(i / SR, a / SR) for i in range(n)]


def chime_bar(freq, dur, decay=2.0):
    """风铃 / 钟管：正和不强的泛音，高次泛音衰减快、量很小。"""
    n = int(dur * SR)
    parts = ((1.0, 1.0, decay), (2.76, 0.22, decay * 3.2), (5.40, 0.06, decay * 6.5),
             (8.93, 0.015, decay * 12.0))
    out = [0.0] * n
    for i in range(n):
        t = i / SR
        v = 0.0
        for ratio, amp, dec in parts:
            v += amp * math.sin(2 * math.pi * freq * ratio * t) * math.exp(-dec * t)
        out[i] = v * _attack(t, 0.005)
    return out


# ---------------------------------------------------------------------------
# arrangements
# ---------------------------------------------------------------------------

C5, D5, E5, G5, A5 = 523.25, 587.33, 659.25, 783.99, 880.00
C6, D6, E6, G6 = 1046.50, 1174.66, 1318.51, 1567.98


def build_wood(break_ver, path):
    buf = [0.0] * int(SR * (2.2 if break_ver else 2.5))
    if break_ver:  # 下行：回到专注
        seq = [(G5, 0.00, 1.2, 0.85), (E5, 0.18, 1.2, 0.85), (C5, 0.36, 1.4, 1.0)]
    else:          # 上行：一段专注结束
        seq = [(C5, 0.00, 1.3, 1.0), (E5, 0.15, 1.3, 0.85),
               (G5, 0.30, 1.4, 0.8), (C6, 0.50, 1.6, 0.55)]
    for f, st, dur, g in seq:
        _add(buf, st, marimba(f, dur), g)
    out = _reverb(buf, wet=0.14, room=0.85, cutoff=2800.0)
    _finish(out, path, peak=0.62)


def build_harp(break_ver, path):
    buf = [0.0] * int(SR * (2.3 if break_ver else 2.7))
    if break_ver:  # 下行分解：G5 - E5 - C5
        seq = [(G5, 0.00, 1.5, 0.85, 3), (E5, 0.16, 1.5, 0.9, 4), (C5, 0.32, 1.8, 1.0, 5)]
    else:          # 上行分解：C4 底 + C5 E5 G5 C6
        seq = [(261.63, 0.00, 2.0, 0.45, 1), (C5, 0.00, 1.8, 0.9, 2),
               (E5, 0.11, 1.8, 0.8, 3), (G5, 0.22, 1.9, 0.75, 4),
               (C6, 0.34, 2.0, 0.6, 5)]
    for f, st, dur, g, sd in seq:
        _add(buf, st, harp_string(f, dur, seed=sd), g)
    out = _lowpass(buf, 2400.0)
    out = _reverb(out, wet=0.22, room=1.0, cutoff=2000.0)
    _finish(out, path, peak=0.68)


def build_wind(break_ver, path):
    buf = [0.0] * int(SR * (2.8 if break_ver else 3.2))
    if break_ver:  # 两声轻响：G5 - D5
        seq = [(G5, 0.00, 2.4, 0.75), (D5, 0.26, 2.6, 0.85)]
    else:          # 散开的风铃：G5 A5 C6 D6 E6，错落、渐轻
        seq = [(G5, 0.00, 2.8, 0.85), (A5, 0.19, 2.6, 0.7),
               (C6, 0.40, 2.4, 0.6), (D6, 0.63, 2.2, 0.5),
               (E6, 0.92, 2.0, 0.34)]
    for f, st, dur, g in seq:
        _add(buf, st, chime_bar(f, dur, decay=1.6), g)
    out = _lowpass(buf, 5200.0)
    out = _reverb(out, wet=0.3, room=1.25, cutoff=3400.0)
    _finish(out, path, peak=0.5)


def main():
    os.makedirs(OUT, exist_ok=True)
    for style, fn in (("wood", build_wood), ("harp", build_harp), ("wind", build_wind)):
        fn(False, os.path.join(OUT, f"chime_{style}.wav"))
        fn(True, os.path.join(OUT, f"chime_{style}_break.wav"))


if __name__ == "__main__":
    main()
