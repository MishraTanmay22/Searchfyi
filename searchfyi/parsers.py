"""Deterministic parsers for official Government PDFs and HTML pages."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

# Canonical state mapping for Indian states & UTs
INDIAN_STATES = [
    "Andhra Pradesh",
    "Arunachal Pradesh",
    "Assam",
    "Bihar",
    "Chandigarh",
    "Chhattisgarh",
    "Dadra & Nagar Haveli, Daman & Diu",
    "Delhi",
    "Goa",
    "Gujarat",
    "Haryana",
    "Himachal Pradesh",
    "Jammu & Kashmir",
    "Jharkhand",
    "Karnataka",
    "Kerala",
    "Ladakh",
    "Lakshadweep",
    "Madhya Pradesh",
    "Maharashtra",
    "Manipur",
    "Meghalaya",
    "Mizoram",
    "Nagaland",
    "Odisha",
    "Puducherry",
    "Punjab",
    "Rajasthan",
    "Sikkim",
    "Tamil Nadu",
    "Telangana",
    "Tripura",
    "Uttar Pradesh",
    "Uttarakhand",
    "West Bengal",
]

STATE_ALIASES = {
    "madhaya pradesh": "Madhya Pradesh",
    "new delhi": "Delhi",
    "orissa": "Odisha",
    "wb": "West Bengal",
    "j&k": "Jammu & Kashmir",
    "ap": "Andhra Pradesh",
    "up": "Uttar Pradesh",
}


def clean_text(text: str) -> str:
    """Remove zero-width spaces and normalize whitespace."""
    return (
        text.replace("\u200b", "")
        .replace("\xa0", " ")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )


def infer_state_from_address(address: str, fallback: str = "Pan-India") -> str:
    """Infer Indian State/UT from an institutional address string."""
    low = clean_text(address).lower()
    for alias, canonical in STATE_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", low):
            return canonical
    for st in INDIAN_STATES:
        if st.lower() in low:
            return st
    city_map = {
        "mumbai": "Maharashtra",
        "pune": "Maharashtra",
        "aurangabad": "Maharashtra",
        "latur": "Maharashtra",
        "chennai": "Tamil Nadu",
        "salem": "Tamil Nadu",
        "bengaluru": "Karnataka",
        "bangalore": "Karnataka",
        "mysuru": "Karnataka",
        "musure": "Karnataka",
        "kolkata": "West Bengal",
        "howrah": "West Bengal",
        "ahmedabad": "Gujarat",
        "vadodara": "Gujarat",
        "gandhinagar": "Gujarat",
        "bharuch": "Gujarat",
        "hyderabad": "Telangana",
        "vijayawada": "Andhra Pradesh",
        "guntur": "Andhra Pradesh",
        "amaravathi": "Andhra Pradesh",
        "lucknow": "Uttar Pradesh",
        "patna": "Bihar",
        "ranchi": "Jharkhand",
        "bhubaneswar": "Odisha",
        "bhubaneshwar": "Odisha",
        "jaipur": "Rajasthan",
        "jodhpur": "Rajasthan",
        "chandigarh": "Chandigarh",
        "ludhiana": "Punjab",
        "jalandhar": "Punjab",
        "kapurthala": "Punjab",
        "gurugram": "Haryana",
        "gurgaon": "Haryana",
        "rohtak": "Haryana",
        "guwahati": "Assam",
        "kamrup": "Assam",
        "shillong": "Meghalaya",
        "aizawl": "Mizoram",
        "aizwal": "Mizoram",
        "imphal": "Manipur",
        "agartala": "Tripura",
        "gangtok": "Sikkim",
        "dehradun": "Uttarakhand",
        "mandi": "Himachal Pradesh",
        "solan": "Himachal Pradesh",
        "bhopal": "Madhya Pradesh",
        "indore": "Madhya Pradesh",
        "raipur": "Chhattisgarh",
        "naya raipur": "Chhattisgarh",
        "thrissur": "Kerala",
        "malappuram": "Kerala",
        "panaji": "Goa",
        "jammu": "Jammu & Kashmir",
        "srinagar": "Jammu & Kashmir",
        "puducherry": "Puducherry",
        "silvassa": "Dadra & Nagar Haveli, Daman & Diu",
    }
    for city, st in city_map.items():
        if re.search(rf"\b{re.escape(city)}\b", low):
            return st
    return fallback


def infer_city_from_address(address: str, state: str) -> str:
    """Extract likely city/district name from address."""
    cleaned = clean_text(address)
    known_cities = [
        "New Delhi", "Delhi", "Mumbai", "Pune", "Aurangabad", "Latur", "Chennai", "Salem",
        "Bengaluru", "Mysuru", "Kolkata", "Howrah", "Ahmedabad", "Vadodara", "Gandhinagar",
        "Bharuch", "Hyderabad", "Vijayawada", "Guntur", "Amaravathi", "Lucknow", "Patna",
        "Ranchi", "Bhubaneswar", "Jaipur", "Jodhpur", "Chandigarh", "Ludhiana", "Jalandhar",
        "Kapurthala", "Gurugram", "Rohtak", "Guwahati", "Shillong", "Aizawl", "Imphal",
        "Agartala", "Gangtok", "Dehradun", "Mandi", "Solan", "Bhopal", "Indore", "Nava Raipur",
        "Raipur", "Thrissur", "Malappuram", "Panaji", "Jammu", "Srinagar", "Puducherry", "Silvassa",
        "Thiruvananthapuram",
    ]
    low = cleaned.lower()
    for city in known_cities:
        if city.lower() in low:
            return city
    if "musure" in low:
        return "Mysuru"
    if "aizwal" in low:
        return "Aizawl"
    if "bhubaneshwar" in low:
        return "Bhubaneswar"
    if "attakulangara" in low:
        return "Thiruvananthapuram"
    if "sarkhej" in low:
        return "Ahmedabad"
    return state if state != "Pan-India" else ""


def extract_pincode(text: str) -> str:
    """Extract 6-digit Indian PIN code if present."""
    m = re.search(r"\b([1-8]\d{2}\s?\d{3})\b", clean_text(text))
    return m.group(1).replace(" ", "") if m else ""


def _split_two_columns(txt: str, split_col: int = 44) -> list[str]:
    """Extract numbered items from a 2-column layout PDF text."""
    left_lines: list[str] = []
    right_lines: list[str] = []
    for raw_line in clean_text(txt).splitlines():
        if not raw_line.strip():
            continue
        if any(
            h in raw_line
            for h in [
                "LIST OF ",
                "Total=",
                "Small Finance Bank-",
            ]
        ):
            continue
        # Detect dynamic split if line has wide whitespace gap after col 28
        left = raw_line[:split_col].rstrip()
        right = raw_line[split_col:].strip()
        # Handle edge case where a single column starts near the split boundary without a gap
        if left and right and len(raw_line) > split_col and raw_line[split_col - 1] != " ":
            # Look for 3+ spaces around split_col
            m = re.search(r"\s{3,}", raw_line[25:65])
            if m:
                idx = 25 + m.end()
                left = raw_line[: 25 + m.start()].rstrip()
                right = raw_line[idx:].strip()
        if left.strip():
            left_lines.append(left.strip())
        if right.strip():
            right_lines.append(right.strip())

    items: list[str] = []
    for block_lines in (left_lines, right_lines):
        cur: list[str] = []
        for line in block_lines:
            if re.match(r"^\d+\s+", line):
                if cur:
                    items.append(" ".join(cur))
                cur = [re.sub(r"^\d+\s+", "", line).strip()]
            else:
                cur.append(line)
        if cur:
            items.append(" ".join(cur))
    return items


def parse_nsfdc_partner_files(nsfdc_dir: Path) -> list[dict[str, Any]]:
    """Parse all 8 official NSFDC channel partner PDF text extracts."""
    partners: list[dict[str, Any]] = []
    source_url = "https://nsfdc.nic.in/our-channel-partners"

    # 1. State Channelizing Agencies (SCAs) - fixed column table
    sca_path = nsfdc_dir / "sca.txt"
    if sca_path.exists():
        sca_txt = clean_text(sca_path.read_text(encoding="utf-8", errors="ignore"))
        rows: list[tuple[str, str, str]] = []
        cur_state, cur_name, cur_addr = [], [], []
        active = False
        for line in sca_txt.splitlines():
            s = line.strip()
            if not s or s.startswith("STATE/UT") or s.startswith("Sl.") or s.startswith("No.") or s.startswith("Total="):
                continue
            if re.match(r"^\d+$", s):
                continue
            # Check if line begins a new numbered SCA entry
            m = re.match(r"^\s*(\d{1,2})\s{2,}(.+)$", line)
            if m:
                if active:
                    rows.append((" ".join(cur_state), " ".join(cur_name), " ".join(cur_addr)))
                active = True
                cur_state, cur_name, cur_addr = [], [], []
            if not active:
                continue
            # Fixed columns in sca.txt: col 0..5 Sl, col 5..21 State, col 21..53 Name, col 53+ Address
            st_col = line[5:21].strip()
            nm_col = line[21:54].strip()
            ad_col = line[54:].strip()
            if st_col:
                cur_state.append(st_col)
            if nm_col:
                cur_name.append(nm_col)
            if ad_col:
                cur_addr.append(ad_col)
        if active:
            rows.append((" ".join(cur_state), " ".join(cur_name), " ".join(cur_addr)))

        for idx, (state, name, addr) in enumerate(rows, 1):
            state_clean = re.sub(r"\s+", " ", state).strip()
            name_clean = re.sub(r"\s+", " ", name).strip().rstrip(",")
            addr_clean = re.sub(r"\s+", " ", addr).strip()
            if not name_clean:
                continue
            partners.append(
                {
                    "slug": f"nsfdc-sca-{idx}",
                    "name": name_clean,
                    "partner_type": "State Channelizing Agency (SCA)",
                    "state": state_clean,
                    "district_city": infer_city_from_address(addr_clean, state_clean),
                    "address": addr_clean,
                    "pincode": extract_pincode(addr_clean),
                    "contact_info": "Apply via PM-SURAJ Portal (pmsuraj.dosje.gov.in) or nearest SCA district office · NSFDC Helpline: 1800-11-0396",
                    "schemes": [
                        "Micro Finance Scheme (MFS)",
                        "Term Loan",
                        "Educational Loan Scheme (ELS)",
                    ],
                    "website": "https://pmsuraj.dosje.gov.in/",
                    "authorization_details": "Official NSFDC State Channelizing Agency (SCA) listed on nsfdc.nic.in/our-channel-partners (PDF list updated 2026).",
                    "source_name": "NSFDC Channel Partners (SCAs)",
                    "source_url": source_url,
                }
            )

    # 2. Public Sector Banks (PSBs)
    psb_path = nsfdc_dir / "psb.txt"
    if psb_path.exists():
        raw_items = _split_two_columns(psb_path.read_text(encoding="utf-8", errors="ignore"), split_col=42)
        for idx, item in enumerate(raw_items, 1):
            item_clean = re.sub(r"\s+", " ", item).strip()
            item_clean = re.sub(r"\bI\s+ndian\b", "Indian", item_clean)
            item_clean = re.sub(r"\bank of Baroda\b", "Bank of Baroda", item_clean)
            item_clean = re.sub(r"\bCO Bank\b", "UCO Bank", item_clean)
            item_clean = re.sub(r"\bentral bank Of India\b", "Central Bank of India", item_clean)
            item_clean = re.sub(r"\b7\s+th\b", "7th", item_clean)
            item_clean = re.sub(r"\b5\s+th\b", "5th", item_clean)
            if "Bank of Maharashtra" in item_clean:
                name = "Bank of Maharashtra"
            elif "Indian Bank" in item_clean:
                name = "Indian Bank"
            else:
                name = item_clean.split(",", 1)[0].strip()
            addr = item_clean
            state = infer_state_from_address(addr, "Pan-India")
            partners.append(
                {
                    "slug": f"nsfdc-psb-{idx}",
                    "name": name,
                    "partner_type": "Public Sector Bank (PSB)",
                    "state": state,
                    "district_city": infer_city_from_address(addr, state),
                    "address": addr,
                    "pincode": extract_pincode(addr),
                    "contact_info": "Pan-India Bank Branches & PM-SURAJ Portal (pmsuraj.dosje.gov.in) · NSFDC Helpline: 1800-11-0396",
                    "schemes": [
                        "Term Loan",
                        "Micro Finance Scheme (MFS)",
                        "Stand-Up India",
                        "Pradhan Mantri Mudra Yojana (PMMY)",
                        "Educational Loan Scheme (ELS)",
                    ],
                    "website": "https://nsfdc.nic.in/our-channel-partners",
                    "authorization_details": "Authorized Public Sector Bank channel partner of NSFDC for concessional SC entrepreneurship & education loans.",
                    "source_name": "NSFDC Channel Partners (PSBs)",
                    "source_url": source_url,
                }
            )

    # 3. Regional Rural Banks (RRBs)
    rrb_path = nsfdc_dir / "rrb.txt"
    if rrb_path.exists():
        raw_items = _split_two_columns(rrb_path.read_text(encoding="utf-8", errors="ignore"), split_col=45)
        for idx, item in enumerate(raw_items, 1):
            item_clean = re.sub(r"\s+", " ", item).strip()
            name = item_clean.split(",")[0].split("  ")[0].strip().rstrip(".")
            if "Bhubaneswar." in name:
                name = "Odisha Grameen Bank"
            if "Head Office" in name:
                name = name.replace("Head Office", "").strip()
            if "Keishampat" in name:
                name = "Manipur Rural Bank"
            if "Jammu & Kashmir" in name:
                name = "J&K Grameen Bank"
            if "Mizoram" in name and "," not in item_clean[:30]:
                name = "Mizoram Rural Bank"
            state = infer_state_from_address(item_clean, "Pan-India")
            partners.append(
                {
                    "slug": f"nsfdc-rrb-{idx}",
                    "name": name,
                    "partner_type": "Regional Rural Bank (RRB)",
                    "state": state,
                    "district_city": infer_city_from_address(item_clean, state),
                    "address": item_clean,
                    "pincode": extract_pincode(item_clean),
                    "contact_info": "Regional Rural Bank Branches & PM-SURAJ Portal · NSFDC Helpline: 1800-11-0396",
                    "schemes": [
                        "Micro Finance Scheme (MFS)",
                        "Term Loan",
                        "Pradhan Mantri Mudra Yojana (PMMY)",
                    ],
                    "website": "https://nsfdc.nic.in/our-channel-partners",
                    "authorization_details": "Authorized Regional Rural Bank (RRB) channel partner listed by NSFDC.",
                    "source_name": "NSFDC Channel Partners (RRBs)",
                    "source_url": source_url,
                }
            )

    # 4. NBFC-MFIs
    nbfc_path = nsfdc_dir / "nbfc_mfi.txt"
    if nbfc_path.exists():
        raw_items = _split_two_columns(nbfc_path.read_text(encoding="utf-8", errors="ignore"), split_col=49)
        for idx, item in enumerate(raw_items, 1):
            item_clean = re.sub(r"\s+", " ", item).strip()
            name = item_clean.split(",")[0].strip()
            if "Regd.Office" in item_clean:
                name = item_clean.split("Regd.Office")[0].strip().rstrip(",")
            elif "RO-K7" in item_clean:
                name = "Vector Finance Pvt Ltd"
            elif "Midland Microfin" in item_clean:
                name = "Midland Microfin Ltd."
            elif "Grameen Development" in item_clean:
                name = "Grameen Development & Finance Private Limited"
            elif "Pahal Financial" in item_clean:
                name = "Pahal Financial Services Pvt. Ltd."
            elif "Satin Creditcare" in item_clean:
                name = "Satin Creditcare Network Ltd."
            elif "ASA International" in item_clean:
                name = "ASA International Microfinance Ltd."
            state = infer_state_from_address(item_clean, "Pan-India")
            partners.append(
                {
                    "slug": f"nsfdc-nbfc-{idx}",
                    "name": name,
                    "partner_type": "NBFC-MFI",
                    "state": state,
                    "district_city": infer_city_from_address(item_clean, state),
                    "address": item_clean,
                    "pincode": extract_pincode(item_clean),
                    "contact_info": "Authorized NBFC-MFI Partner for Aajeevika Micro-Finance Yojana · NSFDC Helpline: 1800-11-0396",
                    "schemes": [
                        "Aajeevika Micro-Finance Yojana",
                        "Micro Finance Scheme (MFS)",
                    ],
                    "website": "https://nsfdc.nic.in/our-channel-partners",
                    "authorization_details": "Selected NBFC-MFI partner under NSFDC Aajeevika Micro-Finance Yojana (max 15% p.a. to SC beneficiaries).",
                    "source_name": "NSFDC Channel Partners (NBFC-MFIs)",
                    "source_url": source_url,
                }
            )

    # 5. Co-operative Banks
    cb_path = nsfdc_dir / "coop_bank.txt"
    if cb_path.exists():
        raw_items = _split_two_columns(cb_path.read_text(encoding="utf-8", errors="ignore"), split_col=40)
        for idx, item in enumerate(raw_items, 1):
            item_clean = re.sub(r"\s+", " ", item).strip()
            name = "Shri Mahila Sewa Sahakari Bank Ltd." if "Mahila" in item_clean else "Konoklata Mahila Urban Cooperative Bank"
            state = infer_state_from_address(item_clean, "Assam" if "Assam" in item_clean else "Gujarat")
            partners.append(
                {
                    "slug": f"nsfdc-coopbank-{idx}",
                    "name": name,
                    "partner_type": "Co-operative Bank",
                    "state": state,
                    "district_city": infer_city_from_address(item_clean, state),
                    "address": item_clean,
                    "pincode": extract_pincode(item_clean),
                    "contact_info": "Co-operative Bank Branch & Udyam Nidhi Yojana Desk · NSFDC Helpline: 1800-11-0396",
                    "schemes": ["Udyam Nidhi Yojana (UNY)", "Micro Finance Scheme (MFS)"],
                    "website": "https://nsfdc.nic.in/our-channel-partners",
                    "authorization_details": "Authorized Co-operative Bank channel partner of NSFDC (Udyam Nidhi Yojana at 13% beneficiary rate).",
                    "source_name": "NSFDC Channel Partners (Co-operative Banks)",
                    "source_url": source_url,
                }
            )

    # 6. Other Agencies & SIDBI
    other_path = nsfdc_dir / "other_sidbi.txt"
    if other_path.exists():
        txt = clean_text(other_path.read_text(encoding="utf-8", errors="ignore"))
        other_entries = []
        if "NEDFi" in txt:
            other_entries.append((
                "North Eastern Development Finance Corporation Ltd. (NEDFi)",
                "Other Agency / Financial Institution",
                "Assam",
                "Guwahati",
                "Tea Auction Center, GS Rd, Sanket Vihar, Dispur, Guwahati, Assam 781006",
                "781006",
                ["Term Loan", "Micro Finance Scheme (MFS)", "NEDFi Startup & Enterprise Schemes"],
            ))
        if "JHARCRAFT" in txt:
            other_entries.append((
                "Jharkhand Silk Textile & Handicraft Development Corporation Ltd. (JHARCRAFT)",
                "Other Agency / Financial Institution",
                "Jharkhand",
                "Ranchi",
                "DIC Campus, Ratu Road, Ranchi, Jharkhand 834001",
                "834001",
                ["Micro Finance Scheme (MFS)", "Term Loan"],
            ))
        if "SIDBI" in txt:
            other_entries.append((
                "Small Industries Development Bank of India (SIDBI)",
                "Development Financial Institution (SIDBI)",
                "Uttar Pradesh",
                "Lucknow",
                "SIDBI Tower, 15, Ashok Marg, Lucknow - 226001, Uttar Pradesh",
                "226001",
                ["Term Loan", "Fund of Funds for Startups (FFS)", "CGTMSE", "Startup India Fund of Funds 2.0"],
            ))
        for idx, (nm, pt, st, ct, ad, pin, sch) in enumerate(other_entries, 1):
            partners.append(
                {
                    "slug": f"nsfdc-other-{idx}",
                    "name": nm,
                    "partner_type": pt,
                    "state": st,
                    "district_city": ct,
                    "address": ad,
                    "pincode": pin,
                    "contact_info": "Official Channel Partner Office · NSFDC Helpline: 1800-11-0396",
                    "schemes": sch,
                    "website": "https://www.sidbi.in/" if "SIDBI" in nm else "https://nsfdc.nic.in/our-channel-partners",
                    "authorization_details": "Authorized agency / national financial institution listed in NSFDC Channel Partners directory.",
                    "source_name": "NSFDC Channel Partners (Other Agencies & SIDBI)",
                    "source_url": source_url,
                }
            )

    # 7. Small Finance Banks (official list provides institution names only)
    sfb_path = nsfdc_dir / "sfb.txt"
    if sfb_path.exists():
        txt_low = clean_text(sfb_path.read_text(encoding="utf-8", errors="ignore")).lower()
        if "au small finance" in txt_low:
            partners.append(
                {
                    "slug": "nsfdc-sfb-1",
                    "name": "AU Small Finance Bank",
                    "partner_type": "Small Finance Bank (SFB)",
                    "state": "Pan-India",
                    "district_city": "",
                    "address": "Pan-India Network (Head Office address not listed in NSFDC SFB circular)",
                    "pincode": "",
                    "contact_info": "AU Small Finance Bank Branches & PM-SURAJ Portal · NSFDC Helpline: 1800-11-0396",
                    "schemes": ["Udyam Nidhi Yojana (UNY)", "Pradhan Mantri Mudra Yojana (PMMY)"],
                    "website": "https://nsfdc.nic.in/our-channel-partners",
                    "authorization_details": "Authorized Small Finance Bank channel partner of NSFDC under Udyam Nidhi Yojana (15% p.a. beneficiary rate).",
                    "source_name": "NSFDC Channel Partners (Small Finance Banks)",
                    "source_url": source_url,
                }
            )
        if "ujjiwan" in txt_low or "ujjivan" in txt_low:
            partners.append(
                {
                    "slug": "nsfdc-sfb-2",
                    "name": "Ujjivan Small Finance Bank",
                    "partner_type": "Small Finance Bank (SFB)",
                    "state": "Pan-India",
                    "district_city": "",
                    "address": "Pan-India Network (Head Office address not listed in NSFDC SFB circular)",
                    "pincode": "",
                    "contact_info": "Ujjivan Small Finance Bank Branches & PM-SURAJ Portal · NSFDC Helpline: 1800-11-0396",
                    "schemes": ["Udyam Nidhi Yojana (UNY)", "Pradhan Mantri Mudra Yojana (PMMY)"],
                    "website": "https://nsfdc.nic.in/our-channel-partners",
                    "authorization_details": "Authorized Small Finance Bank channel partner of NSFDC under Udyam Nidhi Yojana (15% p.a. beneficiary rate).",
                    "source_name": "NSFDC Channel Partners (Small Finance Banks)",
                    "source_url": source_url,
                }
            )

    # 8. Cooperative Societies (Streenidhi Telangana & AP)
    cs_path = nsfdc_dir / "coop_soc.txt"
    if cs_path.exists():
        txt = clean_text(cs_path.read_text(encoding="utf-8", errors="ignore"))
        if "Telangana" in txt:
            partners.append(
                {
                    "slug": "nsfdc-coopsoc-1",
                    "name": "Streenidhi Credit Cooperative Federation Ltd., Telangana",
                    "partner_type": "Cooperative Society",
                    "state": "Telangana",
                    "district_city": "Hyderabad",
                    "address": "401 & 402, 4th Floor, My Home Sarovar Plaza, Secretariat Road, Ambedkar Colony, Saifabad, Hyderabad, Telangana 500004",
                    "pincode": "500004",
                    "contact_info": "Streenidhi Telangana Office & SHG Network · NSFDC Helpline: 1800-11-0396",
                    "schemes": ["Udyam Nidhi Yojana (UNY)", "Micro Finance Scheme (MFS)"],
                    "website": "https://nsfdc.nic.in/our-channel-partners",
                    "authorization_details": "Authorized Cooperative Society channel partner of NSFDC (Udyam Nidhi Yojana at 13% beneficiary rate).",
                    "source_name": "NSFDC Channel Partners (Cooperative Societies)",
                    "source_url": source_url,
                }
            )
        if "Vijayawada" in txt:
            partners.append(
                {
                    "slug": "nsfdc-coopsoc-2",
                    "name": "Streenidhi Credit Cooperative Federation Ltd., Andhra Pradesh",
                    "partner_type": "Cooperative Society",
                    "state": "Andhra Pradesh",
                    "district_city": "Vijayawada",
                    "address": "2nd Floor, NTR Administrative Block, RTC Complex, Vijayawada-520013, Andhra Pradesh",
                    "pincode": "520013",
                    "contact_info": "Streenidhi AP Office & SHG Network · NSFDC Helpline: 1800-11-0396",
                    "schemes": ["Udyam Nidhi Yojana (UNY)", "Micro Finance Scheme (MFS)"],
                    "website": "https://nsfdc.nic.in/our-channel-partners",
                    "authorization_details": "Authorized Cooperative Society channel partner of NSFDC (Udyam Nidhi Yojana at 13% beneficiary rate).",
                    "source_name": "NSFDC Channel Partners (Cooperative Societies)",
                    "source_url": source_url,
                }
            )

    return partners


def parse_startup_india_playbook(pdf_path: Path) -> list[dict[str, Any]]:
    """Parse all structured one-pagers from the Startup India June 2026 Playbook PDF."""
    if not pdf_path.exists():
        return []
    layout_txt = subprocess.check_output(
        ["pdftotext", "-layout", "-f", "32", "-l", "101", str(pdf_path), "-"],
        text=True,
    )
    pages = clean_text(layout_txt).split("\x0c")
    schemes: list[dict[str, Any]] = []

    markers = [
        ("what", "📌"),
        ("objectives", "🎯"),
        ("who", "✅"),
        ("what_get", "💰"),
        ("how", "🚀"),
        ("links", "🔗"),
        ("suited", "💡"),
    ]

    for page_offset, page in enumerate(pages):
        if "WHAT IS" not in page or "WHO" not in page:
            continue
        raw_lines = page.splitlines()
        cleaned_lines = [
            ln for ln in raw_lines
            if ln.strip()
            and "PLAYBOOK OF GOVERNMENT SCHEMES" not in ln
            and not re.match(r"^\s*Page \d+ of \d+\s*$", ln)
        ]
        # Find where first section marker starts
        first_idx = next(
            (i for i, ln in enumerate(cleaned_lines) if ln.lstrip().startswith("📌")),
            None,
        )
        if first_idx is None:
            continue
        header_lines = [ln.strip() for ln in cleaned_lines[:first_idx] if ln.strip()]
        if len(header_lines) >= 2:
            # Check if title spans 2 lines (ministry is usually the last line)
            title = " ".join(header_lines[:-1])
            ministry = header_lines[-1]
        elif header_lines:
            title = header_lines[0]
            ministry = "Government of India"
        else:
            continue

        # Parse sections using left/right column split (content typically starts around col 18-24)
        sections: dict[str, list[str]] = {k: [] for k, _ in markers}
        current_sec = None
        for ln in cleaned_lines[first_idx:]:
            stripped = ln.lstrip()
            matched_key = None
            for k, emo in markers:
                if stripped.startswith(emo):
                    matched_key = k
                    break
            if matched_key:
                current_sec = matched_key
            if not current_sec:
                continue
            # Extract right column content cleanly
            # Find column offset of content on marker lines or regular lines
            # Label column ends around col 19; skip known label fragments on left
            left_part = ln[:20].strip()
            right_part = ln[20:].strip()
            # If line only has content starting earlier (e.g. bullet at col 16..20), check if left_part is label
            label_words = {
                "📌", "WHAT IS", "THIS?", "🎯", "OBJECTIVES", "✅", "WHO", "CAN APPLY?",
                "💰", "WHAT DO", "YOU GET?", "🚀", "HOW TO", "APPLY", "🔗", "KEY", "LINKS",
                "💡", "BEST", "SUITED FOR",
            }
            if any(left_part.startswith(lw) or left_part == lw for lw in label_words):
                text_piece = right_part
            else:
                text_piece = ln.strip()
            if text_piece:
                sections[current_sec].append(text_piece)

        def join_sec(key: str) -> str:
            lines = sections.get(key, [])
            joined = " ".join(lines)
            joined = re.sub(r"\s*•\s*", " • ", joined)
            return re.sub(r"\s+", " ", joined).strip(" •")

        what_txt = join_sec("what")
        obj_txt = join_sec("objectives")
        who_txt = join_sec("who")
        get_txt = join_sec("what_get")
        how_txt = join_sec("how")
        links_txt = " ".join(sections.get("links", []))
        suited_txt = join_sec("suited")

        # Extract URLs safely per section, stitching only genuine wrapped URL continuations
        def _extract_urls(lines: list[str]) -> list[str]:
            stitched = ""
            stop_words = (
                "Operational", "Guidelines", "Visit", "Apply", "FAQs", "Website",
                "Detailed", "Interested", "Startups", "Refer", "Please", "Call",
                "Applicant", "Other", "Note", "The", "Further", "For", "Click", "To",
                "Applications", "Scheme", "Gazette", "Portal", "Link", "Check",
            )
            for part in lines:
                p_clean = part.strip().lstrip("•").strip()
                if not p_clean:
                    continue
                last_tok = stitched.split()[-1] if stitched.split() else ""
                first_tok = p_clean.split()[0]
                is_label_or_sentence = (
                    first_tok.rstrip(":") in stop_words
                    or re.match(r"^(https?://|[A-Z][a-z]+:)", p_clean) is not None
                )
                # Stitch only if previous token started with http AND current line looks like a wrapped URL fragment
                if last_tok.startswith("http") and not is_label_or_sentence and not any(
                    last_tok.lower().endswith(ext) for ext in (".pdf", ".html", ".htm", ".php", ".aspx")
                ):
                    stitched += p_clean
                else:
                    stitched += (" " if stitched else "") + p_clean
            raw_urls = [u.rstrip(".,;:•)") for u in re.findall(r"https?://[^\s;,)\]]+", stitched)]
            cleaned = []
            for u in raw_urls:
                # Strip any capitalized prose word concatenated directly after .pdf/.php/.html/.aspx/slash
                u = re.sub(r"(\.(?:pdf|html|htm|php|aspx)|/)([A-Z][a-zA-Z]+.*)$", r"\1", u)
                u = re.sub(r"(\d)(Startup|Operational|Guidelines|Visit|Apply|Other|The|Support).*$", r"\1", u)
                u = re.sub(r"(Visit|Apply|Operational|Guidelines|FAQs|Website|Detailed|Interested|Startups|Refer|Please)$", "", u)
                if u.endswith("/images/pdf/") and "rdifund.anrf.gov.in" in u:
                    u = "https://rdifund.anrf.gov.in/"
                if u.endswith("res") and "idex.gov.in" in u:
                    u = "https://idex.gov.in/"
                if "startupindia.gov.in" in u and u.endswith(".pdf"):
                    pass
                cleaned.append(u)
            return cleaned

        how_urls = _extract_urls(sections.get("how", []))
        link_urls = _extract_urls(sections.get("links", []))
        all_urls = how_urls + link_urls
        seen_u = set()
        clean_urls = []
        for u in all_urls:
            if u and u not in seen_u:
                seen_u.add(u)
                clean_urls.append(u)
        # Prefer direct application web portal over .pdf guideline link when available
        non_pdf = [u for u in clean_urls if not u.lower().endswith(".pdf")]
        apply_url = (non_pdf[0] if non_pdf else (clean_urls[0] if clean_urls else "https://www.startupindia.gov.in/content/sih/en/government-schemes.html"))

        schemes.append(
            {
                "name": title,
                "provider": ministry,
                "what": what_txt,
                "objectives": obj_txt,
                "who": who_txt,
                "what_get": get_txt,
                "how": how_txt,
                "links": clean_urls,
                "apply_url": apply_url,
                "suited_for": suited_txt,
                "page": 32 + page_offset,
            }
        )

    return schemes
