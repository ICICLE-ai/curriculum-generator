"""Real-font text measurement shared by layout and slide checks.

Estimated character widths let text overflow a box before anyone sees it, so
wrapping is measured with the actual font file through Pillow. Only the fonts
named here are used, because substituting a different font would measure a
different width while looking like a measurement. The 0.95 safety factor
follows the method in slidepoise ``text_fit.py`` (MIT, https://github.com/
slidepoise/slidepoise): the available width is discounted so a line that just
fits the arithmetic also fits when a renderer adds its own rounding.
"""

import os
from functools import lru_cache
from pathlib import Path
from typing import List, Tuple

from PIL import ImageFont

_SAFETY_FACTOR = 0.95
_SCALE = 4

_CONTAINER_REGULAR = "/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf"
_CONTAINER_BOLD = "/usr/share/fonts/truetype/crosextra/Carlito-Bold.ttf"
_WINDOWS_REGULAR = "C:/Windows/Fonts/calibri.ttf"
_WINDOWS_BOLD = "C:/Windows/Fonts/calibrib.ttf"


def _candidate_paths(bold: bool) -> List[str]:
    """Returns every font location tried for one weight, in lookup order.

    The environment directory comes first because a container or a dev
    machine may carry its own copy of the metrics. The two capitalisations of
    the Windows family name are both listed because directories are
    case-sensitive on some systems and case-insensitive on others.
    """
    regular_names = ("Carlito-Regular.ttf", "calibri.ttf", "Calibri.ttf")
    bold_names = ("Carlito-Bold.ttf", "calibrib.ttf", "Calibrib.ttf", "Calibri-Bold.ttf")
    names = bold_names if bold else regular_names

    candidates: List[str] = []
    env_value = os.environ.get("SLIDES_FONT_DIR", "").strip()
    if env_value:
        env_path = Path(env_value)
        if env_path.is_file():
            candidates.append(env_value)
        else:
            candidates.extend(str(env_path / name) for name in names)
    candidates.append(_CONTAINER_BOLD if bold else _CONTAINER_REGULAR)
    candidates.append(_WINDOWS_BOLD if bold else _WINDOWS_REGULAR)
    return candidates


def font_path(bold: bool = False) -> str:
    """Returns the first existing font file for the requested weight.

    Raises RuntimeError naming every path tried when none exists, because
    silently measuring with another font would hide the missing metrics
    instead of reporting them. There is deliberately no fallback from the
    bold weight to the regular weight: they have different widths.
    """
    candidates = _candidate_paths(bold)
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    tried = ", ".join(candidates)
    weight = "bold" if bold else "regular"
    raise RuntimeError(
        f"no {weight} font found; tried: {tried}. "
        "Set SLIDES_FONT_DIR to a directory containing the font files."
    )


@lru_cache(maxsize=64)
def _pillow_font(path: str, size_px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size_px)


@lru_cache(maxsize=8192)
def _text_width_in(path: str, text: str, font_pt: float) -> float:
    """Returns one string's measured width in inches at a point size."""
    size_px = max(1, int(round(font_pt * _SCALE)))
    font = _pillow_font(path, size_px)
    return float(font.getlength(text)) / (72.0 * _SCALE)


def _width_in(text: str, font_pt: float, bold: bool) -> float:
    if not text:
        return 0.0
    return _text_width_in(font_path(bold), text, float(font_pt))


def wrap(text: str, font_pt: float, width_in: float, bold: bool = False) -> List[str]:
    """Wraps text to a width in inches, breaking at spaces when possible.

    A single word wider than the line is split by characters, because long
    identifiers have no spaces to break at and must still fit their box as
    lines instead of spilling. Hard newlines start a new line and blank
    lines are preserved, so the line count matches the lines a renderer
    would draw. Widths are summed from Pillow ``getlength`` per word plus
    the measured space, discounted by the safety factor.

    shortcut: ``width_in`` of zero or less puts every character on its own
    line rather than looping forever; callers treat that as not fitting.
    """
    if not text:
        return []

    available = max(float(width_in), 0.0) * _SAFETY_FACTOR
    font_size = float(font_pt)
    space_width = _width_in(" ", font_size, bold) if available > 0 else 0.0

    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\v", "\n")
    lines: List[List[str]] = []

    for hard_line in normalized.split("\n"):
        words = hard_line.split()
        if not words:
            lines.append([""])
            continue

        current: List[str] = []
        current_width = 0.0

        def flush() -> None:
            lines.append(list(current))
            current.clear()

        for word in words:
            word_width = _width_in(word, font_size, bold)
            if available > 0 and word_width <= available:
                if not current:
                    current.append(word)
                    current_width = word_width
                elif current_width + space_width + word_width <= available:
                    current.append(word)
                    current_width += space_width + word_width
                else:
                    flush()
                    current.append(word)
                    current_width = word_width
                continue

            if current:
                flush()
                current_width = 0.0
            for chunk in _split_token(word, font_size, bold, available):
                lines.append([chunk])
            if lines and lines[-1]:
                last = lines[-1][0]
                if last and _width_in(last, font_size, bold) <= available:
                    current.append(lines.pop()[0])
                    current_width = _width_in(current[0], font_size, bold)
        if current:
            flush()

    return [" ".join(parts) for parts in lines]


def _split_token(
    word: str, font_pt: float, bold: bool, available_in: float
) -> List[str]:
    """Splits one over-wide word into the widest character chunks that fit."""
    chunks: List[str] = []
    chunk = ""
    chunk_width = 0.0
    for character in word:
        char_width = _width_in(character, font_pt, bold)
        if chunk and chunk_width + char_width > available_in:
            chunks.append(chunk)
            chunk = character
            chunk_width = char_width
        else:
            chunk += character
            chunk_width += char_width
    if chunk:
        chunks.append(chunk)
    return chunks


def text_height_in(lines: int, font_pt: float, line_spacing: float = 1.2) -> float:
    """Returns the height in inches of a number of wrapped lines."""
    if lines <= 0:
        return 0.0
    return float(lines) * float(font_pt) * float(line_spacing) / 72.0


def fits(
    text: str,
    font_pt: float,
    width_in: float,
    height_in: float,
    bold: bool = False,
) -> bool:
    """Returns True when the wrapped text fits the given box.

    The box is the area the text itself may occupy; callers subtract their
    own insets before calling, so this stays a pure measurement.
    """
    if not text.strip():
        return True
    if width_in <= 0 or height_in < 0:
        return False
    wrapped = wrap(text, font_pt, width_in, bold=bold)
    return text_height_in(len(wrapped), font_pt) <= float(height_in) + 1e-9


__all__: Tuple[str, ...] = ("font_path", "wrap", "text_height_in", "fits")
