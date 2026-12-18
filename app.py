"""Flask backend application for Searchfyi."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
from typing import Any

from flask import Flask, g, jsonify, render_template, request
from werkzeug.security import check_password_hash, generate_password_hash

from searchfyi.assistant import answer_question
from searchfyi.calculator import calculate_repayment
from searchfyi.db import ensure_user, get_connection, init_db, parse_json_field
from searchfyi.geo import resolve_opportunity_coords
from searchfyi.ingest import CACHE_DIR, RAW_DIR, sync_all_data
from searchfyi.matching import STATUS_ORDER, evaluate_opportunity

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False
app.config["TEMPLATES_AUTO_RELOAD"] = True


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = get_connection()
    return g.db


@app.teardown_appcontext
def close_db(exception: Any = None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _get_session_key() -> str:
    return (
        request.headers.get("X-Session-Key")
        or request.args.get("session_key")
        or "default-local-founder"
    )


def _get_active_profile(conn: sqlite3.Connection, user_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM founder_profiles WHERE user_id = ?", (user_id,)
    ).fetchone()
    return dict(row) if row else None


def _serialize_opp(row: sqlite3.Row | dict[str, Any], saved_ids: set[int] | None = None, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    d = dict(row)
    item = {
        "id": d["id"],
        "slug": d["slug"],
        "name": d["name"],
        "provider": d["provider"],
        "category_slug": d["category_slug"],
        "program_type": d["program_type"],
        "sector_tags": parse_json_field(d.get("sector_tags_json"), []),
        "value_text": d["value_text"],
        "value_usd": d["value_usd"],
        "value_inr": d["value_inr"],
        "short_description": d["short_description"],
        "full_description": d["full_description"],
        "eligibility_summary": d["eligibility_summary"],
        "eligibility": parse_json_field(d.get("eligibility_json"), []),
        "countries": parse_json_field(d.get("countries_json"), []),
        "regions_text": d["regions_text"],
        "india_eligible": bool(d["india_eligible"]),
        "stages": parse_json_field(d.get("stages_json"), []),
        "registration_required": d["registration_required"],
        "dpiit_required": bool(d["dpiit_required"]),
        "udyam_required": bool(d["udyam_required"]),
        "partner_required": bool(d["partner_required"]),
        "max_funding_usd": d["max_funding_usd"],
        "max_age_years": d["max_age_years"],
        "social_categories": parse_json_field(d.get("social_categories_json"), []),
        "income_limit_inr": d["income_limit_inr"],
        "deadline_status": d["deadline_status"],
        "deadline_date": d["deadline_date"],
        "last_verified": d["last_verified"],
        "apply_url": d["apply_url"],
        "source_url": d["source_url"],
        "primary_source": d["primary_source"],
        "attributions": parse_json_field(d.get("attributions_json"), []),
        "is_govt": bool(d["is_govt"]),
        "is_marginalized_focus": bool(d["is_marginalized_focus"]),
        "is_featured": bool(d["is_featured"]),
        "calculator_preset": parse_json_field(d.get("calculator_preset_json"), None),
        "is_saved": d["id"] in (saved_ids or set()),
    }
    if profile:
        item["match"] = evaluate_opportunity(profile, d)
    else:
        item["match"] = None
    return item


def _ensure_bootstrapped() -> None:
    """Fast-check database readiness; initialize & seed only when empty."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT COUNT(*) AS c FROM opportunities").fetchone()
        if row and int(row["c"]) > 0:
            # Ensure users table has password_hash on fast path too
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "password_hash" in cols:
                return
    except Exception:
        pass
    finally:
        try:
            conn.close()
        except Exception:
            pass

    init_db()
    conn = get_connection()
    try:
        cnt = conn.execute("SELECT COUNT(*) AS c FROM opportunities").fetchone()["c"]
        if cnt == 0 and (CACHE_DIR / "creditbase_programs.json").exists():
            conn.close()
            sync_all_data(force_refresh=False, geocode_missing=False)
            return
    finally:
        try:
            conn.close()
        except Exception:
            pass


_ensure_bootstrapped()


@app.route("/")
def index() -> str:
    return render_template("index.html")


