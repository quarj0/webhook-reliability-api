"""Bounded truecolor PNG validation and metadata-free re-encoding."""

import struct
import zlib

MAX_LOGO_BYTES = 256 * 1024
MAX_LOGO_DIMENSION = 512
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_ANIMATION = frozenset({b"acTL", b"fcTL", b"fdAT"})


class InvalidLogo(ValueError):
    pass


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def canonical_logo(value):
    """Validate bounded PNG scanlines; never decode arbitrary metadata.

    Noninterlaced 8-bit RGB/RGBA supports the logo use case without a general
    image decoder. Only rebuilt IHDR/IDAT/IEND chunks may be persisted.
    """
    if not isinstance(value, bytes) or not 1 <= len(value) <= MAX_LOGO_BYTES:
        raise InvalidLogo("Supply a PNG image no larger than 256 KiB.")
    if not value.startswith(PNG_SIGNATURE):
        raise InvalidLogo("Supply a truecolor PNG raster image.")
    offset = len(PNG_SIGNATURE)
    header = None
    compressed = bytearray()
    state = "before"
    ended = False
    for index in range(512):
        if offset + 12 > len(value):
            break
        size, kind = struct.unpack_from(">I4s", value, offset)
        end = offset + 12 + size
        if end > len(value):
            break
        if not all(65 <= char <= 90 or 97 <= char <= 122 for char in kind) or kind[2] & 0x20:
            break
        data = value[offset + 8 : end - 4]
        if zlib.crc32(kind + data) != struct.unpack_from(">I", value, end - 4)[0]:
            break
        if index == 0:
            if kind != b"IHDR" or size != 13:
                break
            width, height, depth, color, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", data
            )
            if not 1 <= width <= MAX_LOGO_DIMENSION or not 1 <= height <= MAX_LOGO_DIMENSION:
                raise InvalidLogo("Logo dimensions must be at most 512×512.")
            if depth != 8 or color not in {2, 6} or compression or filtering or interlace:
                raise InvalidLogo("Use a noninterlaced 8-bit RGB or RGBA PNG.")
            header = data
            stride = width * (3 if color == 2 else 4) + 1
        elif kind in PNG_ANIMATION:
            raise InvalidLogo("Animated images are not supported.")
        elif kind == b"IDAT":
            if state == "after":
                break
            state = "data"
            compressed.extend(data)
        elif kind == b"IEND":
            ended = size == 0 and end == len(value) and bool(compressed)
            break
        elif kind in {b"IHDR", b"PLTE", b"tRNS"} or not kind[0] & 0x20:
            # Do not silently change indexed colors or RGB transparency.
            # Upload explicit RGBA pixels when transparency is needed.
            break
        elif state == "data":
            state = "after"
        offset = end
    if header is None or not ended:
        raise InvalidLogo("Invalid or unsupported PNG image.")

    expected = stride * height
    try:
        decoder = zlib.decompressobj()
        raw = decoder.decompress(bytes(compressed), expected + 1)
    except zlib.error:
        raise InvalidLogo("Invalid PNG raster data.") from None
    if (
        len(raw) != expected
        or not decoder.eof
        or decoder.unconsumed_tail
        or decoder.unused_data
        or any(filter_byte > 4 for filter_byte in raw[::stride])
    ):
        raise InvalidLogo("Invalid PNG raster data.")
    clean = (
        PNG_SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw, 6))
        + _chunk(b"IEND", b"")
    )
    if len(clean) > MAX_LOGO_BYTES:
        raise InvalidLogo("The normalized logo exceeds 256 KiB. Use a simpler or smaller image.")
    return clean, width, height
