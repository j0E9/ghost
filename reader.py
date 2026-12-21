"""
reader.py - Ghost's reading glasses: finds the text in a picture of the screen (OCR).

It runs on this computer and needs no key: the recogniser built into Windows or macOS,
or the tesseract program on Linux.
"""

from dataclasses import dataclass

import system


@dataclass
class Line:
    text: str
    x: float  # centre, in pixels of the picture
    y: float


def read(image):
    """The lines of text in a Pillow image, in reading order. Call it off the UI thread."""
    return [Line(*line) for line in system.read_text(image)]
