"""Geographical routing: ward matching, no-random-assignment, workload balance."""
from core import service
from core.models import Complaint, Officer, OfficerJurisdiction
from core.seed import ensure_seed


def _officer(db, dept_id, name, level=1, jurisdiction_type="district",
             jurisdiction_value="", ward=None, available=True):
    officer = Officer(full_name=name, department_id=dept_id, level=level,
                      jurisdiction_type=jurisdiction_type,
                      jurisdiction_value=jurisdiction_value,
                      available=available, active=True)
    db.add(officer)
    db.flush()
    if ward:
        db.add(OfficerJurisdiction(officer_id=officer.id, scope_type="ward", scope_value=ward))
    db.commit()
    return officer


def test_routes_to_the_officer_of_the_matching_ward(db):
    depts = ensure_seed(db)
    pwd = depts["PWD"]
    ward_a = _officer(db, pwd.id, "Ward A Officer", jurisdiction_type="ward",
                      jurisdiction_value="Ward A", ward="Ward A")
    ward_b = _officer(db, pwd.id, "Ward B Officer", jurisdiction_type="ward",
                      jurisdiction_value="Ward B", ward="Ward B")

    complaint = service.create_complaint(db, citizen_chat_id="c-1", description="Cracked road",
                                         category_label="Road Infra", ward="Ward B")
    assert complaint.assigned_officer_id == ward_b.id
    assert complaint.assigned_officer_id != ward_a.id


def test_unconfigured_department_goes_to_review_instead_of_random_assignment(db):
    ensure_seed(db)      # MUNICIPAL has categories but no officers yet

    complaint = service.create_complaint(db, citizen_chat_id="c-2", description="Garbage pile",
                                         category_label="Sanitation", ward="Ward 4")
    assert complaint.status == "NEEDS_REVIEW"
    assert complaint.assigned_officer_id is None
    assert complaint.escalation_due_at is None


def test_unrecognised_ai_label_is_flagged_not_guessed(db):
    ensure_seed(db)
    complaint = service.create_complaint(db, citizen_chat_id="c-3", description="???",
                                         category_label="Interplanetary Teleport",
                                         ward="Ward 1")
    assert complaint.status == "NEEDS_REVIEW"
    assert complaint.category_id is None


def test_duplicate_reports_are_grouped_but_never_discarded(db):
    depts = ensure_seed(db)
    pwd = depts["PWD"]
    _officer(db, pwd.id, "PWD Officer")

    first = service.create_complaint(db, citizen_chat_id="c-4", description="Pothole",
                                     category_label="Road Infra", lat=20.1000, lon=81.1000)
    second = service.create_complaint(db, citizen_chat_id="c-5", description="Same pothole",
                                      category_label="Road Infra", lat=20.1001, lon=81.1001)
    third = service.create_complaint(db, citizen_chat_id="c-6", description="Far away pothole",
                                     category_label="Road Infra", lat=21.5000, lon=82.5000)

    assert first.id != second.id                       # both submissions preserved
    assert second.group_id == first.id                 # grouped as a duplicate
    assert third.group_id is None                      # far away -> separate
    assert db.query(Complaint).count() == 3


def test_workload_balance_prefers_the_less_loaded_officer(db):
    depts = ensure_seed(db)
    pwd = depts["PWD"]
    busy = _officer(db, pwd.id, "Busy Officer")
    idle = _officer(db, pwd.id, "Idle Officer")

    db.add(Complaint(ticket_ref="GRV-TEST-000900", citizen_chat_id="x",
                     department_id=pwd.id, status="ASSIGNED", level=1,
                     assigned_officer_id=busy.id))
    busy_second = _officer(db, pwd.id, "Busy Officer 2")
    db.add(Complaint(ticket_ref="GRV-TEST-000901", citizen_chat_id="y",
                     department_id=pwd.id, status="IN_PROGRESS", level=1,
                     assigned_officer_id=busy_second.id))
    db.commit()

    complaint = service.create_complaint(db, citizen_chat_id="c-7", description="Pothole",
                                         category_label="Road Infra")
    # busy has 1 open, busy_second has 1 open, idle has 0 -> idle wins
    assert complaint.assigned_officer_id == idle.id


