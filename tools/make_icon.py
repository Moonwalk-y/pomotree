# -*- coding: utf-8 -*-
"""Generate assets/pomotree.ico (a tomato) for the PomoTree windows.

Uses .NET System.Drawing via the same pythonnet that pywebview ships with, so no Pillow needed:

    cwd=D:\\codehub\\pomotree && env -u PYTHONPATH ./.venv/Scripts/python.exe tools/make_icon.py

Each size is drawn as vector shapes at its own resolution (crisp at 16px) and packed as a
classic 32-bit BGRA DIB frame (with AND mask) inside an ICO container. DIB frames (not PNG)
so System.Drawing.Icon / WinForms Form.Icon can read every size without surprises.
"""
from __future__ import annotations

import ctypes
import os
import struct
import sys

import clr

clr.AddReference("System.Drawing")
from System.Drawing import (Bitmap, Color, Graphics, RectangleF, SolidBrush, Pen)  # noqa: E402
from System.Drawing.Drawing2D import GraphicsPath, LinearGradientBrush, PixelOffsetMode, SmoothingMode  # noqa: E402
from System.Drawing.Imaging import ImageLockMode, PixelFormat  # noqa: E402
from System.Runtime.InteropServices import Marshal  # noqa: E402
from System import Array, Byte  # noqa: E402

SIZES = [16, 24, 32, 48, 64, 128, 256]
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "pomotree.ico")


def _c(hexstr: str, alpha: int = 255) -> Color:
    h = hexstr.lstrip("#")
    return Color.FromArgb(alpha, int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def draw(size: int) -> Bitmap:
    """Draw the tomato at `size` px (256 = reference coordinate space)."""
    s = size / 256.0
    bmp = Bitmap(size, size, PixelFormat.Format32bppArgb)
    g = Graphics.FromImage(bmp)
    g.SmoothingMode = SmoothingMode.AntiAlias
    g.PixelOffsetMode = PixelOffsetMode.HighQuality
    g.Clear(Color.Transparent)

    def R(x, y, w, h):
        return RectangleF(x * s, y * s, w * s, h * s)

    # ---- tomato body (round, slightly wider than tall) ----
    body = RectangleF(22 * s, 66 * s, 212 * s, 176 * s)
    grad = LinearGradientBrush(body, _c("#ff6a52"), _c("#c31f18"), 55.0)
    try:
        grad.SetSigmaBellShape(0.6)
    except Exception:
        pass
    g.FillEllipse(grad, body)

    # subtle darker underside so it does not look flat
    g.FillEllipse(SolidBrush(_c("#000000", 26)), R(60, 196, 136, 40))
    # lighter cheek on the upper-left
    g.FillEllipse(SolidBrush(_c("#ffb199", 90)), R(52, 96, 88, 62))

    # ---- calyx: five green leaves on top + short stem ----
    leaf_fill = SolidBrush(_c("#2f9e44"))
    leaf_edge = Pen(_c("#1c6b2d"), max(1.0, 2.0 * s))
    cx, cy = 128 * s, 74 * s
    for k in range(5):
        g.ResetTransform()
        g.TranslateTransform(cx, cy)
        g.RotateTransform(k * 72 - 90)
        p = GraphicsPath()
        p.AddEllipse(RectangleF(0 * s, -8 * s, 62 * s, 17 * s))
        g.FillPath(leaf_fill, p)
        g.DrawPath(leaf_edge, p)
    g.ResetTransform()

    # stem
    stem = GraphicsPath()
    stem.AddEllipse(RectangleF(117 * s, 20 * s, 22 * s, 50 * s))
    g.FillPath(SolidBrush(_c("#1f7a33")), stem)

    # small glint
    g.ResetTransform()
    glint = GraphicsPath()
    glint.AddEllipse(RectangleF(64 * s, 104 * s, 40 * s, 20 * s))
    g.FillPath(SolidBrush(_c("#ffffff", 150)), glint)

    g.Dispose()
    return bmp


def dib_frame(bmp: Bitmap) -> bytes:
    """32bpp BGRA bottom-up pixels + AND mask, in a BITMAPINFOHEADER (an ICO DIB frame)."""
    w, h = bmp.Width, bmp.Height
    rect = _rect(w, h)
    data = bmp.LockBits(rect, ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb)
    try:
        stride = data.Stride
        n = stride * h
        arr = Array.CreateInstance(Byte, n)
        Marshal.Copy(data.Scan0, arr, 0, n)
        raw = bytes(arr)
    finally:
        bmp.UnlockBits(data)

    # top-down BGRA rows -> bottom-up
    rows = [raw[y * stride:y * stride + w * 4] for y in range(h)]
    pixels = b"".join(reversed(rows))

    # AND mask (1bpp, rows padded to 4 bytes): 1 where transparent
    mask_row_bytes = ((w + 31) // 32) * 4
    mask_rows = []
    for row in reversed(rows):
        bits = bytearray(mask_row_bytes)
        for x in range(w):
            if row[x * 4 + 3] < 128:
                bits[x >> 3] |= 0x80 >> (x & 7)
        mask_rows.append(bytes(bits))
    mask = b"".join(mask_rows)

    hdr = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, len(pixels) + len(mask), 0, 0, 0, 0)
    return hdr + pixels + mask


def _rect(w, h):
    from System.Drawing import Rectangle
    return Rectangle(0, 0, w, h)


def build_ico(path: str = OUT) -> str:
    frames = []
    for sz in SIZES:
        bmp = draw(sz)
        frames.append((sz, dib_frame(bmp)))
        bmp.Dispose()
    n = len(frames)
    header = struct.pack("<HHH", 0, 1, n)          # reserved, type=1 (icon), count
    entries, blobs = b"", b""
    offset = 6 + 16 * n
    for sz, data in frames:
        dim = 0 if sz >= 256 else sz               # 0 means 256 in the ICO dir entry
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(header + entries + blobs)
    return path


if __name__ == "__main__":
    p = build_ico(sys.argv[1] if len(sys.argv) > 1 else OUT)
    print("wrote", p, os.path.getsize(p), "bytes", SIZES)
