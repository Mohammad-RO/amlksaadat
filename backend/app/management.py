from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.bot.runner import configure_telegram_logging
from app.database import init_db
from app.routers import offices, superadmin
from app.services.superadmin import require_management_origin

configure_telegram_logging()

@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="مدیریت سامانه",
    lifespan=lifespan,
    dependencies=[Depends(require_management_origin)],
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.include_router(superadmin.router, prefix="/api")
app.include_router(offices.router, prefix="/api")


@app.exception_handler(RequestValidationError)
async def invalid_management_input(_request: Request, _error: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "فیلدهای فرم را بررسی و دوباره ارسال کنید."})


@app.middleware("http")
async def disable_management_caching(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response
