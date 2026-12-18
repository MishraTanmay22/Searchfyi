"""SQLite database initialization and connection helpers for Searchfyi."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from searchfyi.turso import TursoConnection

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.environ.get("SEARCHFYI_DB_PATH", str(DATA_DIR / "searchfyi.db")))


def _read_config_secret(key_name: str) -> str:
    val = os.environ.get(key_name, "").strip()
    if val:
        return val
    for fname in (".secrets", ".env"):
        p = BASE_DIR / fname
        if p.exists():
            try:
                for line in p.read_text(encoding="utf-8").splitlines():
                    s = line.strip()
                    if s and not s.startswith("#") and s.startswith(f"{key_name}="):
                        return s.split("=", 1)[1].strip().strip("\"'")
            except Exception:
                pass
    return ""

CATEGORIES = [
    (
        "government-schemes",
        "Government schemes",
        "Central & state policies, tax exemptions, IP rebates, subsidies, and credit guarantee schemes.",
        "landmark",
        1,
    ),
    (
        "grants-funding",
        "Grants and funding",
        "Non-dilutive startup grants, seed funds, R&D fellowships, and innovation challenges.",
        "award",
        2,
    ),
    (
        "business-loans",
        "Business loans",
        "Concessional term loans, micro-finance, MUDRA, Stand-Up India, and SC/ST enterprise loans.",
        "banknote",
        3,
    ),
    (
        "startup-credits",
        "Startup credits",
        "Developer tools, databases, fintech fee waivers, analytics, and multi-vendor perk bundles.",
        "sparkles",
        4,
    ),
    (
        "ai-credits",
        "AI credits",
        "LLM API credits, GPU compute grants, foundation model perks, and AI research programmes.",
        "cpu",
        5,
    ),
    (
        "cloud-credits",
        "Cloud credits",
        "Cloud hosting, serverless, Kubernetes, and infrastructure credits for early-stage startups.",
        "cloud",
        6,
    ),
    (
        "software-discounts",
        "Software discounts",
        "SaaS discounts, startup-tier free plans, CRM, security, legal, and productivity perks.",
        "tag",
        7,
    ),
    (
        "accelerators-incubators",
        "Accelerators and incubators",
        "Equity and equity-free accelerators, government incubators, and cohort mentorship programmes.",
        "rocket",
        8,
    ),
]


def get_connection(db_path: Path | None = None) -> sqlite3.Connection | TursoConnection:
    """Return a Turso HTTP connection when configured, otherwise local SQLite connection."""
    if db_path is None:
        turso_url = _read_config_secret("TURSO_DATABASE_URL")
        turso_token = _read_config_secret("TURSO_AUTH_TOKEN")
        if turso_url and turso_token:
            return TursoConnection(turso_url, turso_token)

    target = db_path or DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db(db_path: Path | None = None) -> None:
    """Initialize all SQLite tables, indexes, and seed static category/source metadata."""
    conn = get_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_key TEXT UNIQUE NOT NULL,
                name TEXT DEFAULT '',
                email TEXT DEFAULT '',
                password_hash TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS founder_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE,
                full_name TEXT DEFAULT '',
                country TEXT DEFAULT 'IN',
                state TEXT DEFAULT '',
                district TEXT DEFAULT '',
                industry TEXT DEFAULT '',
                stage TEXT DEFAULT 'idea',
                registration_status TEXT DEFAULT 'unregistered',
                company_age_years REAL DEFAULT 0,
                dpiit_recognized INTEGER DEFAULT 0,
                udyam_registered INTEGER DEFAULT 0,
                funding_raised_usd REAL DEFAULT 0,
                required_funding_inr REAL DEFAULT 0,
                social_category TEXT DEFAULT 'general',
                is_woman_founder INTEGER DEFAULT 0,
                annual_family_income_inr REAL,
                required_benefits_json TEXT DEFAULT '[]',
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS categories (
                slug TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                icon TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS opportunities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                dedupe_key TEXT NOT NULL,
                name TEXT NOT NULL,
                provider TEXT NOT NULL,
                category_slug TEXT NOT NULL,
                program_type TEXT NOT NULL,
                sector_tags_json TEXT NOT NULL DEFAULT '[]',
                value_text TEXT DEFAULT '',
                value_usd REAL,
                value_inr REAL,
                short_description TEXT DEFAULT '',
                full_description TEXT DEFAULT '',
                eligibility_summary TEXT DEFAULT '',
                eligibility_json TEXT NOT NULL DEFAULT '[]',
                countries_json TEXT NOT NULL DEFAULT '[]',
                regions_text TEXT DEFAULT '',
                india_eligible INTEGER NOT NULL DEFAULT 0,
                stages_json TEXT NOT NULL DEFAULT '[]',
                registration_required INTEGER,
                dpiit_required INTEGER NOT NULL DEFAULT 0,
                udyam_required INTEGER NOT NULL DEFAULT 0,
                partner_required INTEGER NOT NULL DEFAULT 0,
                max_funding_usd REAL,
                max_age_years REAL,
                social_categories_json TEXT NOT NULL DEFAULT '[]',
                income_limit_inr REAL,
                deadline_status TEXT DEFAULT 'Rolling',
                deadline_date TEXT DEFAULT '',
                last_verified TEXT DEFAULT '',
                apply_url TEXT DEFAULT '',
                source_url TEXT DEFAULT '',
                primary_source TEXT NOT NULL,
                attributions_json TEXT NOT NULL DEFAULT '[]',
                is_govt INTEGER NOT NULL DEFAULT 0,
                is_marginalized_focus INTEGER NOT NULL DEFAULT 0,
                is_featured INTEGER NOT NULL DEFAULT 0,
                calculator_preset_json TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (category_slug) REFERENCES categories(slug)
            );

            CREATE INDEX IF NOT EXISTS idx_opp_cat ON opportunities(category_slug);
            CREATE INDEX IF NOT EXISTS idx_opp_dedupe ON opportunities(dedupe_key);
            CREATE INDEX IF NOT EXISTS idx_opp_india ON opportunities(india_eligible);
            CREATE INDEX IF NOT EXISTS idx_opp_govt ON opportunities(is_govt);
            CREATE INDEX IF NOT EXISTS idx_opp_marg ON opportunities(is_marginalized_focus);
            CREATE INDEX IF NOT EXISTS idx_opp_val ON opportunities(value_usd);

            CREATE TABLE IF NOT EXISTS eligibility_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                opportunity_id INTEGER NOT NULL,
                rule_key TEXT NOT NULL,
                operator TEXT NOT NULL,
                rule_value TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'hard',
                explanation TEXT NOT NULL,
                FOREIGN KEY (opportunity_id) REFERENCES opportunities(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_rules_opp ON eligibility_rules(opportunity_id);

            CREATE TABLE IF NOT EXISTS lending_partners (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                partner_type TEXT NOT NULL,
                state TEXT NOT NULL,
                district_city TEXT DEFAULT '',
                address TEXT NOT NULL,
                pincode TEXT DEFAULT '',
                contact_info TEXT DEFAULT '',
                schemes_json TEXT NOT NULL DEFAULT '[]',
                website TEXT DEFAULT '',
                authorization_details TEXT NOT NULL,
                latitude REAL,
                longitude REAL,
                coord_verified INTEGER NOT NULL DEFAULT 0,
                source_name TEXT NOT NULL,
                source_url TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_partner_state ON lending_partners(state);
            CREATE INDEX IF NOT EXISTS idx_partner_type ON lending_partners(partner_type);

            CREATE TABLE IF NOT EXISTS saved_opportunities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                opportunity_id INTEGER NOT NULL,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(user_id, opportunity_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (opportunity_id) REFERENCES opportunities(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS data_sources (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                base_url TEXT NOT NULL,
                license TEXT NOT NULL,
                attribution_text TEXT NOT NULL,
                attribution_url TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                last_synced_at TEXT DEFAULT '',
                record_count INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS synchronization_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                status TEXT NOT NULL,
                records_fetched INTEGER NOT NULL DEFAULT 0,
                records_imported INTEGER NOT NULL DEFAULT 0,
                records_deduped INTEGER NOT NULL DEFAULT 0,
                message TEXT DEFAULT '',
                FOREIGN KEY (source_id) REFERENCES data_sources(id)
            );

            CREATE TABLE IF NOT EXISTS api_cache (
                cache_key TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            """
        )

        conn.executemany(
            """
            INSERT INTO categories (slug, name, description, icon, sort_order)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                name = excluded.name,
                description = excluded.description,
                icon = excluded.icon,
                sort_order = excluded.sort_order
            """,
            CATEGORIES,
        )

        sources = [
            (
                "creditbase",
                "CreditBase Developer API",
                "live_api",
                "https://creditbase.in/v1/programs",
                "Public Read-Only API",
                "CreditBase (creditbase.in)",
                "https://creditbase.in/developers",
            ),
            (
                "foundersprime",
                "FoundersPrime API",
                "live_api",
                "https://www.foundersprime.com/api/v1/deals",
                "Public Read-Only API",
                "FoundersPrime (foundersprime.com)",
                "https://www.foundersprime.com/developers",
            ),
            (
                "startupperks",
                "StartupPerks Open Dataset",
                "open_dataset",
                "https://github.com/yumaheymans/startupperks-open-dataset",
                "CC BY 4.0",
                "StartupPerks (CC BY 4.0)",
                "https://startupperks.co",
            ),
            (
                "startupcredits_fyi",
                "Startup Credits Dataset",
                "open_dataset",
                "https://startupcredits.fyi/data/",
                "CC BY 4.0",
                "Startup Credits (CC BY 4.0)",
                "https://startupcredits.fyi/data/",
            ),
            (
                "startup_india",
                "Startup India Playbook & Portal",
                "official_govt",
                "https://www.startupindia.gov.in/content/sih/en/government-schemes.html",
                "Government of India Public Document",
                "Startup India / DPIIT (June 2026 Playbook)",
                "https://www.startupindia.gov.in/content/sih/en/government-schemes.html",
            ),
            (
                "nsfdc",
                "NSFDC Schemes & Channel Partners",
                "official_govt",
                "https://nsfdc.nic.in/",
                "Government of India Public Portal",
                "National Scheduled Castes Finance and Development Corporation (NSFDC)",
                "https://nsfdc.nic.in/scheme",
            ),
            (
                "ubp_msme",
                "Udyami Bharat Portal (Ministry of MSME)",
                "official_govt",
                "https://ubp.msme.gov.in/",
                "Government of India Public Portal",
                "Udyami Bharat Portal, Ministry of MSME",
                "https://ubp.msme.gov.in/",
            ),
        ]
        conn.executemany(
            """
            INSERT INTO data_sources (id, name, source_type, base_url, license, attribution_text, attribution_url)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                source_type = excluded.source_type,
                base_url = excluded.base_url,
                license = excluded.license,
                attribution_text = excluded.attribution_text,
                attribution_url = excluded.attribution_url
            """,
            sources,
        )

        # Ensure password_hash column and unique email index exist on existing DBs
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "password_hash" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN password_hash TEXT DEFAULT ''")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(email) WHERE email != ''")

        # Ensure default local demo user exists for single-click usability
        conn.execute(
            """
            INSERT OR IGNORE INTO users (id, session_key, name, email)
            VALUES (1, 'default-local-founder', 'Local Founder', '')
            """
        )
        conn.commit()
    finally:
        conn.close()


def ensure_user(conn: sqlite3.Connection, session_key: str | None) -> int:
    """Resolve or create a user row for the given browser session key."""
    key = (session_key or "default-local-founder").strip()[:120] or "default-local-founder"
    row = conn.execute("SELECT id FROM users WHERE session_key = ?", (key,)).fetchone()
    if row:
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO users (session_key, name) VALUES (?, ?)",
        (key, "Founder"),
    )
    conn.commit()
    return int(cur.lastrowid)


def parse_json_field(val: Any, default: Any = None) -> Any:
    """Safely deserialize a JSON column string."""
    if val is None or val == "":
        return [] if default is None else default
    if isinstance(val, (list, dict)):
        return val
    try:
        return json.loads(val)
    except Exception:
        return [] if default is None else default
