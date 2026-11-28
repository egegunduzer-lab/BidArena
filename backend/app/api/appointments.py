"""
Buluşma randevusu ve teslim uç noktaları (Senaryo 2, Issue #13).

Kural mantığı AppointmentService'tedir; bu katman girdiyi doğrular, servisi
çağırır ve iş kuralı hatalarını HTTP kodlarına çevirir. İşlemi yapan kullanıcı
şimdilik X-User-Id başlığıyla belirtilir (app/api/deps.py).
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import current_user_id
from app.core.database import get_db
from app.schemas import (
    AppointmentOut,
    AppointmentProposal,
    CodeVerifyRequest,
    ErrorResponse,
    IssuedCodeOut,
    OutcomeRequest,
)
from app.services.appointment_service import AppointmentService
from app.services.errors import (
    AppointmentNotFound,
    CodeExpired,
    CodeInvalid,
    DomainError,
    InvalidAppointmentState,
    InvalidMeetingTime,
    NotAppointmentParty,
)

router = APIRouter(tags=["Buluşma ve teslim"])

ERROR_STATUS = {
    AppointmentNotFound: status.HTTP_404_NOT_FOUND,
    NotAppointmentParty: status.HTTP_403_FORBIDDEN,
    InvalidAppointmentState: status.HTTP_409_CONFLICT,
    InvalidMeetingTime: status.HTTP_422_UNPROCESSABLE_CONTENT,
    CodeInvalid: status.HTTP_422_UNPROCESSABLE_CONTENT,
    CodeExpired: status.HTTP_409_CONFLICT,
}
ERROR_RESPONSES = {code: {"model": ErrorResponse} for code in (403, 404, 409, 422)}


def get_appointment_service(db: Session = Depends(get_db)) -> AppointmentService:
    return AppointmentService(db)


def to_http_error(err: DomainError) -> HTTPException:
    detail = {"code": err.code, "message": err.message}
    if isinstance(err, CodeInvalid):
        detail["attempts_left"] = err.attempts_left
    return HTTPException(status_code=ERROR_STATUS.get(type(err), 400), detail=detail)


async def call(fn, *args):
    try:
        result = await run_in_threadpool(fn, *args)
    except DomainError as err:
        raise to_http_error(err)
    return result.to_dict()


@router.get("/appointments/{appointment_id}", response_model=AppointmentOut, responses=ERROR_RESPONSES)
async def get_appointment(
    appointment_id: int,
    user_id: int = Depends(current_user_id),
    service: AppointmentService = Depends(get_appointment_service),
):
    """Randevunun durumu (yalnızca alıcı ve satıcı görebilir)."""
    return await call(service.get, appointment_id, user_id)


@router.put("/appointments/{appointment_id}/proposal", response_model=AppointmentOut, responses=ERROR_RESPONSES)
async def propose(
    appointment_id: int,
    body: AppointmentProposal,
    user_id: int = Depends(current_user_id),
    service: AppointmentService = Depends(get_appointment_service),
):
    """Buluşma yeri ve saatini önerir; karşı tarafın kabulü sıfırlanır."""
    return await call(service.propose, appointment_id, user_id, body.location, body.meeting_time)


@router.post("/appointments/{appointment_id}/accept", response_model=AppointmentOut, responses=ERROR_RESPONSES)
async def accept(
    appointment_id: int,
    user_id: int = Depends(current_user_id),
    service: AppointmentService = Depends(get_appointment_service),
):
    """Güncel öneriyi kabul eder; iki taraf da kabul edince CONFIRMED olur."""
    return await call(service.accept, appointment_id, user_id)


@router.post(
    "/appointments/{appointment_id}/code",
    response_model=IssuedCodeOut,
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
async def issue_code(
    appointment_id: int,
    user_id: int = Depends(current_user_id),
    service: AppointmentService = Depends(get_appointment_service),
):
    """Alıcı tek kullanımlık teslim kodunu alır (eski kod geçersiz olur)."""
    return await call(service.issue_code, appointment_id, user_id)


@router.post("/appointments/{appointment_id}/code/verify", response_model=AppointmentOut, responses=ERROR_RESPONSES)
async def verify_code(
    appointment_id: int,
    body: CodeVerifyRequest,
    user_id: int = Depends(current_user_id),
    service: AppointmentService = Depends(get_appointment_service),
):
    """Satıcı, alıcının kodunu girer; doğruysa MATCHED olur."""
    return await call(service.verify_code, appointment_id, user_id, body.code)


@router.post("/appointments/{appointment_id}/delivery", response_model=AppointmentOut, responses=ERROR_RESPONSES)
async def confirm_delivery(
    appointment_id: int,
    user_id: int = Depends(current_user_id),
    service: AppointmentService = Depends(get_appointment_service),
):
    """Teslimi onaylar; alıcı ve satıcı ayrı ayrı onaylayınca satış tamamlanır."""
    return await call(service.confirm_delivery, appointment_id, user_id)


@router.post("/appointments/{appointment_id}/outcome", response_model=AppointmentOut, responses=ERROR_RESPONSES)
async def report_outcome(
    appointment_id: int,
    body: OutcomeRequest,
    user_id: int = Depends(current_user_id),
    service: AppointmentService = Depends(get_appointment_service),
):
    """İptal, gelmedi veya ürün farklı bildirimi (tek taraflı bildirimler incelemeye düşer)."""
    return await call(service.report_outcome, appointment_id, user_id, body.outcome, body.description)
