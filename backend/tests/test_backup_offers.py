"""Yedek alıcı daveti (Senaryo 3, doküman 4-F, Issue #14)."""
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.services.appointment_service import AppointmentService
from app.services.auction_service import AuctionCloser
from app.services.backup_offer_service import BackupOfferService
from app.services.errors import (
    BackupNotAvailable,
    NotAuctionSeller,
    NotOfferRecipient,
    OfferNotPending,
)
from helpers import CAN_AUTO, CLOSED_AUCTION, ELIF, LIVE_AUCTION, MEHMET, SELLER, UNVERIFIED, run_sql
from main import app

# Seed: açık artırma 2'de kazanan (Mehmet) gelmedi; 1. sıradaki (Can) reddetti,
# 2. sıradakine (Elif) 5.100 TL'den davet gitti ve yanıt bekliyor.
SEED_PENDING_OFFER = 2


def svc():
    return BackupOfferService(SessionLocal())


def offers(auction_id):
    return run_sql(
        "SELECT user_id, price, rank, status FROM backup_offers WHERE auction_id = :a ORDER BY rank",
        a=auction_id,
    ).all()


def pending_count(auction_id):
    return run_sql(
        "SELECT count(*) FROM backup_offers WHERE auction_id = :a AND status = 'PENDING'",
        a=auction_id,
    ).scalar_one()


@pytest.fixture
def failed_sale():
    """Senaryo 3'ün başı: açık artırma 1 kapanır, kazanan (Can) buluşmaya gelmez.

    Kalan teklif sahipleri: Mehmet (en yüksek 11.000) ve Elif (10.500).
    Deniz (4) ilanı sadece takip ediyor, teklif vermedi.
    """
    run_sql("UPDATE auctions SET end_time = clock_timestamp() - interval '1 second' WHERE id = 1")
    appointment_id = AuctionCloser().run_once().closed[0].appointment_id
    meeting = datetime.now(timezone.utc) + timedelta(hours=2)
    AppointmentService(SessionLocal()).propose(appointment_id, SELLER, "Kadıköy", meeting)
    AppointmentService(SessionLocal()).accept(appointment_id, CAN_AUTO)
    run_sql("UPDATE appointments SET meeting_time = now() - interval '1 hour' WHERE id = :i",
            i=appointment_id)
    AppointmentService(SessionLocal()).report_outcome(appointment_id, SELLER, "NO_SHOW_BUYER")
    return LIVE_AUCTION


# ------------------------------------------------------------ aday sırası
def test_candidates_are_bidders_by_their_highest_bid(failed_sale):
    candidates = svc().candidates(failed_sale)
    assert [(c.user_id, c.amount) for c in candidates] == [(MEHMET, 11000), (ELIF, 10500)]
    # İlk kazanan ve yalnızca takip eden kullanıcı aday değil.
    assert CAN_AUTO not in {c.user_id for c in candidates}
    assert UNVERIFIED not in {c.user_id for c in candidates}


def test_first_invite_goes_to_next_bidder_at_own_price(failed_sale):
    result = svc().invite_next(failed_sale, SELLER)
    assert (result.invited.user_id, result.invited.price, result.invited.rank) == (MEHMET, 11000, 1)
    assert result.invited.status == "PENDING"
    note = run_sql(
        "SELECT payload FROM notifications WHERE user_id = :u AND type = 'BACKUP_OFFER'", u=MEHMET
    ).scalar_one()
    assert note["price"] == 11000


# ------------------------------------------------------------ kurallar
def test_only_seller_starts_backup_process(failed_sale):
    with pytest.raises(NotAuctionSeller):
        svc().invite_next(failed_sale, MEHMET)


def test_no_invite_while_sale_is_in_progress():
    run_sql("UPDATE auctions SET end_time = clock_timestamp() - interval '1 second' WHERE id = 1")
    AuctionCloser().run_once()  # kazananla PROPOSED randevu açıldı
    with pytest.raises(BackupNotAvailable):
        svc().invite_next(LIVE_AUCTION, SELLER)


def test_only_one_pending_invite(failed_sale):
    svc().invite_next(failed_sale, SELLER)
    with pytest.raises(BackupNotAvailable):
        svc().invite_next(failed_sale, SELLER)
    assert pending_count(failed_sale) == 1


def test_simultaneous_invites_create_one_pending(failed_sale):
    start = threading.Barrier(2)

    def invite(_):
        start.wait()
        try:
            return svc().invite_next(failed_sale, SELLER)
        except BackupNotAvailable as err:
            return err

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(invite, range(2)))

    assert sum(isinstance(r, BackupNotAvailable) for r in results) == 1
    assert pending_count(failed_sale) == 1


def test_only_invited_user_can_respond():
    with pytest.raises(NotOfferRecipient):
        svc().respond(SEED_PENDING_OFFER, MEHMET, accept=True)