@app.route("/api/health")
def api_health():
    conn = get_db()
    opp_count = conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0]
    partner_count = conn.execute("SELECT COUNT(*) FROM lending_partners").fetchone()[0]
    return jsonify({"status": "ok", "app": "Searchfyi", "opportunities": opp_count, "partners": partner_count})


def _public_user(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "session_key": row["session_key"],
    }


@app.route("/api/auth/me")
def api_auth_me():
    conn = get_db()
    skey = _get_session_key()
    row = conn.execute(
        "SELECT id, name, email, password_hash, session_key FROM users WHERE session_key = ?",
        (skey,),
    ).fetchone()
    if row and row["email"] and row["password_hash"]:
        return jsonify({"user": _public_user(row)})
    return jsonify({"user": None})


@app.route("/api/auth/signup", methods=["POST"])
def api_auth_signup():
    conn = get_db()
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not name or not email or "@" not in email or "." not in email:
        return jsonify({"error": "Please enter your full name and a valid email address."}), 400
    if len(password) < 4:
        return jsonify({"error": "Password must be at least 4 characters."}), 400

    existing = conn.execute("SELECT id FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
    if existing:
        return jsonify({"error": "An account with this email already exists. Please log in."}), 409

    skey = secrets.token_urlsafe(24)
    pw_hash = generate_password_hash(password)
    cur = conn.execute(
        "INSERT INTO users (session_key, name, email, password_hash) VALUES (?, ?, ?, ?)",
        (skey, name, email, pw_hash),
    )
    new_uid = int(cur.lastrowid)

    # Carry over any saved opportunities from current guest session
    guest_key = _get_session_key()
    guest = conn.execute("SELECT id FROM users WHERE session_key = ?", (guest_key,)).fetchone()
    if guest and int(guest["id"]) != new_uid:
        conn.execute(
            """
            INSERT OR IGNORE INTO saved_opportunities (user_id, opportunity_id, notes)
            SELECT ?, opportunity_id, notes FROM saved_opportunities WHERE user_id = ?
            """,
            (new_uid, guest["id"]),
        )
    conn.commit()
    user_row = conn.execute(
        "SELECT id, name, email, session_key FROM users WHERE id = ?",
        (new_uid,),
    ).fetchone()
    return jsonify({"user": _public_user(user_row)}), 201


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    conn = get_db()
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        return jsonify({"error": "Email and password are required."}), 400

    row = conn.execute(
        "SELECT id, name, email, password_hash, session_key FROM users WHERE LOWER(email) = ?",
        (email,),
    ).fetchone()
    if not row or not row["password_hash"] or not check_password_hash(row["password_hash"], password):
        return jsonify({"error": "Invalid email or password."}), 401

    return jsonify({"user": _public_user(row)})


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    return jsonify({"status": "logged_out"})


@app.route("/api/categories")
def api_categories():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT c.*, COUNT(o.id) AS count
        FROM categories c
        LEFT JOIN opportunities o ON o.category_slug = c.slug
        GROUP BY c.slug
        ORDER BY c.sort_order ASC
        """
    ).fetchall()
    return jsonify({"categories": [dict(r) for r in rows]})


@app.route("/api/overview")
def api_overview():
    conn = get_db()
    uid = ensure_user(conn, _get_session_key())
    profile = _get_active_profile(conn, uid)
    saved_ids = {r["opportunity_id"] for r in conn.execute("SELECT opportunity_id FROM saved_opportunities WHERE user_id = ?", (uid,)).fetchall()}

    cats = conn.execute(
        """
        SELECT c.*, COUNT(o.id) AS count
        FROM categories c
        LEFT JOIN opportunities o ON o.category_slug = c.slug
        GROUP BY c.slug
        ORDER BY c.sort_order ASC
        """
    ).fetchall()

    totals = conn.execute(
        """
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN is_govt = 1 THEN 1 ELSE 0 END) AS govt_count,
            SUM(CASE WHEN is_marginalized_focus = 1 THEN 1 ELSE 0 END) AS marginalized_count,
            SUM(CASE WHEN india_eligible = 1 THEN 1 ELSE 0 END) AS india_count
        FROM opportunities
        """
    ).fetchone()
    partner_total = conn.execute("SELECT COUNT(*) FROM lending_partners").fetchone()[0]

    featured_govt = conn.execute(
        """
        SELECT * FROM opportunities
        WHERE is_govt = 1 AND (is_featured = 1 OR is_marginalized_focus = 1)
        ORDER BY is_marginalized_focus DESC, is_featured DESC, value_inr DESC NULLS LAST
        LIMIT 6
        """
    ).fetchall()

    featured_private = conn.execute(
        """
        SELECT * FROM opportunities
        WHERE is_govt = 0 AND india_eligible = 1 AND value_usd IS NOT NULL
        ORDER BY is_featured DESC, value_usd DESC
        LIMIT 6
        """
    ).fetchall()

    recent = conn.execute(
        """
        SELECT * FROM opportunities
        WHERE last_verified != ''
        ORDER BY last_verified DESC, id DESC
        LIMIT 6
        """
    ).fetchall()

    sources = conn.execute("SELECT * FROM data_sources ORDER BY record_count DESC").fetchall()

    return jsonify(
        {
            "stats": {
                "total_opportunities": totals["total"] or 0,
                "govt_opportunities": totals["govt_count"] or 0,
                "marginalized_opportunities": totals["marginalized_count"] or 0,
                "india_eligible": totals["india_count"] or 0,
                "lending_partners": partner_total,
                "saved_count": len(saved_ids),
            },
            "categories": [dict(c) for c in cats],
            "featured_govt": [_serialize_opp(r, saved_ids, profile) for r in featured_govt],
            "featured_private": [_serialize_opp(r, saved_ids, profile) for r in featured_private],
            "recently_verified": [_serialize_opp(r, saved_ids, profile) for r in recent],
            "sources": [dict(s) for s in sources],
            "has_profile": profile is not None,
        }
    )


@app.route("/api/opportunities")
def api_opportunities():
    conn = get_db()
    uid = ensure_user(conn, _get_session_key())
    profile = _get_active_profile(conn, uid)
    saved_ids = {r["opportunity_id"] for r in conn.execute("SELECT opportunity_id FROM saved_opportunities WHERE user_id = ?", (uid,)).fetchall()}

    q = (request.args.get("q") or "").strip().lower()
    category = (request.args.get("category") or "").strip()
    india_only = request.args.get("india_only") in ("1", "true")
    govt_only = request.args.get("govt_only") in ("1", "true")
    marginalized_only = request.args.get("marginalized_only") in ("1", "true")
    unregistered_only = request.args.get("unregistered_only") in ("1", "true")
    no_partner_only = request.args.get("no_partner_only") in ("1", "true")
    source = (request.args.get("source") or "").strip()
    match_filter = (request.args.get("match_filter") or "").strip()
    sort_by = (request.args.get("sort") or "relevance").strip()
    page = max(1, int(request.args.get("page", 1)))
    per_page = min(50, max(6, int(request.args.get("per_page", 18))))

    where = ["1=1"]
    params: list[Any] = []

    if category and category != "all":
        where.append("category_slug = ?")
        params.append(category)
    if india_only:
        where.append("india_eligible = 1")
    if govt_only:
        where.append("is_govt = 1")
    if marginalized_only:
        where.append("is_marginalized_focus = 1")
    if unregistered_only:
        where.append("(registration_required = 0 OR (dpiit_required = 0 AND udyam_required = 0 AND (registration_required IS NULL OR registration_required = 0) AND partner_required = 0))")
    if no_partner_only:
        where.append("partner_required = 0")
    if source:
        where.append("(primary_source = ? OR attributions_json LIKE ?)")
        params.extend([source, f"%{source}%"])

    if q:
        terms = [t for t in q.split() if t]
        for term in terms[:6]:
            like = f"%{term}%"
            where.append(
                "(LOWER(name) LIKE ? OR LOWER(provider) LIKE ? OR LOWER(short_description) LIKE ? OR LOWER(eligibility_summary) LIKE ? OR LOWER(sector_tags_json) LIKE ?)"
            )
            params.extend([like, like, like, like, like])

    sql = f"SELECT * FROM opportunities WHERE {' AND '.join(where)}"
    rows = conn.execute(sql, params).fetchall()

    items = [_serialize_opp(r, saved_ids, profile) for r in rows]

    if match_filter and profile:
        items = [it for it in items if it["match"] and it["match"]["match_status"] == match_filter]

    # Sorting
    if sort_by == "value_desc":
        items.sort(key=lambda x: ((x["value_usd"] or 0), 1 if x["is_govt"] else 0), reverse=True)
    elif sort_by == "verified_desc":
        items.sort(key=lambda x: (x["last_verified"] or "", x["value_usd"] or 0), reverse=True)
    elif sort_by == "name_asc":
        items.sort(key=lambda x: (x["name"] or "").lower())
    elif sort_by == "match_desc" and profile:
        items.sort(
            key=lambda x: (
                STATUS_ORDER.get(x["match"]["match_status"], 9),
                -(x["match"]["match_score"] or 0),
                -(x["value_usd"] or 0),
            )
        )
    else:
        # Relevance: prioritize featured/matched + India + value
        if profile:
            items.sort(
                key=lambda x: (
                    STATUS_ORDER.get(x["match"]["match_status"], 9),
                    -(x["match"]["match_score"] or 0),
                    -(1 if x["is_featured"] else 0),
                    -(x["value_usd"] or 0),
                )
            )
        else:
            items.sort(
                key=lambda x: (
                    -(1 if x["is_featured"] else 0),
                    -(1 if x["is_marginalized_focus"] else 0),
                    -(1 if x["india_eligible"] else 0),
                    -(x["value_usd"] or 0),
                )
            )

    total = len(items)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    start = (page - 1) * per_page
    paginated = items[start : start + per_page]

    return jsonify(
        {
            "total": total,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
            "has_profile": profile is not None,
            "items": paginated,
        }
    )


@app.route("/api/opportunities/<slug>")
def api_opportunity_detail(slug: str):
    conn = get_db()
    uid = ensure_user(conn, _get_session_key())
    profile = _get_active_profile(conn, uid)
    saved_ids = {r["opportunity_id"] for r in conn.execute("SELECT opportunity_id FROM saved_opportunities WHERE user_id = ?", (uid,)).fetchall()}

    row = conn.execute("SELECT * FROM opportunities WHERE slug = ?", (slug,)).fetchone()
    if not row:
        return jsonify({"error": "Opportunity not found"}), 404

    rules = conn.execute(
        "SELECT rule_key, operator, rule_value, severity, explanation FROM eligibility_rules WHERE opportunity_id = ?",
        (row["id"],),
    ).fetchall()

    item = _serialize_opp(row, saved_ids, profile)
    item["rules"] = [dict(r) for r in rules]
    return jsonify({"opportunity": item})


@app.route("/api/profile", methods=["GET", "POST"])
def api_profile():
    conn = get_db()
    uid = ensure_user(conn, _get_session_key())

    if request.method == "GET":
        prof = _get_active_profile(conn, uid)
        if not prof:
            return jsonify({"profile": None})
        prof["required_benefits"] = parse_json_field(prof.get("required_benefits_json"), [])
        return jsonify({"profile": prof})

    data = request.get_json(silent=True) or {}
    req_benefits = data.get("required_benefits") or []
    if isinstance(req_benefits, str):
        req_benefits = [req_benefits]

    def _opt_float(v: Any) -> float | None:
        if v is None or v == "":
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    conn.execute(
        """
        INSERT INTO founder_profiles (
            user_id, full_name, country, state, district, industry, stage,
            registration_status, company_age_years, dpiit_recognized, udyam_registered,
            funding_raised_usd, required_funding_inr, social_category, is_woman_founder,
            annual_family_income_inr, required_benefits_json, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(user_id) DO UPDATE SET
            full_name = excluded.full_name,
            country = excluded.country,
            state = excluded.state,
            district = excluded.district,
            industry = excluded.industry,
            stage = excluded.stage,
            registration_status = excluded.registration_status,
            company_age_years = excluded.company_age_years,
            dpiit_recognized = excluded.dpiit_recognized,
            udyam_registered = excluded.udyam_registered,
            funding_raised_usd = excluded.funding_raised_usd,
            required_funding_inr = excluded.required_funding_inr,
            social_category = excluded.social_category,
            is_woman_founder = excluded.is_woman_founder,
            annual_family_income_inr = excluded.annual_family_income_inr,
            required_benefits_json = excluded.required_benefits_json,
            updated_at = datetime('now')
        """,
        (
            uid,
            (data.get("full_name") or "").strip(),
            (data.get("country") or "IN").strip().upper(),
            (data.get("state") or "").strip(),
            (data.get("district") or "").strip(),
            (data.get("industry") or "").strip(),
            (data.get("stage") or "idea").strip().lower(),
            (data.get("registration_status") or "unregistered").strip().lower(),
            _opt_float(data.get("company_age_years")) or 0.0,
            1 if data.get("dpiit_recognized") else 0,
            1 if data.get("udyam_registered") else 0,
            _opt_float(data.get("funding_raised_usd")) or 0.0,
            _opt_float(data.get("required_funding_inr")) or 0.0,
            (data.get("social_category") or "unspecified").strip().lower(),
            1 if data.get("is_woman_founder") else 0,
            _opt_float(data.get("annual_family_income_inr")),
            json.dumps(req_benefits),
        ),
    )
    conn.commit()
    prof = _get_active_profile(conn, uid)
    if prof:
        prof["required_benefits"] = parse_json_field(prof.get("required_benefits_json"), [])
    return jsonify({"status": "saved", "profile": prof})


@app.route("/api/dashboard")
def api_dashboard():
    conn = get_db()
    uid = ensure_user(conn, _get_session_key())
    profile = _get_active_profile(conn, uid)
    saved_ids = {r["opportunity_id"] for r in conn.execute("SELECT opportunity_id FROM saved_opportunities WHERE user_id = ?", (uid,)).fetchall()}

    rows = conn.execute("SELECT * FROM opportunities").fetchall()
    all_opps = [_serialize_opp(r, saved_ids, profile) for r in rows]

    counts_by_status = {
        "Potential Match": 0,
        "Partially Matched": 0,
        "Needs Verification": 0,
        "Not Eligible": 0,
    }

    if profile:
        for it in all_opps:
            st = it["match"]["match_status"]
            counts_by_status[st] = counts_by_status.get(st, 0) + 1
        ranked = sorted(
            all_opps,
            key=lambda x: (
                STATUS_ORDER.get(x["match"]["match_status"], 9),
                -(x["match"]["match_score"] or 0),
                -(1 if x["is_featured"] else 0),
                -(x["value_usd"] or 0),
            ),
        )
    else:
        ranked = sorted(
            all_opps,
            key=lambda x: (
                -(1 if x["is_featured"] else 0),
                -(1 if x["india_eligible"] else 0),
                -(x["value_usd"] or 0),
            ),
        )

    eligible_pool = [it for it in ranked if not profile or it["match"]["match_status"] in ("Potential Match", "Partially Matched", "Needs Verification")]

    recommended = eligible_pool[:8]
    govt_matches = [it for it in eligible_pool if it["is_govt"]][:8]
    credit_matches = [it for it in eligible_pool if it["category_slug"] in ("startup-credits", "ai-credits", "cloud-credits")][:8]
    funding_matches = [it for it in eligible_pool if it["category_slug"] in ("grants-funding", "business-loans")][:8]
    saved_items = [it for it in all_opps if it["is_saved"]]
    deadlines = [
        it for it in eligible_pool
        if it["deadline_status"] and it["deadline_status"].lower() not in ("rolling", "ongoing")
    ][:6]
    recently_added = sorted(all_opps, key=lambda x: (x["last_verified"] or "", x["id"]), reverse=True)[:6]

    return jsonify(
        {
            "has_profile": profile is not None,
            "profile": profile,
            "match_counts": counts_by_status,
            "recommended": recommended,
            "matching_govt_schemes": govt_matches,
            "matching_credits": credit_matches,
            "funding_opportunities": funding_matches,
            "saved_programmes": saved_items,
            "upcoming_deadlines": deadlines,
            "recently_added": recently_added,
        }
    )


@app.route("/api/saved", methods=["GET", "POST"])
def api_saved():
    conn = get_db()
    uid = ensure_user(conn, _get_session_key())
    profile = _get_active_profile(conn, uid)

    if request.method == "GET":
        rows = conn.execute(
            """
            SELECT o.*
            FROM saved_opportunities s
            JOIN opportunities o ON o.id = s.opportunity_id
            WHERE s.user_id = ?
            ORDER BY s.created_at DESC
            """,
            (uid,),
        ).fetchall()
        saved_ids = {r["id"] for r in rows}
        return jsonify({"items": [_serialize_opp(r, saved_ids, profile) for r in rows]})

    data = request.get_json(silent=True) or {}
    # Support single save or batch sync of slugs from browser localStorage
    slugs = data.get("slugs")
    if isinstance(slugs, list):
        for sl in slugs:
            row = conn.execute("SELECT id FROM opportunities WHERE slug = ?", (sl,)).fetchone()
            if row:
                conn.execute(
                    "INSERT OR IGNORE INTO saved_opportunities (user_id, opportunity_id) VALUES (?, ?)",
                    (uid, row["id"]),
                )
        conn.commit()
        return jsonify({"status": "synced"})

    opp_id = data.get("opportunity_id")
    slug = data.get("slug")
    if not opp_id and slug:
        row = conn.execute("SELECT id FROM opportunities WHERE slug = ?", (slug,)).fetchone()
        opp_id = row["id"] if row else None

    if not opp_id:
        return jsonify({"error": "opportunity_id or slug required"}), 400

    conn.execute(
        "INSERT OR IGNORE INTO saved_opportunities (user_id, opportunity_id, notes) VALUES (?, ?, ?)",
        (uid, int(opp_id), (data.get("notes") or "").strip()),
    )
    conn.commit()
    return jsonify({"status": "saved", "opportunity_id": int(opp_id)})


@app.route("/api/saved/<int:opp_id>", methods=["DELETE"])
def api_unsave(opp_id: int):
    conn = get_db()
    uid = ensure_user(conn, _get_session_key())
    conn.execute(
        "DELETE FROM saved_opportunities WHERE user_id = ? AND opportunity_id = ?",
        (uid, opp_id),
    )
    conn.commit()
    return jsonify({"status": "removed", "opportunity_id": opp_id})


@app.route("/api/calculator/presets")
def api_calculator_presets():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT slug, name, provider, value_text, apply_url, source_url, calculator_preset_json
        FROM opportunities
        WHERE calculator_preset_json IS NOT NULL
        ORDER BY is_marginalized_focus DESC, id ASC
        """
    ).fetchall()
    presets = []
    for r in rows:
        preset = parse_json_field(r["calculator_preset_json"], {})
        if preset:
            presets.append(
                {
                    "slug": r["slug"],
                    "name": r["name"],
                    "provider": r["provider"],
                    "value_text": r["value_text"],
                    "apply_url": r["apply_url"],
                    "source_url": r["source_url"],
                    **preset,
                }
            )
    # Add UNY Small Finance Bank variant (15% p.a. verified on nsfdc.nic.in/scheme)
    presets.append(
        {
            "slug": "nsfdc-udyam-nidhi-sfb",
            "name": "NSFDC Udyam Nidhi Yojana (Small Finance Banks)",
            "provider": "NSFDC via Small Finance Banks",
            "value_text": "Up to ₹4.50 lakh @ 15% p.a.",
            "apply_url": "https://pmsuraj.dosje.gov.in/",
            "source_url": "https://nsfdc.nic.in/scheme",
            "label": "NSFDC Udyam Nidhi Yojana - SFB (15.0% p.a., 5 yrs, Half-Yearly)",
            "default_amount": 450000,
            "max_amount": 450000,
            "annual_rate": 15.0,
            "tenure_months": 60,
            "frequency": "half_yearly",
            "moratorium_months": 3,
            "currency": "INR",
            "notes": "15% p.a. beneficiary rate when routed via Small Finance Banks; quarterly or half-yearly installments over 5 years incl. 3-month moratorium.",
        }
    )
    return jsonify({"presets": presets})


