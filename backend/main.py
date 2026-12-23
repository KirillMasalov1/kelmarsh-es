"""Сборка веб-приложения и управление временем жизни очереди."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from functools import partial
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from knowledge.loader import load_bundle
from .api import problem_response, router
from .calculations import validate_operations
from .catalog import Catalog
from .domain import Problem, Scope, Series
from .postgres_facts import read_series, read_snapshot, worker_database
from .tasks import AnalysisQueue, CatalogCache, load_catalog

FRONTEND = Path(__file__).resolve().parents[1] / 'frontend'


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Проверить БЗ до приёма запросов и закрыть пул при остановке."""
    app.state.bundle = load_bundle()
    validate_operations(app.state.bundle)
    queue = app.state.queue
    consumer = asyncio.create_task(queue.consume())
    try:
        yield
    finally:
        consumer.cancel()
        with suppress(asyncio.CancelledError):
            await consumer


async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    """Скрыть детали внутреннего представления ошибок валидации."""
    return problem_response(Problem('invalid', 'Проверьте формат запроса'))


def read_catalog(app: FastAPI) -> Catalog:
    """Собрать каталог процесса HTTP и сразу закрыть соединения с БД."""
    database = worker_database()
    try:
        return load_catalog(app.state.bundle, database)
    finally:
        database.dispose()


def read_measurements(scope: Scope, keys: tuple[str, ...]) -> tuple[Series, ...]:
    """Прочитать ряды для графиков в отдельном снимке и закрыть соединения."""
    database = worker_database()
    try:
        with read_snapshot(database) as connection:
            return read_series(connection, scope, keys)
    finally:
        database.dispose()


def create_app(
    queue: AnalysisQueue | None = None, catalog: CatalogCache | None = None,
    series: Callable[[Scope, tuple[str, ...]], tuple[Series, ...]] = read_measurements,
) -> FastAPI:
    """Собрать приложение с изолированной очередью и каталогом для сервера или теста."""
    app = FastAPI(title='Kelmarsh ES', lifespan=lifespan)
    app.state.queue = queue or AnalysisQueue()
    app.state.catalog = catalog or CatalogCache(partial(read_catalog, app))
    app.state.series = series
    app.add_exception_handler(RequestValidationError, invalid_request)
    app.include_router(router)
    # Монтируется после маршрутов: /v1 и /docs имеют приоритет перед файлами.
    app.mount('/', StaticFiles(directory=FRONTEND, html=True))
    return app
