"""Сборка веб-приложения и управление временем жизни очереди."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from knowledge.loader import load_bundle
from .api import problem_response, router
from .calculations import validate_operations
from .domain import Problem
from .tasks import AnalysisQueue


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


def create_app(queue: AnalysisQueue | None = None) -> FastAPI:
    """Собрать приложение с изолированной очередью для сервера или теста."""
    app = FastAPI(title='Kelmarsh ES', lifespan=lifespan)
    app.state.queue = queue or AnalysisQueue()
    app.add_exception_handler(RequestValidationError, invalid_request)
    app.include_router(router)
    return app
