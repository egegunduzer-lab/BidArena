"""
Buluşma randevusu, tek kullanımlık teslim kodu ve çift taraflı teslim onayı
(doküman 4-D, 4-E, Senaryo 2; Issue #13).

Açık artırma kapanınca kazanan için PROPOSED bir randevu açılır
(AuctionCloser). Bu servis oradan sonrasını yönetir:

    PROPOSED ──(iki taraf da yer/saati kabul eder)──▶ CONFIRMED
    CONFIRMED ──(satıcı, alıcının kodunu doğrular)──▶ MATCHED
    MATCHED ──(alıcı VE satıcı ayrı ayrı onaylar)──▶ COMPLETED

    Sonuç durumları:
      PROPOSED / CONFIRMED ──(taraflardan biri iptal eder)──▶ CANCELLED
      CONFIRMED ──(buluşma saati geçti, satıcı bildirir)──▶ NO_SHOW_BUYER
      CONFIRMED ──(buluşma saati geçti, alıcı bildirir)──▶ NO_SHOW_SELLER
      MATCHED ──(alıcı, ürün ilandan farklı diye bildirir)──▶ ITEM_MISMATCH

Tek taraflı bildirimler (gelmedi, ürün farklı) otomatik ceza vermez; bir
uyuşmazlık kaydı açılır ve yönetici incelemesine kalır (doküman 4-G).

Tek kullanımlık kod:
    Kodu alıcı alır ve buluşmada satıcıya söyler; satıcı uygulamaya girer.
    Veritabanında kodun kendisi değil, tuzlu SHA-256 özeti (otp_hash) tutulur.
    Kodun süresi vardır (otp_expires_at), bir kez kullanılabilir (otp_used_at)
    ve hatalı deneme sayısı sınırlıdır (otp_failed_attempts). Sınır dolunca
    kod geçersiz olur, alıcı yeni kod almalıdır.

Eşzamanlılık (ADR-02):
    Her durum değişikliği randevu satırını `SELECT ... FOR UPDATE` ile kilitler.
    Örneğin alıcı ve satıcı teslimi aynı anda onaylasa da satış bir kez
    tamamlanır ve güven puanı bir kez verilir.

Saat: tüm zaman kontrolleri veritabanı saatiyle (clock_timestamp) yapılır.
"""
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Appointment,
    AuditLog,
    DeliveryConfirmation,
    Dispute,
    Notification,
    TrustEvent,
)
from app.services.errors import (
    AppointmentNotFound,
    CodeExpired,
    CodeInvalid,
    InvalidAppointmentState,
    InvalidMeetingTime,
    NotAppointmentParty,
)

BUYER, SELLER = "BUYER", "SELLER"

# Taraflardan birinin bildirebileceği sonuçlar: (kim bildirir, hangi durumdan)
OUTCOMES = {
    "CANCELLED": ({BUYER, SELLER}, {"PROPOSED", "CONFIRMED"}),
    "NO_SHOW_BUYER": ({SELLER}, {"CONFIRMED"}),
    "NO_SHOW_SELLER": ({BUYER}, {"CONFIRMED"}),
    "ITEM_MISMATCH": ({BUYER}, {"MATCHED"}),
}
# Uyuşmazlık kaydı açan sonuçlar ve uyuşmazlık türü
DISPUTE_TYPE = {
    "NO_SHOW_BUYER": "NO_SHOW",
    "NO_SHOW_SELLER": "NO_SHOW",
    "ITEM_MISMATCH": "ITEM_MISMATCH",
}


@dataclass(frozen=True)
class AppointmentPolicy:
    """Değiştirilebilir kurallar (servis dışarıdan alır, BidPolicy ile aynı yaklaşım)."""

    code_length: int = 6
    code_ttl: timedelta = timedelta(minutes=15)
    max_failed_attempts: int = 5
    # Satış tamamlanınca her iki tarafa verilen güven puanı (seed.sql ile aynı)
    completion_points: int = 10


@dataclass(frozen=True)
class AppointmentView:
    id: int
    auction_id: int
    buyer_id: int
    seller_id: int
    agreed_price: int
    location: str | None
    meeting_time: datetime | None
    buyer_accepted: bool
    seller_accepted: bool
    status: str
    code_active: bool
    code_expires_at: datetime | None
    buyer_confirmed: bool
    seller_confirmed: bool

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "auction_id": self.auction_id,
            "buyer_id": self.buyer_id,
            "seller_id": self.seller_id,
            "agreed_price": self.agreed_price,
            "location": self.location,
            "meeting_time": self.meeting_time.isoformat() if self.meeting_time else None,
            "buyer_accepted": self.buyer_accepted,
            "seller_accepted": self.seller_accepted,
            "status": self.status,
            "code_active": self.code_active,
            "code_expires_at": self.code_expires_at.isoformat() if self.code_expires_at else None,
            "buyer_confirmed": self.buyer_confirmed,
            "seller_confirmed": self.seller_confirmed,
        }