@app.route("/api/calculator", methods=["POST"])
def api_calculate():
    data = request.get_json(silent=True) or {}
    try:
        result = calculate_repayment(
            loan_amount=float(data.get("loan_amount", 500000)),
            annual_rate=float(data.get("annual_rate", 8.0)),
            tenure_months=int(data.get("tenure_months", 60)),
            frequency=str(data.get("frequency", "quarterly")),
            moratorium_months=int(data.get("moratorium_months", 6)),
            moratorium_mode=str(data.get("moratorium_mode", "interest_only")),
        )
        return jsonify(result)
    except (TypeError, ValueError) as exc:
        return jsonify({"error": f"Invalid calculator inputs: {exc}"}), 400


@app.route("/api/partners")
def api_partners():
    conn = get_db()
    q = (request.args.get("q") or "").strip().lower()
    state = (request.args.get("state") or "").strip()
    partner_type = (request.args.get("partner_type") or "").strip()
    scheme = (request.args.get("scheme") or "").strip().lower()

    where = ["1=1"]
    params: list[Any] = []
    if state and state != "all":
        where.append("(LOWER(state) = ? OR LOWER(state) LIKE ?)")
        params.extend([state.lower(), f"%{state.lower()}%"])
    if partner_type and partner_type != "all":
        where.append("partner_type = ?")
        params.append(partner_type)
    if scheme and scheme != "all":
        where.append("LOWER(schemes_json) LIKE ?")
        params.append(f"%{scheme}%")
    if q:
        like = f"%{q}%"
        where.append("(LOWER(name) LIKE ? OR LOWER(state) LIKE ? OR LOWER(district_city) LIKE ? OR LOWER(address) LIKE ? OR LOWER(pincode) LIKE ?)")
        params.extend([like, like, like, like, like])

    rows = conn.execute(
        f"SELECT * FROM lending_partners WHERE {' AND '.join(where)} ORDER BY coord_verified DESC, state ASC, name ASC",
        params,
    ).fetchall()

    all_states = [
        r["state"]
        for r in conn.execute("SELECT DISTINCT state FROM lending_partners ORDER BY state ASC").fetchall()
    ]
    all_types = [
        r["partner_type"]
        for r in conn.execute("SELECT DISTINCT partner_type FROM lending_partners ORDER BY partner_type ASC").fetchall()
    ]

    partners = []
    for r in rows:
        d = dict(r)
        d["schemes"] = parse_json_field(d.pop("schemes_json", "[]"), [])
        d["coord_verified"] = bool(d["coord_verified"])
        partners.append(d)

    return jsonify(
        {
            "total": len(partners),
            "states": all_states,
            "partner_types": all_types,
            "partners": partners,
        }
    )


