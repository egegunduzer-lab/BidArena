"""
Yedek alıcı daveti (doküman 4-F, Senaryo 3; Issue #14).

Kazananla satış gerçekleşmezse (alıcı gelmedi ya da randevu iptal edildi),
satıcı yedek alıcı sürecini başlatır. Adaylar, açık artırmaya GEÇERLİ TEKLİF
vermiş kullanıcılardır; ilanı yalnızca takip edenler aday değildir.

Sıralama:
    Her kullanıcının en yüksek teklifi alınır; tutara göre büyükten küçüğe,
    eşitlikte önce veren öne geçer. İlk kazanan ve daha önce davet edilmiş
    kullanıcılar atlanır.

Davet:
    Sıradaki adaya KENDİ son (en yüksek) teklif tutarıyla süreli bir davet
    gider (expires_at). Aynı anda yalnızca bir PENDING davet olabilir; bu kural
    veritabanında da kısmi unique index ile korunur.
      - Kabul: davet ACCEPTED olur, aday yeni kazanan olur ve onunla yeni bir
        PROPOSED randevu açılır (Senaryo 2 akışı oradan devam eder).
      - Ret veya süre aşımı: davet REJECTED / EXPIRED olur ve otomatik olarak
        sıradaki adaya geçilir.
      - Aday kalmazsa ilan yeniden ACTIVE olur; satıcı tekrar açık artırmaya
        çıkarabilir.

Eşzamanlılık (ADR-02):
    Tüm işlemler önce açık artırma satırını `SELECT ... FOR UPDATE` ile
    kilitler. Böylece aynı anda iki davet gönderilemez; kabul ile süre aşımı
    da aynı anda işlenemez.

Saat: tüm zaman kontrolleri veritabanı saatiyle (clock_timestamp) yapılır.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Appointment, Auction, AuditLog, BackupOffer, Bid, Notification
from app.services.errors import (
    AuctionNotFound,
    BackupNotAvailable,
    BackupOfferNotFound,
    NotAuctionSeller,
    NotOfferRecipient,
    OfferNotPending,
)

# Kazananla satışın gerçekleşmediğini gösteren randevu durumları
FAILED_SALE = {"NO_SHOW_BUYER", "CANCELLED"}
# Süren ya da tamamlanmış bir satış varken yedek davet gönderilmez
ACTIVE_SALE = {"PROPOSED", "CONFIRMED", "MATCHED", "COMPLETED", "DISPUTED", "ITEM_MISMATCH",
               "NO_SHOW_SELLER"}


@dataclass(frozen=True)
class BackupPolicy:
    offer_ttl: timedelta = timedelta(hours=24)


@dataclass(frozen=True)
class Candidate:
    user_id: int
    bid_id: int
    amount: int


@dataclass(frozen=True)
class OfferView:
    id: int
    auction_id: int
    user_id: int
    price: int
    rank: int
    status: str
    expires_at: datetime

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "auction_id": self.auction_id,
            "user_id": self.user_id,
            "price": self.price,
            "rank": self.rank,
            "status": self.status,
            "expires_at": self.expires_at.isoformat(),
        }


@dataclass
class BackupResult:
    """Bir işlemin sonucu: yanıtlanan davet, varsa yeni davet ve yeni randevu."""

    auction_id: int
    responded: OfferView | None = None
    invited: OfferView | None = None
    appointment_id: int | None = None
    exhausted: bool = False
    expired: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "auction_id": self.auction_id,
            "responded": self.responded.to_dict() if self.responded else None,
            "invited": self.invited.to_dict() if self.invited else None,
            "appointment_id": self.appointment_id,
            "exhausted": self.exhausted,
        }


class BackupOfferService:
    def __init__(self, db: Session, policy: BackupPolicy | None = None):
        self.db = db
        self.policy = policy or BackupPolicy()

    # ------------------------------------------------------------ dış arayüz
    def candidates(self, auction_id: int) -> list[Candidate]:
        """Davet sırasındaki adaylar (henüz davet edilmemiş olanlar)."""
        try:
            auction = self.db.get(Auction, auction_id)
            if auction is None:
                raise AuctionNotFound("Açık artırma bulunamadı.")
            return self._candidates(auction)
        finally:
            self.db.rollback()

    def invite_next(self, auction_id: int, seller_id: int) -> BackupResult:
        """Satıcı, satış gerçekleşmeyince sıradaki adaya davet gönderir."""
        return self._transaction(auction_id, lambda a, now: self._start(a, seller_id, now))

    def respond(self, offer_id: int, user_id: int, accept: bool) -> BackupResult:
        """Davet edilen kullanıcı daveti kabul eder ya da reddeder."""
        auction_id = self.db.scalar(select(BackupOffer.auction_id).where(BackupOffer.id == offer_id))
        self.db.rollback()
        if auction_id is None:
            raise BackupOfferNotFound("Davet bulunamadı.")
        return self._transaction(
            auction_id, lambda a, now: self._respond(a, offer_id, user_id, accept, now)
        )

    def expire_due(self) -> list[BackupResult]:
        """Süresi dolan davetleri kapatır ve sıradakine geçer (zamanlayıcı çağırır)."""
        auction_ids = self.db.scalars(
            select(BackupOffer.auction_id)
            .where(BackupOffer.status == "PENDING",
                   BackupOffer.expires_at <= func.clock_timestamp())
            .distinct()
        ).all()
        self.db.rollback()
        results = []
        for auction_id in auction_ids:
            result = self._transaction(auction_id, lambda a, now: None)
            if result.expired:
                results.append(result)
        return results

    # ------------------------------------------------------------ iç adımlar
    def _transaction(self, auction_id: int, step) -> BackupResult:
        try:
            auction = self._lock_auction(auction_id)
            now = self.db.scalar(select(func.clock_timestamp()))
            result = BackupResult(auction_id=auction.id)
            # Süresi dolmuş bir davet varsa önce onu kapat ve sıradakine geç.
            expired = self._pending(auction, expired_only=True, now=now)
            if expired is not None:
                expired.status = "EXPIRED"
                expired.responded_at = now
                result.expired.append(expired.id)
                self._audit(auction, None, "BACKUP_OFFER_EXPIRED", expired, now)
                self.db.flush()
                self._invite(auction, now, result)
            try:
                step_result = step(auction, now)
            except OfferNotPending:
                # Davetin süresi bu işlemde dolduysa kapanışı yine de kaydet.
                if result.expired:
                    self.db.commit()
                raise
            if step_result is not None:
                step_result.expired = result.expired + step_result.expired
                result = step_result
            self.db.commit()
            return result
        except Exception:
            self.db.rollback()
            raise

    def _start(self, auction: Auction, seller_id: int, now: datetime) -> BackupResult:
        if auction.listing.seller_id != seller_id:
            raise NotAuctionSeller("Yedek alıcı sürecini yalnızca satıcı başlatabilir.")
        if auction.status != "CLOSED":
            raise BackupNotAvailable("Açık artırma henüz kapanmadı.")
        statuses = set(self.db.scalars(
            select(Appointment.status).where(Appointment.auction_id == auction.id)
        ).all())
        if statuses & ACTIVE_SALE:
            raise BackupNotAvailable("Bu açık artırmada süren ya da tamamlanmış bir satış var.")
        if not statuses & FAILED_SALE:
            raise BackupNotAvailable("Kazananla satış gerçekleşmediği bildirilmedi.")
        if self._pending(auction) is not None:
            raise BackupNotAvailable("Yanıt bekleyen bir davet zaten var.")

        result = BackupResult(auction_id=auction.id)
        self._invite(auction, now, result)
        return result

    def _respond(self, auction: Auction, offer_id: int, user_id: int, accept: bool,
                 now: datetime) -> BackupResult:
        offer = self.db.get(BackupOffer, offer_id)
        if offer.user_id != user_id:
            raise NotOfferRecipient("Bu davet size gönderilmedi.")
        if offer.status != "PENDING":
            # Süresi bu işlemde dolduysa da buraya düşer (EXPIRED).
            raise OfferNotPending(f"Davet artık yanıt beklemiyor (durum: {offer.status}).")

        offer.status = "ACCEPTED" if accept else "REJECTED"
        offer.responded_at = now
        result = BackupResult(auction_id=auction.id, responded=self._view(offer))
        self._audit(auction, user_id, "BACKUP_OFFER_" + offer.status, offer, now)
        self.db.flush()

        seller_id = auction.listing.seller_id
        if accept:
            auction.winner_id = user_id
            appointment = Appointment(auction_id=auction.id, buyer_id=user_id,
                                      seller_id=seller_id, agreed_price=offer.price,
                                      status="PROPOSED")
            self.db.add(appointment)
            self.db.flush()
            result.appointment_id = appointment.id
            self._notify(seller_id, "BACKUP_OFFER_ACCEPTED", auction,
                         backup_offer_id=offer.id, appointment_id=appointment.id)
            self._notify(user_id, "AUCTION_WON", auction, price=offer.price,
                         appointment_id=appointment.id)
        else:
            self._notify(seller_id, "BACKUP_OFFER_REJECTED", auction, backup_offer_id=offer.id)
            self._invite(auction, now, result)
        return result

    def _invite(self, auction: Auction, now: datetime, result: BackupResult) -> None:
        """Sıradaki adaya davet gönderir; aday yoksa ilanı yeniden açar."""
        candidates = self._candidates(auction)
        if not candidates:
            result.exhausted = True
            auction.listing.status = "ACTIVE"
            self._notify(auction.listing.seller_id, "BACKUP_OFFERS_EXHAUSTED", auction)
            self._audit(auction, None, "BACKUP_OFFERS_EXHAUSTED", None, now)
            return
        nxt = candidates[0]
        last_rank = self.db.scalar(
            select(func.coalesce(func.max(BackupOffer.rank), 0))
            .where(BackupOffer.auction_id == auction.id)
        )
        offer = BackupOffer(auction_id=auction.id, user_id=nxt.user_id, bid_id=nxt.bid_id,
                            price=nxt.amount, rank=last_rank + 1, status="PENDING",
                            expires_at=now + self.policy.offer_ttl, created_at=now)
        self.db.add(offer)
        self.db.flush()
        result.invited = self._view(offer)
        self._notify(nxt.user_id, "BACKUP_OFFER", auction, price=nxt.amount,
                     backup_offer_id=offer.id, expires_at=offer.expires_at.isoformat())
        self._audit(auction, auction.listing.seller_id, "BACKUP_OFFER_SENT", offer, now)

    def _candidates(self, auction: Auction) -> list[Candidate]:
        invited = select(BackupOffer.user_id).where(BackupOffer.auction_id == auction.id)
        query = select(Bid.bidder_id, Bid.id, Bid.amount, Bid.created_at).where(
            Bid.auction_id == auction.id, Bid.bidder_id.not_in(invited)
        )
        if auction.winner_id is not None:
            query = query.where(Bid.bidder_id != self._original_winner(auction))
        # Teklifler büyükten küçüğe (eşitlikte önce verilen); her kullanıcının
        # ilk görülen teklifi onun en yüksek teklifidir.
        rows = self.db.execute(query.order_by(Bid.amount.desc(), Bid.created_at)).all()
        best: dict[int, Candidate] = {}
        for r in rows:
            best.setdefault(r.bidder_id, Candidate(user_id=r.bidder_id, bid_id=r.id, amount=r.amount))
        return list(best.values())

    def _original_winner(self, auction: Auction) -> int:
        """İlk kazanan: açık artırmanın ilk randevusunun alıcısı."""
        first = self.db.scalar(
            select(Appointment.buyer_id).where(Appointment.auction_id == auction.id)
            .order_by(Appointment.id).limit(1)
        )
        return first if first is not None else auction.winner_id

    def _pending(self, auction: Auction, expired_only: bool = False,
                 now: datetime | None = None) -> BackupOffer | None:
        q = select(BackupOffer).where(BackupOffer.auction_id == auction.id,
                                      BackupOffer.status == "PENDING")
        if expired_only:
            q = q.where(BackupOffer.expires_at <= now)
        return self.db.scalar(q)

    def _lock_auction(self, auction_id: int) -> Auction:
        auction = self.db.execute(
            select(Auction).where(Auction.id == auction_id)
            .with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if auction is None:
            raise AuctionNotFound("Açık artırma bulunamadı.")
        return auction

    @staticmethod
    def _view(offer: BackupOffer) -> OfferView:
        return OfferView(id=offer.id, auction_id=offer.auction_id, user_id=offer.user_id,
                         price=offer.price, rank=offer.rank, status=offer.status,
                         expires_at=offer.expires_at)

    def _notify(self, user_id: int, type_: str, auction: Auction, **extra) -> None:
        self.db.add(Notification(user_id=user_id, type=type_,
                                 payload={"auction_id": auction.id, **extra}))

    def _audit(self, auction: Auction, actor_id: int | None, action: str,
               offer: BackupOffer | None, now: datetime) -> None:
        self.db.add(AuditLog(
            actor_id=actor_id, action=action,
            entity="backup_offer" if offer else "auction",
            entity_id=offer.id if offer else auction.id,
            data={"auction_id": auction.id, "rank": offer.rank, "price": offer.price}
            if offer else {"auction_id": auction.id},
            created_at=now,
        ))
