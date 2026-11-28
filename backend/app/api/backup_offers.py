"""
Yedek alıcı daveti uç noktaları (Senaryo 3, Issue #14).

Kural mantığı BackupOfferService'tedir. İşlemi yapan kullanıcı şimdilik
X-User-Id başlığıyla belirtilir (app/api/deps.py).
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import current_user_id
from app.core.database import get_db
from app.schemas import BackupCandidateOut, BackupResultOut, ErrorResponse
from app.services.backup_offer_service import BackupOfferService
from app.services.errors import (
    AuctionNotFound,
    BackupNotAvailable,
    BackupOfferNotFound,
    DomainError,
    NotAuctionSeller,
    NotOfferRecipient,
    OfferNotPending,
)

router = APIRouter(tags=["Yedek alıcı"])

ERROR_STATUS = {
    AuctionNotFound: status.HTTP_404_NOT_FOUND,
    BackupOfferNotFound: status.HTTP_404_NOT_FOUND,
    NotAuctionSeller: status.HTTP_403_FORBIDDEN,
    NotOfferRecipient: status.HTTP_403_FORBIDDEN,
    BackupNotAvailable: status.HTTP_409_CONFLICT,
    OfferNotPending: status.HTTP_409_CONFLICT,
}
ERROR_RESPONSES = {code: {"model": ErrorResponse} for code in (403, 404, 409)}


def get_backup_service(db: Session = Depends(get_db)) -> BackupOfferService:
    return BackupOfferService(db)


async def call(fn, *args):
    try:
        return await run_in_threadpool(fn, *args)
    except DomainError as err:
        raise HTTPException(
            status_code=ERROR_STATUS.get(type(err), 400),
            detail={"code": err.code, "message": err.message},
        )


@router.get(
    "/auctions/{auction_id}/backup-candidates",
    response_model=list[BackupCandidateOut],
    responses=ERROR_RESPONSES,
)
async def backup_candidates(auction_id: int, service: BackupOfferService = Depends(get_backup_service)):
    """Davet sırası: teklif verenler, en yüksek tekliflerine göre (henüz davet edilmemiş olanlar)."""
    candidates = await call(service.candidates, auction_id)
    return [{"user_id": c.user_id, "bid_id": c.bid_id, "amount": c.amount} for c in candidates]


@router.post(
    "/auctions/{auction_id}/backup-offers",
    response_model=BackupResultOut,
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
async def invite_next(
    auction_id: int,
    user_id: int = Depends(current_user_id),
    service: BackupOfferService = Depends(get_backup_service),
):
    """Satıcı, kazananla satış gerçekleşmeyince sıradaki adaya davet gönderir."""
    return (await call(service.invite_next, auction_id, user_id)).to_dict()


@router.post("/backup-offers/{offer_id}/accept", response_model=BackupResultOut, responses=ERROR_RESPONSES)
async def accept_offer(
    offer_id: int,
    user_id: int = Depends(current_user_id),
    service: BackupOfferService = Depends(get_backup_service),
):
    """Daveti kabul eder; yeni kazanan olunur ve satıcıyla yeni randevu açılır."""
    return (await call(service.respond, offer_id, user_id, True)).to_dict()


@router.post("/backup-offers/{offer_id}/reject", response_model=BackupResultOut, responses=ERROR_RESPONSES)
async def reject_offer(
    offer_id: int,
    user_id: int = Depends(current_user_id),
    service: BackupOfferService = Depends(get_backup_service),
):
    """Daveti reddeder; sıradaki adaya otomatik geçilir."""
    return (await call(service.respond, offer_id, user_id, False)).to_dict()
