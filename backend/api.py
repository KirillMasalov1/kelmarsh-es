"""HTTP v1. Проверка входа, списки выбора и доступ к временным задачам."""

import logging
from dataclasses import asdict
from datetime import datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Query, Request as HttpRequest
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .catalog import Catalog
from .postgres_facts import read_journal
from .domain import (
    Asset, ContractError, FleetPower, Mode, Option, Period, Problem, Request, Scope, Series, StorageError,
    JournalPage, TaskStatus,
)

router = APIRouter(prefix='/v1')


def problem_response(problem: Problem) -> JSONResponse:
    """Вернуть единый формат ошибок, возникших до запуска экспертизы.

    Args:
        problem: Ошибка с кодом и пояснением для клиента.

    Returns:
        JSON с описанием ошибки и соответствующим статусом HTTP.
    """
    codes = {'invalid': 422, 'duplicate': 409, 'not_found': 404, 'unavailable': 503}
    return JSONResponse(asdict(problem), status_code=codes[problem.code])


def valid_period(period: Period) -> bool:
    """Проверить границы UTC на десятиминутной сетке и положительную длительность.

    Args:
        period: Полуоткрытое окно [start, end) в UTC.

    Returns:
        True для непустого периода на десятиминутной сетке UTC.
    """
    # Сравнение дат идёт после проверки пояса: смесь naive и aware вызвала бы TypeError.
    return all(
        bound.utcoffset() == timedelta(0) and bound.minute % 10 == 0
        and bound.second == 0 and bound.microsecond == 0
        for bound in (period.start, period.end)
    ) and period.start < period.end


async def request_catalog(http: HttpRequest) -> Catalog | JSONResponse:
    """Получить каталог процесса или ответ unavailable без внутренних подробностей.

    Args:
        http: HTTP-запрос с доступом к ресурсам приложения.

    Returns:
        Каталог или ответ об ошибке чтения.
    """
    try:
        return await http.app.state.catalog.get()
    except (StorageError, ContractError):
        logging.exception('Каталог объектов недоступен')
        return problem_response(Problem('unavailable', 'Каталог объектов недоступен'))


@router.get('/objects', response_model=tuple[Asset, ...], responses={503: {'model': Problem}})
async def objects(http: HttpRequest) -> tuple[Asset, ...] | JSONResponse:
    """Перечислить парк, устройства и узлы, доступные для выбора.

    Args:
        http: HTTP-запрос с доступом к ресурсам приложения.

    Returns:
        Список объектов для выбора или ответ об ошибке.
    """
    catalog = await request_catalog(http)
    return catalog if isinstance(catalog, JSONResponse) else catalog.objects()


@router.get('/goals', response_model=tuple[Option, ...], responses={
    code: {'model': Problem} for code in (404, 422, 503)
})
async def goals(
    object_id: str, start: datetime, end: datetime, http: HttpRequest,
) -> tuple[Option, ...] | JSONResponse:
    """Перечислить цели целевого режима, применимые к объекту выбранного периода.

    Args:
        object_id: Идентификатор объекта в каталоге.
        start: Начало периода UTC включительно.
        end: Конец периода UTC исключительно.
        http: HTTP-запрос с доступом к ресурсам приложения.

    Returns:
        Доступные вопросы или ответ об ошибке.
    """
    period = Period(start, end)
    if not object_id.strip() or not valid_period(period):
        return problem_response(Problem('invalid', 'Проверьте объект и период UTC'))
    catalog = await request_catalog(http)
    if isinstance(catalog, JSONResponse):
        return catalog
    try:
        return catalog.goals(Scope(object_id, period))
    except ContractError:
        return problem_response(Problem('not_found', 'Объект отсутствует в каталоге'))


@router.get('/journal', response_model=JournalPage, responses={
    code: {'model': Problem} for code in (404, 422, 503)
})
async def journal(
    object_id: str, start: datetime, end: datetime, http: HttpRequest,
    search: str = Query('', max_length=120), page: int = Query(0, ge=0, le=1_000_000),
) -> JournalPage | JSONResponse:
    """Выдать страницу журнала выбранной турбины или всех турбин парка.

    Args:
        object_id: Идентификатор объекта в каталоге.
        start: Начало периода UTC включительно.
        end: Конец периода UTC исключительно.
        http: HTTP-запрос с доступом к ресурсам приложения.
        search: Строка поиска по журналу.
        page: Номер страницы, начиная с нуля.

    Returns:
        Страница событий и признак продолжения либо ответ об ошибке.
    """
    period = Period(start, end)
    if not valid_period(period):
        return problem_response(Problem('invalid', 'Проверьте период UTC'))
    catalog = await request_catalog(http)
    if isinstance(catalog, JSONResponse):
        return catalog
    try:
        options = catalog.goals(Scope(object_id, period))
    except ContractError:
        return problem_response(Problem('not_found', 'Объект отсутствует в каталоге'))
    if not any(option.tool == 'journal' for option in options):
        return problem_response(Problem('invalid', 'У объекта нет журнала'))
    devices = (object_id,)
    if 'Farm' in catalog.classes(object_id):
        devices = tuple(asset.id for asset in catalog.objects() if asset.passport)
    try:
        return await run_in_threadpool(
            read_journal, http.app.state.database, devices, period, search.strip(), page,
        )
    except StorageError:
        return problem_response(Problem('unavailable', 'Журнал недоступен'))