@dataclass(frozen=True)
class IssuedCode:
    """Alıcıya bir kez gösterilen kod. Düz hali yalnızca burada bulunur."""

    appointment_id: int
    code: str
    expires_at: datetime

    def to_dict(self) -> dict:
        return {
            "appointment_id": self.appointment_id,
            "code": self.code,
            "expires_at": self.expires_at.isoformat(),
        }


def hash_code(code: str, salt: str | None = None) -> str:
    """Kodu tuzlu SHA-256 ile özetler: 'tuz$özet'."""
    salt = salt or secrets.token_hex(8)
    digest = hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()
    return f"{salt}${digest}"


def code_matches(code: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    salt = stored.split("$", 1)[0]
    return hmac.compare_digest(hash_code(code, salt), stored)


class AppointmentService:
    def __init__(self, db: Session, policy: AppointmentPolicy | None = None):
        self.db = db
        self.policy = policy or AppointmentPolicy()

    # ------------------------------------------------------------ okuma
    def get(self, appointment_id: int, user_id: int) -> AppointmentView:
        try:
            appointment = self.db.get(Appointment, appointment_id)
            if appointment is None:
                raise AppointmentNotFound("Randevu bulunamadı.")
            self._party(appointment, user_id)
            return self._view(appointment, self._server_now())
        finally:
            self.db.rollback()

    # ------------------------------------------------------------ yer ve saat
    def propose(
        self, appointment_id: int, user_id: int, location: str, meeting_time: datetime
    ) -> AppointmentView:
        """Buluşma yeri ve saatini önerir (karşı öneri de aynı çağrıdır).

        Öneren taraf öneriyi kabul etmiş sayılır; diğer tarafın kabulü sıfırlanır.
        """
        return self._transaction(
            appointment_id, user_id,
            lambda a, party, now: self._propose(a, party, location, meeting_time, now),
        )

    def accept(self, appointment_id: int, user_id: int) -> AppointmentView:
        """Güncel öneriyi kabul eder. İki taraf da kabul ettiyse CONFIRMED olur."""
        return self._transaction(appointment_id, user_id, self._accept)

    # ------------------------------------------------------------ teslim kodu
    def issue_code(self, appointment_id: int, user_id: int) -> IssuedCode:
        """Alıcı için yeni tek kullanımlık kod üretir; varsa eskisini geçersiz kılar."""
        try:
            appointment = self._lock(appointment_id)
            if self._party(appointment, user_id) != BUYER:
                raise NotAppointmentParty("Teslim kodunu yalnızca alıcı alabilir.")
            self._require_status(appointment, {"CONFIRMED"})
            now = self._server_now()

            code = "".join(secrets.choice("0123456789") for _ in range(self.policy.code_length))
            appointment.otp_hash = hash_code(code)
            appointment.otp_expires_at = now + self.policy.code_ttl
            appointment.otp_used_at = None
            appointment.otp_failed_attempts = 0
            self._audit(appointment, user_id, "DELIVERY_CODE_ISSUED", {}, now)

            issued = IssuedCode(appointment.id, code, appointment.otp_expires_at)
            self.db.commit()
            return issued
        except Exception:
            self.db.rollback()
            raise

    def verify_code(self, appointment_id: int, user_id: int, code: str) -> AppointmentView:
        """Satıcı, alıcının söylediği kodu girer. Doğruysa MATCHED olur.

        Yanlış deneme sayısı, istek hata ile bitse de kaydedilir (commit).
        """
        try:
            appointment = self._lock(appointment_id)
            if self._party(appointment, user_id) != SELLER:
                raise NotAppointmentParty("Teslim kodunu yalnızca satıcı doğrulayabilir.")
            self._require_status(appointment, {"CONFIRMED"})
            now = self._server_now()

            if (
                appointment.otp_hash is None
                or appointment.otp_used_at is not None
                or appointment.otp_expires_at is None
                or appointment.otp_expires_at <= now
                or appointment.otp_failed_attempts >= self.policy.max_failed_attempts
            ):
                raise CodeExpired("Geçerli bir teslim kodu yok; alıcı yeni kod almalı.")

            if not code_matches(code.strip(), appointment.otp_hash):
                appointment.otp_failed_attempts += 1
                left = self.policy.max_failed_attempts - appointment.otp_failed_attempts
                if left <= 0:
                    appointment.otp_hash = None  # hak bitti: kod geçersiz
                self._audit(appointment, user_id, "DELIVERY_CODE_FAILED", {"attempts_left": left}, now)
                self.db.commit()
                raise CodeInvalid(f"Kod hatalı. Kalan deneme hakkı: {left}.", max(left, 0))

            appointment.otp_used_at = now
            appointment.status = "MATCHED"
            self._audit(appointment, user_id, "DELIVERY_CODE_MATCHED", {}, now)
            self._notify(appointment.buyer_id, "APPOINTMENT_MATCHED", appointment)
            view = self._view(appointment, now)
            self.db.commit()
            return view
        except Exception:
            self.db.rollback()
            raise

    # ------------------------------------------------------------ teslim onayı
    def confirm_delivery(self, appointment_id: int, user_id: int) -> AppointmentView:
        """Taraf teslimi onaylar. İki taraf da onaylayınca satış COMPLETED olur.

        Tekrar onaylamak hata değildir (mükerrer istek), durum değişmez.
        """
        return self._transaction(appointment_id, user_id, self._confirm_delivery)

    # ------------------------------------------------------------ sonuçlar
    def report_outcome(
        self, appointment_id: int, user_id: int, outcome: str, description: str | None = None
    ) -> AppointmentView:
        """İptal, gelmedi ya da ürün farklı bildirimi."""
        return self._transaction(
            appointment_id, user_id,
            lambda a, party, now: self._report(a, party, outcome, description, now),
        )

    # ------------------------------------------------------------ iç adımlar
    def _transaction(self, appointment_id, user_id, step) -> AppointmentView:
        try:
            appointment = self._lock(appointment_id)
            party = self._party(appointment, user_id)
            now = self._server_now()
            step(appointment, party, now)
            self.db.flush()
            view = self._view(appointment, now)
            self.db.commit()
            return view
        except Exception:
            self.db.rollback()
            raise

    def _propose(self, a: Appointment, party: str, location: str, meeting_time: datetime, now):
        self._require_status(a, {"PROPOSED"})
        location = location.strip()
        if not location:
            raise InvalidAppointmentState("Buluşma yeri boş olamaz.")
        if meeting_time <= now:
            raise InvalidMeetingTime("Buluşma zamanı gelecekte olmalı.")
        a.location = location
        a.meeting_time = meeting_time
        a.buyer_accepted = party == BUYER
        a.seller_accepted = party == SELLER
        self._audit(a, self._user_of(a, party), "APPOINTMENT_PROPOSED",
                    {"location": location, "meeting_time": meeting_time.isoformat()}, now)
        self._notify(self._other(a, party), "APPOINTMENT_PROPOSED", a)

    def _accept(self, a: Appointment, party: str, now):
        self._require_status(a, {"PROPOSED"})
        if a.location is None or a.meeting_time is None:
            raise InvalidAppointmentState("Kabul edilecek bir buluşma önerisi yok.")
        if a.meeting_time <= now:
            raise InvalidMeetingTime("Önerilen buluşma zamanı geçmiş; yeni öneri yapılmalı.")
        if party == BUYER:
            a.buyer_accepted = True
        else:
            a.seller_accepted = True
        if a.buyer_accepted and a.seller_accepted:
            a.status = "CONFIRMED"
            self._audit(a, self._user_of(a, party), "APPOINTMENT_CONFIRMED", {}, now)
            self._notify(a.buyer_id, "APPOINTMENT_CONFIRMED", a)
            self._notify(a.seller_id, "APPOINTMENT_CONFIRMED", a)

    def _confirm_delivery(self, a: Appointment, party: str, now):
        if a.status == "COMPLETED":
            return  # mükerrer istek
        self._require_status(a, {"MATCHED"})
        user_id = self._user_of(a, party)
        already = self._confirmed_parties(a)
        if party in already:
            return  # mükerrer istek
        self.db.add(DeliveryConfirmation(appointment_id=a.id, user_id=user_id, party=party,
                                         confirmed_at=now))
        # Onay satırı, durum değişmeden önce yazılmalı: trigger iki onayı sayar.
        self.db.flush()
        if already | {party} == {BUYER, SELLER}:
            a.status = "COMPLETED"
            for uid, p in ((a.buyer_id, BUYER), (a.seller_id, SELLER)):
                self.db.add(TrustEvent(user_id=uid, party=p, type="SALE_COMPLETED",
                                       points=self.policy.completion_points, verified=True,
                                       appointment_id=a.id, created_at=now))
            self._audit(a, user_id, "SALE_COMPLETED", {"price": a.agreed_price}, now)
            self._notify(a.buyer_id, "SALE_COMPLETED", a)
            self._notify(a.seller_id, "SALE_COMPLETED", a)
        else:
            self._notify(self._other(a, party), "DELIVERY_CONFIRMED_BY_OTHER", a)

    def _report(self, a: Appointment, party: str, outcome: str, description: str | None, now):
        if outcome not in OUTCOMES:
            raise InvalidAppointmentState(f"Bilinmeyen sonuç: {outcome}.")
        allowed_parties, allowed_states = OUTCOMES[outcome]
        if party not in allowed_parties:
            raise NotAppointmentParty("Bu sonucu yalnızca karşı taraf bildirebilir.")
        self._require_status(a, allowed_states)
        if outcome.startswith("NO_SHOW") and (a.meeting_time is None or a.meeting_time > now):
            raise InvalidMeetingTime("Buluşma saati gelmeden 'gelmedi' bildirilemez.")

        user_id = self._user_of(a, party)
        a.status = outcome
        if outcome in DISPUTE_TYPE:
            # Tek taraflı bildirim: ceza yok, yönetici incelemesi (doküman 4-G).
            self.db.add(Dispute(appointment_id=a.id, opened_by=user_id,
                                against_user_id=self._other(a, party),
                                type=DISPUTE_TYPE[outcome], description=description,
                                status="OPEN", created_at=now))
        self._audit(a, user_id, "APPOINTMENT_" + outcome, {"description": description}, now)
        self._notify(self._other(a, party), "APPOINTMENT_" + outcome, a)

    # ------------------------------------------------------------ yardımcılar
    def _lock(self, appointment_id: int) -> Appointment:
        appointment = self.db.execute(
            select(Appointment)
            .where(Appointment.id == appointment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if appointment is None:
            raise AppointmentNotFound("Randevu bulunamadı.")
        return appointment

    def _server_now(self) -> datetime:
        return self.db.scalar(select(func.clock_timestamp()))

    @staticmethod
    def _party(a: Appointment, user_id: int) -> str:
        if user_id == a.buyer_id:
            return BUYER
        if user_id == a.seller_id:
            return SELLER
        raise NotAppointmentParty("Bu randevunun tarafı değilsiniz.")

    @staticmethod
    def _user_of(a: Appointment, party: str) -> int:
        return a.buyer_id if party == BUYER else a.seller_id

    @staticmethod
    def _other(a: Appointment, party: str) -> int:
        return a.seller_id if party == BUYER else a.buyer_id

    @staticmethod
    def _require_status(a: Appointment, allowed: set[str]) -> None:
        if a.status not in allowed:
            raise InvalidAppointmentState(
                f"Randevu durumu {a.status}; bu işlem için {'/'.join(sorted(allowed))} olmalı."
            )

    def _confirmed_parties(self, a: Appointment) -> set[str]:
        return set(self.db.scalars(
            select(DeliveryConfirmation.party).where(DeliveryConfirmation.appointment_id == a.id)
        ).all())

    def _view(self, a: Appointment, now: datetime) -> AppointmentView:
        confirmed = self._confirmed_parties(a)
        code_active = (
            a.otp_hash is not None
            and a.otp_used_at is None
            and a.otp_expires_at is not None
            and a.otp_expires_at > now
            and a.otp_failed_attempts < self.policy.max_failed_attempts
        )
        return AppointmentView(
            id=a.id, auction_id=a.auction_id, buyer_id=a.buyer_id, seller_id=a.seller_id,
            agreed_price=a.agreed_price, location=a.location, meeting_time=a.meeting_time,
            buyer_accepted=a.buyer_accepted, seller_accepted=a.seller_accepted, status=a.status,
            code_active=code_active,
            code_expires_at=a.otp_expires_at if code_active else None,
            buyer_confirmed=BUYER in confirmed, seller_confirmed=SELLER in confirmed,
        )

    def _notify(self, user_id: int, type_: str, a: Appointment) -> None:
        self.db.add(Notification(user_id=user_id, type=type_,
                                 payload={"appointment_id": a.id, "auction_id": a.auction_id,
                                          "status": a.status}))

    def _audit(self, a: Appointment, actor_id: int, action: str, data: dict, now: datetime) -> None:
        self.db.add(AuditLog(actor_id=actor_id, action=action, entity="appointment",
                             entity_id=a.id, data=data, created_at=now))
