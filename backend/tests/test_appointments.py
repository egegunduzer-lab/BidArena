"""Buluşma randevusu, tek kullanımlık teslim kodu ve çift taraflı teslim onayı
(Senaryo 2, doküman 4-D ve 4-E, Issue #13)."""
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.services.appointment_service import AppointmentService
from app.services.auction_service import AuctionCloser
from app.services.errors import (
    CodeExpired,
    CodeInvalid,
    InvalidAppointmentState,
    InvalidMeetingTime,
    NotAppointmentParty,
)
from helpers import CAN_AUTO, ELIF, LIVE_AUCTION, SELLER, run_sql, set_end_in
from main import app

BUYER = CAN_AUTO        # açık artırma 1'in kazananı (11.500 TL)
PLACE = "Kadıköy Belediyesi önü"


# ------------------------------------------------------------ yardımcılar
def later(hours=24):
    return datetime.now(timezone.utc) + timedelta(hours=hours)


def svc():
    """Her çağrı kendi oturumunu açar (gerçek isteklerdeki gibi)."""
    return AppointmentService(SessionLocal())


def row(appointment_id):
    return run_sql(
        "SELECT status, location, buyer_accepted, seller_accepted, otp_hash, otp_used_at, "
        "otp_failed_attempts FROM appointments WHERE id = :i",
        i=appointment_id,
    ).one()


@pytest.fixture
def appointment_id():
    """Canlı açık artırmayı kapatır; kazanan için PROPOSED randevu açılır."""
    set_end_in(-1)
    closed = AuctionCloser().run_once().closed
    assert closed and closed[0].auction_id == LIVE_AUCTION
    return closed[0].appointment_id


def to_confirmed(aid):
    svc().propose(aid, SELLER, PLACE, later())
    return svc().accept(aid, BUYER)


def to_matched(aid):
    to_confirmed(aid)
    issued = svc().issue_code(aid, BUYER)
    return svc().verify_code(aid, SELLER, issued.code)


# ------------------------------------------------------------ yer ve saat onayı
def test_proposal_and_acceptance_confirm_appointment(appointment_id):
    view = svc().propose(appointment_id, SELLER, PLACE, later())
    assert (view.status, view.seller_accepted, view.buyer_accepted) == ("PROPOSED", True, False)

    view = svc().accept(appointment_id, BUYER)
    assert (view.status, view.buyer_accepted, view.seller_accepted) == ("CONFIRMED", True, True)
    assert view.location == PLACE


def test_counter_proposal_resets_other_side(appointment_id):
    svc().propose(appointment_id, SELLER, PLACE, later())
    view = svc().propose(appointment_id, BUYER, "Moda sahili", later(30))
    assert view.status == "PROPOSED"
    assert (view.buyer_accepted, view.seller_accepted) == (True, False)
    assert view.location == "Moda sahili"


def test_meeting_time_must_be_in_future(appointment_id):
    with pytest.raises(InvalidMeetingTime):
        svc().propose(appointment_id, SELLER, PLACE, later(-1))


def test_accept_requires_a_proposal(appointment_id):
    with pytest.raises(InvalidAppointmentState):
        svc().accept(appointment_id, BUYER)


def test_outsider_cannot_act_on_appointment(appointment_id):
    with pytest.raises(NotAppointmentParty):
        svc().propose(appointment_id, ELIF, PLACE, later())
    with pytest.raises(NotAppointmentParty):
        svc().get(appointment_id, ELIF)


def test_cannot_change_place_after_confirmation(appointment_id):
    to_confirmed(appointment_id)
    with pytest.raises(InvalidAppointmentState):
        svc().propose(appointment_id, BUYER, "Başka yer", later())


# ------------------------------------------------------------ tek kullanımlık kod
def test_code_requires_confirmed_appointment(appointment_id):
    with pytest.raises(InvalidAppointmentState):
        svc().issue_code(appointment_id, BUYER)


def test_only_buyer_gets_code_and_only_seller_verifies(appointment_id):
    to_confirmed(appointment_id)
    with pytest.raises(NotAppointmentParty):
        svc().issue_code(appointment_id, SELLER)
    issued = svc().issue_code(appointment_id, BUYER)
    with pytest.raises(NotAppointmentParty):
        svc().verify_code(appointment_id, BUYER, issued.code)


def test_only_hash_of_code_is_stored(appointment_id):
    to_confirmed(appointment_id)
    issued = svc().issue_code(appointment_id, BUYER)
    stored = row(appointment_id).otp_hash
    assert len(issued.code) == 6 and issued.code.isdigit()
    assert stored and issued.code not in stored


