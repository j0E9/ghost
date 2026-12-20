"""
reader.py - Ghost's reading glasses: finds the text in a picture of the screen (OCR).

Uses the recogniser built into Windows, so it runs on this PC, needs no key and no
download. It reads the languages that have text recognition installed in Windows
(Settings > Time & language > Language & region).
"""

from dataclasses import dataclass


@dataclass
class Line:
    text: str
    x: float  # centre, in pixels of the picture
    y: float


def read(image):
    """The lines of text in a Pillow image, in reading order. Call it off the UI thread."""
    from PIL import Image
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("Windows has no text recognition installed for your language")
    # Screen text is small; the recogniser does clearly better with it enlarged.
    limit = OcrEngine.max_image_dimension
    scale = min(2.0, limit / image.width, limit / image.height)
    size = (max(40, int(image.width * scale)), max(40, int(image.height * scale)))
    big = image.convert("RGB").resize(size, Image.LANCZOS)
    writer = DataWriter()
    writer.write_bytes(big.convert("RGBA").tobytes("raw", "BGRA"))
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, *size)
    lines = []
    for line in engine.recognize_async(bitmap).get().lines:
        boxes = [w.bounding_rect for w in line.words]
        left, right = min(b.x for b in boxes), max(b.x + b.width for b in boxes)
        top, bottom = min(b.y for b in boxes), max(b.y + b.height for b in boxes)
        lines.append(Line(line.text, (left + right) / 2 * image.width / size[0],
                          (top + bottom) / 2 * image.height / size[1]))
    return lines