# --------------------------------------------- department isolation + removal
def test_ticket_never_goes_to_another_department_even_in_the_same_ward(db):
    """AI says PWD; only an Electricity officer covers the ward -> review, not him."""
    depts = ensure_seed(db)
    _officer(db, depts["ELECTRICITY"].id, "Lineman Ward B", jurisdiction_type="ward",
             jurisdiction_value="Ward B", ward="Ward B")
    _officer(db, None, "No-department officer")

    complaint = service.create_complaint(db, citizen_chat_id="c-10", description="Pothole",
                                         category_label="Road Infra", ward="Ward B")
    assert complaint.department_id == depts["PWD"].id
    assert complaint.status == "NEEDS_REVIEW"
    assert complaint.assigned_officer_id is None


def test_each_department_gets_only_its_own_tickets(db):
    depts = ensure_seed(db)
    pwd = _officer(db, depts["PWD"].id, "PWD Sub-Engineer")
    power = _officer(db, depts["ELECTRICITY"].id, "Lineman")

    road = service.create_complaint(db, citizen_chat_id="c-11", description="Pothole",
                                    category_label="Road Infra", ward="Ward 1")
    light = service.create_complaint(db, citizen_chat_id="c-12", description="No power",
                                     category_label="Power Outage", ward="Ward 1")
    assert road.assigned_officer_id == pwd.id
    assert light.assigned_officer_id == power.id


def test_deleting_an_officer_hands_open_tickets_to_the_same_department_only(db):
    from core.models import ComplaintHistory, OfficerRegistration, TelegramMapping

    depts = ensure_seed(db)
    leaving = _officer(db, depts["PWD"].id, "Leaving Officer")
    open_ticket = service.create_complaint(db, citizen_chat_id="c-20", description="Pothole",
                                           category_label="Road Infra", ward="Ward 1")
    closed_ticket = service.create_complaint(db, citizen_chat_id="c-21", description="Pothole",
                                             category_label="Road Infra", ward="Ward 1")
    closed_ticket.status = "CLOSED"
    leaving.telegram_chat_id = "999"
    db.add(TelegramMapping(chat_id="999", officer_id=leaving.id))
    db.add(OfficerRegistration(officer_id=leaving.id, status="approved"))
    db.commit()
    assert open_ticket.assigned_officer_id == leaving.id

    # same ward, other department: must NOT receive the PWD ticket
    _officer(db, depts["ELECTRICITY"].id, "Lineman")
    successor = _officer(db, depts["PWD"].id, "Next PWD Officer")

    result = service.delete_officer(db, leaving, "admin")
    assert result == {"deleted": True, "id": result["id"], "reassigned": 1, "needs_review": 0}

    db.expire_all()
    assert db.get(Officer, result["id"]) is None
    assert db.get(Complaint, open_ticket.id).assigned_officer_id == successor.id
    closed = db.get(Complaint, closed_ticket.id)
    assert closed.assigned_officer_id is None and closed.status == "CLOSED"
    assert db.query(ComplaintHistory).filter(
        ComplaintHistory.complaint_id == closed_ticket.id).count() >= 1   # history kept
    assert db.query(TelegramMapping).filter(TelegramMapping.chat_id == "999").count() == 0
    assert db.get(OfficerRegistration, result["id"]) is None


def test_deleting_the_only_department_officer_sends_tickets_to_review(db):
    depts = ensure_seed(db)
    only = _officer(db, depts["PWD"].id, "Only PWD Officer")
    _officer(db, depts["ELECTRICITY"].id, "Lineman")
    ticket = service.create_complaint(db, citizen_chat_id="c-30", description="Pothole",
                                      category_label="Road Infra", ward="Ward 1")

    result = service.delete_officer(db, only, "admin")
    assert result["needs_review"] == 1 and result["reassigned"] == 0
    db.expire_all()
    ticket = db.get(Complaint, ticket.id)
    assert ticket.status == "NEEDS_REVIEW"
    assert ticket.assigned_officer_id is None


