"""Which official posts exist per department, and the level each one maps to.

Source: the district office's handwritten ladder (Nov 2026). Two rules:

* Only **four** escalation stages exist, so several posts can share a level
  (``PWD: Sub-Engineer -> 1``, ``SBM: CC and BC -> 2``). The officer never sees
  the number; the dashboard does.
* ``rank`` keeps the real seniority order inside the ladder, so the dashboard can
  display the posts in the order the office thinks of them.

Editing: seeded rows are admin-editable (``PATCH /api/v2/designations/{id}``);
re-seeding never overwrites an edited level.
"""
from typing import Optional

from sqlalchemy.orm import Session

from .models import DepartmentDesignation

#: Senior posts above this level need administrator approval after self-service
#: registration - an invitation link must not be enough to claim an EE/Collector
#: chair. 2 -> L1 and L2 posts activate immediately, L3/L4 wait for approval.
AUTO_APPROVE_MAX_LEVEL = 2

# department code -> [(designation, hindi name, level, rank)]
LADDERS = {
    "ELECTRICITY": [
        ("Lineman", "लाइनमैन", 1, 1),
        ("Junior Engineer (JE)", "कनिष्ठ अभियंता", 2, 2),
        ("Assistant Engineer (AE)", "सहायक अभियंता", 3, 3),
        ("Executive Engineer (EE)", "कार्यपालन अभियंता", 4, 4),
    ],
    "PWD": [
        ("Sub-Engineer", "उप अभियंता", 1, 1),
        ("SDO", "उप संभागीय अधिकारी", 2, 2),
        ("Executive Engineer (EE)", "कार्यपालन अभियंता", 3, 3),
        ("Collector", "कलेक्टर", 4, 4),
    ],
    "SBM": [
        ("Safai Karmachari", "सफ़ाई कर्मचारी", 1, 1),
        ("Cluster Coordinator (CC)", "क्लस्टर समन्वयक", 2, 2),
        ("Block Coordinator (BC)", "ब्लॉक समन्वयक", 2, 3),
        ("CEO Janpad Panchayat", "मुख्य कार्यपालन अधिकारी, जनपद पंचायत", 3, 4),
        ("District Coordinator (DC)", "ज़िला समन्वयक", 3, 5),
        ("CEO Zila Panchayat", "मुख्य कार्यपालन अधिकारी, ज़िला पंचायत", 4, 6),
    ],
    "MUNICIPAL": [
        ("Safai Karmachari", "सफ़ाई कर्मचारी", 1, 1),
        ("Sanitation Inspector", "स्वच्छता निरीक्षक", 1, 2),
        ("Health Officer", "स्वास्थ्य अधिकारी", 2, 3),
        ("Chief Municipal Officer (CMO)", "मुख्य नगर पालिका अधिकारी", 3, 4),
        ("Collector", "कलेक्टर", 4, 5),
    ],
    # Provisional ladders - the office will confirm these later (see docs).
    "PHE": [
        ("Lineman", "लाइनमैन", 1, 1),
        ("Junior Engineer (JE)", "कनिष्ठ अभियंता", 2, 2),
        ("Assistant Engineer (AE)", "सहायक अभियंता", 3, 3),
        ("Executive Engineer (EE)", "कार्यपालन अभियंता", 4, 4),
    ],
    "REVENUE": [
        ("Revenue Inspector", "राजस्व निरीक्षक", 1, 1),
        ("Nayab Tehsildar", "नायब तहसीलदार", 2, 2),
        ("Tehsildar", "तहसीलदार", 3, 3),
        ("SDM", "एसडीएम", 4, 4),
        ("Collector", "कलेक्टर", 4, 5),
    ],
}


def ensure_designations(db: Session, department_map: dict) -> int:
    """Insert any missing designation rows. Never changes an existing level."""
    created = 0
    for code, ladder in LADDERS.items():
        dept = department_map.get(code)
        if dept is None:
            continue
        for name, name_hi, level, rank in ladder:
            exists = (db.query(DepartmentDesignation.id)
                      .filter(DepartmentDesignation.department_id == dept.id,
                              DepartmentDesignation.name == name)
                      .first())
            if exists:
                continue
            db.add(DepartmentDesignation(department_id=dept.id, name=name,
                                         name_hi=name_hi, level=level, rank=rank))
            created += 1
    db.flush()
    return created


def for_department(db: Session, department_id: str, active_only: bool = True) -> list:
    query = db.query(DepartmentDesignation).filter(
        DepartmentDesignation.department_id == department_id)
    if active_only:
        query = query.filter(DepartmentDesignation.active.is_(True))
    return query.order_by(DepartmentDesignation.rank, DepartmentDesignation.name).all()


def find(db: Session, department_id: str, designation_id: str) -> Optional[DepartmentDesignation]:
    row = db.get(DepartmentDesignation, designation_id)
    if not row or not row.active or row.department_id != department_id:
        return None
    return row


def label(row: DepartmentDesignation, language: str = "en") -> str:
    """Display name in the language the officer picked in the bot."""
    if language == "hi" and (row.name_hi or "").strip():
        return row.name_hi
    return row.name


def needs_approval(level: int) -> bool:
    return int(level or 1) > AUTO_APPROVE_MAX_LEVEL
