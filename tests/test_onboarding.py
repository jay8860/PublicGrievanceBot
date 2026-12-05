"""Officer onboarding: invitation links, designation levels, hidden levels."""
from datetime import datetime, timedelta

from core import designations, invites, onboarding, service
from core.models import Officer, OfficerInviteLink, OfficerRegistration
from core.seed import ensure_seed


class Ctx:
    """Stand-in for telegram's CallbackContext (only user_data is used)."""

    def __init__(self, data):
        self.user_data = {onboarding.STATE: data}


# ---------------------------------------------------------------- the ladders
def test_designations_are_seeded_with_levels(db):
    depts = ensure_seed(db)

    pwd = [(row.name, row.level) for row in
           designations.for_department(db, depts["PWD"].id)]
    assert pwd[0] == ("Sub-Engineer", 1)
    assert pwd[-1] == ("Collector", 4)

    sbm = designations.for_department(db, depts["SBM"].id)
    assert len(sbm) == 6                                  # Safai .. CEO ZP
    assert {row.level for row in sbm} == {1, 2, 3, 4}     # 6 posts, 4 stages


def test_senior_posts_need_approval(db):
    depts = ensure_seed(db)
    by_name = {row.name: row for row in designations.for_department(db, depts["PWD"].id)}

    assert designations.needs_approval(by_name["Sub-Engineer"].level) is False
    assert designations.needs_approval(by_name["SDO"].level) is False
    assert designations.needs_approval(by_name["Executive Engineer (EE)"].level) is True
    assert designations.needs_approval(by_name["Collector"].level) is True


def test_seeding_never_overwrites_an_edited_level(db):
    depts = ensure_seed(db)
    row = designations.for_department(db, depts["PWD"].id)[0]
    row.level = 2
    db.commit()

    ensure_seed(db)                       # idempotent re-seed (every restart)
    db.refresh(row)
    assert row.level == 2


# ------------------------------------------------------------- invite links
def test_invite_link_is_scoped_limited_and_revocable(db, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "@SukmaGrievanceBot")
    depts = ensure_seed(db)

    link = invites.create(db, created_by="admin", department_id=depts["PWD"].id,
                          ttl_hours=24, max_uses=2, label="PWD drive")
    body = invites.out(link, db)

    assert body["url"] == f"https://t.me/SukmaGrievanceBot?start=inv_{link.token}"
    assert body["department"] == depts["PWD"].name
    assert body["remaining"] == 2
    assert len(link.token) >= 16                 # not guessable

    resolved, error = invites.resolve(db, f"inv_{link.token}")
    assert error == "" and resolved.id == link.id

    invites.consume(db, link, "111")
    invites.consume(db, link, "222")
    _, error = invites.resolve(db, f"inv_{link.token}")
    assert "used up" in error

    fresh = invites.create(db, created_by="admin", ttl_hours=1, max_uses=5)
    invites.revoke(db, fresh, "admin")
    _, error = invites.resolve(db, f"inv_{fresh.token}")
    assert "cancelled" in error


def test_expired_and_foreign_tokens_are_rejected(db):
    link = invites.create(db, created_by="admin", max_uses=1, ttl_hours=1)
    link.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()

    _, error = invites.resolve(db, f"inv_{link.token}")
    assert "expired" in error
    _, error = invites.resolve(db, "inv_doesnotexist")
    assert "not recognised" in error
    _, error = invites.resolve(db, "GRV-1234ABCD")
    assert "not an officer invitation" in error


def test_every_link_gets_a_distinct_token(db):
    tokens = {invites.create(db, created_by="admin").token for _ in range(5)}
    assert len(tokens) == 5


# ------------------------------------------------------------ hidden levels
def test_onboarding_stores_the_level_but_never_shows_it(db):
    depts = ensure_seed(db)
    link = invites.create(db, created_by="admin", department_id=depts["SBM"].id)
    row = next(item for item in designations.for_department(db, depts["SBM"].id)
               if item.name == "Block Coordinator (BC)")

    ctx = Ctx({"link_id": link.id, "department_id": depts["SBM"].id,
               "designation_id": row.id, "language": "hi",
               "name": "Sunita Sahu", "area": "Ward 4", "area_type": "ward"})
    body, pending = onboarding._finish(db, ctx, "555001")

    officer = db.query(Officer).filter(Officer.telegram_chat_id == "555001").one()
    assert officer.level == 2                    # BC -> stage 2, internal only
    assert officer.designation == "Block Coordinator (BC)"
    assert officer.jurisdiction_type == "ward"
    assert officer.jurisdiction_value == "Ward 4"
    assert officer.active is True and pending is False

    registration = db.get(OfficerRegistration, officer.id)
    assert registration.status == "approved"
    assert registration.language == "hi"

    assert "ब्लॉक समन्वयक" in body               # hindi label, as they chose
    assert "Level" not in body and "L2" not in body and "स्तर" not in body

    db.refresh(link)
    assert link.uses == 1