def test_api_deletes_officer_and_refuses_cross_department_assignment(db):
    from fastapi.testclient import TestClient

    import api
    from core.security import create_token

    depts = ensure_seed(db)
    headers = {"Authorization": f"Bearer {create_token('admin', role='admin')}"}
    pwd = _officer(db, depts["PWD"].id, "PWD Officer")
    nodept = _officer(db, None, "Floating Officer")
    power = _officer(db, depts["ELECTRICITY"].id, "Lineman")
    ticket = service.create_complaint(db, citizen_chat_id="c-40", description="Pothole",
                                      category_label="Road Infra", ward="Ward 1")
    pwd_id, nodept_id, power_id, ticket_id = pwd.id, nodept.id, power.id, ticket.id

    with TestClient(api.app) as client:
        for other in (power_id, nodept_id):
            resp = client.post(f"/api/v2/complaints/{ticket_id}/assign", headers=headers,
                               json={"officer_id": other})
            assert resp.status_code == 400

        resp = client.delete(f"/api/v2/officers/{pwd_id}", headers=headers)
        assert resp.status_code == 200 and resp.json()["needs_review"] == 1
        assert client.delete(f"/api/v2/officers/{pwd_id}", headers=headers).status_code == 404
        assert client.delete(f"/api/v2/officers/{power_id}").status_code in (401, 403)


def test_bot_reply_reports_the_platform_department(db):
    from core import bot_hooks

    depts = ensure_seed(db)
    _officer(db, depts["PWD"].id, "PWD Officer").designation = "Sub-Engineer"
    db.commit()

    routed = bot_hooks.record_complaint(citizen_chat_id="c-50",
                                        analysis={"category": "Road Infra"}, lat=None,
                                        lon=None, accuracy=None, geo_info={},
                                        photo_file_id="")
    assert routed["assigned"] is True
    assert routed["department"] == depts["PWD"].name
    assert routed["assigned_to"] == f"Sub-Engineer - {depts['PWD'].name}"

    review = bot_hooks.record_complaint(citizen_chat_id="c-51",
                                        analysis={"category": "Power Outage"}, lat=None,
                                        lon=None, accuracy=None, geo_info={},
                                        photo_file_id="")
    assert review["assigned"] is False and review["ticket"]
    assert review["department"] == depts["ELECTRICITY"].name
    assert review["assigned_to"] == "District office (review)"


# ------------------------------------------------------------ GPS radius
# Dhamtari town centre and points roughly 1.1 km (NEAR) / 0.8 km (NEARER) / 11 km east.
TOWN = (20.7070, 81.5480)
NEAR = (20.7070, 81.5585)
NEARER = (20.7070, 81.5560)   # ~0.3 km from NEAR, ~0.8 km from TOWN
FAR = (20.7070, 81.6540)


def _gps_officer(db, dept_id, name, point, radius_km=4.0):
    from core.models import OfficerLocation

    officer = _officer(db, dept_id, name, jurisdiction_type="radius")
    db.add(OfficerLocation(officer_id=officer.id, lat=point[0], lon=point[1],
                           radius_km=radius_km))
    db.commit()
    return officer


def _report(db, chat, point, label="Road Infra"):
    return service.create_complaint(db, citizen_chat_id=chat, description="Issue",
                                    category_label=label, lat=point[0], lon=point[1])


def test_complaint_inside_4km_reaches_the_gps_officer(db):
    depts = ensure_seed(db)
    officer = _gps_officer(db, depts["PWD"].id, "Town PWD", TOWN)
    complaint = _report(db, "g-1", NEAR)
    assert complaint.assigned_officer_id == officer.id


def test_complaint_outside_the_radius_does_not_reach_the_gps_officer(db):
    depts = ensure_seed(db)
    _gps_officer(db, depts["PWD"].id, "Town PWD", TOWN)
    complaint = _report(db, "g-2", FAR)                      # ~11 km away
    assert complaint.status == "NEEDS_REVIEW"
    assert complaint.assigned_officer_id is None


def test_outside_every_radius_falls_back_to_a_district_officer(db):
    depts = ensure_seed(db)
    _gps_officer(db, depts["PWD"].id, "Town PWD", TOWN)
    district = _officer(db, depts["PWD"].id, "District PWD")  # jurisdiction 'district'
    complaint = _report(db, "g-3", FAR)
    assert complaint.assigned_officer_id == district.id


def test_gps_officer_beats_a_district_officer_inside_the_radius(db):
    depts = ensure_seed(db)
    _officer(db, depts["PWD"].id, "District PWD")
    local = _gps_officer(db, depts["PWD"].id, "Town PWD", TOWN)
    assert _report(db, "g-4", NEAR).assigned_officer_id == local.id


