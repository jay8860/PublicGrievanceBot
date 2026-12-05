"""Officer self-onboarding over Telegram (invitation-link only).

Flow:  /start inv_<token>  ->  language  ->  [department]  ->  designation
       ->  share GPS location  ->  done

* The name is taken from the officer's Telegram profile - nothing is typed.
* The area comes from the shared GPS point, reverse-geocoded with the same
  ``core.geo.reverse_geocode`` a citizen complaint uses, so officer areas and
  complaint areas match by construction.

* No generic ``/start`` path: without a valid link nothing here runs.
* Department comes from the link when the link is department-scoped, otherwise
  the officer picks it.
* The level is looked up from ``core.designations`` and written to the officer
  row only. Nothing in this module ever puts a level in a message.
* L3/L4 posts land as ``pending`` (officer inactive) and need dashboard approval,
  so an invitation link cannot be used to seize a senior chair.

State lives in ``context.user_data`` rather than a ConversationHandler: the
citizen photo/location conversation already owns those states, and a second
conversation on the same command is the classic source of "bot stopped replying"
bugs.
"""
import asyncio
import logging
from datetime import datetime

from . import designations, geo, invites
from .audit import log_action
from .db import SessionLocal
from .escalation import TELEGRAM_MAX_LEVEL
from .models import (Department, Officer, OfficerJurisdiction, OfficerLocation,
                     OfficerRegistration, TelegramMapping)

logger = logging.getLogger(__name__)


def officer_for_chat(db, chat_id):
    """Local copy (bot_hooks imports this module, so importing back would cycle)."""
    return (db.query(Officer)
            .filter(Officer.telegram_chat_id == str(chat_id), Officer.active.is_(True))
            .one_or_none())


def any_officer_for_chat(db, chat_id):
    """Includes pending (inactive) registrations, so nobody registers twice."""
    return (db.query(Officer)
            .filter(Officer.telegram_chat_id == str(chat_id))
            .one_or_none())

STATE = "officer_onboarding"
CALLBACK_PREFIX = "oreg"

