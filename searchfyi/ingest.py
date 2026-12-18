"""Data fetching, caching, normalization, deduplication, and SQLite ingestion for Searchfyi."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from searchfyi.db import BASE_DIR, DATA_DIR, ensure_user, get_connection, init_db
from searchfyi.parsers import parse_nsfdc_partner_files, parse_startup_india_playbook

CACHE_DIR = DATA_DIR / "cache"
RAW_DIR = DATA_DIR / "raw"
GEOCODE_CACHE_PATH = CACHE_DIR / "geocodes.json"

USD_TO_INR_APPROX = 85.0  # Used only for sorting fallback when value_inr is unstated


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(text: str, max_len: int = 80) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:max_len].strip("-") or "item")


def canonical_url(url: str | None) -> str:
    if not url:
        return ""
    try:
        u = urlparse(url.strip())
        if not u.netloc:
            return ""
        host = u.netloc.lower().removeprefix("www.")
        path = u.path.rstrip("/").lower()
        # Ignore generic root-only homepages when used as dedupe key
        if not path:
            return host
        return f"{host}{path}"
    except Exception:
        return ""


def canonical_name_key(provider: str, name: str) -> str:
    """Create a normalized provider+program key for cross-source deduplication."""
    p = re.sub(r"[^a-z0-9]+", "", (provider or "").lower())
    n = (name or "").lower()
    for stop in [
        "for startups",
        "startup program",
        "startup credits",
        "for founders",
        "program",
        "scheme",
        "credits",
        "perk",
    ]:
        n = n.replace(stop, " ")
    n_tok = re.sub(r"[^a-z0-9]+", "", n)
    if p and n_tok.startswith(p):
        n_tok = n_tok[len(p):] or n_tok
    return f"{p}:{n_tok}"


def _fetch_or_cache(
    conn: sqlite3.Connection,
    cache_key: str,
    source_id: str,
    file_path: Path,
    fetcher,
    force_refresh: bool = False,
    ttl_hours: int = 24,
) -> tuple[Any, str]:
    """Read from SQLite/file cache unless force_refresh is True or cache expired."""
    now = datetime.now(timezone.utc)
    if not force_refresh:
        row = conn.execute(
            "SELECT payload_json, expires_at FROM api_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if row and row["expires_at"] > now.strftime("%Y-%m-%dT%H:%M:%SZ"):
            return json.loads(row["payload_json"]), "sqlite_cache"
        if file_path.exists():
            try:
                data = json.loads(file_path.read_text(encoding="utf-8"))
                return data, "file_cache"
            except Exception:
                pass

    try:
        data = fetcher()
        payload = json.dumps(data)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        file_path.write_text(payload, encoding="utf-8")
        expires = (now + timedelta(hours=ttl_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute(
            """
            INSERT INTO api_cache (cache_key, source_id, payload_json, fetched_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                fetched_at = excluded.fetched_at,
                expires_at = excluded.expires_at
            """,
            (cache_key, source_id, payload, utcnow_iso(), expires),
        )
        conn.commit()
        return data, "live_fetch"
    except Exception as exc:
        if file_path.exists():
            return json.loads(file_path.read_text(encoding="utf-8")), f"fallback_cache ({exc})"
        raise


def _fetch_creditbase() -> dict[str, Any]:
    programs: list[dict[str, Any]] = []
    offset = 0
    total = None
    updated_at = ""
    while total is None or offset < total:
        resp = requests.get(
            "https://creditbase.in/v1/programs",
            params={"limit": 100, "offset": offset},
            timeout=25,
        )
        if resp.status_code == 429:
            wait = int(resp.headers.get("Retry-After", "5"))
            time.sleep(min(wait, 15))
            continue
        resp.raise_for_status()
        page = resp.json()
        total = page.get("total", 0)
        updated_at = page.get("updated_at", "")
        batch = page.get("programs", [])
        if not batch:
            break
        programs.extend(batch)
        offset += len(batch)
        time.sleep(0.15)
    return {"total": total or len(programs), "updated_at": updated_at, "programs": programs}


def _fetch_foundersprime() -> dict[str, Any]:
    resp = requests.get("https://www.foundersprime.com/api/v1/deals", params={"limit": 200}, timeout=25)
    resp.raise_for_status()
    return resp.json()


def _fetch_startupperks() -> dict[str, Any]:
    resp = requests.get(
        "https://raw.githubusercontent.com/yumaheymans/startupperks-open-dataset/main/data/startupperks-dataset.json",
        timeout=35,
    )
    resp.raise_for_status()
    return resp.json()


def _fetch_startupcredits_fyi() -> dict[str, Any]:
    resp = requests.get("https://startupcredits.fyi/deals.json", timeout=30)
    resp.raise_for_status()
    return resp.json()


def _map_category_creditbase(item: dict[str, Any]) -> str:
    ptype = (item.get("type") or "").lower()
    cat = (item.get("category") or "").lower()
    name = (item.get("name") or "").lower()
    if ptype == "accelerator" or cat == "accelerators":
        return "accelerators-incubators"
    if ptype == "govt":
        if any(k in name for k in ["loan", "mudra"]):
            return "business-loans"
        return "government-schemes"
    if ptype == "grant":
        if "loan" in name and "grant" not in name:
            return "business-loans"
        return "grants-funding"
    if "loan" in name or "credit guarantee" in name or "mudra" in name or cat == "loans & funding":
        return "business-loans"
    if "grant" in cat:
        return "grants-funding"
    if cat == "ai" or "ai " in name or "gpu" in name:
        return "ai-credits"
    if cat == "cloud":
        return "cloud-credits"
    if ptype == "discount":
        return "software-discounts"
    return "startup-credits"


def _map_category_startupperks(item: dict[str, Any]) -> str:
    cat = (item.get("category") or "").lower()
    btype = (item.get("benefit_type") or "").lower()
    if cat == "ai-ml":
        return "ai-credits"
    if cat == "cloud-infra":
        return "cloud-credits"
    if btype == "program":
        return "accelerators-incubators"
    if btype in ("discount", "free plan"):
        return "software-discounts"
    return "startup-credits"


def _map_category_startupcredits(item: dict[str, Any]) -> str:
    cat = (item.get("category") or "").lower()
    ptype = (item.get("perkType") or "").lower()
    if cat == "ai":
        return "ai-credits"
    if cat == "cloud":
        return "cloud-credits"
    if ptype in ("discount", "free-plan"):
        return "software-discounts"
    return "startup-credits"


def _map_category_foundersprime(item: dict[str, Any]) -> str:
    cat = (item.get("category") or "").lower()
    title = (item.get("title") or "").lower()
    if cat == "cloud-credits":
        if any(k in title for k in ["gpu", "openai", "anthropic", "ai "]):
            return "ai-credits"
        return "cloud-credits"
    if cat == "saas-discounts":
        return "software-discounts"
    return "startup-credits"


def _map_category_playbook(scheme: dict[str, Any]) -> str:
    name = (scheme.get("name") or "").lower()
    suited = (scheme.get("suited_for") or "").lower()
    what_get = (scheme.get("what_get") or "").lower()
    if any(k in name for k in ["mudra", "stand-up india", "vcfsc", "vcf-sc"]) or (
        "credit support" in suited and "guarantee" not in name
    ):
        return "business-loans"
    if any(k in suited for k in ["incubation", "accelerator"]) or any(
        k in name for k in ["incubation centre", "incubator", "bioNest".lower(), "nidhi-tbi", "nidhi-accelerator", "samridh", "tide 2.0", "ngis"]
    ):
        return "accelerators-incubators"
    if any(k in name for k in ["seed fund", "grant", "prayas", "big ", "prism", "idex", "aditi", "sbiri", "bipp", "pace", "sitare", "e-yuva", "great", "nidhi – seed", "birac"]) or "grant" in what_get[:120]:
        return "grants-funding"
    return "government-schemes"


def _infer_stages_from_text(text: str) -> list[str]:
    low = (text or "").lower()
    stages = []
    if any(k in low for k in ["idea", "ideation", "aspiring", "student", "early-stage", "early stage", "pre-seed", "poc", "prototype"]):
        stages.append("idea")
    if any(k in low for k in ["prototype", "mvp", "validation", "early-stage", "early stage", "seed"]):
        stages.append("mvp")
    if any(k in low for k in ["early", "market entry", "commercialisation", "revenue", "seed", "mse"]):
        stages.append("early")
    if any(k in low for k in ["scaling", "growth", "series", "expansion"]):
        stages.append("growth")
    return sorted(set(stages))


def _verified_nsfdc_schemes() -> list[dict[str, Any]]:
    """Verified NSFDC schemes directly extracted from nsfdc.nic.in/scheme, seed-scheme, and faqs."""
    return [
        {
            "slug": "nsfdc-micro-finance-scheme",
            "name": "NSFDC Micro Finance Scheme (MFS)",
            "provider": "National Scheduled Castes Finance and Development Corporation (NSFDC)",
            "category_slug": "business-loans",
            "program_type": "Concessional Loan",
            "sector_tags": ["Micro Enterprise", "Self-Employment", "Retail", "Artisan", "SC Entrepreneurship"],
            "value_text": "Up to ₹1.25 lakh (90% of project cost up to ₹1.40 lakh) @ 6.5% p.a.",
            "value_usd": round(125000 / USD_TO_INR_APPROX, 2),
            "value_inr": 125000,
            "short_description": "Concessional micro credit finance for Scheduled Caste entrepreneurs for projects costing up to ₹1.40 lakh, routed through State Channelizing Agencies (SCAs) and Channel Partners.",
            "full_description": "NSFDC provides Micro Credit Finance for units costing up to ₹1.40 lakh. Loans cover up to 90% of the project cost (maximum ₹1.25 lakh per unit). NSFDC charges 2.5% from SCAs/CAs, which charge 6.5% p.a. from beneficiaries. 40% of funds are targeted for women beneficiaries.",
            "eligibility_summary": "Scheduled Caste (SC) individuals with valid caste certificate; annual family income ≤ ₹5.00 lakh (effective Jan 7, 2026); apply via PM-SURAJ or SCA/CA.",
            "eligibility": [
                "Applicant must belong to Scheduled Caste (SC) community with valid Caste Certificate",
                "Annual family income from all sources must not exceed ₹5,00,000 (effective January 7, 2026)",
                "Project cost up to ₹1.40 lakh (90% financed up to ₹1.25 lakh)",
                "40% target allocation earmarked for women beneficiaries",
            ],
            "countries": ["IN"],
            "regions_text": "India (All States & UTs via SCAs/CAs)",
            "india_eligible": 1,
            "stages": ["idea", "mvp", "early"],
            "registration_required": 0,
            "dpiit_required": 0,
            "udyam_required": 0,
            "partner_required": 0,
            "max_funding_usd": None,
            "max_age_years": None,
            "social_categories": ["sc", "women"],
            "income_limit_inr": 500000,
            "deadline_status": "Rolling",
            "deadline_date": "",
            "last_verified": "2026-12-14",
            "apply_url": "https://pmsuraj.dosje.gov.in/",
            "source_url": "https://nsfdc.nic.in/scheme",
            "primary_source": "nsfdc",
            "attributions": [{"name": "NSFDC Official Portal", "url": "https://nsfdc.nic.in/scheme"}],
            "is_govt": 1,
            "is_marginalized_focus": 1,
            "is_featured": 1,
            "calculator_preset": {
                "label": "NSFDC Micro Finance Scheme (6.5% p.a., 3 yrs, Quarterly)",
                "default_amount": 125000,
                "max_amount": 125000,
                "annual_rate": 6.5,
                "tenure_months": 36,
                "frequency": "quarterly",
                "moratorium_months": 3,
                "currency": "INR",
                "notes": "Up to 90% of project cost (max ₹1.25 lakh); quarterly installments over 3 years including 3-month moratorium.",
            },
        },
        {
            "slug": "nsfdc-term-loan",
            "name": "NSFDC Term Loan Scheme",
            "provider": "National Scheduled Castes Finance and Development Corporation (NSFDC)",
            "category_slug": "business-loans",
            "program_type": "Concessional Loan",
            "sector_tags": ["Manufacturing", "Services", "Agriculture & Allied", "Transport", "SC Entrepreneurship"],
            "value_text": "Above ₹1.25 lakh up to ₹45 lakh (90% of project cost up to ₹50 lakh) @ 8% p.a.",
            "value_usd": round(4500000 / USD_TO_INR_APPROX, 2),
            "value_inr": 4500000,
            "short_description": "Long-term concessional enterprise loans for Scheduled Caste founders setting up or expanding income-generating businesses costing ₹1.40 lakh to ₹50 lakh.",
            "full_description": "NSFDC provides Term Loans for units costing more than ₹1.40 lakh and up to ₹50.00 lakh, covering up to 90% of project cost (above ₹1.25 lakh up to ₹45 lakh per unit). NSFDC charges 4% from SCAs/CAs, which charge 8% p.a. from beneficiaries. Repaid in quarterly instalments within 7 years, including a 6-month moratorium (12 months for plantation and construction activities).",
            "eligibility_summary": "Scheduled Caste (SC) entrepreneurs; annual family income ≤ ₹5.00 lakh; project cost ₹1.40 lakh–₹50 lakh.",
            "eligibility": [
                "Applicant must belong to Scheduled Caste (SC) community with valid Caste Certificate",
                "Annual family income from all sources must not exceed ₹5,00,000 (effective January 7, 2026)",
                "Project cost between ₹1.40 lakh and ₹50.00 lakh (up to 90% financed, max ₹45 lakh)",
                "40% target allocation earmarked for women beneficiaries",
            ],
            "countries": ["IN"],
            "regions_text": "India (All States & UTs via SCAs/PSBs/RRBs)",
            "india_eligible": 1,
            "stages": ["idea", "mvp", "early", "growth"],
            "registration_required": 0,
            "dpiit_required": 0,
            "udyam_required": 0,
            "partner_required": 0,
            "max_funding_usd": None,
            "max_age_years": None,
            "social_categories": ["sc", "women"],
            "income_limit_inr": 500000,
            "deadline_status": "Rolling",
            "deadline_date": "",
            "last_verified": "2026-12-14",
            "apply_url": "https://pmsuraj.dosje.gov.in/",
            "source_url": "https://nsfdc.nic.in/scheme",
            "primary_source": "nsfdc",
            "attributions": [{"name": "NSFDC Official Portal", "url": "https://nsfdc.nic.in/scheme"}],
            "is_govt": 1,
            "is_marginalized_focus": 1,
            "is_featured": 1,
            "calculator_preset": {
                "label": "NSFDC Term Loan (8.0% p.a., 7 yrs, Quarterly)",
                "default_amount": 1000000,
                "max_amount": 4500000,
                "annual_rate": 8.0,
                "tenure_months": 84,
                "frequency": "quarterly",
                "moratorium_months": 6,
                "currency": "INR",
                "notes": "Quarterly installments within 7 years including 6-month moratorium (12 months for plantation/construction).",
            },
        },
        {
            "slug": "nsfdc-aajeevika-micro-finance",
            "name": "NSFDC Aajeevika Micro-Finance Yojana",
            "provider": "National Scheduled Castes Finance and Development Corporation (NSFDC) via NBFC-MFIs",
            "category_slug": "business-loans",
            "program_type": "Micro-Finance Loan",
            "sector_tags": ["Micro Business", "NBFC-MFI", "SC Entrepreneurship"],
            "value_text": "Up to ₹1.25 lakh (90% of project cost up to ₹1.40 lakh) @ 15% p.a.",
            "value_usd": round(125000 / USD_TO_INR_APPROX, 2),
            "value_inr": 125000,
            "short_description": "Prompt, need-based micro-finance for eligible Scheduled Caste persons delivered through NSFDC-selected NBFC-MFIs to pursue small and micro business activities.",
            "full_description": "NSFDC provides loans up to 90% (up to ₹1.25 lakh) for projects costing up to ₹1.40 lakh through authorized NBFC-MFIs. NSFDC charges 5% from NBFC-MFIs, which charge 15% p.a. from beneficiaries. Repaid in quarterly instalments of up to 3 years including a 3-month moratorium.",
            "eligibility_summary": "Scheduled Caste (SC) individuals; annual family income ≤ ₹5.00 lakh; routed through NSFDC-selected NBFC-MFIs.",
            "eligibility": [
                "Applicant must belong to Scheduled Caste (SC) community with valid Caste Certificate",
                "Annual family income from all sources must not exceed ₹5,00,000",
                "Applied through authorized NSFDC NBFC-MFI partner",
            ],
            "countries": ["IN"],
            "regions_text": "India (via NSFDC Authorized NBFC-MFIs)",
            "india_eligible": 1,
            "stages": ["idea", "early"],
            "registration_required": 0,
            "dpiit_required": 0,
            "udyam_required": 0,
            "partner_required": 0,
            "max_funding_usd": None,
            "max_age_years": None,
            "social_categories": ["sc"],
            "income_limit_inr": 500000,
            "deadline_status": "Rolling",
            "deadline_date": "",
            "last_verified": "2026-12-14",
            "apply_url": "https://pmsuraj.dosje.gov.in/",
            "source_url": "https://nsfdc.nic.in/scheme",
            "primary_source": "nsfdc",
            "attributions": [{"name": "NSFDC Official Portal", "url": "https://nsfdc.nic.in/scheme"}],
            "is_govt": 1,
            "is_marginalized_focus": 1,
            "is_featured": 0,
            "calculator_preset": {
                "label": "NSFDC Aajeevika Micro-Finance (15.0% p.a., 3 yrs, Quarterly)",
                "default_amount": 100000,
                "max_amount": 125000,
                "annual_rate": 15.0,
                "tenure_months": 36,
                "frequency": "quarterly",
                "moratorium_months": 3,
                "currency": "INR",
                "notes": "Routed via NBFC-MFIs; quarterly installments up to 3 years including 3-month moratorium.",
            },
        },
        {
            "slug": "nsfdc-udyam-nidhi-yojana",
            "name": "NSFDC Udyam Nidhi Yojana (UNY)",
            "provider": "National Scheduled Castes Finance and Development Corporation (NSFDC)",
            "category_slug": "business-loans",
            "program_type": "Concessional Loan",
            "sector_tags": ["Small & Micro Activities", "Cooperative Banks", "Small Finance Banks", "SC Entrepreneurship"],
            "value_text": "Up to ₹4.50 lakh (90% of project cost up to ₹5.00 lakh) @ 13%–15% p.a.",
            "value_usd": round(450000 / USD_TO_INR_APPROX, 2),
            "value_inr": 450000,
            "short_description": "Enterprise loans up to ₹4.50 lakh for Scheduled Caste founders via Cooperative Societies, Cooperative Banks (13% p.a.), and Small Finance Banks (15% p.a.).",
            "full_description": "Provides loans for projects/units costing up to ₹5.00 lakh (90% funded, up to ₹4.50 lakh). Cooperative Banks/Societies charge 13% p.a. and Small Finance Banks charge 15% p.a. from beneficiaries. Repaid in quarterly or half-yearly instalments within 5 years including a 3-month moratorium.",
            "eligibility_summary": "Scheduled Caste (SC) individuals; annual family income ≤ ₹5.00 lakh; routed via Cooperative Banks/Societies or Small Finance Banks.",
            "eligibility": [
                "Applicant must belong to Scheduled Caste (SC) community with valid Caste Certificate",
                "Annual family income from all sources must not exceed ₹5,00,000",
                "Project cost up to ₹5.00 lakh (max ₹4.50 lakh loan)",
            ],
            "countries": ["IN"],
            "regions_text": "India (via Cooperative Banks, Cooperative Societies & Small Finance Banks)",
            "india_eligible": 1,
            "stages": ["idea", "mvp", "early"],
            "registration_required": 0,
            "dpiit_required": 0,
            "udyam_required": 0,
            "partner_required": 0,
            "max_funding_usd": None,
            "max_age_years": None,
            "social_categories": ["sc"],
            "income_limit_inr": 500000,
            "deadline_status": "Rolling",
            "deadline_date": "",
            "last_verified": "2026-12-14",
            "apply_url": "https://pmsuraj.dosje.gov.in/",
            "source_url": "https://nsfdc.nic.in/scheme",
            "primary_source": "nsfdc",
            "attributions": [{"name": "NSFDC Official Portal", "url": "https://nsfdc.nic.in/scheme"}],
            "is_govt": 1,
            "is_marginalized_focus": 1,
            "is_featured": 1,
            "calculator_preset": {
                "label": "NSFDC Udyam Nidhi Yojana - Coop Bank (13.0% p.a., 5 yrs, Quarterly)",
                "default_amount": 450000,
                "max_amount": 450000,
                "annual_rate": 13.0,
                "tenure_months": 60,
                "frequency": "quarterly",
                "moratorium_months": 3,
                "currency": "INR",
                "notes": "13% p.a. via Cooperative Banks/Societies (or 15% p.a. via Small Finance Banks); quarterly/half-yearly over 5 years incl. 3-month moratorium.",
            },
        },
        {
            "slug": "nsfdc-educational-loan-scheme",
            "name": "NSFDC Educational Loan Scheme (ELS)",
            "provider": "National Scheduled Castes Finance and Development Corporation (NSFDC)",
            "category_slug": "business-loans",
            "program_type": "Education Loan",
            "sector_tags": ["Technical Education", "Skill & Founders", "SC Students"],
            "value_text": "Up to ₹40.00 lakh or 90% of course fee @ 6.5% p.a.",
            "value_usd": round(4000000 / USD_TO_INR_APPROX, 2),
            "value_inr": 4000000,
            "short_description": "Concessional education loan for Scheduled Caste students pursuing full-time recognized professional/technical courses (Engineering, MBA, Medical, IT, CA, PhD) in India or abroad.",
            "full_description": "Covers up to ₹40.00 lakh or 90% of course fee (whichever is less) at 6.5% p.a. beneficiary interest rate (2.5% charged from CAs). Repayment period up to 10–12 years with moratorium of course period + 1 year (where repayment has not started).",
            "eligibility_summary": "Scheduled Caste (SC) students admitted to recognized professional/technical courses; annual family income ≤ ₹5.00 lakh.",
            "eligibility": [
                "Applicant must belong to Scheduled Caste (SC) community with valid Caste Certificate",
                "Annual family income from all sources must not exceed ₹5,00,000",
                "Admitted to regular full-time Government-approved professional/technical course in India or abroad",
            ],
            "countries": ["IN"],
            "regions_text": "India & Abroad (for Indian SC Students)",
            "india_eligible": 1,
            "stages": ["idea"],
            "registration_required": 0,
            "dpiit_required": 0,
            "udyam_required": 0,
            "partner_required": 0,
            "max_funding_usd": None,
            "max_age_years": None,
            "social_categories": ["sc"],
            "income_limit_inr": 500000,
            "deadline_status": "Rolling",
            "deadline_date": "",
            "last_verified": "2026-12-14",
            "apply_url": "https://pmsuraj.dosje.gov.in/",
            "source_url": "https://nsfdc.nic.in/scheme",
            "primary_source": "nsfdc",
            "attributions": [{"name": "NSFDC Official Portal", "url": "https://nsfdc.nic.in/scheme"}],
            "is_govt": 1,
            "is_marginalized_focus": 1,
            "is_featured": 0,
            "calculator_preset": {
                "label": "NSFDC Educational Loan (6.5% p.a., 10 yrs, Quarterly)",
                "default_amount": 1000000,
                "max_amount": 4000000,
                "annual_rate": 6.5,
                "tenure_months": 120,
                "frequency": "quarterly",
                "moratorium_months": 12,
                "currency": "INR",
                "notes": "Up to 10–12 years repayment; moratorium is course period + 1 year (or 6 months if already disbursed).",
            },
        },
        {
            "slug": "nsfdc-seed-livelihood-scheme",
            "name": "SEED Livelihood Scheme (for DNTs)",
            "provider": "DWBDNC / Ministry of Social Justice & Empowerment (implemented by NSFDC)",
            "category_slug": "government-schemes",
            "program_type": "Livelihood & Skill Scheme",
            "sector_tags": ["De-notified Tribes", "SHG Livelihood", "Skill Training"],
            "value_text": "SHG formation, skill training & livelihood facilitation (1,450 SHGs across 28 districts)",
            "value_usd": None,
            "value_inr": None,
            "short_description": "Scheme for Economic Empowerment of De-notified, Nomadic and Semi-Nomadic Tribes (SEED) livelihood component implemented by NSFDC across 28 districts in AP, Maharashtra, Tamil Nadu, and UP.",
            "full_description": "Implemented by NSFDC for DWBDNC (MoSJ&E) across 28 districts in Andhra Pradesh, Maharashtra, Tamil Nadu, and Uttar Pradesh through 8 Partner Agencies. Supports SHG formation, capacity building, skill training, and self-employment.",
            "eligibility_summary": "Members of De-notified, Nomadic, and Semi-Nomadic Tribes (DNT/NT/SNT) in targeted districts of AP, Maharashtra, Tamil Nadu, and UP.",
            "eligibility": [
                "Target group: De-notified, Nomadic, and Semi-Nomadic Tribes (DNT)",
                "Active in 28 sanctioned districts across AP, Maharashtra, Tamil Nadu, and Uttar Pradesh",
            ],
            "countries": ["IN"],
            "regions_text": "Andhra Pradesh, Maharashtra, Tamil Nadu, Uttar Pradesh (28 Districts)",
            "india_eligible": 1,
            "stages": ["idea"],
            "registration_required": 0,
            "dpiit_required": 0,
            "udyam_required": 0,
            "partner_required": 0,
            "max_funding_usd": None,
            "max_age_years": None,
            "social_categories": ["sc", "st"],
            "income_limit_inr": None,
            "deadline_status": "Ongoing",
            "deadline_date": "",
            "last_verified": "2026-12-14",
            "apply_url": "https://nsfdc.nic.in/seed-scheme",
            "source_url": "https://nsfdc.nic.in/seed-scheme",
            "primary_source": "nsfdc",
            "attributions": [{"name": "NSFDC SEED Scheme", "url": "https://nsfdc.nic.in/seed-scheme"}],
            "is_govt": 1,
            "is_marginalized_focus": 1,
            "is_featured": 0,
            "calculator_preset": None,
        },
    ]


def _extract_inr_amount(text: str) -> float | None:
    """Parse headline INR value (crore / lakh) strictly when clearly stated."""
    if not text:
        return None
    matches_cr = re.findall(r"₹\s*([\d,]+(?:\.\d+)?)\s*crore", text, re.I)
    if matches_cr:
        vals = [float(m.replace(",", "")) * 1e7 for m in matches_cr]
        return max(vals)
    matches_lk = re.findall(r"₹\s*([\d,]+(?:\.\d+)?)\s*lakh", text, re.I)
    if matches_lk:
        vals = [float(m.replace(",", "")) * 1e5 for m in matches_lk]
        return max(vals)
    return None


def _normalize_creditbase(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for item in items:
        countries = item.get("countries") or []
        india_ok = 1 if ("IN" in countries or "GLOBAL" in countries or not countries) else 0
        elig_txt = (item.get("eligibility") or "").strip()
        benefits = item.get("benefits") or []
        full_desc = (item.get("description") or "").strip()
        if benefits:
            full_desc = f"{full_desc}\n\nKey benefits: " + "; ".join(str(b) for b in benefits)
        ptype = (item.get("type") or "").lower()
        name = (item.get("name") or "").strip()
        provider = (item.get("provider") or "").strip()
        is_govt = 1 if ptype == "govt" or any(k in (name + " " + provider).lower() for k in ["ministry", "dpiit", "birac", "nidhi", "dst", "meity", "mudra", "cgtmse", "indiaai", "sba", "ukri"]) else 0
        is_marg = 1 if any(k in (name + " " + elig_txt).lower() for k in ["sc/st", "scheduled caste", "women", "minority", "differently abled", "underrepresented"]) else 0
        dpiit_req = 1 if "dpiit" in elig_txt.lower() else 0
        udyam_req = 1 if "udyam" in elig_txt.lower() else 0
        partner_req = 1 if any(k in elig_txt.lower() for k in ["partner investor", "accelerator", "vc-backed", "venture-backed", "associated with a partner"]) else 0
        reg_req = 1 if any(k in elig_txt.lower() for k in ["registered", "incorporated", "dpiit", "entity", "pvt", "llc"]) else (0 if "unregistered" in elig_txt.lower() or "anyone" in elig_txt.lower() or "individual" in elig_txt.lower() else None)
        val_inr = _extract_inr_amount(item.get("value") or "")
        out.append(
            {
                "slug": f"cb-{item.get('id')}",
                "name": name,
                "provider": provider,
                "category_slug": _map_category_creditbase(item),
                "program_type": item.get("type_label") or ptype.title(),
                "sector_tags": [item.get("category") or "Startup"],
                "value_text": item.get("value") or "",
                "value_usd": item.get("value_usd"),
                "value_inr": val_inr,
                "short_description": (item.get("description") or "").strip()[:280],
                "full_description": full_desc,
                "eligibility_summary": elig_txt[:350],
                "eligibility": [elig_txt] if elig_txt else [],
                "countries": countries,
                "regions_text": ", ".join(countries) if countries else "Global",
                "india_eligible": india_ok,
                "stages": _infer_stages_from_text(elig_txt + " " + full_desc),
                "registration_required": reg_req,
                "dpiit_required": dpiit_req,
                "udyam_required": udyam_req,
                "partner_required": partner_req,
                "max_funding_usd": None,
                "max_age_years": None,
                "social_categories": ["sc", "st", "women"] if "sc/st" in elig_txt.lower() else [],
                "income_limit_inr": None,
                "deadline_status": "Rolling" if item.get("status") == "live" else str(item.get("status") or "Rolling").title(),
                "deadline_date": "",
                "last_verified": item.get("last_verified") or "",
                "apply_url": item.get("apply_url") or item.get("page_url") or "",
                "source_url": item.get("page_url") or "https://creditbase.in/developers",
                "primary_source": "creditbase",
                "attributions": [{"name": "CreditBase", "url": item.get("page_url") or "https://creditbase.in/developers"}],
                "is_govt": is_govt,
                "is_marginalized_focus": is_marg,
                "is_featured": 1 if (india_ok and (item.get("value_usd") or 0) >= 25000) or is_govt else 0,
                "calculator_preset": None,
            }
        )
    return out


def _normalize_startupperks(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for item in records:
        geos = item.get("geographies") or []
        india_ok = 1 if (not geos or any(g.lower() in ("global", "worldwide", "india", "apac", "asia") for g in geos)) else 0
        elig_str = item.get("eligibility") or "Any startup"
        other_req = item.get("other_requirements") or ""
        elig_list = [elig_str]
        if other_req:
            elig_list.append(other_req)
        partner_req = 1 if any(k in elig_str.lower() for k in ["vc", "accelerator", "investor", "backed"]) else 0
        stage_map = {
            "idea": "idea",
            "pre-seed": "idea",
            "seed": "mvp",
            "early": "early",
            "series a": "growth",
            "growth": "growth",
        }
        stages = sorted({stage_map.get(s.lower(), s.lower()) for s in (item.get("stages") or []) if s})
        out.append(
            {
                "slug": f"sp-{item.get('key')}",
                "name": (item.get("name") or "").strip(),
                "provider": (item.get("provider") or "").strip(),
                "category_slug": _map_category_startupperks(item),
                "program_type": item.get("benefit_type") or "Credits",
                "sector_tags": [item.get("category_label") or item.get("category") or "Startup"],
                "value_text": item.get("value_text") or (f"Up to ${int(item['value_usd']):,}" if item.get("value_usd") else item.get("benefit_type") or "Startup perk"),
                "value_usd": item.get("value_usd"),
                "value_inr": None,
                "short_description": f"{item.get('benefit_type', 'Perk')} from {item.get('provider', '')} in {item.get('category_label', 'Startup Tools')}. {other_req}".strip()[:280],
                "full_description": f"Benefit: {item.get('value_text') or item.get('benefit_type')}. Eligibility: {elig_str}. {other_req}".strip(),
                "eligibility_summary": "; ".join(elig_list),
                "eligibility": elig_list,
                "countries": ["GLOBAL"] if not geos else geos,
                "regions_text": ", ".join(geos) if geos else "Global",
                "india_eligible": india_ok,
                "stages": stages,
                "registration_required": 0 if "anyone" in elig_str.lower() or "any startup" in elig_str.lower() else None,
                "dpiit_required": 0,
                "udyam_required": 0,
                "partner_required": partner_req,
                "max_funding_usd": item.get("max_funding_raised_usd"),
                "max_age_years": item.get("max_company_age_years"),
                "social_categories": [],
                "income_limit_inr": None,
                "deadline_status": item.get("recurring_or_expiry") or "Rolling",
                "deadline_date": "",
                "last_verified": (item.get("last_verified") or "")[:10],
                "apply_url": item.get("apply_url") or item.get("source_url") or item.get("url") or "",
                "source_url": item.get("source_url") or item.get("url") or "https://startupperks.co",
                "primary_source": "startupperks",
                "attributions": [{"name": "StartupPerks (CC BY 4.0)", "url": item.get("url") or "https://startupperks.co"}],
                "is_govt": 0,
                "is_marginalized_focus": 0,
                "is_featured": 0,
                "calculator_preset": None,
            }
        )
    return out


def _normalize_startupcredits_fyi(deals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for item in deals:
        regions = (item.get("regions") or "Global").strip()
        r_low = regions.lower()
        india_ok = 1 if ("global" in r_low or "worldwide" in r_low or "india" in r_low or "most countries" in r_low or r_low == "") else 0
        elig = item.get("eligibility") or []
        if item.get("selfServeValue"):
            elig = list(elig) + [f"Self-serve (no investor): {item['selfServeValue']}"]
        full_desc = item.get("valueText") or ""
        if item.get("howToApply"):
            full_desc += f"\n\nHow to apply: {item['howToApply']}"
        if item.get("notes"):
            full_desc += f"\n\nNotes: {item['notes']}"
        val_usd = item.get("valueUsd")
        out.append(
            {
                "slug": f"scf-{item.get('slug')}",
                "name": (item.get("program") or "").strip(),
                "provider": (item.get("company") or "").strip(),
                "category_slug": _map_category_startupcredits(item),
                "program_type": (item.get("perkType") or "credits").replace("-", " ").title(),
                "sector_tags": [item.get("category") or "Credits"],
                "value_text": item.get("valueText") or "",
                "value_usd": val_usd if val_usd else None,
                "value_inr": None,
                "short_description": (item.get("valueText") or "")[:280],
                "full_description": full_desc.strip(),
                "eligibility_summary": "; ".join(str(x) for x in elig)[:350],
                "eligibility": [str(x) for x in elig],
                "countries": ["GLOBAL"] if "global" in r_low or "worldwide" in r_low else [regions],
                "regions_text": regions,
                "india_eligible": india_ok,
                "stages": _infer_stages_from_text(" ".join(str(x) for x in elig)),
                "registration_required": 0 if item.get("selfServeValue") and not item.get("requiresPartner") else None,
                "dpiit_required": 0,
                "udyam_required": 0,
                "partner_required": 1 if (item.get("requiresPartner") and not item.get("selfServeValue")) else 0,
                "max_funding_usd": None,
                "max_age_years": None,
                "social_categories": [],
                "income_limit_inr": None,
                "deadline_status": item.get("validFor") or "Rolling",
                "deadline_date": "",
                "last_verified": item.get("verifiedAt") or "",
                "apply_url": item.get("url") or "",
                "source_url": f"https://startupcredits.fyi/programs/{item.get('slug')}",
                "primary_source": "startupcredits_fyi",
                "attributions": [{"name": "Startup Credits (CC BY 4.0)", "url": "https://startupcredits.fyi/data/"}],
                "is_govt": 0,
                "is_marginalized_focus": 0,
                "is_featured": 1 if (item.get("confidence") == "high" and (val_usd or 0) >= 25000) else 0,
                "calculator_preset": None,
            }
        )
    return out


def _normalize_foundersprime(deals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for item in deals:
        if item.get("status") and item["status"].lower() not in ("active", "live"):
            continue
        elig = (item.get("eligibility") or []) + (item.get("requirements") or [])
        val_txt = item.get("value") or ""
        m_usd = re.search(r"\$\s*([\d,]+)", val_txt)
        val_usd = float(m_usd.group(1).replace(",", "")) if m_usd else None
        out.append(
            {
                "slug": f"fp-{item.get('slug')}",
                "name": (item.get("title") or "").strip(),
                "provider": (item.get("provider") or "").strip(),
                "category_slug": _map_category_foundersprime(item),
                "program_type": (item.get("category") or "Deal").replace("-", " ").title(),
                "sector_tags": item.get("tags") or [item.get("subcategory") or "Startup"],
                "value_text": val_txt,
                "value_usd": val_usd,
                "value_inr": None,
                "short_description": (item.get("shortDescription") or item.get("description") or "").strip()[:280],
                "full_description": (item.get("description") or "").strip(),
                "eligibility_summary": "; ".join(str(x) for x in elig)[:350] or "Startup deal; see provider terms",
                "eligibility": [str(x) for x in elig],
                "countries": ["GLOBAL"],
                "regions_text": "Global",
                "india_eligible": 1,
                "stages": _infer_stages_from_text(item.get("description") or ""),
                "registration_required": None,
                "dpiit_required": 0,
                "udyam_required": 0,
                "partner_required": 1 if "vc-backed" in (item.get("description") or "").lower() else 0,
                "max_funding_usd": None,
                "max_age_years": None,
                "social_categories": [],
                "income_limit_inr": None,
                "deadline_status": "Rolling" if not item.get("expiryDate") else f"Expires {item['expiryDate']}",
                "deadline_date": item.get("expiryDate") or "",
                "last_verified": (item.get("updatedAt") or item.get("lastUpdated") or "")[:10],
                "apply_url": item.get("applicationUrl") or item.get("providerWebsite") or "",
                "source_url": f"https://www.foundersprime.com/deals/{item.get('slug')}",
                "primary_source": "foundersprime",
                "attributions": [{"name": "FoundersPrime", "url": "https://www.foundersprime.com/developers"}],
                "is_govt": 0,
                "is_marginalized_focus": 0,
                "is_featured": 1 if item.get("featured") else 0,
                "calculator_preset": None,
            }
        )
    return out


def _normalize_playbook(schemes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    # Verified scheme-specific calculator presets from the June 2026 Playbook
    presets_by_name = {
        "Pradhan Mantri Mudra Yojana (PMMY)": {
            "label": "PMMY MUDRA Loan (Indicative 10.0% p.a., 5 yrs, Monthly)",
            "default_amount": 500000,
            "max_amount": 2000000,
            "annual_rate": 10.0,
            "tenure_months": 60,
            "frequency": "monthly",
            "moratorium_months": 0,
            "currency": "INR",
            "notes": "Shishu up to ₹50k, Kishor ₹50k–₹5L, Tarun ₹5L–₹10L, Tarun Plus ₹10L–₹20L. Actual rate set by lending bank/NBFC.",
        },
        "Stand-Up India": {
            "label": "Stand-Up India Composite Loan (Indicative 9.5% p.a., 7 yrs, Monthly)",
            "default_amount": 2500000,
            "max_amount": 10000000,
            "annual_rate": 9.5,
            "tenure_months": 84,
            "frequency": "monthly",
            "moratorium_months": 18,
            "currency": "INR",
            "notes": "Composite loan ₹10 lakh to ₹1 crore for SC/ST/Women greenfield enterprises; repayable in 7 years with up to 18-month moratorium.",
        },
        "Venture Capital Fund for Scheduled Castes (VCF- SC)": {
            "label": "VCF-SC Concessional Assistance (4.0% coupon p.a., 6 yrs, Quarterly)",
            "default_amount": 5000000,
            "max_amount": 150000000,
            "annual_rate": 4.0,
            "tenure_months": 72,
            "frequency": "quarterly",
            "moratorium_months": 12,
            "currency": "INR",
            "notes": "Loans from ₹10 lakh to ₹15 crore to SC-owned companies (≥51% SC shareholding) at 4% coupon rate via IFCI Venture Capital.",
        },
    }

    for sc in schemes:
        name = sc["name"].replace("VCF- SC", "VCF-SC")
        who = sc.get("who") or ""
        what_get = sc.get("what_get") or ""
        how = sc.get("how") or ""
        provider = sc.get("provider") or "Government of India"
        combined = f"{name} {who} {what_get} {sc.get('what', '')}".lower()

        dpiit_req = 1 if ("dpiit" in who.lower() and "recognis" in who.lower()) or "dpiit recognised startups" in who.lower() else 0
        udyam_req = 1 if "udyam" in who.lower() or "micro and small enterprises" in who.lower() or "msme" in provider.lower() else 0
        reg_req = 1 if (dpiit_req or udyam_req or any(k in who.lower() for k in ["incorporated", "private limited", "companies", "entity"])) else (0 if "individual" in who.lower() or "aspiring" in who.lower() else None)

        social_cats = []
        if re.search(r"\bsc\b|scheduled caste", combined):
            social_cats.append("sc")
        if re.search(r"\bst\b|scheduled tribe", combined):
            social_cats.append("st")
        if "women" in combined or "woman" in combined:
            social_cats.append("women")
        is_marg = 1 if social_cats else 0

        max_age = None
        m_age = re.search(r"not more than (\d+)\s*years", who, re.I)
        if m_age:
            max_age = float(m_age.group(1))

        val_inr = _extract_inr_amount(what_get)
        val_usd = round(val_inr / USD_TO_INR_APPROX, 2) if val_inr else None
        # Headline value text
        first_get = what_get.split(" • ")[0].strip()
        if len(first_get) > 150:
            first_get = first_get[:147] + "..."

        is_msme = "micro, small" in provider.lower() or "cgtmse" in name.lower() or "sc-st hub" in name.lower() or "msme" in name.lower()
        attrs = [{"name": "Startup India Playbook (June 2026)", "url": "https://www.startupindia.gov.in/content/sih/en/government-schemes.html"}]
        if is_msme:
            attrs.append({"name": "Udyami Bharat Portal (MSME)", "url": "https://ubp.msme.gov.in/"})

        deadline_status = "Rolling / Check Portal"
        if "31 May 2026" in how:
            deadline_status = "Disbursals ongoing (window check)"
        elif "2025" in how and "till march 2025" in how.lower():
            deadline_status = "Check latest extension on official portal"

        elig_bullets = [b.strip() for b in who.split(" • ") if b.strip()]
        preset = presets_by_name.get(sc["name"]) or presets_by_name.get(name)

        out.append(
            {
                "slug": f"sih-{slugify(name, 70)}",
                "name": name,
                "provider": provider,
                "category_slug": _map_category_playbook(sc),
                "program_type": "Central Govt Scheme",
                "sector_tags": [sc.get("suited_for") or "Government Scheme"],
                "value_text": first_get or "Government support / funding",
                "value_usd": val_usd,
                "value_inr": val_inr,
                "short_description": (sc.get("what") or sc.get("objectives") or "").strip()[:280],
                "full_description": f"{sc.get('what', '')}\n\nObjectives: {sc.get('objectives', '')}\n\nBenefits: {what_get}\n\nHow to apply: {how}".strip(),
                "eligibility_summary": who[:350],
                "eligibility": elig_bullets,
                "countries": ["IN"],
                "regions_text": "India",
                "india_eligible": 1,
                "stages": _infer_stages_from_text(sc.get("suited_for", "") + " " + who),
                "registration_required": reg_req,
                "dpiit_required": dpiit_req,
                "udyam_required": udyam_req,
                "partner_required": 0,
                "max_funding_usd": None,
                "max_age_years": max_age,
                "social_categories": social_cats,
                "income_limit_inr": None,
                "deadline_status": deadline_status,
                "deadline_date": "",
                "last_verified": "2026-06-01",
                "apply_url": sc.get("apply_url") or "https://www.startupindia.gov.in/content/sih/en/government-schemes.html",
                "source_url": "https://www.startupindia.gov.in/content/sih/en/government-schemes.html",
                "primary_source": "ubp_msme" if is_msme else "startup_india",
                "attributions": attrs,
                "is_govt": 1,
                "is_marginalized_focus": is_marg,
                "is_featured": 1 if (is_marg or any(k in name.lower() for k in ["seed fund", "cgss", "cgtmse", "mudra", "stand-up", "sipp", "samridh", "nidhi"])) else 0,
                "calculator_preset": preset,
            }
        )
    return out


def _deduplicate_opportunities(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Merge duplicates across sources while preserving full attributions and verified metadata."""
    by_url: dict[str, dict[str, Any]] = {}
    by_name: dict[str, dict[str, Any]] = {}
    deduped_count = 0
    merged: list[dict[str, Any]] = []

    for rec in records:
        if not rec.get("name"):
            continue
        url_key = canonical_url(rec.get("apply_url"))
        name_key = canonical_name_key(rec.get("provider", ""), rec.get("name", ""))
        rec["dedupe_key"] = name_key

        existing = None
        # Only match by apply_url if it includes a specific path (not bare domain)
        if url_key and "/" in url_key and url_key in by_url:
            existing = by_url[url_key]
        elif name_key and len(name_key) > 5 and name_key in by_name:
            existing = by_name[name_key]

        if existing is not None:
            deduped_count += 1
            # Merge attributions uniquely
            seen_attr = {a["name"] for a in existing["attributions"]}
            for a in rec["attributions"]:
                if a["name"] not in seen_attr:
                    existing["attributions"].append(a)
                    seen_attr.add(a["name"])
            # Merge countries, stages, eligibility
            existing["countries"] = sorted(set(existing["countries"]) | set(rec["countries"]))
            existing["india_eligible"] = 1 if (existing["india_eligible"] or rec["india_eligible"]) else 0
            existing["stages"] = sorted(set(existing["stages"]) | set(rec["stages"]))
            for eb in rec.get("eligibility") or []:
                if eb and eb not in existing["eligibility"] and len(existing["eligibility"]) < 8:
                    existing["eligibility"].append(eb)
            if len(rec.get("full_description") or "") > len(existing.get("full_description") or ""):
                existing["full_description"] = rec["full_description"]
            if (rec.get("value_usd") or 0) > (existing.get("value_usd") or 0) and not existing.get("is_govt"):
                existing["value_usd"] = rec["value_usd"]
                if rec.get("value_text"):
                    existing["value_text"] = rec["value_text"]
            if (rec.get("last_verified") or "") > (existing.get("last_verified") or ""):
                existing["last_verified"] = rec["last_verified"]
            if not existing.get("calculator_preset") and rec.get("calculator_preset"):
                existing["calculator_preset"] = rec["calculator_preset"]
            if rec.get("is_govt"):
                existing["is_govt"] = 1
            if rec.get("is_marginalized_focus"):
                existing["is_marginalized_focus"] = 1
            continue

        merged.append(rec)
        if url_key and "/" in url_key:
            by_url[url_key] = rec
        if name_key and len(name_key) > 5:
            by_name[name_key] = rec

    return merged, deduped_count


def _build_rules_for_opportunity(opp_id: int, rec: dict[str, Any]) -> list[tuple[Any, ...]]:
    """Build deterministic eligibility_rules rows strictly from verified attributes."""
    rules: list[tuple[Any, ...]] = []
    countries = rec.get("countries") or []
    if countries and "GLOBAL" not in countries:
        rules.append((
            opp_id,
            "country",
            "in",
            json.dumps(countries),
            "hard",
            f"Available in: {', '.join(countries)}",
        ))
    if rec.get("dpiit_required"):
        rules.append((
            opp_id,
            "dpiit_recognized",
            "eq",
            "1",
            "hard",
            "Requires DPIIT Startup Recognition",
        ))
    if rec.get("udyam_required"):
        rules.append((
            opp_id,
            "udyam_registered",
            "eq",
            "1",
            "soft",
            "Udyam / MSME registration required or recommended",
        ))
    if rec.get("registration_required") == 1 and not rec.get("dpiit_required"):
        rules.append((
            opp_id,
            "registration_status",
            "neq",
            "unregistered",
            "hard",
            "Requires registered/incorporated business entity",
        ))
    if rec.get("partner_required"):
        rules.append((
            opp_id,
            "partner_backed",
            "recommended",
            "1",
            "soft",
            "Requires partner VC, incubator, or accelerator affiliation",
        ))
    if rec.get("max_funding_usd") is not None:
        rules.append((
            opp_id,
            "funding_raised_usd",
            "lte",
            str(rec["max_funding_usd"]),
            "hard",
            f"Prior funding raised must be ≤ ₹{int(float(rec['max_funding_usd']) * USD_TO_INR_APPROX):,}",
        ))
    if rec.get("max_age_years") is not None:
        rules.append((
            opp_id,
            "company_age_years",
            "lte",
            str(rec["max_age_years"]),
            "hard",
            f"Company age must be ≤ {rec['max_age_years']:g} years",
        ))
    if rec.get("social_categories"):
        rules.append((
            opp_id,
            "social_category",
            "in",
            json.dumps(rec["social_categories"]),
            "hard",
            f"Targeted social/founder category: {', '.join(c.upper() for c in rec['social_categories'])}",
        ))
    if rec.get("income_limit_inr") is not None:
        rules.append((
            opp_id,
            "annual_family_income_inr",
            "lte",
            str(rec["income_limit_inr"]),
            "hard",
            f"Annual family income ceiling: ≤ ₹{int(rec['income_limit_inr']):,}",
        ))
    if rec.get("stages"):
        rules.append((
            opp_id,
            "stage",
            "in",
            json.dumps(rec["stages"]),
            "soft",
            f"Suited for startup stage(s): {', '.join(rec['stages'])}",
        ))
    return rules


def geocode_partners(partners: list[dict[str, Any]], fetch_missing: bool = True) -> list[dict[str, Any]]:
    """Attach verified OpenStreetMap Nominatim coordinates from local cache (or fetch once)."""
    cache: dict[str, dict[str, Any]] = {}
    if GEOCODE_CACHE_PATH.exists():
        try:
            cache = json.loads(GEOCODE_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    headers = {"User-Agent": "Searchfyi/1.0 (SIH26092 Educational Startup Discovery App)"}
    updated = False

    for p in partners:
        city = (p.get("district_city") or "").strip()
        state = (p.get("state") or "").strip()
        if state == "Pan-India" and not city:
            p["latitude"] = None
            p["longitude"] = None
            p["coord_verified"] = 0
            continue

        # Normalize spelling variants only for geocoder lookup
        q_city = "Amaravati" if city == "Amaravathi" else city
        q_state = state.replace("Dadra & Nagar Haveli, Daman & Diu", "Silvassa, Dadra and Nagar Haveli")
        query = f"{q_city}, {q_state}, India" if q_city and q_city.lower() != q_state.lower() else f"{q_state}, India"

        if query not in cache and fetch_missing:
            try:
                resp = requests.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={"q": query, "format": "json", "limit": 1},
                    headers=headers,
                    timeout=10,
                )
                if resp.status_code == 200 and resp.json():
                    top = resp.json()[0]
                    cache[query] = {
                        "lat": float(top["lat"]),
                        "lon": float(top["lon"]),
                    }
                    updated = True
                time.sleep(1.05)  # Strict Nominatim rate limit compliance
            except Exception:
                pass

        coords = cache.get(query)
        if coords:
            p["latitude"] = coords["lat"]
            p["longitude"] = coords["lon"]
            p["coord_verified"] = 1
        else:
            p["latitude"] = None
            p["longitude"] = None
            p["coord_verified"] = 0

    if updated:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        GEOCODE_CACHE_PATH.write_text(json.dumps(cache, indent=2), encoding="utf-8")

    return partners


def sync_all_data(force_refresh: bool = False, geocode_missing: bool = False) -> dict[str, Any]:
    """Run full sync, normalization, deduplication, and SQLite load."""
    init_db()
    conn = get_connection()
    started = utcnow_iso()
    summary: dict[str, Any] = {"sources": {}, "total_opportunities": 0, "total_partners": 0, "deduped": 0}

    try:
        ensure_user(conn, "default-local-founder")
        all_records: list[dict[str, Any]] = []
        source_counts: dict[str, int] = {}

        # 1. CreditBase
        t0 = utcnow_iso()
        cb_data, cb_mode = _fetch_or_cache(
            conn, "creditbase_programs", "creditbase", CACHE_DIR / "creditbase_programs.json", _fetch_creditbase, force_refresh
        )
        cb_norm = _normalize_creditbase(cb_data.get("programs", []))
        all_records.extend(cb_norm)
        source_counts["creditbase"] = len(cb_norm)
        conn.execute(
            "INSERT INTO synchronization_logs (source_id, started_at, finished_at, status, records_fetched, records_imported, message) VALUES (?,?,?,?,?,?,?)",
            ("creditbase", t0, utcnow_iso(), "success", len(cb_norm), len(cb_norm), f"Mode: {cb_mode}"),
        )

        # 2. StartupPerks Open Dataset (CC BY 4.0)
        t0 = utcnow_iso()
        sp_data, sp_mode = _fetch_or_cache(
            conn, "startupperks_dataset", "startupperks", CACHE_DIR / "startupperks.json", _fetch_startupperks, force_refresh
        )
        sp_norm = _normalize_startupperks(sp_data.get("records", []))
        all_records.extend(sp_norm)
        source_counts["startupperks"] = len(sp_norm)
        conn.execute(
            "INSERT INTO synchronization_logs (source_id, started_at, finished_at, status, records_fetched, records_imported, message) VALUES (?,?,?,?,?,?,?)",
            ("startupperks", t0, utcnow_iso(), "success", len(sp_norm), len(sp_norm), f"Mode: {sp_mode}"),
        )

        # 3. StartupCredits.fyi (CC BY 4.0)
        t0 = utcnow_iso()
        sc_data, sc_mode = _fetch_or_cache(
            conn, "startupcredits_fyi", "startupcredits_fyi", CACHE_DIR / "startupcredits_fyi.json", _fetch_startupcredits_fyi, force_refresh
        )
        sc_norm = _normalize_startupcredits_fyi(sc_data.get("deals", []))
        all_records.extend(sc_norm)
        source_counts["startupcredits_fyi"] = len(sc_norm)
        conn.execute(
            "INSERT INTO synchronization_logs (source_id, started_at, finished_at, status, records_fetched, records_imported, message) VALUES (?,?,?,?,?,?,?)",
            ("startupcredits_fyi", t0, utcnow_iso(), "success", len(sc_norm), len(sc_norm), f"Mode: {sc_mode}"),
        )

        # 4. FoundersPrime API
        t0 = utcnow_iso()
        fp_data, fp_mode = _fetch_or_cache(
            conn, "foundersprime_deals", "foundersprime", CACHE_DIR / "foundersprime.json", _fetch_foundersprime, force_refresh
        )
        fp_norm = _normalize_foundersprime(fp_data.get("deals", []))
        all_records.extend(fp_norm)
        source_counts["foundersprime"] = len(fp_norm)
        conn.execute(
            "INSERT INTO synchronization_logs (source_id, started_at, finished_at, status, records_fetched, records_imported, message) VALUES (?,?,?,?,?,?,?)",
            ("foundersprime", t0, utcnow_iso(), "success", len(fp_norm), len(fp_norm), f"Mode: {fp_mode}"),
        )

        # 5. Startup India Playbook (June 2026) & UBP MSME
        t0 = utcnow_iso()
        pb_pdf = RAW_DIR / "startup_schemes_playbook_june_2026.pdf"
        pb_schemes = parse_startup_india_playbook(pb_pdf)
        pb_norm = _normalize_playbook(pb_schemes)
        # Put official Indian govt schemes FIRST so they become the authoritative primary record during dedupe
        msme_cnt = sum(1 for r in pb_norm if r["primary_source"] == "ubp_msme")
        sih_cnt = len(pb_norm) - msme_cnt
        source_counts["startup_india"] = sih_cnt
        source_counts["ubp_msme"] = msme_cnt
        conn.execute(
            "INSERT INTO synchronization_logs (source_id, started_at, finished_at, status, records_fetched, records_imported, message) VALUES (?,?,?,?,?,?,?)",
            ("startup_india", t0, utcnow_iso(), "success", sih_cnt, sih_cnt, "Parsed official June 2026 Playbook PDF"),
        )
        conn.execute(
            "INSERT INTO synchronization_logs (source_id, started_at, finished_at, status, records_fetched, records_imported, message) VALUES (?,?,?,?,?,?,?)",
            ("ubp_msme", t0, utcnow_iso(), "success", msme_cnt, msme_cnt, "MSME schemes verified via Playbook & UBP portal"),
        )

        # 6. NSFDC Official Schemes & Channel Partners
        t0 = utcnow_iso()
        nsfdc_norm = _verified_nsfdc_schemes()
        source_counts["nsfdc"] = len(nsfdc_norm)

        # Order: NSFDC -> Startup India Playbook -> CreditBase -> StartupCredits.fyi -> FoundersPrime -> StartupPerks
        ordered = nsfdc_norm + pb_norm + all_records
        deduped_records, deduped_count = _deduplicate_opportunities(ordered)

        # Preserve user bookmarks across re-sync by mapping slug -> saved (user_id, notes)
        saved_backup = conn.execute(
            """
            SELECT s.user_id, s.notes, o.slug
            FROM saved_opportunities s
            JOIN opportunities o ON o.id = s.opportunity_id
            """
        ).fetchall()

        conn.execute("DELETE FROM eligibility_rules")
        conn.execute("DELETE FROM opportunities")

        used_slugs: set[str] = set()
        opp_rows: list[tuple[Any, ...]] = []
        rec_by_slug: dict[str, dict[str, Any]] = {}
        now_stamp = utcnow_iso()
        for rec in deduped_records:
            slug = rec["slug"]
            if slug in used_slugs:
                slug = f"{slug}-{len(used_slugs)}"
            used_slugs.add(slug)
            rec_by_slug[slug] = rec
            opp_rows.append(
                (
                    slug,
                    rec["dedupe_key"],
                    rec["name"],
                    rec["provider"],
                    rec["category_slug"],
                    rec["program_type"],
                    json.dumps(rec.get("sector_tags") or []),
                    rec.get("value_text") or "",
                    rec.get("value_usd"),
                    rec.get("value_inr"),
                    rec.get("short_description") or "",
                    rec.get("full_description") or "",
                    rec.get("eligibility_summary") or "",
                    json.dumps(rec.get("eligibility") or []),
                    json.dumps(rec.get("countries") or []),
                    rec.get("regions_text") or "",
                    int(rec.get("india_eligible") or 0),
                    json.dumps(rec.get("stages") or []),
                    rec.get("registration_required"),
                    int(rec.get("dpiit_required") or 0),
                    int(rec.get("udyam_required") or 0),
                    int(rec.get("partner_required") or 0),
                    rec.get("max_funding_usd"),
                    rec.get("max_age_years"),
                    json.dumps(rec.get("social_categories") or []),
                    rec.get("income_limit_inr"),
                    rec.get("deadline_status") or "Rolling",
                    rec.get("deadline_date") or "",
                    rec.get("last_verified") or "",
                    rec.get("apply_url") or "",
                    rec.get("source_url") or "",
                    rec.get("primary_source") or "creditbase",
                    json.dumps(rec.get("attributions") or []),
                    int(rec.get("is_govt") or 0),
                    int(rec.get("is_marginalized_focus") or 0),
                    int(rec.get("is_featured") or 0),
                    json.dumps(rec["calculator_preset"]) if rec.get("calculator_preset") else None,
                    now_stamp,
                )
            )

        conn.executemany(
            """
            INSERT INTO opportunities (
                slug, dedupe_key, name, provider, category_slug, program_type,
                sector_tags_json, value_text, value_usd, value_inr,
                short_description, full_description, eligibility_summary, eligibility_json,
                countries_json, regions_text, india_eligible, stages_json,
                registration_required, dpiit_required, udyam_required, partner_required,
                max_funding_usd, max_age_years, social_categories_json, income_limit_inr,
                deadline_status, deadline_date, last_verified, apply_url, source_url,
                primary_source, attributions_json, is_govt, is_marginalized_focus,
                is_featured, calculator_preset_json, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            opp_rows,
        )

        slug_to_id: dict[str, int] = {
            r["slug"]: int(r["id"])
            for r in conn.execute("SELECT id, slug FROM opportunities").fetchall()
        }
        all_rules: list[tuple[Any, ...]] = []
        for slug, opp_id in slug_to_id.items():
            rec = rec_by_slug.get(slug)
            if rec:
                all_rules.extend(_build_rules_for_opportunity(opp_id, rec))
        if all_rules:
            conn.executemany(
                """
                INSERT INTO eligibility_rules (opportunity_id, rule_key, operator, rule_value, severity, explanation)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                all_rules,
            )

        # Restore saved bookmarks
        if saved_backup:
            bookmark_rows = [
                (sb["user_id"], slug_to_id[sb["slug"]], sb["notes"])
                for sb in saved_backup
                if sb["slug"] in slug_to_id
            ]
            if bookmark_rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO saved_opportunities (user_id, opportunity_id, notes) VALUES (?, ?, ?)",
                    bookmark_rows,
                )

        # Lending partners
        partners = parse_nsfdc_partner_files(RAW_DIR / "nsfdc")
        partners = geocode_partners(partners, fetch_missing=geocode_missing)
        conn.execute("DELETE FROM lending_partners")
        partner_rows = [
            (
                p["slug"],
                p["name"],
                p["partner_type"],
                p["state"],
                p["district_city"],
                p["address"],
                p["pincode"],
                p["contact_info"],
                json.dumps(p["schemes"]),
                p["website"],
                p["authorization_details"],
                p["latitude"],
                p["longitude"],
                p["coord_verified"],
                p["source_name"],
                p["source_url"],
            )
            for p in partners
        ]
        if partner_rows:
            conn.executemany(
                """
                INSERT INTO lending_partners (
                    slug, name, partner_type, state, district_city, address, pincode,
                    contact_info, schemes_json, website, authorization_details,
                    latitude, longitude, coord_verified, source_name, source_url
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                partner_rows,
            )

        conn.execute(
            "INSERT INTO synchronization_logs (source_id, started_at, finished_at, status, records_fetched, records_imported, records_deduped, message) VALUES (?,?,?,?,?,?,?,?)",
            ("nsfdc", t0, utcnow_iso(), "success", len(nsfdc_norm) + len(partners), len(nsfdc_norm) + len(partners), 0, f"Imported {len(nsfdc_norm)} NSFDC schemes & {len(partners)} authorized partners"),
        )

        # Update source metadata
        now_iso = utcnow_iso()
        for sid, cnt in source_counts.items():
            conn.execute(
                "UPDATE data_sources SET last_synced_at = ?, record_count = ?, status = 'active' WHERE id = ?",
                (now_iso, cnt, sid),
            )

        conn.commit()
        summary = {
            "started_at": started,
            "finished_at": now_iso,
            "sources": source_counts,
            "total_raw": len(ordered),
            "total_opportunities": len(deduped_records),
            "deduped": deduped_count,
            "total_partners": len(partners),
        }
    finally:
        conn.close()

    return summary