def test_nearest_gps_officer_wins(db):
    depts = ensure_seed(db)
    _gps_officer(db, depts["PWD"].id, "Town PWD", TOWN)
    closer = _gps_officer(db, depts["PWD"].id, "East PWD", NEAR)
    assert _report(db, "g-5", NEARER).assigned_officer_id == closer.id


def test_radius_never_crosses_departments(db):
    depts = ensure_seed(db)
    _gps_officer(db, depts["ELECTRICITY"].id, "Town Lineman", TOWN)
    complaint = _report(db, "g-6", NEAR)                     # PWD ticket next to him
    assert complaint.status == "NEEDS_REVIEW"


def test_custom_radius_is_respected(db):
    depts = ensure_seed(db)
    officer = _gps_officer(db, depts["PWD"].id, "Tight PWD", TOWN, radius_km=1.0)
    assert _report(db, "g-7", NEAR).assigned_officer_id is None        # 1.1 km > 1 km
    officer_loc = officer.id
    from core.models import OfficerLocation
    db.get(OfficerLocation, officer_loc).radius_km = 2.0
    db.commit()
    assert _report(db, "g-8", NEAR).assigned_officer_id == officer.id


def test_api_edits_radius_and_shows_location(db):
    from fastapi.testclient import TestClient

    import api
    from core.security import create_token

    depts = ensure_seed(db)
    headers = {"Authorization": f"Bearer {create_token('admin', role='admin')}"}
    gps = _gps_officer(db, depts["PWD"].id, "Town PWD", TOWN)
    plain = _officer(db, depts["PWD"].id, "Desk PWD")
    gps_id, plain_id = gps.id, plain.id

    with TestClient(api.app) as client:
        body = client.patch(f"/api/v2/officers/{gps_id}", headers=headers,
                            json={"radius_km": 6}).json()
        assert body["location"]["radius_km"] == 6
        assert client.patch(f"/api/v2/officers/{gps_id}", headers=headers,
                            json={"radius_km": 0.1}).status_code == 422
        assert client.patch(f"/api/v2/officers/{plain_id}", headers=headers,
                            json={"radius_km": 5}).status_code == 400
        assert client.get(f"/api/v2/officers/{plain_id}",
                          headers=headers).json()["location"] is None


def test_deleting_a_gps_officer_removes_the_location(db):
    from core.models import OfficerLocation

    depts = ensure_seed(db)
    officer = _gps_officer(db, depts["PWD"].id, "Town PWD", TOWN)
    officer_id = officer.id
    service.delete_officer(db, officer, "admin")
    db.expire_all()
    assert db.get(OfficerLocation, officer_id) is None


# ------------------------------------------------------- reverse geocoding
class _Resp:
    def __init__(self, status, payload):
        self.status_code, self._payload = status, payload

    def json(self):
        return self._payload


def test_geocoder_falls_back_to_photon_when_nominatim_refuses(monkeypatch):
    from core import geo

    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        assert "example.com" not in kwargs["headers"]["User-Agent"]
        if "nominatim" in url:
            return _Resp(403, {})
        return _Resp(200, {"features": [{"properties": {
            "city": "Dhamtari", "postcode": "493773"}}]})

    monkeypatch.setattr(geo.requests, "get", fake_get)
    assert geo.reverse_geocode(20.707, 81.548) == {"pincode": "493773", "area": "Dhamtari"}
    assert len(calls) == 2


def test_geocoder_uses_nominatim_when_it_answers(monkeypatch):
    from core import geo

    monkeypatch.setattr(geo.requests, "get", lambda url, **kw: _Resp(200, {
        "address": {"suburb": "Ramsagarpara", "postcode": "493773"}}))
    assert geo.reverse_geocode(20.7, 81.5) == {"pincode": "493773", "area": "Ramsagarpara"}


def test_geocoder_total_failure_returns_empty(monkeypatch):
    from core import geo

    def boom(url, **kw):
        raise OSError("offline")

    monkeypatch.setattr(geo.requests, "get", boom)
    assert geo.reverse_geocode(20.7, 81.5) == {"pincode": "", "area": ""}