TEXTS = {
    "en": {
        "language": "<b>Welcome.</b>\nPlease choose your language.",
        "department": "Select your department.",
        "designation": "Select your designation.",
        "area": ("Please share your current location so tickets from your area reach you.\n"
                 "Tap <b>📍 Share my location</b> below."),
        "location_button": "📍 Share my location",
        "location_only": ("Please tap the <b>📍 Share my location</b> button below "
                          "(use the Telegram app on your phone)."),
        "area_button": "Entire district",
        "area_radius": "{place} (within {km} km)",
        "your_location": "Around your shared location",
        "pick_from_list": "Please use the buttons above.",
        "already": "This Telegram account is already linked to an officer.",
        "pending": ("Your registration is already received and is waiting for "
                    "administrator approval."),
        "approved": ("<b>Your account is approved.</b>\nGrievance tickets for your area "
                     "will now arrive in this chat."),
        "expired": ("This registration session has expired (the bot restarted). "
                    "Please open your invitation link again."),
        "cancelled": "Registration cancelled. Open your invitation link again to restart.",
        "link_deleted": ("This invitation link was removed by the district office. "
                         "Please ask them for a new link."),
        "no_designations": "No posts are configured for this department yet. "
                           "Please contact the district office.",
        "done_active": ("<b>You are registered.</b>\n\n{name}\n{designation} · {department}\n"
                        "Area: {area}\n\n"
                        "Grievance tickets for your area will arrive in this chat. "
                        "Tap <b>Accept</b> on a ticket to take it up."),
        "done_pending": ("<b>Registration received.</b>\n\n{name}\n{designation} · {department}\n"
                         "Area: {area}\n\n"
                         "Your account is waiting for administrator approval. "
                         "You will get a message here once it is approved."),
        "done_dashboard": ("<b>You are registered.</b>\n\n{name}\n{designation} · {department}\n"
                           "Area: {area}\n\n"
                           "Tickets at your stage are handled in the district dashboard, "
                           "not in this chat. You do not need to do anything here."),
        "done_pending_dashboard": ("<b>Registration received.</b>\n\n{name}\n{designation} · "
                                   "{department}\nArea: {area}\n\n"
                                   "Your account is waiting for administrator approval. "
                                   "Tickets at your stage are handled in the district "
                                   "dashboard, not in this chat."),
        "approved_dashboard": ("<b>Your account is approved.</b>\nTickets at your stage are "
                               "handled in the district dashboard."),
    },
    "hi": {
        "language": "<b>स्वागत है।</b>\nकृपया अपनी भाषा चुनें।",
        "department": "अपना विभाग चुनें।",
        "designation": "अपना पद चुनें।",
        "area": ("कृपया अपना वर्तमान लोकेशन भेजें ताकि आपके क्षेत्र की शिकायतें आप तक पहुँचें।\n"
                 "नीचे <b>📍 मेरा लोकेशन भेजें</b> दबाएँ।"),
        "location_button": "📍 मेरा लोकेशन भेजें",
        "location_only": ("कृपया नीचे दिया <b>📍 मेरा लोकेशन भेजें</b> बटन दबाएँ "
                          "(फ़ोन के टेलीग्राम ऐप से)।"),
        "area_button": "पूरा ज़िला",
        "area_radius": "{place} ({km} कि.मी. के दायरे में)",
        "your_location": "आपके भेजे गए लोकेशन के आसपास",
        "pick_from_list": "कृपया ऊपर दिए बटनों का उपयोग करें।",
        "already": "यह टेलीग्राम खाता पहले से किसी अधिकारी से जुड़ा है।",
        "pending": ("आपका पंजीकरण प्राप्त हो चुका है और प्रशासक की स्वीकृति की "
                    "प्रतीक्षा में है।"),
        "approved": ("<b>आपका खाता स्वीकृत हो गया है।</b>\nआपके क्षेत्र की शिकायतें "
                     "अब इसी चैट में आएँगी।"),
        "expired": ("यह पंजीकरण सत्र समाप्त हो गया है (बॉट फिर से चालू हुआ)। "
                    "कृपया अपना आमंत्रण लिंक दोबारा खोलें।"),
        "cancelled": "पंजीकरण रद्द किया गया। दोबारा शुरू करने के लिए अपना लिंक खोलें।",
        "link_deleted": ("यह आमंत्रण लिंक ज़िला कार्यालय द्वारा हटा दिया गया है। "
                         "कृपया उनसे नया लिंक माँगें।"),
        "no_designations": "इस विभाग के पद अभी तय नहीं हैं। कृपया ज़िला कार्यालय से संपर्क करें।",
        "done_active": ("<b>आपका पंजीकरण हो गया।</b>\n\n{name}\n{designation} · {department}\n"
                        "क्षेत्र: {area}\n\n"
                        "आपके क्षेत्र की शिकायतें इसी चैट में आएँगी। "
                        "टिकट पर <b>स्वीकार करें</b> दबाएँ।"),
        "done_pending": ("<b>पंजीकरण प्राप्त हुआ।</b>\n\n{name}\n{designation} · {department}\n"
                         "क्षेत्र: {area}\n\n"
                         "आपका खाता प्रशासक की स्वीकृति की प्रतीक्षा में है। "
                         "स्वीकृति के बाद यहाँ संदेश आएगा।"),
        "done_dashboard": ("<b>आपका पंजीकरण हो गया।</b>\n\n{name}\n{designation} · {department}\n"
                           "क्षेत्र: {area}\n\n"
                           "आपके स्तर की शिकायतें ज़िला डैशबोर्ड पर देखी जाती हैं, "
                           "इस चैट में नहीं। यहाँ आपको कुछ करने की आवश्यकता नहीं है।"),
        "done_pending_dashboard": ("<b>पंजीकरण प्राप्त हुआ।</b>\n\n{name}\n{designation} · "
                                   "{department}\nक्षेत्र: {area}\n\n"
                                   "आपका खाता प्रशासक की स्वीकृति की प्रतीक्षा में है। "
                                   "आपके स्तर की शिकायतें ज़िला डैशबोर्ड पर देखी जाती हैं, "
                                   "इस चैट में नहीं।"),
        "approved_dashboard": ("<b>आपका खाता स्वीकृत हो गया है।</b>\nआपके स्तर की शिकायतें "
                               "ज़िला डैशबोर्ड पर देखी जाती हैं।"),
    },
}

AREA_TYPES = (("ward", "ward"), ("block", "block"), ("village", "village"))


def text(language: str, key: str, **kwargs) -> str:
    bundle = TEXTS.get(language) or TEXTS["en"]
    template = bundle.get(key) or TEXTS["en"][key]
    return template.format(**kwargs) if kwargs else template


def state(context):
    return (context.user_data or {}).get(STATE)


