"""Deterministic eligibility matching engine for Searchfyi."""

from __future__ import annotations

import json
import re
from typing import Any

from searchfyi.db import parse_json_field

STATUS_ORDER = {
    "Potential Match": 0,
    "Partially Matched": 1,
    "Needs Verification": 2,
    "Not Eligible": 3,
}

BENEFIT_TO_CATEGORIES = {
    "govt_schemes": {"government-schemes"},
    "grants": {"grants-funding"},
    "loans": {"business-loans"},
    "startup_credits": {"startup-credits"},
    "ai_credits": {"ai-credits"},
    "cloud_credits": {"cloud-credits"},
    "software_discounts": {"software-discounts"},
    "accelerators": {"accelerators-incubators"},
}


def evaluate_opportunity(profile: dict[str, Any], opp: dict[str, Any]) -> dict[str, Any]:
    """Deterministically evaluate a founder profile against an opportunity's verified rules."""
    reasons: list[str] = []
    missing: list[str] = []
    hard_fail: list[str] = []
    needs_verify: list[str] = []
    score = 50.0

    country = (profile.get("country") or "IN").upper().strip()
    state = (profile.get("state") or "").strip().lower()
    stage = (profile.get("stage") or "").strip().lower()
    reg_status = (profile.get("registration_status") or "unregistered").strip().lower()
    age_years = profile.get("company_age_years")
    dpiit = bool(profile.get("dpiit_recognized"))
    udyam = bool(profile.get("udyam_registered"))
    funding_usd = profile.get("funding_raised_usd")
    social_cat = (profile.get("social_category") or "unspecified").strip().lower()
    is_woman = bool(profile.get("is_woman_founder"))
    family_income = profile.get("annual_family_income_inr")
    req_benefits = set(parse_json_field(profile.get("required_benefits_json"), []))
    industry = (profile.get("industry") or "").strip().lower()

    # 1. Geography check
    countries = parse_json_field(opp.get("countries_json"), [])
    india_ok = bool(opp.get("india_eligible"))
    if country == "IN":
        if india_ok or "IN" in countries or "GLOBAL" in countries or not countries:
            reasons.append("Available for Indian founders / entities")
            score += 10
        else:
            hard_fail.append(f"Restricted to {', '.join(countries) or opp.get('regions_text')}; India not listed")
    else:
        if "GLOBAL" in countries or country in countries or not countries:
            reasons.append(f"Available in {country}")
            score += 10
        else:
            hard_fail.append(f"Restricted to {', '.join(countries) or opp.get('regions_text')}")

    # State-specific scheme check (only when scheme title/regions clearly targets a specific state)
    regions_text = (opp.get("regions_text") or "").lower()
    if state and regions_text and "india" not in regions_text and "global" not in regions_text:
        if state in regions_text:
            reasons.append(f"Active in your state ({profile.get('state')})")
            score += 8
        elif any(st in regions_text for st in ["andhra pradesh", "maharashtra", "tamil nadu", "uttar pradesh", "karnataka", "kerala", "bihar", "odisha", "rajasthan", "telangana"]):
            needs_verify.append(f"Regional scope: {opp.get('regions_text')}")

    # 2. Social category / marginalized founder rules (strictly from verified scheme fields)
    social_allowed = [s.lower() for s in parse_json_field(opp.get("social_categories_json"), [])]
    if social_allowed:
        founder_cats = set()
        if social_cat and social_cat not in ("", "unspecified", "prefer_not_to_say"):
            founder_cats.add(social_cat)
        if is_woman:
            founder_cats.add("women")

        if not founder_cats:
            needs_verify.append(
                f"Requires verification of social/founder category ({', '.join(c.upper() for c in social_allowed)})"
            )
        elif founder_cats & set(social_allowed):
            matched_c = sorted(founder_cats & set(social_allowed))
            reasons.append(f"Tailored for {', '.join(c.upper() for c in matched_c)} entrepreneur category")
            score += 22
        else:
            hard_fail.append(
                f"Restricted to {', '.join(c.upper() for c in social_allowed)} beneficiaries"
            )

    # 3. Annual family income limit (e.g. NSFDC <= ₹5,00,000)
    income_limit = opp.get("income_limit_inr")
    if income_limit is not None:
        if family_income is None or family_income == "":
            needs_verify.append(f"Confirm annual family income is ≤ ₹{int(income_limit):,}")
        else:
            try:
                inc_val = float(family_income)
                if inc_val <= float(income_limit):
                    reasons.append(f"Meets annual family income limit (≤ ₹{int(income_limit):,})")
                    score += 12
                else:
                    hard_fail.append(f"Annual family income exceeds scheme limit of ₹{int(income_limit):,}")
            except (TypeError, ValueError):
                needs_verify.append(f"Confirm annual family income is ≤ ₹{int(income_limit):,}")

    # 4. Registration / DPIIT / Udyam checks
    if opp.get("dpiit_required"):
        if dpiit:
            reasons.append("Meets DPIIT Startup Recognition requirement")
            score += 12
        elif reg_status == "unregistered":
            missing.append("Requires business incorporation & DPIIT Startup Recognition")
        else:
            missing.append("Requires DPIIT Startup Recognition certificate")

    if opp.get("udyam_required"):
        if udyam:
            reasons.append("Meets Udyam / MSME registration requirement")
            score += 10
        elif reg_status == "unregistered":
            missing.append("Requires Udyam MSME registration (available post-setup)")
        else:
            missing.append("Requires Udyam registration for MSME benefits")

    reg_req = opp.get("registration_required")
    if reg_req == 1 and not opp.get("dpiit_required") and not opp.get("udyam_required"):
        if reg_status == "unregistered":
            missing.append("Requires registered / incorporated business entity")
        else:
            reasons.append("Meets incorporated / registered business entity requirement")
            score += 6
    elif reg_req == 0:
        if reg_status == "unregistered":
            reasons.append("Accessible to unregistered / aspiring founders without incorporation")
            score += 14
        else:
            reasons.append("Open to individuals as well as registered ventures")
            score += 5

    # 5. Partner / Investor backing check (e.g. startupcredits.fyi / startupperks)
    if opp.get("partner_required"):
        if funding_usd is not None and float(funding_usd) > 0:
            reasons.append("Prior funding aligns with partner-backed tier requirements")
            score += 6
        else:
            missing.append("Requires referral/backing from an affiliated VC, incubator, or accelerator")
    else:
        if reg_status == "unregistered" and opp.get("category_slug") in ("ai-credits", "cloud-credits", "startup-credits", "software-discounts"):
            reasons.append("Direct self-serve application (no VC or accelerator referral needed)")
            score += 8

    # 6. Funding raised cap
    max_fund = opp.get("max_funding_usd")
    if max_fund is not None and funding_usd is not None and funding_usd != "":
        try:
            if float(funding_usd) <= float(max_fund):
                reasons.append(f"Within prior funding cap (≤ ₹{int(float(max_fund) * 85):,})")
                score += 6
            else:
                hard_fail.append(f"Prior funding exceeds cap of ₹{int(float(max_fund) * 85):,}")
        except (TypeError, ValueError):
            pass

    # 7. Company age cap
    max_age = opp.get("max_age_years")
    if max_age is not None and age_years is not None and age_years != "":
        try:
            if float(age_years) <= float(max_age):
                reasons.append(f"Within company age limit (≤ {max_age:g} years)")
                score += 6
            else:
                hard_fail.append(f"Company age exceeds {max_age:g}-year limit")
        except (TypeError, ValueError):
            pass

    # 8. Stage alignment
    stages = [s.lower() for s in parse_json_field(opp.get("stages_json"), [])]
    if stages and stage:
        if stage in stages:
            reasons.append(f"Aligned with your startup stage ({stage.title()})")
            score += 8
        else:
            missing.append(f"Typically targets stage(s): {', '.join(s.title() for s in stages)}")

    # 9. Benefit preference & industry relevance boost
    if req_benefits:
        desired_cats: set[str] = set()
        for b in req_benefits:
            desired_cats |= BENEFIT_TO_CATEGORIES.get(b, set())
        if opp.get("category_slug") in desired_cats:
            reasons.append("Matches your requested support category")
            score += 12

    if industry:
        hay = " ".join([
            opp.get("name") or "",
            opp.get("short_description") or "",
            opp.get("full_description") or "",
            " ".join(parse_json_field(opp.get("sector_tags_json"), [])),
        ]).lower()
        tokens = [t for t in re.split(r"[\s,/&]+", industry) if len(t) > 2]
        if any(t in hay for t in tokens):
            reasons.append(f"Relevant to your industry ({profile.get('industry')})")
            score += 8

    # Final deterministic classification
    if hard_fail:
        status = "Not Eligible"
        score = max(0.0, score - 55.0)
    elif missing:
        status = "Partially Matched"
        score = max(25.0, min(84.0, score - 10.0 * len(missing)))
    elif needs_verify:
        status = "Needs Verification"
        score = max(35.0, min(88.0, score - 5.0 * len(needs_verify)))
    else:
        status = "Potential Match"
        score = min(100.0, max(60.0, score))

    if not reasons and status != "Not Eligible":
        reasons.append("Matches general founder eligibility criteria")

    return {
        "match_status": status,
        "match_score": round(score, 1),
        "match_reasons": reasons,
        "missing_requirements": hard_fail + missing + needs_verify,
    }
