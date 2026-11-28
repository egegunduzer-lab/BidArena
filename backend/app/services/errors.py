"""
Teklif motorunun iş kuralı hataları.

Servis katmanı HTTP bilmez; kural ihlallerini bu istisnalarla bildirir.
API katmanı (app/api/bids.py) her istisnayı uygun HTTP koduna çevirir.
Böylece aynı servis REST, WebSocket veya testlerden aynı şekilde çağrılabilir.
"""


class DomainError(Exception):
    """Tüm iş kuralı hatalarının temel sınıfı."""

    code = "DOMAIN_ERROR"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class BidError(DomainError):
    """Teklif motoru hatalarının temel sınıfı."""

    code = "BID_ERROR"


class AuctionNotFound(BidError):
    code = "AUCTION_NOT_FOUND"


class UserNotFound(BidError):
    code = "USER_NOT_FOUND"


class AuctionNotActive(BidError):
    """Açık artırma henüz başlamadı ya da sunucu saatine göre bitti."""

    code = "AUCTION_NOT_ACTIVE"


class BidTooLow(BidError):
    """Teklif, başlangıç fiyatının veya minimum artışın altında."""

    code = "BID_TOO_LOW"

    def __init__(self, message: str, min_amount: int):
        super().__init__(message)
        self.min_amount = min_amount


class BidNotAllowed(BidError):
    """Kullanıcı bu açık artırmaya teklif veremez (satıcı, kısıtlı, zaten önde vb.)."""

    code = "BID_NOT_ALLOWED"


class IdempotencyConflict(BidError):
    """Aynı idempotency anahtarı farklı bir teklif için yeniden kullanıldı."""

    code = "IDEMPOTENCY_CONFLICT"


# ------------------------------------------------------------ ilan ve üyelik
class ListingError(DomainError):
    """İlan açma hatalarının temel sınıfı."""

    code = "LISTING_ERROR"


class NoActiveSubscription(ListingError):
    """Satıcının aktif ve süresi dolmamış bir üyeliği yok."""

    code = "NO_ACTIVE_SUBSCRIPTION"


class ListingQuotaExceeded(ListingError):
    """Üyelik planının ilan kotası dolu."""

    code = "LISTING_QUOTA_EXCEEDED"

    def __init__(self, message: str, quota: int):
        super().__init__(message)
        self.quota = quota


# ------------------------------------------------------------ randevu ve teslim
class AppointmentError(DomainError):
    """Buluşma randevusu ve teslim hatalarının temel sınıfı."""

    code = "APPOINTMENT_ERROR"


class AppointmentNotFound(AppointmentError):
    code = "APPOINTMENT_NOT_FOUND"


class NotAppointmentParty(AppointmentError):
    """Kullanıcı bu randevunun alıcısı veya satıcısı değil ya da bu adım
    onun rolüne ait değil (ör. kodu satıcı ister, alıcı doğrular)."""

    code = "NOT_APPOINTMENT_PARTY"


class InvalidAppointmentState(AppointmentError):
    """İşlem randevunun şu anki durumunda yapılamaz."""

    code = "INVALID_APPOINTMENT_STATE"


class InvalidMeetingTime(AppointmentError):
    """Buluşma zamanı geçmişte ya da henüz gelmedi (ör. 'gelmedi' bildirimi için)."""

    code = "INVALID_MEETING_TIME"


class CodeError(AppointmentError):
    """Tek kullanımlık teslim kodu hatalarının temel sınıfı."""

    code = "CODE_ERROR"


class CodeInvalid(CodeError):
    """Kod yanlış. Kalan deneme hakkı bildirilir."""

    code = "CODE_INVALID"

    def __init__(self, message: str, attempts_left: int):
        super().__init__(message)
        self.attempts_left = attempts_left


class CodeExpired(CodeError):
    """Kod yok, süresi dolmuş, kullanılmış ya da deneme hakkı bitmiş; alıcı yeni kod almalı."""

    code = "CODE_EXPIRED"


# ------------------------------------------------------------ yedek alıcı
class BackupOfferError(DomainError):
    """Yedek alıcı daveti hatalarının temel sınıfı."""

    code = "BACKUP_OFFER_ERROR"


class BackupOfferNotFound(BackupOfferError):
    code = "BACKUP_OFFER_NOT_FOUND"


class NotAuctionSeller(BackupOfferError):
    """Yedek alıcı sürecini yalnızca ilanın satıcısı başlatabilir."""

    code = "NOT_AUCTION_SELLER"


class NotOfferRecipient(BackupOfferError):
    """Daveti yalnızca davet edilen kullanıcı yanıtlayabilir."""

    code = "NOT_OFFER_RECIPIENT"


class BackupNotAvailable(BackupOfferError):
    """Yedek davet şu an gönderilemez (satış sürüyor, tamamlandı ya da
    zaten yanıt bekleyen bir davet var)."""

    code = "BACKUP_NOT_AVAILABLE"


class OfferNotPending(BackupOfferError):
    """Davet artık yanıt beklemiyor (yanıtlanmış ya da süresi dolmuş)."""

    code = "OFFER_NOT_PENDING"