# ------------------------------------------------------------ yanıtlar
def test_reject_moves_to_next_candidate(failed_sale):
    first = svc().invite_next(failed_sale, SELLER).invited
    result = svc().respond(first.id, MEHMET, accept=False)

    assert result.responded.status == "REJECTED"
    assert (result.invited.user_id, result.invited.price, result.invited.rank) == (ELIF, 10500, 2)
    assert [tuple(o) for o in offers(failed_sale)] == [
        (MEHMET, 11000, 1, "REJECTED"),
        (ELIF, 10500, 2, "PENDING"),
    ]


def test_accept_makes_new_winner_with_new_appointment(failed_sale):
    first = svc().invite_next(failed_sale, SELLER).invited
    result = svc().respond(first.id, MEHMET, accept=True)

    assert result.responded.status == "ACCEPTED"
    assert result.invited is None
    appointment = run_sql(
        "SELECT buyer_id, seller_id, agreed_price, status FROM appointments WHERE id = :i",
        i=result.appointment_id,
    ).one()
    assert tuple(appointment) == (MEHMET, SELLER, 11000, "PROPOSED")
    assert run_sql("SELECT winner_id FROM auctions WHERE id = 1").scalar_one() == MEHMET


def test_no_new_invite_after_acceptance(failed_sale):
    first = svc().invite_next(failed_sale, SELLER).invited
    svc().respond(first.id, MEHMET, accept=True)
    with pytest.raises(BackupNotAvailable):
        svc().invite_next(failed_sale, SELLER)


def test_cannot_respond_twice(failed_sale):
    first = svc().invite_next(failed_sale, SELLER).invited
    svc().respond(first.id, MEHMET, accept=False)
    with pytest.raises(OfferNotPending):
        svc().respond(first.id, MEHMET, accept=True)


def test_last_candidate_rejects_and_listing_reopens():
    # Seed: Elif son aday; reddedince aday kalmaz.
    result = svc().respond(SEED_PENDING_OFFER, ELIF, accept=False)
    assert result.invited is None and result.exhausted is True
    assert run_sql("SELECT status FROM listings WHERE id = 2").scalar_one() == "ACTIVE"


def test_seed_pending_offer_can_be_accepted():
    result = svc().respond(SEED_PENDING_OFFER, ELIF, accept=True)
    appointment = run_sql(
        "SELECT buyer_id, agreed_price, status FROM appointments WHERE id = :i",
        i=result.appointment_id,
    ).one()
    assert tuple(appointment) == (ELIF, 5100, "PROPOSED")


# ------------------------------------------------------------ süre aşımı
def expire_pending(auction_id):
    run_sql(
        "UPDATE backup_offers SET expires_at = now() - interval '1 minute' "
        "WHERE auction_id = :a AND status = 'PENDING'",
        a=auction_id,
    )


def test_expired_offer_cannot_be_accepted():
    expire_pending(CLOSED_AUCTION)
    with pytest.raises(OfferNotPending):
        svc().respond(SEED_PENDING_OFFER, ELIF, accept=True)
    # Süre aşımı kaydedildi; aday kalmadığı için ilan yeniden açıldı.
    assert offers(CLOSED_AUCTION)[-1].status == "EXPIRED"
    assert run_sql("SELECT status FROM listings WHERE id = 2").scalar_one() == "ACTIVE"


def test_expire_due_moves_to_next_candidate(failed_sale):
    svc().invite_next(failed_sale, SELLER)
    expire_pending(failed_sale)

    results = svc().expire_due()

    assert [r.auction_id for r in results] == [failed_sale]
    assert [(o.user_id, o.status) for o in offers(failed_sale)] == [
        (MEHMET, "EXPIRED"),
        (ELIF, "PENDING"),
    ]


def test_expire_due_ignores_offers_still_valid(failed_sale):
    svc().invite_next(failed_sale, SELLER)
    assert svc().expire_due() == []
    assert pending_count(failed_sale) == 1


# ------------------------------------------------------------ REST uçtan uca
@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_scenario_3_over_http(client, failed_sale):
    as_ = lambda uid: {"X-User-Id": str(uid)}  # noqa: E731

    r = client.get(f"/api/auctions/{failed_sale}/backup-candidates")
    assert [c["user_id"] for c in r.json()] == [MEHMET, ELIF]

    r = client.post(f"/api/auctions/{failed_sale}/backup-offers", headers=as_(MEHMET))
    assert r.status_code == 403

    r = client.post(f"/api/auctions/{failed_sale}/backup-offers", headers=as_(SELLER))
    assert r.status_code == 201
    first = r.json()["invited"]
    assert (first["user_id"], first["price"]) == (MEHMET, 11000)

    r = client.post(f"/api/backup-offers/{first['id']}/reject", headers=as_(MEHMET))
    second = r.json()["invited"]
    assert (second["user_id"], second["price"]) == (ELIF, 10500)

    r = client.post(f"/api/backup-offers/{second['id']}/accept", headers=as_(ELIF))
    assert r.status_code == 200
    appointment_id = r.json()["appointment_id"]

    r = client.get(f"/api/appointments/{appointment_id}", headers=as_(ELIF))
    assert (r.json()["buyer_id"], r.json()["agreed_price"], r.json()["status"]) == (ELIF, 10500, "PROPOSED")