def _clear(context) -> None:
    (context.user_data or {}).pop(STATE, None)


def _area_type(value: str) -> str:
    lowered = (value or "").lower()
    for keyword, scope in AREA_TYPES:
        if keyword in lowered:
            return scope
    return "village"


def _language_of(db, chat_id) -> str:
    officer = any_officer_for_chat(db, chat_id)
    if officer:
        registration = db.get(OfficerRegistration, officer.id)
        if registration and registration.language in TEXTS:
            return registration.language
    return "en"


# --------------------------------------------------------------------- helpers
def _keyboard(options, prefix):
    """[[InlineKeyboardButton]] two per row."""
    from telegram import InlineKeyboardButton

    rows, row = [], []
    for label, data in options:
        row.append(InlineKeyboardButton(label, callback_data=f"{CALLBACK_PREFIX}:{prefix}:{data}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def _department_options(db):
    rows = (db.query(Department)
            .filter(Department.active.is_(True))
            .order_by(Department.code).all())
    return [(dept.name, dept.id) for dept in rows]


def _telegram_designation(row) -> bool:
    """Only stage 1-2 posts register over Telegram; L3/L4 are dashboard-only."""
    return row is not None and int(row.level or 1) <= TELEGRAM_MAX_LEVEL


def _designations_text(db, department_id, language):
    rows = designations.for_department(db, department_id)
    return [(designations.label(row, language), row.id)
            for row in rows if _telegram_designation(row)]


def _next_step(db, state_dict, context, chat_id, language):
    """Send the prompt for whatever ``state_dict['step']`` says comes next."""
    step = state_dict.get("step")
    if step == "language":
        return _send(db, None, language, "language", context, chat_id,
                     options=[("English", "en"), ("हिंदी", "hi")], prefix="lang")
    if step == "department":
        return _send(db, None, language, "department", context, chat_id,
                     options=_department_options(db), prefix="dept")
    if step == "designation":
        options = _designations_text(db, state_dict["department_id"], language)
        if not options:
            return _send(db, None, language, "no_designations", context, chat_id)
        return _send(db, None, language, "designation", context, chat_id,
                     options=options, prefix="des")
    if step == "area":
        return _send(db, None, language, "area", context, chat_id,
                     reply_markup=location_keyboard(language))
    return None


def location_keyboard(language):
    """Reply keyboard with Telegram's built-in "send my GPS location" button."""
    from telegram import KeyboardButton, ReplyKeyboardMarkup

    return ReplyKeyboardMarkup(
        [[KeyboardButton(text(language, "location_button"), request_location=True)]],
        resize_keyboard=True, one_time_keyboard=True)


def _remove_keyboard():
    from telegram import ReplyKeyboardRemove

    return ReplyKeyboardRemove()


def telegram_name(user) -> str:
    """Officer name straight from the Telegram profile (first + last name)."""
    if user is None:
        return "Officer"
    name = " ".join(f"{getattr(user, 'first_name', '') or ''} "
                    f"{getattr(user, 'last_name', '') or ''}".split())
    if not name:
        name = (getattr(user, "username", "") or "").strip()
    return (name or "Officer")[:120]


async def _send(db, message, language, key, context, chat_id, options=None, prefix="",
                reply_markup=None, **kwargs):
    """Send one onboarding prompt (inline buttons, or a given reply keyboard)."""
    from telegram import InlineKeyboardMarkup

    markup = InlineKeyboardMarkup(_keyboard(options, prefix)) if options else reply_markup
    body = text(language, key, **kwargs)
    if message is not None:
        await message.reply_text(body, parse_mode="HTML", reply_markup=markup)
    else:
        await context.bot.send_message(chat_id=chat_id, text=body, parse_mode="HTML",
                                       reply_markup=markup)
    return markup


def _finish(db, context, chat_id) -> tuple[str, bool]:
    """Create the officer + registration. Returns (reply text, is_pending)."""
    data = state(context) or {}
    designation = designations.find(db, data.get("department_id"), data.get("designation_id"))
    department = db.get(Department, data.get("department_id")) if data.get("department_id") else None
    if not designation or not department:
        return text(data.get("language", "en"), "no_designations"), False

    pending = designations.needs_approval(designation.level)
    link = db.get(invites.OfficerInviteLink, data.get("link_id")) if data.get("link_id") else None
    if data.get("link_id") and link is None:
        # The link was deleted from the dashboard while this officer was mid-way.
        return text(data.get("language", "en"), "link_deleted"), False

    area = (data.get("area") or "").strip()
    has_gps = data.get("lat") is not None and data.get("lon") is not None
    if has_gps:
        # GPS decides coverage: a circle around the shared point (see core.geo).
        jurisdiction_type = "radius"
    else:
        jurisdiction_type = "district" if not area else data.get("area_type", "village")

    officer = Officer(
        full_name=data.get("name", ""),
        designation=designation.name,
        department_id=department.id,
        level=designation.level,                 # stored, never displayed to them
        jurisdiction_type=jurisdiction_type,
        jurisdiction_value=area,
        telegram_chat_id=str(chat_id),
        telegram_linked_at=datetime.utcnow(),
        active=not pending,
    )
    db.add(officer)
    db.flush()

    if has_gps:
        db.add(OfficerLocation(officer_id=officer.id, lat=float(data["lat"]),
                               lon=float(data["lon"]), radius_km=geo.DEFAULT_RADIUS_KM))
    if area:
        # Area name as a fallback for complaints that arrive without GPS.
        db.add(OfficerJurisdiction(officer_id=officer.id,
                                   scope_type=data.get("area_type") or _area_type(area),
                                   scope_value=area))
    db.add(TelegramMapping(chat_id=str(chat_id), officer_id=officer.id))
    db.add(OfficerRegistration(officer_id=officer.id,
                               link_id=link.id if link else None,
                               language=data.get("language", "en"),
                               status="pending" if pending else "approved",
                               reviewed_at=None if pending else datetime.utcnow(),
                               reviewed_by="" if pending else "auto"))
    if link is not None:
        invites.consume(db, link, chat_id)
    log_action(db, "officer.self_register", actor_type="officer", actor_id=str(chat_id),
               entity="officer", entity_id=officer.id,
               detail={"designation": designation.name, "level": designation.level,
                       "department_id": department.id, "pending": pending,
                       "link_id": link.id if link else None,
                       "lat": data.get("lat"), "lon": data.get("lon")})
    db.commit()

    language = data.get("language", "en")
    if pending and designation.level > TELEGRAM_MAX_LEVEL:
        key = "done_pending_dashboard"
    elif pending:
        key = "done_pending"
    elif designation.level > TELEGRAM_MAX_LEVEL:
        # L3/L4 never receive tickets in Telegram - say so instead of promising
        # assignments that will never arrive here.
        key = "done_dashboard"
    else:
        key = "done_active"
    body = text(language, key, name=officer.full_name,
                designation=designations.label(designation, language),
                department=department.name,
                area=_area_label(language, area, has_gps))
    return body, pending


def _area_label(language, area, has_gps) -> str:
    if not has_gps:
        return area or text(language, "area_button")
    km = f"{geo.DEFAULT_RADIUS_KM:g}"
    return text(language, "area_radius", place=area or text(language, "your_location"), km=km)


# ----------------------------------------------------------------- entry points
async def begin(update, context, payload: str) -> bool:
    """Handle ``/start inv_<token>``. Returns True when it took the message."""
    db = SessionLocal()
    try:
        chat_id = update.effective_chat.id
        message = update.message
        language = _language_of(db, chat_id)

        existing = any_officer_for_chat(db, chat_id)
        if existing:
            key = "already" if existing.active else "pending"
            await _send(db, message, language, key, context, chat_id)
            return True

        link, error = invites.resolve(db, payload)
        if error:
            await message.reply_text(error, parse_mode="HTML")
            return True

        context.user_data[STATE] = {
            "link_id": link.id,
            "department_id": link.department_id or "",
            "step": "language",
            "language": "",
            "designation_id": "",
            "name": telegram_name(getattr(update, "effective_user", None)),
            "area": "",
            "lat": None,
            "lon": None,
            "area_type": "",
        }
        await _next_step(db, state(context), context, chat_id, "en")
        return True
    except Exception as exc:
        logger.error("Officer onboarding start failed: %s", exc)
        return False
    finally:
        db.close()


async def handle_callback(update, context) -> None:
    """Inline-keyboard choices: language, department, designation, area.

    Every branch answers the callback exactly once (Telegram ignores a second
    answer, which used to make a rejected tap look like the bot had died). If the
    session state is gone - a redeploy restarts the bot and clears ``user_data`` -
    the officer is told to reopen the link instead of the tap vanishing.
    """
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 3 or parts[0] != CALLBACK_PREFIX:
        await query.answer()
        return

    data = state(context)
    if not data:
        await query.answer(text("en", "expired"), show_alert=True)
        return

    action, value = parts[1], parts[2]
    db = SessionLocal()
    try:
        chat_id = update.effective_chat.id
        language = data.get("language") or "en"

        if action == "lang" and value in TEXTS:
            data["language"] = language = value
            data["step"] = "designation" if data.get("department_id") else "department"
        elif action == "dept":
            dept = db.get(Department, value)
            if not dept or not dept.active:
                await query.answer(text(language, "pick_from_list"), show_alert=True)
                return
            data["department_id"] = dept.id
            data["designation_id"] = ""
            data["step"] = "designation"
        elif action == "des":
            row = designations.find(db, data.get("department_id") or "", value)
            if not _telegram_designation(row):   # also blocks taps on an old L3/L4 button
                await query.answer(text(language, "pick_from_list"), show_alert=True)
                return
            data["designation_id"] = row.id
            data["step"] = "area"
        else:
            await query.answer()
            return

        await query.answer()
        context.user_data[STATE] = data
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        await _next_step(db, data, context, chat_id, language)
    except Exception as exc:
        logger.error("Officer onboarding callback failed: %s", exc)
        try:
            await query.answer("Something went wrong - please open your link again.",
                               show_alert=True)
        except Exception:
            pass
    finally:
        db.close()


async def handle_text(update, context) -> bool:
    """Typed text while an onboarding run is open: nothing is typed any more,
    so point the officer at the right button instead of going silent."""
    data = state(context)
    message = update.message
    if not data or message is None:
        return False
    if not " ".join((message.text or "").split()):
        return False

    language = data.get("language") or "en"
    if data.get("step") == "area":
        await message.reply_text(text(language, "location_only"), parse_mode="HTML",
                                 reply_markup=location_keyboard(language))
        return True
    await message.reply_text(text(language, "pick_from_list"), parse_mode="HTML")
    return True


async def handle_location(update, context) -> bool:
    """GPS location shared from the 📍 button: resolve the area and register."""
    data = state(context)
    message = update.message
    if not data or message is None or message.location is None:
        return False
    language = data.get("language") or "en"
    if data.get("step") != "area":
        await message.reply_text(text(language, "pick_from_list"), parse_mode="HTML")
        return True

    lat, lon = message.location.latitude, message.location.longitude
    try:
        found = await asyncio.to_thread(geo.reverse_geocode, lat, lon)
    except Exception as exc:                  # geocoding must never block registration
        logger.error("Officer location lookup failed: %s", exc)
        found = {}
    area = (found or {}).get("area", "").strip()
    if area.lower() == "unknown area":
        area = ""                    # no name; coverage still comes from the GPS radius

    data["lat"], data["lon"] = lat, lon
    data["area"] = area
    data["area_type"] = _area_type(area) if area else "district"
    context.user_data[STATE] = data

    db = SessionLocal()
    try:
        body, _pending = _finish(db, context, update.effective_chat.id)
        _clear(context)
        await message.reply_text(body, parse_mode="HTML", reply_markup=_remove_keyboard())
        return True
    except Exception as exc:
        logger.error("Officer onboarding location failed: %s", exc)
        await message.reply_text("Something went wrong - please open your link again.",
                                 reply_markup=_remove_keyboard())
        _clear(context)
        return True
    finally:
        db.close()


async def cancel(update, context) -> None:
    """Abandon a half-finished registration."""
    data = state(context)
    language = (data or {}).get("language") or "en"
    _clear(context)
    await update.message.reply_text(text(language, "cancelled"), parse_mode="HTML",
                                    reply_markup=_remove_keyboard())


def register_handlers(application) -> None:
    """Attach the onboarding handlers (link-only; never on a bare /start)."""
    from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler, filters

    application.add_handler(
        CallbackQueryHandler(handle_callback, pattern=rf"^{CALLBACK_PREFIX}:"), group=2)
    application.add_handler(CommandHandler("cancel", cancel), group=2)
    # Text answers, group 2: the citizen conversation (group 0) and the legacy
    # invitation-code handler (group 1) keep priority; this only reacts while an
    # onboarding run is actually open in user_data.
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text), group=2)
    # GPS answer. Group 3 so it never competes with the text handler above; the
    # citizen conversation (group 0) only takes a location inside its own state.
    application.add_handler(MessageHandler(filters.LOCATION, handle_location), group=3)