def test_senior_post_lands_as_pending(db):
    depts = ensure_seed(db)
    link = invites.create(db, created_by="admin", department_id=depts["PWD"].id)
    row = next(item for item in designations.for_department(db, depts["PWD"].id)
               if item.name == "Collector")

    ctx = Ctx({"link_id": link.id, "department_id": depts["PWD"].id,
               "designation_id": row.id, "language": "en",
               "name": "District Collector", "area": "", "area_type": "district"})
    body, pending = onboarding._finish(db, ctx, "555002")

    officer = db.query(Officer).filter(Officer.telegram_chat_id == "555002").one()
    assert pending is True
    assert officer.active is False               # nothing assigned until approved
    assert "approval" in body
    assert "dashboard" in body                   # told tickets are not in this chat
    assert "Level" not in body and "L4" not in body


def test_officer_messages_never_mention_a_level(db):
    """Designation replaces the level in every officer-facing string."""
    from core import notify

    depts = ensure_seed(db)
    officer = Officer(full_name="Anil Sahu", designation="Junior Engineer (JE)",
                      department_id=depts["PWD"].id, level=2, active=True)
    db.add(officer)
    db.commit()

    complaint = service.create_complaint(db, citizen_chat_id="cit-1",
                                         description="Pothole near the school",
                                         category_label="Road Infra")
    messages = (notify.assignment_message(complaint, officer, "PWD", "Potholes"),
                notify.reminder_message(complaint, officer),
                notify.escalation_message(complaint, officer, "TAT expired",
                                          "PWD", "Potholes"))
    for message in messages:
        assert "L2" not in message
        assert "Level" not in message
        assert "Junior Engineer (JE)" in message


# ------------------------------------------------------------------- the API
def test_api_mints_links_for_superadmin_only(db, monkeypatch):
    from fastapi.testclient import TestClient

    import api
    from core.security import create_token

    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "SukmaBot")
    depts = ensure_seed(db)
    boss = {"Authorization": f"Bearer {create_token('admin', role='superadmin')}"}
    plain = {"Authorization": f"Bearer {create_token('admin', role='admin')}"}

    with TestClient(api.app) as client:
        assert client.post("/api/v2/officer-links", headers=plain,
                           json={}).status_code == 403

        created = client.post("/api/v2/officer-links", headers=boss,
                              json={"department_id": depts["PWD"].id, "ttl_hours": 24,
                                    "max_uses": 3, "label": "PWD drive"}).json()
        assert created["url"].startswith("https://t.me/SukmaBot?start=inv_")
        assert created["department"] == depts["PWD"].name
        assert created["remaining"] == 3

        listing = client.get("/api/v2/officer-links", headers=boss).json()
        assert listing["bot_username"] == "SukmaBot"
        assert any(item["id"] == created["id"] for item in listing["items"])

        revoked = client.post(f"/api/v2/officer-links/{created['id']}/revoke",
                              headers=boss).json()
        assert revoked["revoked"] is True
        assert revoked["usable"] is False


