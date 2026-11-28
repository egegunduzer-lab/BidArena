"""API istek/yanıt şemaları (Pydantic). Girdi doğrulaması burada yapılır."""
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field


class BidRequest(BaseModel):
    amount: int = Field(gt=0, description="Teklif tutarı (TL, tam sayı)")


class AutoBidRequest(BaseModel):
    max_amount: int = Field(gt=0, description="Otomatik teklif üst limiti (TL)")


class PlacedBidOut(BaseModel):
    id: int
    bidder_id: int
    amount: int
    is_auto: bool
    created_at: str


class BidResponse(BaseModel):
    auction_id: int
    current_price: int
    min_next_bid: int
    highest_bidder_id: int | None
    end_time: str
    server_time: str
    extended: bool
    duplicate: bool
    bids: list[PlacedBidOut]


class ListingInfo(BaseModel):
    id: int
    title: str
    description: str | None
    defects: str | None
    category: str | None
    city: str | None
    district: str | None
    seller_id: int


class AuctionState(BaseModel):
    auction_id: int
    status: str
    start_price: int
    min_increment: int
    current_price: int
    min_next_bid: int
    highest_bidder_id: int | None
    winner_id: int | None
    end_time: str
    server_time: str
    listing: ListingInfo
    bids: list[PlacedBidOut]


class AuctionSummary(BaseModel):
    auction_id: int
    title: str
    status: str
    current_price: int
    end_time: str
    bid_count: int


class ListingCreate(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=5000)
    defects: str | None = Field(default=None, max_length=2000, description="Ürün kusurları")
    category: str | None = Field(default=None, max_length=60)
    city: str | None = Field(default=None, max_length=60)
    district: str | None = Field(default=None, max_length=60)
    photos: list[str] | None = Field(default=None, max_length=10, description="Fotoğraf adresleri")
    safe_meeting_prefs: dict | None = Field(default=None, description="Güvenli buluşma tercihleri")
    start_price: int = Field(gt=0, description="Başlangıç fiyatı (TL)")
    min_increment: int = Field(gt=0, description="Minimum teklif artışı (TL)")
    duration_minutes: int = Field(ge=1, le=43200, description="Açık artırma süresi (en fazla 30 gün)")


class QuotaOut(BaseModel):
    subscription_id: int
    plan: str
    quota: int
    used: int
    remaining: int
    ends_at: str


class ListingCreated(BaseModel):
    listing_id: int
    auction_id: int
    end_time: str
    quota: QuotaOut


class ErrorResponse(BaseModel):
    code: str
    message: str
    min_amount: int | None = None
    attempts_left: int | None = None


# ------------------------------------------------------------ randevu ve teslim
class AppointmentProposal(BaseModel):
    location: str = Field(min_length=3, max_length=200, description="Güvenli, açık bir buluşma yeri")
    meeting_time: AwareDatetime = Field(description="Buluşma zamanı (saat dilimiyle, ör. 2026-12-01T15:00:00+03:00)")


class CodeVerifyRequest(BaseModel):
    code: str = Field(min_length=4, max_length=12, pattern=r"^\s*\d+\s*$")


class OutcomeRequest(BaseModel):
    outcome: Literal["CANCELLED", "NO_SHOW_BUYER", "NO_SHOW_SELLER", "ITEM_MISMATCH"]
    description: str | None = Field(default=None, max_length=2000)


class AppointmentOut(BaseModel):
    id: int
    auction_id: int
    buyer_id: int
    seller_id: int
    agreed_price: int
    location: str | None
    meeting_time: str | None
    buyer_accepted: bool
    seller_accepted: bool
    status: str
    code_active: bool
    code_expires_at: str | None
    buyer_confirmed: bool
    seller_confirmed: bool


class IssuedCodeOut(BaseModel):
    appointment_id: int
    code: str = Field(description="Yalnızca bu yanıtta görünür; veritabanında özeti tutulur")
    expires_at: str


# ------------------------------------------------------------ yedek alıcı
class BackupCandidateOut(BaseModel):
    user_id: int
    bid_id: int
    amount: int


class BackupOfferOut(BaseModel):
    id: int
    auction_id: int
    user_id: int
    price: int
    rank: int
    status: str
    expires_at: str


class BackupResultOut(BaseModel):
    auction_id: int
    responded: BackupOfferOut | None
    invited: BackupOfferOut | None
    appointment_id: int | None
    exhausted: bool
