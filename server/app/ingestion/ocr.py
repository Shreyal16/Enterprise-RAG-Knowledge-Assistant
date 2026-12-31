from __future__ import annotations

import abc
import logging
import subprocess
from pathlib import Path

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class OCRAdapter(abc.ABC):
    """Pluggable local OCR engine interface (RapidOCR default, Tesseract swappable)."""

    name: str

    @abc.abstractmethod
    def extract_text_from_image(self, image_path: Path) -> str:
        raise NotImplementedError


class RapidOCRAdapter(OCRAdapter):
    name = "rapidocr"

    def __init__(self) -> None:
        self._engine = None

    def _get_engine(self):
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()
        return self._engine

    def extract_text_from_image(self, image_path: Path) -> str:
        engine = self._get_engine()
        result, _elapse = engine(str(image_path))
        if not result:
            return ""
        lines = [item[1].strip() for item in result if len(item) >= 2 and item[1].strip()]
        return "\n".join(lines)


class TesseractAdapter(OCRAdapter):
    name = "tesseract"

    def __init__(self, binary_path: str = "tesseract") -> None:
        self.binary_path = binary_path

    def extract_text_from_image(self, image_path: Path) -> str:
        proc = subprocess.run(
            [self.binary_path, str(image_path), "stdout", "--oem", "3", "--psm", "3"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Tesseract OCR failed (exit={proc.returncode}): {proc.stderr.strip()}")
        return proc.stdout.strip()


def get_ocr_adapter(settings: Settings | None = None) -> OCRAdapter:
    cfg = settings or get_settings()
    engine = cfg.ocr_engine.lower().strip()
    if engine == "tesseract":
        return TesseractAdapter()
    if engine != "rapidocr":
        logger.warning("Unknown OCR_ENGINE=%r; defaulting to rapidocr", engine)
    return RapidOCRAdapter()
