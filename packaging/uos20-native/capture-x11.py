"""Capture the disposable Xvfb display as PNG using Xlib and Python stdlib."""
import ctypes as c
from pathlib import Path
import struct
import zlib


class XImage(c.Structure):
    _fields_ = [('width', c.c_int), ('height', c.c_int), ('xoffset', c.c_int),
                ('format', c.c_int), ('data', c.c_void_p), ('byte_order', c.c_int),
                ('bitmap_unit', c.c_int), ('bitmap_bit_order', c.c_int),
                ('bitmap_pad', c.c_int), ('depth', c.c_int),
                ('bytes_per_line', c.c_int), ('bits_per_pixel', c.c_int)]


def capture(path):
    x = c.CDLL('libX11.so.6')
    x.XOpenDisplay.argtypes = [c.c_char_p]
    x.XOpenDisplay.restype = c.c_void_p
    x.XDefaultRootWindow.argtypes = [c.c_void_p]
    x.XDefaultRootWindow.restype = c.c_ulong
    x.XDisplayWidth.argtypes = [c.c_void_p, c.c_int]
    x.XDisplayHeight.argtypes = [c.c_void_p, c.c_int]
    x.XGetImage.argtypes = [c.c_void_p, c.c_ulong, c.c_int, c.c_int, c.c_uint, c.c_uint, c.c_ulong, c.c_int]
    x.XGetImage.restype = c.POINTER(XImage)
    x.XDestroyImage.argtypes = [c.POINTER(XImage)]
    x.XCloseDisplay.argtypes = [c.c_void_p]
    display = x.XOpenDisplay(None)
    assert display, 'No X11 display'
    width, height = x.XDisplayWidth(display, 0), x.XDisplayHeight(display, 0)
    image = x.XGetImage(display, x.XDefaultRootWindow(display), 0, 0, width, height, c.c_ulong(-1).value, 2)
    assert image
    try:
        info = image.contents
        assert info.bits_per_pixel == 32 and info.byte_order == 0, 'Expected little-endian Xvfb BGRX pixels'
        raw = c.string_at(info.data, info.bytes_per_line * height)
        samples = [raw[i:i + 3] for i in range(0, len(raw), 64)]
        distinct_colors = len(set(samples))
        blue_samples = sum(pixel[0] > pixel[2] + 20 and pixel[0] > pixel[1] + 10 for pixel in samples)
        rows = bytearray()
        for y in range(height):
            row = raw[y * info.bytes_per_line:y * info.bytes_per_line + width * 4]
            rgb = bytearray(width * 3)
            rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
            rows.extend(b'\0' + rgb)
        def chunk(kind, data):
            return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data) & 0xffffffff)
        Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))
        return {'distinct_sampled_colors': distinct_colors, 'blue_samples': blue_samples, 'width': width, 'height': height}
    finally:
        x.XDestroyImage(image)
        x.XCloseDisplay(display)