def test_correct_code_matches_once(appointment_id):
    to_confirmed(appointment_id)
    issued = svc().issue_code(appointment_id, BUYER)

    view = svc().verify_code(appointment_id, SELLER, issued.code)
    assert view.status == "MATCHED"
    assert row(appointment_id).otp_used_at is not None

    # Tek kullanımlık: aynı kod ikinci kez kullanılamaz.
    with pytest.raises(InvalidAppointmentState):
        svc().verify_code(appointment_id, SELLER, issued.code)


def wrong(code):
    return "000000" if code != "000000" else "111111"


def test_wrong_code_counts_attempts_and_is_saved(appointment_id):
    to_confirmed(appointment_id)
    issued = svc().issue_code(appointment_id, BUYER)

    with pytest.raises(CodeInvalid) as err:
        svc().verify_code(appointment_id, SELLER, wrong(issued.code))
    assert err.value.attempts_left == 4
    # Hata dönse de deneme sayısı veritabanına yazıldı.
    assert row(appointment_id).otp_failed_attempts == 1
    assert row(appointment_id).status == "CONFIRMED"


def test_code_is_invalidated_after_max_attempts(appointment_id):
    to_confirmed(appointment_id)
    issued = svc().issue_code(appointment_id, BUYER)
    for _ in range(5):
        with pytest.raises(CodeInvalid):
            svc().verify_code(appointment_id, SELLER, wrong(issued.code))

    # Hak bitti: doğru kod da artık kabul edilmez.
    with pytest.raises(CodeExpired):
        svc().verify_code(appointment_id, SELLER, issued.code)

    # Alıcı yeni kod alınca süreç devam eder.
    fresh = svc().issue_code(appointment_id, BUYER)
    assert svc().verify_code(appointment_id, SELLER, fresh.code).status == "MATCHED"


def test_expired_code_is_rejected(appointment_id):
    to_confirmed(appointment_id)
    issued = svc().issue_code(appointment_id, BUYER)
    run_sql("UPDATE appointments SET otp_expires_at = now() - interval '1 minute' WHERE id = :i",
            i=appointment_id)
    with pytest.raises(CodeExpired):
        svc().verify_code(appointment_id, SELLER, issued.code)


def test_new_code_replaces_old_one(appointment_id):
    to_confirmed(appointment_id)
    old = svc().issue_code(appointment_id, BUYER)
    new = svc().issue_code(appointment_id, BUYER)
    if old.code != new.code:
        with pytest.raises(CodeInvalid):
            svc().verify_code(appointment_id, SELLER, old.code)
    assert svc().verify_code(appointment_id, SELLER, new.code).status == "MATCHED"


# ------------------------------------------------------------ çift taraflı teslim onayı
def trust_events(appointment_id):
    return run_sql(
        "SELECT user_id, party, points, verified FROM trust_events WHERE appointment_id = :i",
        i=appointment_id,
    ).all()


def test_single_confirmation_does_not_complete(appointment_id):
    to_matched(appointment_id)
    view = svc().confirm_delivery(appointment_id, BUYER)
    assert view.status == "MATCHED"
    assert (view.buyer_confirmed, view.seller_confirmed) == (True, False)
    assert trust_events(appointment_id) == []


def test_both_confirmations_complete_sale(appointment_id):
    to_matched(appointment_id)
    svc().confirm_delivery(appointment_id, BUYER)
    view = svc().confirm_delivery(appointment_id, SELLER)
    assert view.status == "COMPLETED"
    events = {(e.user_id, e.party, e.points, e.verified) for e in trust_events(appointment_id)}
    assert events == {(BUYER, "BUYER", 10, True), (SELLER, "SELLER", 10, True)}


def test_repeated_confirmation_is_harmless(appointment_id):
    to_matched(appointment_id)
    svc().confirm_delivery(appointment_id, BUYER)
    view = svc().confirm_delivery(appointment_id, BUYER)
    assert view.status == "MATCHED"
    count = run_sql("SELECT count(*) FROM delivery_confirmations WHERE appointment_id = :i",
                    i=appointment_id).scalar_one()
    assert count == 1


def test_delivery_cannot_be_confirmed_before_code_match(appointment_id):
    to_confirmed(appointment_id)
    with pytest.raises(InvalidAppointmentState):
        svc().confirm_delivery(appointment_id, BUYER)


