"""Geographical routing + duplicate grouping.

Routing order (most specific first):
    GPS radius -> village -> ward -> block -> district-wide officer

GPS radius: an officer who shared their location during onboarding covers a
circle of ``radius_km`` (default ``OFFICER_RADIUS_KM`` = 4 km). When the
complaint has GPS too, that circle is the ONLY thing that decides for this
officer - inside it is the strongest match (nearest officer first), outside it
the officer is not a candidate at all.
Officers can hold several jurisdictions via ``OfficerJurisdiction``; when more
than one L1 matches, the least-loaded available officer wins (workload
distribution) instead of "last row in the sheet wins".
"""
import logging
from datetime import datetime, timedelta
from math import asin, cos, radians, sin, sqrt
from typing import Iterable, Optional

import requests
from sqlalchemy import func
from sqlalchemy.orm import Session

from config import get_env

from .models import Complaint, Officer, OfficerJurisdiction, OfficerLocation

logger = logging.getLogger(__name__)

OPEN_STATUSES = ("NEW", "ASSIGNED", "ACKNOWLEDGED", "IN_PROGRESS", "ESCALATED", "REOPENED")
DUPLICATE_RADIUS_M = 500.0
DUPLICATE_WINDOW_HOURS = 72
DEFAULT_RADIUS_KM = float(get_env("OFFICER_RADIUS_KM", "4") or 4)
GPS_MATCH = 4                 # specificity score for "complaint inside my circle"


GEOCODER_USER_AGENT = (get_env("GEOCODER_USER_AGENT", "")
                       or "PublicGrievanceBot/1.1 (district grievance platform)")
GEOCODER_TIMEOUT_S = 6


def _nominatim(lat, lon) -> dict:
    """OpenStreetMap Nominatim. It refuses (403) placeholder contact strings such
    as an example.com address, which is why the User-Agent is configurable."""
    response = requests.get("https://nominatim.openstreetmap.org/reverse",
                            params={"format": "json", "lat": lat, "lon": lon},
                            headers={"User-Agent": GEOCODER_USER_AGENT},
                            timeout=GEOCODER_TIMEOUT_S)
    if response.status_code != 200:
        logger.warning("Nominatim reverse geocode HTTP %s", response.status_code)
        return {}
    address = (response.json() or {}).get("address", {}) or {}
    # Prefer: Suburb > Neighbourhood > Residential > Village > City District > City
    area = (address.get("suburb") or address.get("neighbourhood")
            or address.get("residential") or address.get("village")
            or address.get("city_district") or address.get("city")
            or address.get("town") or address.get("hamlet") or "")
    return {"pincode": address.get("postcode", "") or "", "area": area}


def _photon(lat, lon) -> dict:
    """Komoot Photon (OpenStreetMap data, no key) - used when Nominatim fails."""
    response = requests.get("https://photon.komoot.io/reverse",
                            params={"lat": lat, "lon": lon},
                            headers={"User-Agent": GEOCODER_USER_AGENT},
                            timeout=GEOCODER_TIMEOUT_S)
    if response.status_code != 200:
        logger.warning("Photon reverse geocode HTTP %s", response.status_code)
        return {}
    features = (response.json() or {}).get("features") or []
    if not features:
        return {}
    props = features[0].get("properties", {}) or {}
    area = (props.get("district") or props.get("locality") or props.get("city")
            or props.get("county") or props.get("name") or "")
    return {"pincode": props.get("postcode", "") or "", "area": area}


