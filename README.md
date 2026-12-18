# Searchfyi

**Discover opportunities. Unlock funding. Build your startup.**

Searchfyi is a full-stack startup opportunity discovery, eligibility matching, financial loan estimation, and authorized lending partner discovery platform built for entrepreneurs, aspiring founders, MSMEs, and marginalized entrepreneurs (aligned with **SIH Problem Statement SIH26092: AI-Driven Scheme Matching for Marginalized Entrepreneurs**).

---

## Core Capabilities

### Completed & Verified Features
1. **Multi-Source Data Sync, Normalization & Deduplication (`searchfyi/ingest.py`, `searchfyi/parsers.py`)**
   - Integrates **7 verified live APIs, open datasets, and Indian government portals**:
     - **CreditBase Developer API** (`https://creditbase.in/v1/programs`, `/v1/facets`) — paginated live API sync with rate-limit handling (`429` + `Retry-After`) and SQLite/file caching.
     - **FoundersPrime API** (`https://www.foundersprime.com/api/v1/deals`) — startup cloud, SaaS, and ad deals.
     - **StartupPerks Open Dataset** (`https://github.com/yumaheymans/startupperks-open-dataset`) — 1,040 programs (CC BY 4.0 attribution to [StartupPerks](https://startupperks.co)).
     - **Startup Credits Dataset** (`https://startupcredits.fyi/data/`) — 284 programs (CC BY 4.0 attribution to [Startup Credits](https://startupcredits.fyi/data/)).
     - **Startup India Playbook (June 2026) & Portal** (`https://www.startupindia.gov.in/content/sih/en/government-schemes.html`) — 69 central government startup schemes extracted directly from the official June 2026 Playbook PDF.
     - **NSFDC Official Schemes & Channel Partners** (`https://nsfdc.nic.in/scheme`, `nsfdc.nic.in/seed-scheme`, `nsfdc.nic.in/faqs`, `nsfdc.nic.in/our-channel-partners`) — verified Scheduled Caste (SC) concessional loan schemes (MFS, Term Loan, Aajeevika, Udyam Nidhi Yojana, Educational Loan Scheme, SEED) with exact interest rates, repayment periods, moratorium rules, and ₹5,00,000 annual family income ceiling (effective Jan 7, 2026).
     - **Udyami Bharat Portal (Ministry of MSME)** (`https://ubp.msme.gov.in/`) — attributed MSME schemes including CGTMSE, National SC-ST Hub, SRI Fund, and MSME Champions.
   - Cross-source deduplication merges overlapping records across APIs while preserving all source attributions and official links.
   - Local caching (`api_cache` SQLite table + `data/cache/*.json`) keeps the app functional even when external APIs are offline.

2. **Opportunity Directory (`#directory`)**
   - 8 core categories:
     - `Government schemes`
     - `Grants and funding`
     - `Business loans`
     - `Startup credits`
     - `AI credits`
     - `Cloud credits`
     - `Software discounts`
     - `Accelerators and incubators`
   - Search, sorting (`Relevance`, `Highest Value`, `Recently Verified`, `A–Z`), pagination, and filters for India eligibility, Govt/Public sector, SC/Marginalized/Women focus, Unregistered/Aspiring friendly, No VC/Investor required, Source, and Match classification.

3. **Founder Profile & Deterministic Eligibility Matching (`searchfyi/matching.py`)**
   - Collects location (country, state, district), industry, startup stage, company registration status (explicitly supporting unregistered/aspiring founders), company age, DPIIT/Udyam status, funding raised, required funding, optional social category (`SC`, `ST`, `OBC`, `General`), woman founder indicator, annual family income, and required business benefits.
   - Deterministically classifies opportunities into:
     - **Potential Match**
     - **Partially Matched**
     - **Needs Verification**
     - **Not Eligible**
   - Explains exact match reasons and missing prerequisites without inventing unverified criteria.

4. **Personalized Dashboard (`#dashboard`) & LocalStorage Sync**
   - Surfaces recommended matches, matching government schemes, matching AI/cloud/startup credits, funding opportunities, bookmarked programmes, deadlines, and recently verified opportunities.
   - Uses browser `localStorage` (`searchfyi_session_key`, `searchfyi_profile`, `searchfyi_saved_slugs`, `searchfyi_calc_state`, `searchfyi_recent_searches`) synchronized with SQLite.

5. **Financial Loan & Repayment Calculator (`searchfyi/calculator.py`, `#calculator`)**
   - Interactive reducing-balance calculator supporting **Monthly**, **Quarterly**, and **Half-Yearly** installments, **Moratorium period** (`interest_only` or `capitalized`), **Chart.js** breakdown visualizations, full period-by-period schedule, and verified scheme presets (NSFDC MFS 6.5%, NSFDC Term Loan 8%, NSFDC UNY 13%/15%, NSFDC Aajeevika 15%, NSFDC ELS 6.5%, Stand-Up India, PMMY MUDRA, VCF-SC 4%).
   - All results are clearly labeled as indicative estimates.

6. **Authorized Lending Partner Locator (`#partners`)**
   - Searchable directory of **91 verified NSFDC channel partners** parsed directly from the 8 official NSFDC channel partner circulars (38 SCAs, 11 Public Sector Banks, 26 Regional Rural Banks, 7 NBFC-MFIs, 2 Co-operative Banks, 2 Small Finance Banks, 2 Cooperative Societies, and 3 Other Agencies including SIDBI, NEDFi, and JHARCRAFT).
   - Interactive **Leaflet + OpenStreetMap** map using OpenStreetMap Nominatim geocoding (`data/cache/geocodes.json`). Pan-India institutions without a single HQ address in the official circular appear in the list without fabricated map coordinates.

7. **Grounded Opportunity Assistant (`searchfyi/assistant.py`, `#assistant`)**
   - Answers natural-language queries strictly from verified SQLite database records with clickable official links and eligibility notes.
   - Supports optional LLM synthesis when `GEMINI_API_KEY` is configured in the environment, constrained strictly to retrieved records; otherwise runs deterministically offline with zero external API keys required.

### Planned / Optional Enhancements
- Automated scheduled background cron sync (`scripts/init_and_sync.py --refresh`) for weekly CreditBase/StartupCredits updates.
- Optional user account login / email export if multi-user cloud deployment is desired.

---

## Tech Stack

- **Backend:** Python 3.12, Flask, SQLite, Requests, BeautifulSoup4
- **Frontend:** HTML5, Tailwind CSS, Vanilla JavaScript, Browser `localStorage`, Lucide Icons
- **Visualization & Maps:** Chart.js, Leaflet + OpenStreetMap

---

## Project Structure

```text
Searchfyi/
├── app.py                      # Flask server & REST API routes
├── requirements.txt            # Python dependencies
├── README.md
├── searchfyi/
│   ├── __init__.py
│   ├── db.py                   # SQLite schema & connection helpers
│   ├── parsers.py              # Startup India Playbook PDF & NSFDC partner PDF parsers
│   ├── ingest.py               # API sync, caching, normalization, deduplication & geocoding
│   ├── matching.py             # Deterministic eligibility matching engine
│   ├── calculator.py           # Reducing-balance & moratorium loan repayment calculator
│   └── assistant.py            # Grounded DB + optional Gemini opportunity assistant
├── scripts/
│   └── init_and_sync.py        # CLI database initializer & sync script
├── templates/
│   └── index.html              # Responsive Searchfyi web application
├── static/
│   ├── css/app.css             # Clean SaaS styling
│   └── js/app.js               # SPA router, directory, profile, Chart.js, Leaflet & localStorage
├── data/
│   ├── searchfyi.db            # SQLite database (created by sync script / app boot)
│   ├── cache/                  # Cached JSON API responses & Nominatim geocodes
│   └── raw/                    # Official NSFDC & Startup India Playbook PDFs & extracts
└── tests/
    └── test_searchfyi.py       # Automated route, matching, calculator & partner tests
```

---

## Local Setup & Run Instructions

1. **Create and activate a virtual environment (optional):**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Initialize database & sync datasets:**
   - Fast load from cached datasets:
     ```bash
     python3 scripts/init_and_sync.py
     ```
   - Force live API refresh + geocode any missing partner cities:
     ```bash
     python3 scripts/init_and_sync.py --refresh --geocode
     ```

4. **Start the Searchfyi web server:**
   ```bash
   python3 app.py
   ```
   Open **http://localhost:5050** in your browser.
   *(Optional: export `GEMINI_API_KEY=...` before running `app.py` to enable Gemini-phrased summaries in the Opportunity Assistant; otherwise Searchfyi uses grounded local retrieval automatically.)*

5. **Run automated tests:**
   ```bash
   python3 tests/test_searchfyi.py
   ```