def test_simultaneous_confirmations_complete_once(appointment_id):
    """Alıcı ve satıcı aynı anda onaylar: satır kilidi sayesinde satış bir kez
    tamamlanır ve güven puanı bir kez verilir."""
    to_matched(appointment_id)
    start = threading.Barrier(2)

    def confirm(user_id):
        start.wait()
        return svc().confirm_delivery(appointment_id, user_id)

    with ThreadPoolExecutor(2) as pool:
        views = list(pool.map(confirm, (BUYER, SELLER)))

    assert row(appointment_id).status == "COMPLETED"
    assert sorted(v.status for v in views) == ["COMPLETED", "MATCHED"]
    assert len(trust_events(appointment_id)) == 2


# ------------------------------------------------------------ sonuç durumları
def disputes(appointment_id):
    return run_sql(
        "SELECT opened_by, against_user_id, type, status FROM disputes WHERE appointment_id = :i",
        i=appointment_id,
    ).all()


def meeting_passed(appointment_id):
    run_sql("UPDATE appointments SET meeting_time = now() - interval '1 hour' WHERE id = :i",
            i=appointment_id)


def test_seller_reports_buyer_no_show_after_meeting_time(appointment_id):
    to_confirmed(appointment_id)
    meeting_passed(appointment_id)
    view = svc().report_outcome(appointment_id, SELLER, "NO_SHOW_BUYER", "Gelmedi.")
    assert view.status == "NO_SHOW_BUYER"
    # Tek taraflı bildirim: uyuşmazlık açılır, otomatik ceza yok (doküman 4-G).
    assert [tuple(d) for d in disputes(appointment_id)] == [(SELLER, BUYER, "NO_SHOW", "OPEN")]
    assert trust_events(appointment_id) == []


def test_no_show_cannot_be_reported_before_meeting_time(appointment_id):
    to_confirmed(appointment_id)
    with pytest.raises(InvalidMeetingTime):
        svc().report_outcome(appointment_id, SELLER, "NO_SHOW_BUYER")


def test_only_other_side_reports_no_show(appointment_id):
    to_confirmed(appointment_id)
    meeting_passed(appointment_id)
    with pytest.raises(NotAppointmentParty):
        svc().report_outcome(appointment_id, BUYER, "NO_SHOW_BUYER")
    assert svc().report_outcome(appointment_id, BUYER, "NO_SHOW_SELLER").status == "NO_SHOW_SELLER"


def test_buyer_reports_item_mismatch_after_meeting(appointment_id):
    to_matched(appointment_id)
    view = svc().report_outcome(appointment_id, BUYER, "ITEM_MISMATCH", "Ekranda çatlak var.")
    assert view.status == "ITEM_MISMATCH"
    assert [tuple(d) for d in disputes(appointment_id)] == [(BUYER, SELLER, "ITEM_MISMATCH", "OPEN")]


def test_cancel_before_meeting(appointment_id):
    svc().propose(appointment_id, SELLER, PLACE, later())
    view = svc().report_outcome(appointment_id, BUYER, "CANCELLED")
    assert view.status == "CANCELLED"
    assert disputes(appointment_id) == []
    with pytest.raises(InvalidAppointmentState):
        svc().accept(appointment_id, SELLER)


def test_completed_sale_cannot_be_cancelled(appointment_id):
    to_matched(appointment_id)
    svc().confirm_delivery(appointment_id, BUYER)
    svc().confirm_delivery(appointment_id, SELLER)
    with pytest.raises(InvalidAppointmentState):
        svc().report_outcome(appointment_id, BUYER, "CANCELLED")


# ------------------------------------------------------------ REST uçtan uca
@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_full_flow_over_http(client, appointment_id):
    base = f"/api/appointments/{appointment_id}"
    as_buyer, as_seller = {"X-User-Id": str(BUYER)}, {"X-User-Id": str(SELLER)}

    r = client.put(f"{base}/proposal", headers=as_seller,
                   json={"location": PLACE, "meeting_time": later().isoformat()})
    assert r.status_code == 200 and r.json()["status"] == "PROPOSED"

    assert client.post(f"{base}/accept", headers=as_buyer).json()["status"] == "CONFIRMED"

    r = client.post(f"{base}/code", headers=as_buyer)
    assert r.status_code == 201
    code = r.json()["code"]

    r = client.post(f"{base}/code/verify", headers=as_seller, json={"code": wrong(code)})
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "CODE_INVALID"
    assert r.json()["detail"]["attempts_left"] == 4

    r = client.post(f"{base}/code/verify", headers=as_seller, json={"code": code})
    assert r.json()["status"] == "MATCHED"

    assert client.post(f"{base}/delivery", headers=as_buyer).json()["status"] == "MATCHED"
    assert client.post(f"{base}/delivery", headers=as_seller).json()["status"] == "COMPLETED"

    r = client.get(base, headers={"X-User-Id": str(ELIF)})
    assert r.status_code == 403