def test_api_edits_a_link_and_changes_its_expiry(db):
    from datetime import datetime, timedelta, timezone

    from fastapi.testclient import TestClient

    import api
    from core.security import create_token

    depts = ensure_seed(db)
    boss = {"Authorization": f"Bearer {create_token('root', role='superadmin')}"}
    plain = {"Authorization": f"Bearer {create_token('admin', role='admin')}"}

    with TestClient(api.app) as client:
        created = client.post("/api/v2/officer-links", headers=boss,
                              json={"department_id": depts["PWD"].id, "ttl_hours": 24,
                                    "max_uses": 3, "label": "PWD"}).json()
        url = f"/api/v2/officer-links/{created['id']}"
        assert client.patch(url, headers=plain, json={"label": "x"}).status_code == 403

        new_expiry = datetime.now(timezone.utc) + timedelta(days=10)
        edited = client.patch(url, headers=boss, json={
            "label": "SBM drive", "department_id": depts["SBM"].id, "max_uses": 20,
            "expires_at": new_expiry.isoformat()}).json()
        assert edited["token"] == created["token"]            # same link keeps working
        assert edited["label"] == "SBM drive"
        assert edited["department"] == depts["SBM"].name
        assert edited["max_uses"] == 20
        stored = datetime.fromisoformat(edited["expires_at"].replace("Z", ""))
        assert abs((stored - new_expiry.replace(tzinfo=None)).total_seconds()) < 2

        # district-wide, then bad expiry values are refused
        assert client.patch(url, headers=boss, json={"department_id": ""}).json()[
            "department"] == "Any department"
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        assert client.patch(url, headers=boss, json={"expires_at": past}).status_code == 400
        far = (datetime.now(timezone.utc) + timedelta(days=200)).isoformat()
        assert client.patch(url, headers=boss, json={"expires_at": far}).status_code == 400

        # an expired link can be brought back by moving the date
        link = db.get(OfficerInviteLink, created["id"])
        link.expires_at = datetime.utcnow() - timedelta(days=1)
        db.commit()
        assert invites.resolve(db, f"inv_{created['token']}")[1]
        soon = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        assert client.patch(url, headers=boss, json={"expires_at": soon}).json()["usable"]
        db.expire_all()
        assert invites.resolve(db, f"inv_{created['token']}")[1] == ""

        # a revoked link stays revoked
        client.post(f"{url}/revoke", headers=boss)
        assert client.patch(url, headers=boss, json={"expires_at": soon}).status_code == 400


def test_api_deletes_a_link_and_keeps_registered_officers(db):
    from fastapi.testclient import TestClient

    import api
    from core.security import create_token

    depts = ensure_seed(db)
    boss = {"Authorization": f"Bearer {create_token('root', role='superadmin')}"}
    plain = {"Authorization": f"Bearer {create_token('admin', role='admin')}"}

    link = invites.create(db, created_by="admin", department_id=depts["PWD"].id)
    link_id, token = link.id, link.token
    row = next(item for item in designations.for_department(db, depts["PWD"].id)
               if item.level == 1)
    ctx = Ctx({"department_id": depts["PWD"].id, "designation_id": row.id,
               "language": "en", "name": "Anil Sahu", "area": "", "link_id": link_id})
    onboarding._finish(db, ctx, "555")
    officer = db.query(Officer).filter(Officer.telegram_chat_id == "555").one()

    with TestClient(api.app) as client:
        url = f"/api/v2/officer-links/{link_id}"
        assert client.delete(url, headers=plain).status_code == 403
        assert client.delete(url, headers=boss).json()["deleted"] is True
        assert client.delete(url, headers=boss).status_code == 404
        listing = client.get("/api/v2/officer-links", headers=boss).json()
        assert all(item["id"] != link_id for item in listing["items"])

    db.expire_all()
    assert db.get(Officer, officer.id) is not None                 # officer untouched
    assert db.get(OfficerRegistration, officer.id).link_id is None
    assert invites.resolve(db, f"inv_{token}")[1]                  # link no longer works

    # someone half-way through registering cannot finish on a deleted link
    ctx = Ctx({"department_id": depts["PWD"].id, "designation_id": row.id,
               "language": "en", "name": "Late Comer", "area": "", "link_id": link_id})
    body, _ = onboarding._finish(db, ctx, "556")
    assert "removed" in body
    assert db.query(Officer).filter(Officer.telegram_chat_id == "556").count() == 0


def test_api_lists_designations_and_edits_a_level(db):
    from fastapi.testclient import TestClient

    import api
    from core.security import create_token

    depts = ensure_seed(db)
    headers = {"Authorization": f"Bearer {create_token('admin', role='superadmin')}"}

    with TestClient(api.app) as client:
        rows = client.get(f"/api/v2/departments/{depts['PWD'].id}/designations",
                          headers=headers).json()
        assert [row["name"] for row in rows][0] == "Sub-Engineer"
        assert rows[-1]["needs_approval"] is True

        patched = client.patch(f"/api/v2/designations/{rows[0]['id']}",
                               headers=headers, json={"level": 2}).json()
        assert patched["level"] == 2