@router.get('/channels', response_model=tuple[Option, ...], responses={
    code: {'model': Problem} for code in (404, 503)
})
async def channels(object_id: str, http: HttpRequest) -> tuple[Option, ...] | JSONResponse:
    """Перечислить каналы измерений объекта. У парка список пуст.

    Args:
        object_id: Идентификатор объекта в каталоге.
        http: HTTP-запрос с доступом к ресурсам приложения.

    Returns:
        Доступные каналы или ответ об ошибке.
    """
    catalog = await request_catalog(http)
    if isinstance(catalog, JSONResponse):
        return catalog
    try:
        return catalog.measured(object_id)[1]
    except ContractError:
        return problem_response(Problem('not_found', 'Объект отсутствует в каталоге'))


@router.get('/fleet-power', response_model=tuple[FleetPower, ...], responses={
    422: {'model': Problem}, 503: {'model': Problem},
})
async def fleet_power(
    http: HttpRequest, start: datetime, end: datetime,
) -> tuple[FleetPower, ...] | JSONResponse:
    """Получить среднюю мощность и покрытие каждой машины за общий период UTC.

    Args:
        http: HTTP-запрос с доступом к ресурсам приложения.
        start: Начало периода UTC включительно.
        end: Конец периода UTC исключительно.

    Returns:
        Средняя мощность в кВт и покрытие по каждой машине либо ответ об ошибке.
    """
    period = Period(start, end)
    if not valid_period(period):
        return problem_response(Problem('invalid', 'Проверьте период UTC'))
    try:
        return await run_in_threadpool(http.app.state.fleet_power, period)
    except StorageError:
        return problem_response(Problem('unavailable', 'База данных недоступна'))


@router.get('/series', response_model=tuple[Series, ...], responses={
    code: {'model': Problem} for code in (404, 422, 503)
})
async def series(
    object_id: str, start: datetime, end: datetime, http: HttpRequest,
    channel: list[str] = Query(),
) -> tuple[Series, ...] | JSONResponse:
    """Отдать ряды до шести каналов объекта за период для графиков.

    Args:
        object_id: Идентификатор объекта в каталоге.
        start: Начало периода UTC включительно.
        end: Конец периода UTC исключительно.
        http: HTTP-запрос с доступом к ресурсам приложения.
        channel: Список ключей выбранных каналов.

    Returns:
        Ряды для графиков или ответ об ошибке.
    """
    period = Period(start, end)
    if not valid_period(period) or not 0 < len(channel) <= 6 or len(set(channel)) != len(channel):
        return problem_response(Problem('invalid', 'Проверьте период UTC и каналы'))
    catalog = await request_catalog(http)
    if isinstance(catalog, JSONResponse):
        return catalog
    try:
        device, available = catalog.measured(object_id)
    except ContractError:
        return problem_response(Problem('not_found', 'Объект отсутствует в каталоге'))
    if not set(channel) <= {option.id for option in available}:
        return problem_response(Problem('invalid', 'У объекта нет такого канала'))
    try:
        return await run_in_threadpool(http.app.state.series, Scope(device, period), tuple(channel))
    except StorageError:
        logging.exception('Ряды измерений недоступны')
        return problem_response(Problem('unavailable', 'База данных недоступна'))


@router.post('/analyses', status_code=202, response_model=TaskStatus, responses={
    code: {'model': Problem} for code in (409, 422, 503)
})
async def submit(request: Request, http: HttpRequest) -> TaskStatus | JSONResponse:
    """Проверить UUID, режим и границы десятиминутных окон до постановки.

    Args:
        request: Параметры запуска экспертизы.
        http: HTTP-запрос с доступом к ресурсам приложения.

    Returns:
        Статус принятой задачи или ответ об ошибке.
    """
    try:
        if str(UUID(request.run_id)) != request.run_id:
            raise ValueError
    except ValueError:
        return problem_response(Problem('invalid', 'Ожидается канонический UUID'))
    if not valid_period(request.scope.period):
        return problem_response(Problem('invalid', 'Некорректный период UTC'))
    if (not request.scope.object_id.strip() or
            bool(request.goals) != (request.mode == Mode.TARGETED) or
            len(set(request.goals)) != len(request.goals) or
            any(not goal.strip() for goal in request.goals)):
        return problem_response(Problem('invalid', 'Проверьте объект, режим и цели'))
    result = http.app.state.queue.submit(request)
    return problem_response(result) if isinstance(result, Problem) else result


@router.get('/analyses/{run_id}', response_model=TaskStatus, responses={
    404: {'model': Problem}, 422: {'model': Problem},
})
async def retrieve(run_id: UUID, http: HttpRequest) -> TaskStatus | JSONResponse:
    """Получить текущее состояние без повторной постановки задачи.

    Args:
        run_id: Уникальный идентификатор запуска.
        http: HTTP-запрос с доступом к ресурсам приложения.

    Returns:
        Текущий статус с результатом при завершении либо ответ об ошибке.
    """
    status = http.app.state.queue.statuses.get(str(run_id))
    return status or problem_response(Problem('not_found', 'Задача отсутствует или истекла'))
