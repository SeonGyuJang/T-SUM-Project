"""로컬 OCR 엔진 래퍼 (README 5.1 (c) 2). 외부 유료 API를 쓰지 않는다.

PaddleOCR(한국어) 1순위, EasyOCR 대안. 패키지가 없으면 NullOcrEngine(사용 불가)으로 동작하고
/api/health에 표시된다.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from dataclasses import dataclass
from typing import Any, Protocol

from PIL import Image

log = logging.getLogger(__name__)


@dataclass
class OcrLine:
    text: str
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1 (픽셀)
    confidence: float

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]

    @property
    def top(self) -> float:
        return self.bbox[1]


class OcrEngine(Protocol):
    name: str
    available: bool

    def read(self, image: Image.Image) -> list[OcrLine]: ...


class NullOcrEngine:
    name = "none"
    available = False

    def __init__(self, reason: str = "OCR 엔진이 설치되지 않았습니다") -> None:
        self.reason = reason

    def read(self, image: Image.Image) -> list[OcrLine]:
        from realstar.errors import VisionUnavailableError

        raise VisionUnavailableError(self.reason)


def _quad_to_bbox(quad: Any) -> tuple[float, float, float, float]:
    xs = [float(p[0]) for p in quad]
    ys = [float(p[1]) for p in quad]
    return (min(xs), min(ys), max(xs), max(ys))


class PaddleOcrEngine:
    """PaddleOCR 한국어 인식. 3.x(predict API)를 기본으로, 2.x(ocr API)도 받는다.

    3.x 기본 구성: 검출 PP-OCRv5_mobile_det + 인식 korean_PP-OCRv5_mobile_rec(한국어·영어·숫자).
    - 문서 방향·휘어짐 보정, 글줄 방향 분류는 끈다(쇼핑 화면 캡처에는 필요 없고 느려짐).
    - enable_mkldnn 기본 False: paddlepaddle 3.3에서 CPU 가속(oneDNN)을 켜면 인식 단계가
      "ConvertPirAttribute2RuntimeAttribute not support"로 실패하는 경우가 있어 끈다(조금 느려도 안전).
    - 모델은 처음 쓸 때 내려받아 ~/.paddlex/official_models 에 둔다.
    PaddleOCR 객체 하나를 여러 스레드가 같이 쓰지 않도록 잠금을 건다.
    """

    name = "paddleocr"
    available = True

    def __init__(self, det_model: str = "PP-OCRv5_mobile_det", rec_model: str = "korean_PP-OCRv5_mobile_rec",
                 device: str = "", enable_mkldnn: bool = False) -> None:
        import paddleocr  # type: ignore[import-not-found]
        from paddleocr import PaddleOCR

        self.version = str(getattr(paddleocr, "__version__", "0"))
        self._lock = threading.Lock()
        self._v3 = _major(self.version) >= 3
        if self._v3:
            kw: dict[str, Any] = {
                "text_detection_model_name": det_model, "text_recognition_model_name": rec_model,
                "use_doc_orientation_classify": False, "use_doc_unwarping": False, "use_textline_orientation": False,
                "enable_mkldnn": enable_mkldnn,
            }
            if device:
                kw["device"] = device
            self._ocr = PaddleOCR(**kw)
            self.models = f"{det_model} + {rec_model}"
        else:  # 2.x
            self._ocr = PaddleOCR(lang="korean", use_angle_cls=True, show_log=False)
            self.models = "korean (2.x)"

    def read(self, image: Image.Image) -> list[OcrLine]:
        import numpy as np

        from realstar.errors import VisionUnavailableError

        rgb = np.asarray(image.convert("RGB"))
        try:
            with self._lock:
                if self._v3:
                    out = self._ocr.predict(np.ascontiguousarray(rgb[:, :, ::-1]))  # PaddleX는 배열을 BGR로 받는다
                    return _lines_v3(out)
                return _lines_v2(self._ocr.ocr(rgb, cls=True))
        except VisionUnavailableError:
            raise
        except Exception as e:  # 엔진 내부 오류는 사용자에게 '이미지 인식 불가'로 안내
            log.exception("paddleocr failed")
            raise VisionUnavailableError(f"paddleocr error: {type(e).__name__}: {str(e)[:200]}") from e


def _major(version: str) -> int:
    try:
        return int(version.split(".")[0])
    except ValueError:
        return 0


def _field(res: Any, key: str) -> Any:
    """3.x 결과(OCRResult, dict 계열)에서 값 꺼내기. 예전 형식({'res': {...}})도 받는다."""
    try:
        if key in res:
            return res[key]
    except TypeError:
        pass
    inner = res.get("res") if hasattr(res, "get") else None
    return inner.get(key) if isinstance(inner, dict) else None


def _lines_v3(out: Any) -> list[OcrLine]:
    lines: list[OcrLine] = []
    for res in out or []:
        texts = list(_field(res, "rec_texts") or [])
        scores = list(_field(res, "rec_scores") if _field(res, "rec_scores") is not None else [])
        boxes = _field(res, "rec_boxes")
        polys = _field(res, "rec_polys")
        for i, text in enumerate(texts):
            if not text or not str(text).strip():
                continue
            if boxes is not None and len(boxes) > i:
                x0, y0, x1, y1 = (float(v) for v in boxes[i])
                bbox = (x0, y0, x1, y1)
            elif polys is not None and len(polys) > i:
                bbox = _quad_to_bbox(polys[i])
            else:
                continue
            conf = float(scores[i]) if i < len(scores) else 0.0
            lines.append(OcrLine(str(text).strip(), bbox, conf))
    return lines


def _lines_v2(result: Any) -> list[OcrLine]:
    lines: list[OcrLine] = []
    for page in result or []:
        for quad, (text, conf) in page or []:
            if text and text.strip():
                lines.append(OcrLine(text.strip(), _quad_to_bbox(quad), float(conf)))
    return lines


class EasyOcrEngine:
    name = "easyocr"
    available = True

    def __init__(self) -> None:
        import easyocr  # type: ignore[import-not-found]

        self._reader = easyocr.Reader(["ko", "en"], gpu=False)

    def read(self, image: Image.Image) -> list[OcrLine]:
        import numpy as np

        lines = []
        for quad, text, conf in self._reader.readtext(np.asarray(image.convert("RGB"))):
            if text and text.strip():
                lines.append(OcrLine(text.strip(), _quad_to_bbox(quad), float(conf)))
        return lines


_engine_cache: dict[str, OcrEngine] = {}
_cache_lock = threading.Lock()


def get_ocr_engine(name: str, settings: Any = None) -> OcrEngine:
    """엔진은 처음 쓸 때 한 번만 만든다(모델 로딩·다운로드). 만들지 못하면 사용 불가 엔진을 돌려준다."""
    with _cache_lock:
        if name in _engine_cache:
            return _engine_cache[name]
        engine: OcrEngine
        try:
            if name == "paddleocr":
                kw = {}
                if settings is not None:
                    kw = {"det_model": settings.ocr_det_model, "rec_model": settings.ocr_rec_model,
                          "device": settings.ocr_device, "enable_mkldnn": settings.ocr_enable_mkldnn}
                engine = PaddleOcrEngine(**kw)
            elif name == "easyocr":
                engine = EasyOcrEngine()
            else:
                engine = NullOcrEngine("OCR_ENGINE=none")
        except Exception as e:  # ImportError 포함: 기능 저하 모드
            log.warning("OCR engine %s unavailable: %s", name, e)
            hint = ""
            if name == "paddleocr" and (isinstance(e, ImportError) or "paddlepaddle" in str(e)):
                import platform
                import sys

                py = f"{sys.version_info.major}.{sys.version_info.minor}"
                hint = (f" → pip install paddleocr paddlepaddle (지금 Python {py}·{platform.machine()}."
                        " paddlepaddle은 Python 3.9~3.13, 맥은 Apple 칩(arm64)만 지원해요."
                        " 안 되면 OCR_ENGINE=easyocr)")
            engine = NullOcrEngine(f"{name} 사용 불가: {type(e).__name__}: {str(e)[:200]}{hint}")
        _engine_cache[name] = engine
        return engine


def ocr_status(name: str) -> dict[str, Any]:
    """상태 확인용(/api/health): 모델을 올리지 않고 설치 여부와 로딩 상태만 본다."""
    if name == "none":
        return {"engine": name, "installed": False, "loaded": False, "available": False}
    pkgs = {"paddleocr": ("paddleocr", "paddle"), "easyocr": ("easyocr",)}.get(name, (name,))
    installed = all(importlib.util.find_spec(p) is not None for p in pkgs)
    eng = _engine_cache.get(name)
    st: dict[str, Any] = {"engine": name, "installed": installed, "loaded": eng is not None and eng.available,
                          "available": installed and (eng is None or eng.available)}
    if eng is not None and not eng.available:
        st["error"] = getattr(eng, "reason", None)
    if eng is not None and hasattr(eng, "models"):
        st["models"] = eng.models
    if not installed:
        st["error"] = f"{'·'.join(pkgs)} 패키지가 설치되지 않았어요"
    return st
