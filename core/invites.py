"""Link-only officer onboarding.

Why links instead of a public ``/start``:

* the token is random (24 chars), so it cannot be guessed or enumerated;
* it expires, is use-limited and revocable, so one leaked link is contained;
* it can be scoped to a department, which keeps officer lists clean at scale -
  a PWD link can never produce a Municipal officer;
* every creation/redemption is audited, so "who onboarded whom" is answerable.

Deep link format understood by Telegram::

    https://t.me/<bot_username>?start=inv_<token>
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from config import get_env

from .audit import log_action
from .models import Department, OfficerInviteLink

logger = logging.getLogger(__name__)

PREFIX = "inv_"
DEFAULT_TTL_HOURS = int(get_env("OFFICER_LINK_TTL_HOURS", "72"))
DEFAULT_MAX_USES = int(get_env("OFFICER_LINK_MAX_USES", "10"))


def bot_username() -> str:
    return (get_env("TELEGRAM_BOT_USERNAME", "") or "").lstrip("@")


def build_url(token: str, username: Optional[str] = None) -> str:
    """Deep link for a token; empty when the bot username is not configured."""
    handle = username or bot_username()
    if not handle:
        return ""
    return f"https://t.me/{handle}?start={PREFIX}{token}"


def create(db: Session, *, created_by: str, department_id: Optional[str] = None,
           ttl_hours: Optional[int] = None, max_uses: Optional[int] = None,
           label: str = "") -> OfficerInviteLink:
    """Mint a link. ``department_id=None`` makes it district-wide."""
    ttl = int(ttl_hours or DEFAULT_TTL_HOURS)
    uses = int(max_uses or DEFAULT_MAX_USES)

    token = ""
    for _ in range(5):
        candidate = secrets.token_urlsafe(18).replace("-", "").replace("_", "")[:24]
        if not db.query(OfficerInviteLink.id).filter(OfficerInviteLink.token == candidate).first():
            token = candidate
            break
    if not token:
        raise RuntimeError("Could not allocate a unique invite token")

    link = OfficerInviteLink(token=token, label=label[:120], department_id=department_id,
                             max_uses=max(1, uses),
                             expires_at=datetime.utcnow() + timedelta(hours=max(1, ttl)),
                             created_by=created_by)
    db.add(link)
    log_action(db, "officer_link.create", actor_type="admin", actor_id=created_by,
               entity="officer_invite_link", entity_id=link.id,
               detail={"label": link.label, "department_id": department_id,
                       "max_uses": link.max_uses, "ttl_hours": ttl})
    db.commit()
    return link


def resolve(db: Session, payload: str) -> Tuple[Optional[OfficerInviteLink], str]:
    """Validate a ``/start`` payload. Returns (link, error message)."""
    raw = (payload or "").strip()
    if not raw.startswith(PREFIX):
        return None, "This link is not an officer invitation."
    token = raw[len(PREFIX):].strip()
    if not token:
        return None, "This link is incomplete."

    link = (db.query(OfficerInviteLink)
            .filter(OfficerInviteLink.token == token).one_or_none())
    if not link:
        return None, "This invitation link is not recognised."
    if link.revoked_at:
        return None, "This invitation link was cancelled. Ask the district office for a new one."
    if link.expires_at < datetime.utcnow():
        return None, "This invitation link has expired. Ask the district office for a new one."
    if link.uses >= link.max_uses:
        return None, "This invitation link has already been used up. Ask for a new one."
    return link, ""


def consume(db: Session, link: OfficerInviteLink, chat_id) -> None:
    """Record a use. Called once the officer has finished the questions."""
    link.uses = int(link.uses or 0) + 1
    log_action(db, "officer_link.redeem", actor_type="officer", actor_id=str(chat_id),
               entity="officer_invite_link", entity_id=link.id,
               detail={"uses": link.uses, "max_uses": link.max_uses,
                       "department_id": link.department_id})
    db.commit()


MAX_EXPIRY_DAYS = 90
_UNSET = object()


def update(db: Session, link: OfficerInviteLink, actor: str, *, label=_UNSET,
           department_id=_UNSET, max_uses=_UNSET, expires_at=_UNSET) -> OfficerInviteLink:
    """Edit a link in place (same token, so the URL already sent keeps working).

    Raises ``ValueError`` with a user-facing message on bad input. A revoked link
    stays revoked: editing is not a way to bring it back.
    """
    if link.revoked_at:
        raise ValueError("This link was revoked and cannot be edited. Create a new link.")

    changes = {}
    if label is not _UNSET:
        link.label = (label or "")[:120]
        changes["label"] = link.label
    if department_id is not _UNSET:
        link.department_id = department_id or None
        changes["department_id"] = link.department_id
    if max_uses is not _UNSET and max_uses is not None:
        uses = int(max_uses)
        used = int(link.uses or 0)
        if uses < max(1, used):
            raise ValueError(f"This link has already been used {used} time(s); "
                             f"the limit cannot be lower than that.")
        link.max_uses = uses
        changes["max_uses"] = uses
    if expires_at is not _UNSET and expires_at is not None:
        when = expires_at
        if when.tzinfo is not None:                       # store naive UTC like the rest
            when = when.astimezone(timezone.utc).replace(tzinfo=None)
        now = datetime.utcnow()
        if when <= now:
            raise ValueError("The expiry date must be in the future.")
        if when > now + timedelta(days=MAX_EXPIRY_DAYS):
            raise ValueError(f"The expiry date can be at most {MAX_EXPIRY_DAYS} days from now.")
        link.expires_at = when
        changes["expires_at"] = when.isoformat() + "Z"

    if changes:
        log_action(db, "officer_link.update", actor_type="admin", actor_id=actor,
                   entity="officer_invite_link", entity_id=link.id, detail=changes)
    db.commit()
    return link


def revoke(db: Session, link: OfficerInviteLink, actor: str) -> OfficerInviteLink:
    link.revoked_at = datetime.utcnow()
    log_action(db, "officer_link.revoke", actor_type="admin", actor_id=actor,
               entity="officer_invite_link", entity_id=link.id,
               detail={"label": link.label, "uses": link.uses})
    db.commit()
    return link


def delete(db: Session, link: OfficerInviteLink, actor: str) -> None:
    """Remove a link for good. Officers who registered through it are untouched;
    their registration just stops pointing at the link. The audit log keeps the
    record of who created, used and deleted it."""
    from .models import OfficerRegistration

    (db.query(OfficerRegistration)
       .filter(OfficerRegistration.link_id == link.id)
       .update({OfficerRegistration.link_id: None}, synchronize_session=False))
    log_action(db, "officer_link.delete", actor_type="admin", actor_id=actor,
               entity="officer_invite_link", entity_id=link.id,
               detail={"label": link.label, "uses": link.uses, "max_uses": link.max_uses,
                       "department_id": link.department_id})
    db.delete(link)
    db.commit()


def out(link: OfficerInviteLink, db: Optional[Session] = None) -> dict:
    """JSON-ready view for the dashboard."""
    department = db.get(Department, link.department_id) if (db and link.department_id) else None
    remaining = max(0, int(link.max_uses) - int(link.uses or 0))
    expired = link.expires_at < datetime.utcnow()
    return {
        "id": link.id,
        "label": link.label,
        "token": link.token,
        "url": build_url(link.token),
        "department_id": link.department_id,
        "department": department.name if department else "Any department",
        "max_uses": link.max_uses,
        "uses": link.uses,
        "remaining": remaining,
        "expires_at": link.expires_at.isoformat() + "Z",
        "created_by": link.created_by,
        "revoked": bool(link.revoked_at),
        "expired": expired,
        "usable": (not link.revoked_at) and (not expired) and remaining > 0,
    }