def reverse_geocode(lat, lon):
    """Lat/Lon -> {"pincode", "area"}. Nominatim first, Photon as fallback.

    Returns ``{"pincode": "", "area": ""}`` when every service fails; callers
    must cope with that (routing then relies on GPS distance, not names).
    """
    if lat is None or lon is None:
        return {"pincode": "", "area": ""}
    found = {}
    for service in (_nominatim, _photon):
        try:
            result = service(lat, lon)
        except Exception as exc:
            logger.error("Geocoding error (%s): %s", service.__name__, exc)
            continue
        if result.get("area"):
            return result
        found = found or result
    return {"pincode": found.get("pincode", ""), "area": ""}


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres."""
    if None in (lat1, lon1, lat2, lon2):
        return float("inf")
    r = 6371000.0
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * r * asin(sqrt(a))


def _jurisdiction_sets(db: Session, officer_ids: Iterable[str]) -> dict:
    rows = db.query(OfficerJurisdiction).filter(OfficerJurisdiction.officer_id.in_(list(officer_ids))).all()
    scopes: dict[str, dict] = {}
    for row in rows:
        scopes.setdefault(row.officer_id, {}).setdefault(row.scope_type, set()).add(
            (row.scope_value or "").strip().lower())
    return scopes


def _locations(db: Session, officer_ids: Iterable[str]) -> dict:
    rows = (db.query(OfficerLocation)
            .filter(OfficerLocation.officer_id.in_(list(officer_ids))).all())
    return {row.officer_id: row for row in rows}


def distance_km(location: OfficerLocation, lat, lon) -> float:
    return haversine_m(location.lat, location.lon, lat, lon) / 1000.0


def _specificity(officer: Officer, scopes: dict, ctx: dict,
                 locations: Optional[dict] = None) -> int:
    """4 = inside GPS radius, 3 = village, 2 = ward, 1 = block, 0 = district."""
    location = (locations or {}).get(officer.id)
    if location is not None and ctx.get("lat") is not None and ctx.get("lon") is not None:
        radius = location.radius_km or DEFAULT_RADIUS_KM
        return GPS_MATCH if distance_km(location, ctx["lat"], ctx["lon"]) <= radius else -1
    mine = scopes.get(officer.id, {})
    if ctx["village"] and ctx["village"] in mine.get("village", set()):
        return 3
    if ctx["ward"] and ctx["ward"] in mine.get("ward", set()):
        return 2
    if ctx["block"] and ctx["block"] in mine.get("block", set()):
        return 1
    if officer.jurisdiction_type == "district":
        return 0
    value = (officer.jurisdiction_value or "").strip().lower()
    if value and value in (ctx["village"], ctx["ward"], ctx["block"], ctx["area"]):
        return 1
    return -1


def find_officer(db: Session, *, department_id: Optional[str], level: int = 1,
                 ward: str = "", village: str = "", block: str = "", area: str = "",
                 lat: Optional[float] = None, lon: Optional[float] = None) -> Optional[Officer]:
    """Pick the responsible officer for a department/level/area."""
    if not department_id:
        return None

    candidates = (db.query(Officer)
                  .filter(Officer.department_id == department_id,
                          Officer.level == level,
                          Officer.active.is_(True),
                          Officer.available.is_(True))
                  .all())
    if not candidates:
        return None

    ctx = {
        "ward": (ward or "").strip().lower(),
        "village": (village or "").strip().lower(),
        "block": (block or "").strip().lower(),
        "area": (area or "").strip().lower(),
        "lat": lat, "lon": lon,
    }
    scopes = _jurisdiction_sets(db, [o.id for o in candidates])
    locations = _locations(db, [o.id for o in candidates])

    scored = [(o, _specificity(o, scopes, ctx, locations)) for o in candidates]
    matched = [(o, score) for o, score in scored if score >= 0]
    if not matched:
        return None          # -> caller flags the complaint for administrative review

    best_score = max(score for _, score in matched)
    shortlist = [o for o, score in matched if score == best_score]

    # Workload-aware tie-break: fewest open complaints wins.
    def open_load(officer: Officer) -> int:
        return (db.query(func.count(Complaint.id))
                .filter(Complaint.assigned_officer_id == officer.id,
                        Complaint.status.in_(OPEN_STATUSES))
                .scalar() or 0)

    if best_score == GPS_MATCH:
        # Nearest officer first; workload only breaks a tie at the same distance.
        shortlist.sort(key=lambda o: (round(distance_km(locations[o.id], lat, lon), 2),
                                      open_load(o), o.full_name or ""))
    else:
        shortlist.sort(key=lambda o: (open_load(o), o.full_name or ""))
    return shortlist[0]


def escalations_chain(db: Session, department_id: Optional[str], start_level: int) -> list[Officer]:
    """Officers at each level above ``start_level`` (used by the TAT engine)."""
    if not department_id:
        return []
    return (db.query(Officer)
            .filter(Officer.department_id == department_id,
                    Officer.level > start_level,
                    Officer.active.is_(True))
            .order_by(Officer.level.asc())
            .all())


def find_duplicate_group(db: Session, *, category_id: Optional[str], lat: Optional[float],
                         lon: Optional[float], exclude_id: Optional[str] = None) -> Optional[str]:
    """Return an existing group_id for a nearby, recent, same-category complaint.

    Submissions are **never discarded** - the new complaint is linked into the
    same group so the dashboard can show "N citizens reported this".
    """
    if not category_id or lat is None or lon is None:
        return None

    since = datetime.utcnow() - timedelta(hours=DUPLICATE_WINDOW_HOURS)
    query = (db.query(Complaint)
             .filter(Complaint.category_id == category_id,
                     Complaint.created_at >= since,
                     Complaint.lat.isnot(None),
                     Complaint.lon.isnot(None)))
    if exclude_id:
        query = query.filter(Complaint.id != exclude_id)

    for other in query.order_by(Complaint.created_at.desc()).limit(50).all():
        if haversine_m(lat, lon, other.lat, other.lon) <= DUPLICATE_RADIUS_M:
            return other.group_id or other.id
    return None
