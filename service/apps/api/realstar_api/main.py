"""FastAPI 앱 (README 5.7).

  POST /api/resolve              multipart: url | query | image 중 하나 → 5.1 출력
  POST /api/analyses             {"product_id", "force_refresh", "redetect"} → {"analysis_id", "status", "queue_position"}
  GET  /api/analyses/{id}        상태·진행률·결과
  GET  /api/analyses/{id}/events SSE 진행 이벤트
  GET  /api/products             수집한 상품 목록 (수집기 output/ + DB)
  GET  /api/products/{id}/reviews  수집한 리뷰 (별점 필터·페이지)
  POST /api/detect               {"reviews": [{"text"}]} → 사용자가 입력한 리뷰 글을 바로 판별 (저장하지 않음)
  GET  /api/health               detector, 수집기, 차단 쿨다운 상태
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from realstar import __version__
from realstar.config import Settings, get_settings
from realstar.db.session import init_db
from realstar.detection import preprocess
from realstar.detection.backends import light_info
from realstar.errors import InvalidInputError, RealstarError
from realstar.pipeline.service import Dispatcher, RealstarService, make_dispatcher
from realstar.state.store import Cooldown, get_state_store

log = logging.getLogger(__name__)

STATUS_FOR_CODE = {
    "invalid_input": 422,
    "forbidden_area": 422,
    "scraper_busy": 503,
    "vision_unavailable": 503,
    "detector_unavailable": 503,
    "blocked": 503,
    "crawler_unavailable": 503,
    "crawler_failed": 502,
    "page_budget_exceeded": 429,
}


class ReviewText(BaseModel):
    text: str = Field(min_length=1, max_length=3000)
    title: str | None = Field(default=None, max_length=200)
    star: int | None = Field(default=None, ge=1, le=5)


class DetectRequest(BaseModel):
    reviews: list[ReviewText] = Field(min_length=1, max_length=20)


class CreateAnalysis(BaseModel):
    product_id: str = Field(min_length=1, max_length=20)
    force_refresh: bool = False
    # True면 리뷰를 다시 모으지 않고 저장된 리뷰를 현재 모델로 다시 판별한다
    redetect: bool = False
    source: dict[str, Any] | None = None


def _crawler_health(settings: Settings) -> dict[str, Any]:
    if settings.review_provider != "crawler":
        return {"enabled": False}
    from realstar.collectors.crawler_provider import check_crawler

    return {"enabled": True, **check_crawler(settings), "headless": settings.crawler_headless,
            "output_dir": str(settings.crawler_output_dir)}


def _env_file_report(path: Path | None = None) -> list[str]:
    """어떤 .env를 읽었는지, 같은 설정이 두 번 있거나 터미널 환경 변수가 .env를 덮어쓰는지 알려 준다.
    (pydantic-settings: 터미널 환경 변수 > .env, .env 안에서 같은 이름이면 아래쪽 줄이 적용)"""
    import os
    from collections import Counter

    env = (path or Path(".env")).resolve()
    if not env.exists():
        return [f"  설정 파일     : {env}  (없음! → 기본값으로 실행. service 폴더에서 서버를 켰는지 확인하세요)"]
    out = [f"  설정 파일     : {env}"]
    keys: list[tuple[str, str]] = []
    for raw in env.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        keys.append((k.strip().upper(), v.split(" #")[0].strip().strip('"').strip("'")))
    dup = [k for k, n in Counter(k for k, _ in keys).items() if n > 1]
    if dup:
        last = {k: v for k, v in keys}
        out.append("  ⚠ .env에 같은 설정이 여러 번 있어요(아래쪽 줄이 적용): " + ", ".join(f"{k}={last[k]}" for k in dup))
    shell = [k for k in dict(keys) if k in os.environ and os.environ[k] != dict(keys)[k]]
    if shell:
        out.append("  ⚠ 터미널 환경 변수가 .env보다 우선해요: " + ", ".join(f"{k}={os.environ[k]}" for k in shell)
                   + "  → 의도한 게 아니면 unset " + " ".join(shell))
    return out


def _reachable(url: str, default_port: int, timeout: float = 1.0) -> bool:
    import socket
    from urllib.parse import urlparse

    u = urlparse(url)
    try:
        with socket.create_connection((u.hostname or "localhost", u.port or default_port), timeout=timeout):
            return True
    except OSError:
        return False


def _infra_report(settings: Settings) -> list[str]:
    """배포용 설정(PostgreSQL·Redis·Celery)이 내 PC에서 켜졌을 때 바로 알려 준다."""
    import importlib.util

    out: list[str] = []
    local_tip = "내 PC에서 실행하는 거라면 service/.env.local.example 을 .env 로 복사해 쓰세요."
    db = settings.database_url
    if db.startswith("postgresql"):
        if importlib.util.find_spec("psycopg") is None:
            out.append(f"  ⚠ DATABASE_URL이 PostgreSQL인데 psycopg가 없어요 → {local_tip} (DATABASE_URL 줄을 지우면 SQLite 사용)")
        elif not _reachable(db, 5432):
            out.append(f"  ⚠ PostgreSQL({db.split('@')[-1]})에 연결할 수 없어요 → {local_tip}")
    if settings.redis_url and not _reachable(settings.redis_url, 6379):
        out.append(f"  ⚠ Redis({settings.redis_url})에 연결할 수 없어요 → REDIS_URL= 로 비우고 TASK_BACKEND=inline. {local_tip}")
    if settings.task_backend == "celery":
        out.append("  ⚠ TASK_BACKEND=celery: 별도 worker가 떠 있어야 분석이 진행돼요. 내 PC 실행이면 TASK_BACKEND=inline")
    return out


def _startup_banner(settings: Settings) -> None:
    """uvicorn 터미널에 실행 모드를 크게 보여 준다(잘못된 .env를 바로 알아차리도록)."""
    lines = ["", "=" * 72, f"  리얼별점 API  ·  REVIEW_PROVIDER={settings.review_provider}  ·  DETECTOR_MODE={settings.detector_mode}  ·  OCR_ENGINE={settings.ocr_engine}"]
    lines += _env_file_report()
    lines += _infra_report(settings)
    if settings.review_provider == "crawler":
        c = _crawler_health(settings)
        lines.append(f"  수집기 파일   : {c['script']}  ({'있음' if c['script_found'] else '없음!'})")
        lines.append(f"  수집기 파이썬 : {c['python']}")
        fix = '없음! → 이 파이썬에 pip install "scrapling[fetchers]" 또는 .env의 CRAWLER_PYTHON 지정'
        lines.append("  scrapling     : " + ("설치됨" if c["scrapling_installed"] else fix))
        if c.get("browser_installed") is not None:
            lines.append("  수집용 브라우저: " + ("설치됨" if c["browser_installed"] else "없음!"))
        lines.append(f"  수집 결과 폴더: {settings.crawler_output_dir}")
        if c.get("problem"):
            lines.append(f"  ⚠ {c['problem']}")
    else:
        lines.append("  ⚠ 예시 데이터(fixture) 모드: 쿠팡 수집기를 실행하지 않아요.")
        lines.append("    실제 수집을 하려면 service/.env 에 REVIEW_PROVIDER=crawler 로 두고 다시 시작하세요.")
    lines.append(f"  홈페이지: service/apps/web 에서 `npm run dev` → {(settings.cors_origin_list or ['http://localhost:3000'])[0]}")
    lines.append("=" * 72)
    print("\n".join(lines), flush=True)


def create_app(settings: Settings | None = None, dispatcher: Dispatcher | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if settings.database_url.startswith("sqlite"):
            init_db(settings.database_url)  # 운영(PostgreSQL)은 alembic upgrade head
        try:
            await asyncio.to_thread(_startup_banner, settings)
        except Exception:  # 안내 출력 실패로 서버가 멈추면 안 된다
            log.exception("startup banner failed")
        if settings.ocr_engine != "none" and settings.ocr_warmup:
            # OCR 모델을 미리 올려 둔다(처음 쓸 때 모델 다운로드·로딩으로 수십 초 걸리는 것을 첫 이미지 요청에서 피함)
            import threading

            from realstar.vision.ocr import get_ocr_engine

            def _warm() -> None:
                eng = get_ocr_engine(settings.ocr_engine, settings)
                msg = f"[OCR] {settings.ocr_engine} 준비 완료 ({getattr(eng, 'models', '')})" if eng.available else f"[OCR] 사용 불가: {getattr(eng, 'reason', '')}"
                print(msg, flush=True)

            threading.Thread(target=_warm, name="ocr-warmup", daemon=True).start()
        yield

    app = FastAPI(title="리얼별점 API", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origin_list, allow_methods=["GET", "POST"], allow_headers=["*"],
    )
    disp = dispatcher or make_dispatcher(settings)
    svc = RealstarService(settings, disp)
    app.state.service = svc
    app.state.settings = settings

    @app.exception_handler(RealstarError)
    async def _realstar_error(request: Request, exc: RealstarError) -> JSONResponse:
        # 거절·실패 이유를 서버 터미널에도 남긴다(브라우저 콘솔에는 상태 코드만 보인다)
        print(f"[요청 오류] {request.method} {request.url.path} → {exc.code}: {exc.user_message} ({exc.detail})", flush=True)
        return JSONResponse(
            status_code=STATUS_FOR_CODE.get(exc.code, 500),
            content={"error": {"code": exc.code, "message": exc.user_message}},
        )

    from fastapi.exceptions import RequestValidationError

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"error": {"code": "invalid_input", "message": "입력을 확인해 주세요.", "detail": [{"loc": list(e.get("loc", [])), "msg": str(e.get("msg"))} for e in exc.errors()[:3]]}})

    @app.post("/api/resolve")
    async def resolve(
        url: str | None = Form(default=None),
        query: str | None = Form(default=None),
        image: UploadFile | None = File(default=None),
        # 후보 화면에서 더 자세히 다시 검색할 때: 결과가 하나로 좁혀져도 바로 분석하지 않고 후보로 보여준다
        select: bool = Form(default=False),
    ) -> dict[str, Any]:
        given = [x for x in (url, query, image) if x not in (None, "")]
        if len(given) != 1:
            raise InvalidInputError("exactly one of url/query/image", "링크, 상품명, 이미지 중 하나만 입력해 주세요.")
        if url:
            res = await asyncio.to_thread(svc.resolve_link, url)
        elif query:
            res = await asyncio.to_thread(svc.search, query, force_selection=select)
        else:
            assert image is not None
            data = await image.read(settings.image_max_bytes + 1)  # 메모리에서만 처리, 저장하지 않음
            res = await asyncio.to_thread(svc.resolve_image, data)
            del data
        return res.model_dump()

    @app.post("/api/analyses", status_code=202)
    async def create_analysis(body: CreateAnalysis) -> dict[str, Any]:
        return await asyncio.to_thread(svc.start_analysis, body.product_id, force_refresh=body.force_refresh, redetect=body.redetect, input_=body.source)

    @app.get("/api/analyses/{analysis_id}")
    async def get_analysis(analysis_id: str) -> dict[str, Any]:
        view = await asyncio.to_thread(svc.get_analysis, analysis_id)
        if view is None:
            return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": "분석 결과를 찾지 못했어요. 주소를 확인하거나 다시 분석해 주세요."}})  # type: ignore[return-value]
        return view

    @app.post("/api/detect")
    async def detect(body: DetectRequest) -> dict[str, Any]:
        reviews = [r.model_dump() for r in body.reviews]
        if any(not r["text"].strip() for r in reviews):
            raise InvalidInputError("empty review text", "판별할 리뷰 내용을 입력해 주세요.")
        return await asyncio.to_thread(svc.check_reviews, reviews)

    @app.get("/api/products")
    async def list_products() -> dict[str, Any]:
        return {"items": await asyncio.to_thread(svc.list_products)}

    @app.get("/api/products/{product_id}/reviews")
    async def list_reviews(
        product_id: str,
        star: int | None = Query(default=None, ge=1, le=5),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=10, ge=1, le=50),
        model_version: str | None = Query(default=None, max_length=64),
    ) -> dict[str, Any]:
        if not product_id.isdigit():
            raise InvalidInputError("bad product_id", "상품 번호가 올바르지 않아요.")
        return await asyncio.to_thread(svc.list_reviews, product_id, star=star, offset=offset, limit=limit, model_version=model_version)

    @app.get("/api/analyses/{analysis_id}/events")
    async def analysis_events(analysis_id: str, request: Request) -> StreamingResponse:
        async def gen() -> AsyncIterator[str]:
            last = None
            idle = 0
            for _ in range(3600):
                if await request.is_disconnected():
                    return
                view = await asyncio.to_thread(svc.get_analysis, analysis_id)
                if view is None:
                    yield "event: error\ndata: {\"code\": \"not_found\"}\n\n"
                    return
                payload = json.dumps({k: view[k] for k in ("analysis_id", "status", "progress", "error")}, ensure_ascii=False)
                if payload != last:
                    yield f"event: progress\ndata: {payload}\n\n"
                    last = payload
                    idle = 0
                else:
                    idle += 1
                    if idle >= 15:  # 프록시 유휴 연결 종료 방지(Heroku: 55초 동안 데이터가 없으면 끊김)
                        yield ": keep-alive\n\n"
                        idle = 0
                if view["status"] in ("done", "failed", "blocked"):
                    yield f"event: end\ndata: {json.dumps({'status': view['status']})}\n\n"
                    return
                await asyncio.sleep(1.0)

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, Any]:
        # 이 서버는 API다. 홈페이지는 Next.js(service/apps/web, `npm run dev`)가 따로 띄운다.
        web = settings.cors_origin_list[0] if settings.cors_origin_list else "http://localhost:3000"
        return {
            "service": "리얼별점 API",
            "message": f"여기는 API 서버예요. 홈페이지는 service/apps/web 에서 `npm run dev`를 실행한 뒤 {web} 으로 접속하세요.",
            "homepage": web,
            "health": "/api/health",
            "docs": "/docs",
        }

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        def _collect() -> dict[str, Any]:
            try:
                cd = Cooldown(get_state_store(settings), settings.block_cooldown_min).status()
                cooldown: dict[str, Any] = {"active": cd is not None, **(cd or {})}
            except Exception as e:  # Redis가 꺼져 있어도 상태 화면은 원인과 함께 응답한다
                cooldown = {"active": False, "error": f"상태 저장소에 연결할 수 없어요: {type(e).__name__}"}
            det = light_info(
                settings.detector_mode, detector_url=settings.detector_url, artifact_path=settings.model_artifact_path,
                min_chars=settings.min_chars, thresholds=settings.detect_thresholds, max_length=settings.detect_max_length,
            )
            from realstar.vision.ocr import ocr_status

            ocr = ocr_status(settings.ocr_engine)
            return {
                "status": "ok",
                "version": __version__,
                "detector": det.model_dump(),
                "preprocess": {"realstar_model": preprocess.model_preprocess_available()},
                "review_provider": settings.review_provider,
                "crawler": _crawler_health(settings),
                "cooldown": cooldown,
                "ocr": {**ocr, "vlm_enabled": settings.vlm_enabled},
                "task_backend": settings.task_backend,
            }

        return await asyncio.to_thread(_collect)

    return app