@app.route("/api/global-partners")
def api_global_partners():
    """Return worldwide lending partners + all 1,883+ global credits, GPU, grant & scheme providers for the interactive map."""
    conn = get_db()
    q = (request.args.get("q") or "").strip().lower()
    scope = (request.args.get("scope") or "all").strip().lower()
    region = (request.args.get("region") or "all").strip()
    page = max(1, int(request.args.get("page", 1)))
    per_page = min(30, max(8, int(request.args.get("per_page", 15))))

    unified: list[dict[str, Any]] = []
    counts: dict[str, int] = {"all": 0, "lending-partner": 0}
    region_set: set[str] = set()

    # 1. Verified NSFDC Authorized Lending Partners (India)
    p_rows = conn.execute("SELECT * FROM lending_partners ORDER BY coord_verified DESC, state ASC, name ASC").fetchall()
    for r in p_rows:
        schemes = parse_json_field(r["schemes_json"], [])
        region_lbl = r["state"] or "India"
        region_set.add(region_lbl)
        unified.append(
            {
                "id": f"lp-{r['id']}",
                "slug": r["slug"],
                "kind": "lending_partner",
                "category_slug": "lending-partner",
                "badge": r["partner_type"],
                "name": r["name"],
                "provider": "NSFDC Authorized Channel Partner",
                "region": region_lbl,
                "address": r["address"],
                "contact_info": r["contact_info"],
                "tags": schemes,
                "value_text": " · ".join(schemes[:2]) if schemes else "Authorized SC Lending Partner",
                "value_usd": None,
                "value_inr": None,
                "apply_url": r["website"] or r["source_url"],
                "latitude": r["latitude"],
                "longitude": r["longitude"],
                "coord_verified": bool(r["coord_verified"]),
                "is_india": True,
            }
        )
        counts["lending-partner"] += 1

    # 2. All Worldwide Opportunities (Cloud, AI/GPU, Grants, Govt, Loans, Discounts, Accelerators)
    o_rows = conn.execute(
        "SELECT id, slug, name, provider, category_slug, program_type, value_text, value_usd, value_inr, countries_json, regions_text, india_eligible, apply_url, is_govt, is_marginalized_focus FROM opportunities ORDER BY is_featured DESC, is_marginalized_focus DESC, value_usd DESC NULLS LAST, id ASC"
    ).fetchall()
    for idx, r in enumerate(o_rows):
        cat = r["category_slug"]
        counts[cat] = counts.get(cat, 0) + 1
        countries = parse_json_field(r["countries_json"], [])
        lat, lon, hub_label = resolve_opportunity_coords(countries, r["regions_text"], idx)
        disp_region = r["regions_text"] or hub_label
        if r["india_eligible"]:
            region_set.add("India")
        if "GLOBAL" in countries or "global" in disp_region.lower():
            region_set.add("Global")
        for c in countries:
            if len(c) > 2 and c not in ("GLOBAL", "Not specified"):
                region_set.add(c)
        unified.append(
            {
                "id": f"opp-{r['id']}",
                "slug": r["slug"],
                "kind": "opportunity",
                "category_slug": cat,
                "badge": r["program_type"] or cat.replace("-", " ").title(),
                "name": r["name"],
                "provider": r["provider"],
                "region": disp_region,
                "address": f"{hub_label} · {disp_region}",
                "contact_info": r["value_text"] or "",
                "tags": [cat.replace("-", " ").title()],
                "value_text": r["value_text"] or "",
                "value_usd": r["value_usd"],
                "value_inr": r["value_inr"],
                "apply_url": r["apply_url"],
                "latitude": lat,
                "longitude": lon,
                "coord_verified": True,
                "is_india": bool(r["india_eligible"]),
            }
        )

    counts["all"] = len(unified)

    # Apply scope, region, and search filters
    filtered = unified
    if scope and scope != "all":
        filtered = [x for x in filtered if x["category_slug"] == scope]

    if region and region != "all":
        reg_low = region.lower()
        if reg_low == "india":
            filtered = [x for x in filtered if x["is_india"] or "india" in (x["region"] or "").lower()]
        else:
            filtered = [
                x for x in filtered
                if reg_low in (x["region"] or "").lower() or reg_low in (x["address"] or "").lower()
            ]

    if q:
        terms = [t for t in q.split() if t]
        filtered = [
            x for x in filtered
            if all(
                t in f"{x['name']} {x['provider']} {x['badge']} {x['region']} {x['address']} {x['value_text']} {' '.join(x['tags'])}".lower()
                for t in terms
            )
        ]

    total = len(filtered)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    start = (page - 1) * per_page
    items = filtered[start : start + per_page]

    map_points = [
        {
            "id": x["id"],
            "slug": x["slug"],
            "kind": x["kind"],
            "cat": x["category_slug"],
            "name": x["name"],
            "provider": x["provider"],
            "badge": x["badge"],
            "region": x["region"],
            "val": x["value_text"],
            "v_usd": x["value_usd"],
            "v_inr": x["value_inr"],
            "url": x["apply_url"],
            "lat": x["latitude"],
            "lon": x["longitude"],
        }
        for x in filtered
        if x["coord_verified"] and x["latitude"] is not None and x["longitude"] is not None
    ]

    return jsonify(
        {
            "total": total,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
            "counts": counts,
            "regions": sorted(region_set),
            "items": items,
            "map_points": map_points,
        }
    )


@app.route("/api/assistant", methods=["POST"])
def api_assistant():
    conn = get_db()
    uid = ensure_user(conn, _get_session_key())
    profile = _get_active_profile(conn, uid)
    data = request.get_json(silent=True) or {}
    question = data.get("question") or ""
    result = answer_question(conn, question, profile=profile)
    return jsonify(result)


@app.route("/api/sources")
def api_sources():
    conn = get_db()
    sources = [dict(r) for r in conn.execute("SELECT * FROM data_sources ORDER BY record_count DESC").fetchall()]
    logs = [
        dict(r)
        for r in conn.execute(
            """
            SELECT l.*, s.name AS source_name
            FROM synchronization_logs l
            LEFT JOIN data_sources s ON s.id = l.source_id
            ORDER BY l.id DESC
            LIMIT 25
            """
        ).fetchall()
    ]
    return jsonify({"sources": sources, "logs": logs})


@app.route("/api/sync", methods=["POST"])
def api_sync():
    data = request.get_json(silent=True) or {}
    refresh = bool(data.get("refresh", True))
    result = sync_all_data(force_refresh=refresh, geocode_missing=False)
    return jsonify({"status": "ok", "summary": result})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5050"))
    app.run(host="0.0.0.0", port=port, debug=False)
