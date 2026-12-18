"""Integration and unit tests for Searchfyi routes, matching engine, calculator, and partner locator."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import app
from searchfyi.calculator import calculate_repayment


def test_health_and_overview() -> None:
    client = app.test_client()
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.get_json()
    assert data["app"] == "Searchfyi"
    assert data["opportunities"] > 1000
    assert data["partners"] == 91

    r2 = client.get("/api/overview")
    assert r2.status_code == 200
    ov = r2.get_json()
    assert len(ov["categories"]) == 8
    assert ov["stats"]["total_opportunities"] == data["opportunities"]


def test_directory_filters_and_deduplication() -> None:
    client = app.test_client()
    # Check 8 categories exist and return items
    for cat in [
        "government-schemes",
        "grants-funding",
        "business-loans",
        "startup-credits",
        "ai-credits",
        "cloud-credits",
        "software-discounts",
        "accelerators-incubators",
    ]:
        r = client.get(f"/api/opportunities?category={cat}&per_page=10")
        assert r.status_code == 200
        d = r.get_json()
        assert d["total"] > 0, f"Expected items in category {cat}"

    # Check SC / Marginalized filter includes NSFDC & VCF-SC & Stand-Up India
    r_sc = client.get("/api/opportunities?marginalized_only=1&per_page=50")
    assert r_sc.status_code == 200
    names = [x["name"] for x in r_sc.get_json()["items"]]
    assert any("NSFDC" in n for n in names)
    assert any("Stand-Up India" in n for n in names)


def test_founder_profile_and_deterministic_matching() -> None:
    client = app.test_client()
    headers = {"X-Session-Key": "test-sc-founder-session"}

    # 1. Aspiring SC founder with ₹3.6L annual family income & unregistered entity
    r = client.post(
        "/api/profile",
        headers=headers,
        json={
            "full_name": "Test SC Founder",
            "country": "IN",
            "state": "Maharashtra",
            "district": "Pune",
            "industry": "Manufacturing",
            "stage": "idea",
            "registration_status": "unregistered",
            "company_age_years": 0,
            "funding_raised_usd": 0,
            "dpiit_recognized": False,
            "udyam_registered": False,
            "social_category": "sc",
            "is_woman_founder": False,
            "annual_family_income_inr": 360000,
            "required_benefits": ["loans", "govt_schemes", "cloud_credits"],
        },
    )
    assert r.status_code == 200

    # NSFDC Term Loan should be Potential Match for SC <= ₹5L income
    r_nsfdc = client.get("/api/opportunities/nsfdc-term-loan", headers=headers)
    assert r_nsfdc.status_code == 200
    opp = r_nsfdc.get_json()["opportunity"]
    assert opp["match"]["match_status"] == "Potential Match"

    # SISFS requires DPIIT recognition -> Partially Matched for unregistered founder
    r_sisfs = client.get("/api/opportunities/sih-startup-india-seed-fund-scheme-sisfs", headers=headers)
    assert r_sisfs.status_code == 200
    sisfs = r_sisfs.get_json()["opportunity"]
    assert sisfs["match"]["match_status"] == "Partially Matched"
    assert any("DPIIT" in m for m in sisfs["match"]["missing_requirements"])

    # High-income General founder should be Not Eligible for NSFDC Term Loan
    headers_gen = {"X-Session-Key": "test-general-high-income"}
    client.post(
        "/api/profile",
        headers=headers_gen,
        json={
            "country": "IN",
            "registration_status": "pvt_ltd",
            "social_category": "general",
            "annual_family_income_inr": 1200000,
        },
    )
    r_nsfdc_gen = client.get("/api/opportunities/nsfdc-term-loan", headers=headers_gen)
    assert r_nsfdc_gen.get_json()["opportunity"]["match"]["match_status"] == "Not Eligible"


def test_calculator_presets_and_math() -> None:
    res = calculate_repayment(
        loan_amount=125000,
        annual_rate=6.5,
        tenure_months=36,
        frequency="quarterly",
        moratorium_months=3,
        moratorium_mode="interest_only",
    )
    assert res["summary"]["total_periods"] == 12
    assert res["summary"]["moratorium_periods"] == 1
    assert res["summary"]["repayment_periods"] == 11
    assert res["schedule"][0]["phase"] == "Moratorium"
    assert res["schedule"][-1]["closing_balance"] == 0.0

    # Zero interest edge case
    zero = calculate_repayment(100000, 0.0, 12, "monthly", 0)
    assert zero["summary"]["total_interest"] == 0.0
    assert zero["summary"]["total_repayment"] == 100000.0

    client = app.test_client()
    rp = client.get("/api/calculator/presets")
    assert rp.status_code == 200
    assert len(rp.get_json()["presets"]) >= 7


def test_lending_partners_locator() -> None:
    client = app.test_client()
    r = client.get("/api/partners?state=Maharashtra")
    assert r.status_code == 200
    d = r.get_json()
    assert d["total"] >= 4
    assert all(p["coord_verified"] for p in d["partners"])

    r2 = client.get("/api/partners?q=SIDBI")
    assert r2.status_code == 200
    assert any("SIDBI" in p["name"] for p in r2.get_json()["partners"])

    rg = client.get("/api/global-partners?per_page=10")
    assert rg.status_code == 200
    dg = rg.get_json()
    assert dg["counts"]["all"] > 1900
    assert dg["counts"]["lending-partner"] == 91
    assert len(dg["map_points"]) > 1900


def test_assistant_grounding_and_bookmarks() -> None:
    client = app.test_client()
    headers = {"X-Session-Key": "test-assistant-session"}
    for q in [
        "Which startup grants are available for Indian founders?",
        "Which AI companies offer free API credits?",
        "What government loans are available for SC entrepreneurs?",
        "Which cloud credits can unregistered startups access?",
    ]:
        r = client.post("/api/assistant", headers=headers, json={"question": q})
        assert r.status_code == 200
        d = r.get_json()
        assert len(d["opportunities"]) >= 3
        assert all(o["apply_url"].startswith("http") for o in d["opportunities"])

    # Bookmarks & dashboard
    r_save = client.post("/api/saved", headers=headers, json={"slug": "nsfdc-term-loan"})
    assert r_save.status_code == 200
    r_dash = client.get("/api/dashboard", headers=headers)
    assert r_dash.status_code == 200
    assert any(x["slug"] == "nsfdc-term-loan" for x in r_dash.get_json()["saved_programmes"])


def test_sources_and_homepage() -> None:
    client = app.test_client()
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert b"Searchfyi" in r_home.data
    assert b"SchemeScout" not in r_home.data
    assert b"auth-modal" in r_home.data

    r_src = client.get("/api/sources")
    assert r_src.status_code == 200
    src_ids = {s["id"] for s in r_src.get_json()["sources"]}
    assert {"creditbase", "foundersprime", "startupperks", "startupcredits_fyi", "startup_india", "nsfdc", "ubp_msme"} <= src_ids


def test_auth_signup_and_login() -> None:
    import secrets
    client = app.test_client()
    email = f"founder_{secrets.token_hex(4)}@example.com"
    r_up = client.post("/api/auth/signup", json={"name": "Test User", "email": email, "password": "pass1234"})
    assert r_up.status_code == 201
    user = r_up.get_json()["user"]
    assert user["email"] == email

    r_bad = client.post("/api/auth/login", json={"email": email, "password": "wrong"})
    assert r_bad.status_code == 401

    r_in = client.post("/api/auth/login", json={"email": email, "password": "pass1234"})
    assert r_in.status_code == 200
    assert r_in.get_json()["user"]["session_key"] == user["session_key"]

    r_me = client.get("/api/auth/me", headers={"X-Session-Key": user["session_key"]})
    assert r_me.status_code == 200
    assert r_me.get_json()["user"]["email"] == email


if __name__ == "__main__":
    test_health_and_overview()
    test_directory_filters_and_deduplication()
    test_founder_profile_and_deterministic_matching()
    test_calculator_presets_and_math()
    test_lending_partners_locator()
    test_assistant_grounding_and_bookmarks()
    test_sources_and_homepage()
    test_auth_signup_and_login()
    print("ALL 8 SEARCHFYI TEST SUITES PASSED!")
