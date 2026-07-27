"""Pure-Python BlurHash encoder.

BlurHash compresses an image into a ~20-character string that decodes to a blurred
gradient. We store it on the media row so the placeholder ships inside the JSON payload:
the client paints a recognisable blur before a single image byte has been requested.

Vendored rather than pulled from PyPI to keep the worker image free of a native build
step — it is a small discrete-cosine transform and a base-83 encoder.
"""

from __future__ import annotations

import math

_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz#$%*+,-.:;=?@[]^_{|}~"


def _b83_encode(value: int, length: int) -> str:
    out = ""
    for index in range(1, length + 1):
        digit = (value // (83 ** (length - index))) % 83
        out += _ALPHABET[digit]
    return out


def _srgb_to_linear(component: int) -> float:
    normalized = component / 255.0
    if normalized <= 0.04045:
        return normalized / 12.92
    return ((normalized + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(value: float) -> int:
    clamped = max(0.0, min(1.0, value))
    if clamped <= 0.0031308:
        return int(clamped * 12.92 * 255 + 0.5)
    return int((1.055 * (clamped ** (1 / 2.4)) - 0.055) * 255 + 0.5)


def _sign_pow(value: float, exponent: float) -> float:
    return math.copysign(abs(value) ** exponent, value)


def _quantize_ac(value: float, max_value: float) -> int:
    quantized = int(_sign_pow(value / max_value, 0.5) * 9 + 9.5)
    return max(0, min(18, quantized))


def encode(
    pixels: list[tuple[int, int, int]],
    width: int,
    height: int,
    components_x: int = 4,
    components_y: int = 3,
) -> str:
    """Encode a flat row-major list of RGB tuples into a BlurHash string.

    ``components_x``/``components_y`` control detail; 4×3 is the standard choice and
    yields a 28-character hash.
    """
    if not 1 <= components_x <= 9 or not 1 <= components_y <= 9:
        raise ValueError("BlurHash components must each be between 1 and 9")
    if width * height != len(pixels):
        raise ValueError("Pixel count does not match the declared dimensions")

    linear = [(_srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b)) for r, g, b in pixels]

    factors: list[tuple[float, float, float]] = []
    for component_y in range(components_y):
        for component_x in range(components_x):
            normalisation = 1.0 if (component_x == 0 and component_y == 0) else 2.0
            r = g = b = 0.0
            for y in range(height):
                cos_y = math.cos(math.pi * component_y * y / height)
                row_offset = y * width
                for x in range(width):
                    basis = normalisation * math.cos(math.pi * component_x * x / width) * cos_y
                    pixel = linear[row_offset + x]
                    r += basis * pixel[0]
                    g += basis * pixel[1]
                    b += basis * pixel[2]
            scale = 1.0 / (width * height)
            factors.append((r * scale, g * scale, b * scale))

    dc = factors[0]
    ac = factors[1:]

    size_flag = (components_x - 1) + (components_y - 1) * 9
    result = _b83_encode(size_flag, 1)

    if ac:
        actual_max = max(max(abs(channel) for channel in factor) for factor in ac)
        quantised_max = max(0, min(82, int(actual_max * 166 - 0.5)))
        maximum = (quantised_max + 1) / 166
        result += _b83_encode(quantised_max, 1)
    else:
        maximum = 1.0
        result += _b83_encode(0, 1)

    dc_value = (
        (_linear_to_srgb(dc[0]) << 16) + (_linear_to_srgb(dc[1]) << 8) + _linear_to_srgb(dc[2])
    )
    result += _b83_encode(dc_value, 4)

    for factor in ac:
        value = (
            _quantize_ac(factor[0], maximum) * 19 * 19
            + _quantize_ac(factor[1], maximum) * 19
            + _quantize_ac(factor[2], maximum)
        )
        result += _b83_encode(value, 2)

    return result


def average_color(pixels: list[tuple[int, int, int]]) -> str:
    """Average colour as ``#rrggbb`` — used as the ultimate fallback placeholder."""
    if not pixels:
        return "#8E8E93"
    count = len(pixels)
    r = sum(p[0] for p in pixels) // count
    g = sum(p[1] for p in pixels) // count
    b = sum(p[2] for p in pixels) // count
    return f"#{r:02X}{g:02X}{b:02X}"
