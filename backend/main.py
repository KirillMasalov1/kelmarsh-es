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
from .domain import FleetPower, Period, Problem, Scope, Series
from .postgres_facts import read_fleet_power, read_series, read_snapshot, worker_database
from .tasks import AnalysisQueue, CatalogCache, load_catalog

FRONTEND = Path(__file__).resolve().parents[1] / 'frontend'


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Проверить БЗ до приёма запросов и закрыть пул при остановке.

    Args:
        app: Экземпляр приложения FastAPI.

    Yields:
        Управление серверу после запуска очереди и подготовки ресурсов.
    """
    app.state.bundle = load_bundle()
    validate_operations(app.state.bundle)
    app.state.database = worker_database()
    queue = app.state.queue
    consumer = asyncio.create_task(queue.consume())
    try:
        yield
    finally:
        consumer.cancel()
        with suppress(asyncio.CancelledError):
            await consumer
        app.state.database.dispose()


async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    """Скрыть детали внутреннего представления ошибок валидации.

    Args:
        request: HTTP-запрос с ошибкой валидации.
        error: Ошибка проверки входных данных.

    Returns:
        Ответ с описанием ошибки проверки параметров.
    """
    return problem_response(Problem('invalid', 'Проверьте формат запроса'))


def read_catalog(app: FastAPI) -> Catalog:
    """Собрать каталог из паспортов через пул HTTP-процесса.

    Args:
        app: Экземпляр приложения FastAPI.

    Returns:
        Каталог оборудования и знаний для приложения.
    """
    return load_catalog(app.state.bundle, app.state.database)


def read_measurements(app: FastAPI, scope: Scope, keys: tuple[str, ...]) -> tuple[Series, ...]:
    """Прочитать ряды графиков в отдельном снимке HTTP-процесса.

    Args:
        app: Экземпляр приложения FastAPI.
        scope: Объект и полуоткрытый период [start, end) в UTC.
        keys: Ключи каналов в порядке запроса.

    Returns:
        Ряды каналов с агрегатами и сведениями о покрытии.
    """
    with read_snapshot(app.state.database) as connection:
        return read_series(connection, scope, keys)


def fleet_power(app: FastAPI, period: Period) -> tuple[FleetPower, ...]:
    """Получить сводку парка в отдельной транзакции чтения.

    Args:
        app: Экземпляр приложения FastAPI.
        period: Полуоткрытое окно [start, end) в UTC.

    Returns:
        Средняя мощность в кВт и покрытие по каждой машине.
    """
    with read_snapshot(app.state.database) as connection:
        return read_fleet_power(connection, period)


def create_app(
    queue: AnalysisQueue | None = None, catalog: CatalogCache | None = None,
    series: Callable[[Scope, tuple[str, ...]], tuple[Series, ...]] | None = None,
) -> FastAPI:
    """Собрать приложение с изолированной очередью и каталогом для сервера или теста.

    Args:
        queue: Очередь анализа. При отсутствии создаётся новая.
        catalog: Кэш каталога. При отсутствии создаётся новый.
        series: Функция чтения рядов для графиков. По умолчанию используется PostgreSQL.

    Returns:
        Приложение с маршрутами и обработчиком ошибок.
    """
    app = FastAPI(title='Kelmarsh ES', lifespan=lifespan)
    app.state.queue = queue or AnalysisQueue()
    app.state.catalog = catalog or CatalogCache(partial(read_catalog, app))
    app.state.series = series or partial(read_measurements, app)
    app.state.fleet_power = partial(fleet_power, app)
    app.add_exception_handler(RequestValidationError, invalid_request)
    app.include_router(router)
    # Монтируется после маршрутов: /v1 и /docs имеют приоритет перед файлами.
    app.mount('/', StaticFiles(directory=FRONTEND, html=True))
    return app
