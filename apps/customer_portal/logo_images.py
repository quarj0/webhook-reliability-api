"""Bounded raster-only logo normalization.

No original bytes, embedded metadata, filenames, remote URLs or active content
are persisted. Only the encoder's newly generated PNG may be served.
"""

import struct
import zlib
from io import BytesIO

from PIL import Image, UnidentifiedImageError

MAX_LOGO_BYTES = 256 * 1024
MAX_LOGO_DIMENSION = 512
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_ALLOWED = frozenset({b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"})
PNG_ANIMATION = frozenset({b"acTL", b"fcTL", b"fdAT"})


class InvalidLogo(ValueError):
    pass


def _strip_png_metadata(data):
    """Discard ancillary metadata *before* handing compressed chunks to Pillow.

    In particular compressed textual/ICC metadata cannot expand into a large
    memory allocation. The raster decoder still validates all pixel data.
    """
    clean = bytearray(PNG_SIGNATURE)
    offset = len(PNG_SIGNATURE)
    for i in range(512):
        if offset + 12 > len(data):
            break
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 12 + size
        if end > len(data):
            break
        content = data[offset + 8 : end - 4]
        expected_crc = struct.unpack_from(">I", data, end - 4)[0]
        if zlib.crc32(kind + content) != expected_crc:
            break
        if i == 0:
            if kind != b"IHDR" or size != 13:
                break
            w, h = struct.unpack_from(">II", content)
            _check_size(w, h)
        elif kind == b"IHDR":
            break
        if kind in PNG_ANIMATION:
            raise InvalidLogo("Animated images are not supported.")
        if kind in PNG_ALLOWED:
            clean.extend(data[offset:end])
        elif not kind[0] & 0x20:
            # Unknown critical chunks are incompatible, not safe to discard.
            break
        offset = end
        if kind == b"IEND" and size == 0 and end == len(data):
            return bytes(clean)
    raise InvalidLogo("Invalid PNG image.")


def _check_size(width, height):
    if not 1 <= width <= MAX_LOGO_DIMENSION or not 1 <= height <= MAX_LOGO_DIMENSION:
        raise InvalidLogo(
            f"Logo dimensions must be at most {MAX_LOGO_DIMENSION}×{MAX_LOGO_DIMENSION}."
        )


def canonical_logo(value):
    if not isinstance(value, bytes) or not 1 <= len(value) <= MAX_LOGO_BYTES:
        raise InvalidLogo("Supply a PNG or JPEG image no larger than 256 KiB.")
    # Restrict supported decoder plugins explicitly (no SVG, GIF, EPS, TIFF,
    # PDF, programmatic/remote formats or animated images).
    if value.startswith(PNG_SIGNATURE):
        value = _strip_png_metadata(value)
        expected = "PNG"
    elif value.startswith(b"\xff\xd8\xff"):
        expected = "JPEG"
    else:
        raise InvalidLogo("Supply a PNG or JPEG raster image.")
    try:
        with Image.open(BytesIO(value), formats=[expected]) as image:
            _check_size(*image.size)
            if getattr(image, "n_frames", 1) != 1:
                raise InvalidLogo("Animated or multi-image files are not supported.")
            image.verify()
        with Image.open(BytesIO(value), formats=[expected]) as image:
            _check_size(*image.size)
            image.load()
            # A fresh/detached image avoids Pillow implicitly propagating
            # image.info (ICC, EXIF, timestamps or arbitrary metadata).
            mode = "RGBA" if image.mode in {"RGBA", "LA"} or "transparency" in image.info else "RGB"
            pixels = image.convert(mode)
            clean = Image.frombytes(mode, pixels.size, pixels.tobytes())
            try:
                output = BytesIO()
                clean.save(output, format="PNG", compress_level=6)
                width, height = clean.size
            finally:
                clean.close()
                pixels.close()
    except InvalidLogo:
        raise
    except UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError:
        raise InvalidLogo("Invalid or unsupported raster image.") from None
    data = output.getvalue()
    if len(data) > MAX_LOGO_BYTES:
        raise InvalidLogo("The normalized logo exceeds 256 KiB. Use a simpler or smaller image.")
    return data, width, height
