"""Candidate profile for portal form filling."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from docbuilder.candidate import candidate_name, default_email, default_phone
from docbuilder.config import CandidateProfileConfig, load_config

_STANDARD_KEYS = frozenset(
    {
        "name",
        "gender",
        "education",
        "email",
        "phone",
        "linkedin_url",
        "location",
        "field_mappings",
    }
)

_BUILTIN_PATTERNS: Dict[str, List[str]] = {
    "first_name": ["first name", "given name", "legal first", "fname", "forename"],
    "last_name": ["last name", "family name", "surname", "legal last", "lname"],
    "full_name": ["full name", "legal name", "your name", "candidate name", "name"],
    "email": ["email", "e-mail", "email address"],
    "phone": ["phone", "mobile", "telephone", "cell", "contact number"],
    "linkedin_url": ["linkedin", "linked in", "profile url", "professional profile"],
    "location": ["location", "city", "address", "where are you located", "current location"],
    "education": [
        "education",
        "degree",
        "university",
        "college",
        "school",
        "field of study",
        "highest degree",
    ],
    "gender": ["gender", "sex"],
    "willingness_to_travel": ["willing to travel", "willingness to travel", "travel", "travel required"],
    "willingness_to_relocate": ["willing to relocate", "relocation", "relocate", "open to relocation"],
    "can_start_immediately": [
        "start immediately",
        "available to start",
        "earliest start",
        "when can you start",
        "start date",
    ],
}


def _split_name(full: str) -> tuple[str, str]:
    parts = (full or "").strip().split()
    if not parts:
        return "Candidate", "User"
    if len(parts) == 1:
        return parts[0], parts[0]
    return parts[0], " ".join(parts[1:])


@dataclass(frozen=True)
class CandidateProfile:
    """Resolved applicant fields used by portal adapters."""

    full_name: str
    first_name: str
    last_name: str
    email: str
    phone: str
    gender: str
    education: str
    linkedin_url: str
    location: str
    extra_fields: Dict[str, str] = field(default_factory=dict)
    field_mappings: Dict[str, List[str]] = field(default_factory=dict)

    def patterns_for(self, key: str) -> List[str]:
        custom = self.field_mappings.get(key) or self.field_mappings.get(key.lower())
        base = list(_BUILTIN_PATTERNS.get(key.lower(), []))
        norm_key = key.lower()
        if norm_key not in _BUILTIN_PATTERNS:
            human = key.replace("_", " ").replace("-", " ").strip().lower()
            if human:
                base.append(human)
        if custom:
            base = list(custom) + base
        return list(dict.fromkeys(p for p in base if p.strip()))


def load_candidate_profile() -> CandidateProfile:
    """Merge ``docbuilder.json`` ``candidate_profile`` with env fallbacks."""

    cfg = load_config()
    block: Optional[CandidateProfileConfig] = cfg.candidate_profile
    raw: Dict[str, object] = block.model_dump() if block else {}

    full = (block.name if block and block.name else None) or candidate_name()
    first, last = _split_name(full)
    email = (block.email if block and block.email else None) or default_email()
    phone = (block.phone if block and block.phone else None) or default_phone()
    gender = (block.gender if block and block.gender else None) or "Male"
    education = (
        (block.education if block and block.education else None)
        or "Bachelor of Engineering, Computer Science"
    )
    linkedin = (block.linkedin_url if block and block.linkedin_url else None) or ""
    location = (block.location if block and block.location else None) or ""

    mappings: Dict[str, List[str]] = {}
    if block and block.field_mappings:
        mappings = {str(k): list(v) for k, v in block.field_mappings.items()}

    extra: Dict[str, str] = {}
    for key, val in raw.items():
        if key in _STANDARD_KEYS or val is None:
            continue
        if isinstance(val, (str, int, float, bool)):
            extra[str(key)] = str(val).strip()

    return CandidateProfile(
        full_name=full.strip(),
        first_name=first,
        last_name=last,
        email=email.strip(),
        phone=phone.strip(),
        gender=gender.strip(),
        education=education.strip(),
        linkedin_url=linkedin.strip(),
        location=location.strip(),
        extra_fields=extra,
        field_mappings=mappings,
    )