def test_api_approves_a_pending_registration(db):
    from fastapi.testclient import TestClient

    import api
    from core.security import create_token

    depts = ensure_seed(db)
    headers = {"Authorization": f"Bearer {create_token('admin', role='superadmin')}"}
    row = next(item for item in designations.for_department(db, depts["PWD"].id)
               if item.name == "Collector")
    ctx = Ctx({"department_id": depts["PWD"].id, "designation_id": row.id,
               "language": "en", "name": "New Collector", "area": "",
               "area_type": "district"})
    onboarding._finish(db, ctx, "555003")
    officer = db.query(Officer).filter(Officer.telegram_chat_id == "555003").one()

    with TestClient(api.app) as client:
        pending = client.get("/api/v2/officers?pending=true", headers=headers).json()
        assert [item["id"] for item in pending] == [officer.id]
        assert pending[0]["registration_status"] == "pending"

        approved = client.post(f"/api/v2/officers/{officer.id}/approve",
                               headers=headers).json()
        assert approved["active"] is True
        assert approved["registration_status"] == "approved"
        assert client.get("/api/v2/officers?pending=true", headers=headers).json() == []


# ------------------------------------------------------------- bot start-up
def test_platform_handlers_register_without_error():
    """Startup smoke: an exception here means the bot process never comes up.

    (Regression: a duplicated block inside onboarding.register_handlers raised
    NameError at boot, so the bot exited while the API kept running.)
    """
    from telegram.ext import Application

    from core import bot_hooks

    application = Application.builder().token("123456:dummy-token").build()
    bot_hooks.register_platform_handlers(application)

    groups = application.handlers
    assert groups, "no handler groups registered"
    assert all(len(handlers) > 0 for handlers in groups.values())


class _FakeMessage:
    def __init__(self):
        self.welcome = None
        self.replies = []
        self.text = ""

    async def reply_html(self, text):
        self.welcome = text

    async def reply_text(self, text, **kwargs):
        self.replies.append(text)


class _FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
        buttons = ([button.text for row in reply_markup.inline_keyboard for button in row]
                   if reply_markup else [])
        self.sent.append({"text": text, "buttons": buttons})


class _FakeQuery:
    """Counts answers so a double-answer (ignored by Telegram) is caught."""

    def __init__(self, data):
        self.data = data
        self.answers = 0
        self.alerts = []
        self.message = _FakeMessage()

    async def answer(self, text=None, show_alert=False):
        self.answers += 1
        if text and show_alert:
            self.alerts.append(text)

    async def edit_message_reply_markup(self, reply_markup=None):
        return None


class _FakeUpdate:
    def __init__(self):
        self.message = _FakeMessage()
        self.callback_query = None
        self.effective_chat = type("Chat", (), {"id": 777})()
        self.effective_user = type("User", (), {"mention_html": lambda self=None: "@citizen"})()


class _FakeContext:
    def __init__(self, args=None, bot=None):
        self.args = args or []
        self.bot = bot or _FakeBot()
        self.user_data = {}


def test_bare_start_never_opens_officer_onboarding(db):
    """A plain /start stays the citizen welcome - no officer account is begun."""
    import asyncio

    import bot

    ensure_seed(db)
    update, context = _FakeUpdate(), _FakeContext([])
    asyncio.run(bot.start(update, context))

    assert onboarding.STATE not in context.user_data
    assert update.message.welcome and "Public Grievance" in update.message.welcome


def test_invite_start_runs_onboarding_instead_of_the_welcome(db):
    import asyncio

    import bot

    ensure_seed(db)
    update, context = _FakeUpdate(), _FakeContext(["inv_unknown-token"])
    asyncio.run(bot.start(update, context))

    assert update.message.welcome is None            # citizen welcome skipped
    assert any("not recognised" in reply for reply in update.message.replies)


