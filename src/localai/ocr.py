"""Offline English text recognition using MuPDF's embedded Tesseract engine."""

import sys
import sysconfig
from pathlib import Path

IMAGE_TYPES = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}


def read_image(source, suffix: str, max_side: int):
    from PIL import Image, ImageOps

    try:
        with Image.open(source, formats=[IMAGE_TYPES[suffix]]) as image:
            if image.width * image.height > 50_000_000:
                raise ValueError("Image exceeds the 50 megapixel limit.")
            image.thumbnail((max_side, max_side))
            oriented = ImageOps.exif_transpose(image)
            if oriented.has_transparency_data:
                rgba = oriented.convert("RGBA")
                background = Image.new("RGB", rgba.size, "white")
                background.paste(rgba, mask=rgba.getchannel("A"))
                return background
            return oriented.convert("RGB")
    except (Image.DecompressionBombError, OSError) as error:
        raise ValueError(f"Could not decode {IMAGE_TYPES[suffix]} image.") from error


def recognize(pixmap) -> str:
    import pymupdf

    base = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(sysconfig.get_path("data"))
    data = base / "share" / "tessdata"
    if not (data / "eng.traineddata").is_file():
        raise ValueError("Missing English OCR data. Reinstall tessdata.eng and retry extraction.")
    pdf = pixmap.pdfocr_tobytes(language="eng", tessdata=str(data))
    with pymupdf.open(stream=pdf, filetype="pdf") as result:
        return result[0].get_text(sort=True).strip()


def image_text(path: Path) -> str:
    import pymupdf

    image = read_image(path, path.suffix.lower(), 4096)
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, image.width, image.height, image.tobytes(), False)
    pixmap.set_dpi(300, 300)
    return recognize(pixmap)


def page_text(page) -> str:
    import pymupdf

    # Limit the raster even when a PDF declares unusually large page dimensions.
    scale = min(300 / 72, 4096 / max(page.rect.width, page.rect.height, 1))
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
    pixmap.set_dpi(300, 300)
    return recognize(pixmap)
