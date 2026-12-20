"""HTTP v1. Проверка входа и доступ к временным задачам."""

from dataclasses import asdict
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Request as HttpRequest
from fastapi.responses import JSONResponse

from .domain import Mode, Problem, Request, TaskStatus

router = APIRouter(prefix='/v1')


def problem_response(problem: Problem) -> JSONResponse:
    """Вернуть единый формат ошибок, возникших до запуска экспертизы."""
    codes = {'invalid': 422, 'duplicate': 409, 'not_found': 404, 'unavailable': 503}
    return JSONResponse(asdict(problem), status_code=codes[problem.code])


@router.post('/analyses', status_code=202, response_model=TaskStatus, responses={
    code: {'model': Problem} for code in (409, 422, 503)
})
async def submit(request: Request, http: HttpRequest) -> TaskStatus | JSONResponse:
    """Проверить UUID, режим и границы десятиминутных окон до постановки."""
    try:
        if str(UUID(request.run_id)) != request.run_id:
            raise ValueError
    except ValueError:
        return problem_response(Problem('invalid', 'Ожидается канонический UUID'))
    period = request.scope.period
    valid_bounds = all(
        bound.utcoffset() == timedelta(0) and bound.minute % 10 == 0
        and bound.second == 0 and bound.microsecond == 0
        for bound in (period.start, period.end)
    )
    if not valid_bounds or period.start >= period.end:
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
    """Получить текущее состояние без повторной постановки задачи."""
    status = http.app.state.queue.statuses.get(str(run_id))
    return status or problem_response(Problem('not_found', 'Задача отсутствует или истекла'))
