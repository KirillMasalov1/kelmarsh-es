"""Ограниченная очередь и каталог HTTP-процесса, отдельный процесс экспертизы."""

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from multiprocessing import get_context

from knowledge.definitions import Bundle
from knowledge.loader import load_bundle
from sqlalchemy.engine import Engine

from .catalog import Catalog, build_catalog
from .calculations import validate_operations
from .domain import ContractError, Problem, Report, Request, StorageError, TaskStatus
from .engine import run_analysis
from .postgres_facts import imported_years, read_assets, read_snapshot, worker_database


def load_catalog(bundle: Bundle, database: Engine) -> Catalog:
    """Прочитать паспорта в едином снимке и собрать каталог для процесса.

    Args:
        bundle: Проверенная поставка базы знаний.
        database: Подключение SQLAlchemy к базе проекта.

    Returns:
        Каталог с привязками к загруженному оборудованию.
    """
    with read_snapshot(database) as connection:
        assets = read_assets(connection)
        years = imported_years(connection)
    return build_catalog(bundle, assets, years)


@cache
def worker_resources() -> tuple[Catalog, Engine]:
    """Подготовить локальные ресурсы при первой задаче дочернего процесса."""
    bundle = load_bundle()
    validate_operations(bundle)
    database = worker_database()
    return load_catalog(bundle, database), database


class CatalogCache:
    """Каталог HTTP-процесса. Читается из БД при первом обращении, сбой не запоминается.

    Список объектов и целей не должен ждать рабочий процесс, поэтому процесс HTTP
    держит собственный каталог. Чтение выполняется в потоке под блокировкой,
    чтобы одновременные запросы не читали паспорта повторно. Каталог неизменен
    до перезапуска сервера, как и знания.
    """

    def __init__(self, load: Callable[[], Catalog]) -> None:
        """Подготовить ленивую загрузку каталога с блокировкой первого обращения.

        Args:
            load: Функция загрузки каталога при первом обращении.
        """
        self._load = load
        self._lock = asyncio.Lock()
        self._catalog: Catalog | None = None

    async def get(self) -> Catalog:
        """Вернуть каталог или пробросить StorageError и ContractError чтения.

        Returns:
            Загруженный каталог, общий для запросов приложения.

        Raises:
            StorageError: Не удалось прочитать данные для каталога.
            ContractError: Данные несовместимы с каталогом.
        """
        async with self._lock:
            if self._catalog is None:
                self._catalog = await asyncio.to_thread(self._load)
            return self._catalog


class CatalogBuildError(RuntimeError):
    """Каталог не собран из знаний и паспортов. Запрос пользователя здесь ни при чём."""


def process_request(
    request: Request, resources: Callable[[], tuple[Catalog, Engine]] = worker_resources,
) -> Report:
    """Передавать через границу процессов только запрос и компактный результат.

    ContractError при подготовке ресурсов не вина запроса, поэтому он заменяется
    на CatalogBuildError. Причина остаётся в цепочке исключений для журнала сервера.
    ContractError из самого анализа по-прежнему означает несовместимый запрос.

    Args:
        request: Запрос экспертизы с идентификатором запуска.
        resources: Функция получения каталога и подключения рабочего процесса.

    Returns:
        Отчёт с результатами экспертизы.

    Raises:
        CatalogBuildError: Не удалось собрать каталог для рабочего процесса.
        ContractError: Запрос несовместим с каталогом.
        StorageError: Не удалось прочитать данные из PostgreSQL.
    """
    try:
        catalog, database = resources()
    except ContractError as error:
        raise CatalogBuildError('Каталог знаний и паспортов не собран') from error
    return run_analysis(request, catalog, database)


class AnalysisQueue:
    """Очередь и временные статусы принадлежат одному циклу событий FastAPI."""

    def __init__(self, handler: Callable[[Request], Report] = process_request,
                 capacity: int = 32, ttl_seconds: float = 300) -> None:
        """Создать ограниченную очередь и задать срок хранения статусов в секундах.

        Args:
            handler: Функция выполнения одного запроса в рабочем процессе.
            capacity: Максимальное число задач вместе с сохранёнными результатами.
            ttl_seconds: Время хранения результата после завершения в секундах.
        """
        self.handler = handler
        self.capacity = capacity
        self.ttl_seconds = ttl_seconds
        self.pending: asyncio.Queue[Request] = asyncio.Queue()
        self.statuses: dict[str, TaskStatus] = {}

    def submit(self, request: Request) -> TaskStatus | Problem:
        """Зарезервировать UUID и место до удаления результата по таймеру.

        Args:
            request: Запрос экспертизы с идентификатором запуска.

        Returns:
            Статус принятой задачи или ответ об ошибке.
        """
        if request.run_id in self.statuses:
            return Problem('duplicate', 'UUID уже занят')
        if len(self.statuses) >= self.capacity:
            return Problem('unavailable', 'Лимит задач исчерпан')
        status = TaskStatus(request.run_id, 'pending')
        self.statuses[request.run_id] = status
        self.pending.put_nowait(request)
        return status

    async def consume(self) -> None:
        """Передавать по одной задаче процессу, отсчитывать TTL с завершения."""
        loop = asyncio.get_running_loop()
        with ProcessPoolExecutor(max_workers=1, mp_context=get_context('spawn')) as pool:
            while True:
                request = await self.pending.get()
                run_id = request.run_id
                self.statuses[run_id] = TaskStatus(run_id, 'running')
                try:
                    report = await loop.run_in_executor(pool, self.handler, request)
                except NotImplementedError:
                    error = Problem('not_implemented', 'Этап экспертизы ещё не реализован')
                except CatalogBuildError:
                    logging.exception('Каталог не собран для %s', run_id)
                    error = Problem('failed', 'Каталог объектов не собран')
                except ContractError:
                    error = Problem('invalid', 'Запрос несовместим с каталогом')
                except StorageError:
                    logging.exception('База данных недоступна для %s', run_id)
                    error = Problem('unavailable', 'База данных недоступна')
                except Exception:
                    logging.exception('Ошибка обработки %s', run_id)
                    error = Problem('failed', 'Ошибка экспертизы')
                else:
                    self.statuses[run_id] = TaskStatus(run_id, 'completed', report)
                    del report
                    error = None
                if error:
                    self.statuses[run_id] = TaskStatus(run_id, 'failed', error=error)
                loop.call_later(self.ttl_seconds, self.statuses.pop, run_id, None)
                self.pending.task_done()