# ------------------------------------------------ the full onboarding sequence
def test_full_onboarding_flow_from_link_to_officer(db):
    """Regression: every tap must advance the flow (a swallowed tap looked dead)."""
    import asyncio

    depts = ensure_seed(db)
    link = invites.create(db, created_by="admin", department_id=depts["SBM"].id,
                          max_uses=3)
    bot = _FakeBot()
    context = _FakeContext([f"inv_{link.token}"], bot=bot)
    update = _FakeUpdate()

    # 1. open the link -> language buttons
    asyncio.run(onboarding.begin(update, context, context.args[0]))
    assert bot.sent[-1]["text"].startswith("<b>Welcome.</b>")
    assert set(bot.sent[-1]["buttons"]) == {"English", "हिंदी"}

    # 2. pick English -> department comes from the link, so designations show
    update.callback_query = _FakeQuery("oreg:lang:en")
    asyncio.run(onboarding.handle_callback(update, context))
    assert update.callback_query.answers == 1
    assert bot.sent[-1]["text"].startswith("Select your designation.")
    assert "Safai Karmachari" in bot.sent[-1]["buttons"]

    # 3. pick a designation -> name request
    row = designations.for_department(db, depts["SBM"].id)[0]
    update.callback_query = _FakeQuery(f"oreg:des:{row.id}")
    asyncio.run(onboarding.handle_callback(update, context))
    assert update.callback_query.answers == 1
    assert bot.sent[-1]["text"].startswith("Send your full name.")

    # 4. type the name -> area request with the district button
    update.message = _FakeMessage()
    update.message.text = "Sunita Sahu"
    asyncio.run(onboarding.handle_text(update, context))
    assert "ward, block or village" in bot.sent[-1]["text"]
    assert bot.sent[-1]["buttons"] == ["Entire district"]

    # 5. type the area -> officer created
    update.message = _FakeMessage()
    update.message.text = "Ward 4"
    asyncio.run(onboarding.handle_text(update, context))
    assert "You are registered." in update.message.replies[-1]

    officer = db.query(Officer).filter(Officer.telegram_chat_id == "777").one()
    assert officer.full_name == "Sunita Sahu"
    assert officer.designation == "Safai Karmachari"
    assert officer.level == 1
    assert officer.jurisdiction_type == "ward"
    assert officer.jurisdiction_value == "Ward 4"
    assert onboarding.STATE not in context.user_data


def test_bot_offers_only_stage_1_and_2_designations(db):
    """L3/L4 posts are dashboard-only: no button, and an old button is refused."""
    import asyncio

    depts = ensure_seed(db)
    link = invites.create(db, created_by="admin", department_id=depts["SBM"].id)
    bot = _FakeBot()
    context = _FakeContext([f"inv_{link.token}"], bot=bot)
    update = _FakeUpdate()

    asyncio.run(onboarding.begin(update, context, context.args[0]))
    update.callback_query = _FakeQuery("oreg:lang:en")
    asyncio.run(onboarding.handle_callback(update, context))
    assert set(bot.sent[-1]["buttons"]) == {"Safai Karmachari", "Cluster Coordinator (CC)",
                                            "Block Coordinator (BC)"}

    senior = next(row for row in designations.for_department(db, depts["SBM"].id)
                  if row.level == 4)
    update.callback_query = _FakeQuery(f"oreg:des:{senior.id}")
    asyncio.run(onboarding.handle_callback(update, context))
    assert context.user_data[onboarding.STATE]["step"] == "designation"
    assert context.user_data[onboarding.STATE]["designation_id"] == ""


def test_entire_district_button_creates_a_district_officer(db):
    import asyncio

    depts = ensure_seed(db)
    link = invites.create(db, created_by="admin", department_id=depts["PWD"].id)
    bot = _FakeBot()
    context = _FakeContext([f"inv_{link.token}"], bot=bot)
    update = _FakeUpdate()

    asyncio.run(onboarding.begin(update, context, context.args[0]))
    update.callback_query = _FakeQuery("oreg:lang:hi")
    asyncio.run(onboarding.handle_callback(update, context))
    row = designations.for_department(db, depts["PWD"].id)[0]
    update.callback_query = _FakeQuery(f"oreg:des:{row.id}")
    asyncio.run(onboarding.handle_callback(update, context))

    context.user_data[onboarding.STATE]["name"] = "Anil Sahu"
    context.user_data[onboarding.STATE]["step"] = "area"
    update.callback_query = _FakeQuery("oreg:area:district")
    asyncio.run(onboarding.handle_callback(update, context))

    officer = db.query(Officer).filter(Officer.telegram_chat_id == "777").one()
    assert officer.jurisdiction_type == "district"
    assert officer.jurisdiction_value == ""
    assert officer.designation == "Sub-Engineer"


def test_tap_after_a_restart_tells_the_officer_to_reopen_the_link(db):
    """user_data is memory only: after a redeploy a tap must not vanish."""
    import asyncio

    ensure_seed(db)
    update, context = _FakeUpdate(), _FakeContext([])
    update.callback_query = _FakeQuery("oreg:des:whatever")

    asyncio.run(onboarding.handle_callback(update, context))

    assert update.callback_query.answers == 1        # answered once, no crash
    assert update.callback_query.alerts
    assert "expired" in update.callback_query.alerts[0].lower()
