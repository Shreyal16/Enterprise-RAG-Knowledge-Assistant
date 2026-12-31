from __future__ import annotations

import abc
import logging
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


@dataclass
class OCRRegion:
    """Single recognized OCR text line/box in top-left image pixel coordinates."""

    text: str
    confidence: float
    polygon: list[list[float]]  # 4 points: [[x0,y0], [x1,y1], [x2,y2], [x3,y3]]
    bbox: list[float]  # [x_min, y_min, x_max, y_max]

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "confidence": round(float(self.confidence), 4),
            "polygon": [[round(float(x), 2), round(float(y), 2)] for x, y in self.polygon],
            "bbox": [round(float(v), 2) for v in self.bbox],
        }


@dataclass
class OCRPageResult:
    """Full OCR output for one rendered PDF page image."""

    text: str
    engine: str
    image_width: int
    image_height: int
    regions: list[OCRRegion] = field(default_factory=list)
    coord_space: str = "image_pixels_top_left"

    def to_ocr_meta(
        self,
        *,
        page_number: int,
        render_scale: float,
        page_rotation: int,
    ) -> dict[str, Any]:
        return {
            "source_type": "ocr",
            "engine": self.engine,
            "page_number": page_number,
            "image_width": self.image_width,
            "image_height": self.image_height,
            "render_scale": round(float(render_scale), 3),
            "page_rotation": int(page_rotation) % 360,
            "coord_space": self.coord_space,
            "regions": [r.to_dict() for r in self.regions],
        }


def _read_image_size(image_path: Path) -> tuple[int, int]:
    from PIL import Image

    with Image.open(image_path) as img:
        return int(img.width), int(img.height)


class OCRAdapter(abc.ABC):
    """Pluggable local OCR engine interface (RapidOCR default, Tesseract swappable)."""

    name: str

    @abc.abstractmethod
    def extract_text_from_image(self, image_path: Path) -> str:
        raise NotImplementedError

    def extract_regions_from_image(self, image_path: Path) -> OCRPageResult:
        """Return text plus optional bounding-box regions (adapters without boxes return empty regions)."""
        text = self.extract_text_from_image(image_path)
        width, height = _read_image_size(image_path)
        return OCRPageResult(
            text=text,
            engine=self.name,
            image_width=width,
            image_height=height,
            regions=[],
        )


class RapidOCRAdapter(OCRAdapter):
    name = "rapidocr"

    def __init__(self) -> None:
        self._engine = None

    def _get_engine(self):
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()
        return self._engine

    def extract_regions_from_image(self, image_path: Path) -> OCRPageResult:
        engine = self._get_engine()
        width, height = _read_image_size(image_path)
        result, _elapse = engine(str(image_path))
        if not result:
            return OCRPageResult(
                text="",
                engine=self.name,
                image_width=width,
                image_height=height,
                regions=[],
            )

        regions: list[OCRRegion] = []
        lines: list[str] = []
        for item in result:
            if len(item) < 2:
                continue
            raw_box = item[0]
            txt = str(item[1] or "").strip()
            conf = float(item[2]) if len(item) >= 3 and item[2] is not None else 0.0
            if not txt:
                continue
            lines.append(txt)

            # Parse 4-point polygon [[x0,y0], ...]
            poly: list[list[float]] = []
            if isinstance(raw_box, (list, tuple)) and len(raw_box) >= 4:
                try:
                    poly = [[float(pt[0]), float(pt[1])] for pt in raw_box[:4]]
                except (TypeError, ValueError, IndexError):
                    poly = []

            if len(poly) == 4:
                xs = [p[0] for p in poly]
                ys = [p[1] for p in poly]
                bbox = [
                    max(0.0, min(xs)),
                    max(0.0, min(ys)),
                    min(float(width), max(xs)),
                    min(float(height), max(ys)),
                ]
                regions.append(
                    OCRRegion(
                        text=txt,
                        confidence=conf,
                        polygon=poly,
                        bbox=bbox,
                    )
                )

        return OCRPageResult(
            text="\n".join(lines),
            engine=self.name,
            image_width=width,
            image_height=height,
            regions=regions,
        )

    def extract_text_from_image(self, image_path: Path) -> str:
        return self.extract_regions_from_image(image_path).text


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
