"""Grounded AI Opportunity Assistant backed strictly by Searchfyi SQLite records."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

import requests

from searchfyi.db import BASE_DIR, parse_json_field
from searchfyi.matching import evaluate_opportunity


def _get_secret(key_name: str) -> str:
    """Read secret from environment or local .secrets / .env files."""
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


def _extract_query_intent(question: str) -> dict[str, Any]:
    q = (question or "").lower()
    wants_india = any(k in q for k in ["india", "indian", "dpiit", "udyam", "nsfdc", "mudra", "sc ", "sc/", "rupee", "lakh", "crore"])
    wants_sc = any(k in q for k in ["sc ", "sc/", "scheduled caste", "dalit", "marginalized", "nsfdc", "sc/st", "sc-st"])
    wants_women = "women" in q or "woman" in q or "female" in q
    wants_unregistered = any(k in q for k in ["unregistered", "aspiring", "not incorporated", "without company", "no company", "idea stage", "individual"])
    wants_grants = any(k in q for k in ["grant", "seed fund", "non-dilutive", "fellowship", "prize"])
    wants_loans = any(k in q for k in ["loan", "credit scheme", "micro finance", "mudra", "term loan", "lending", "borrow"])
    wants_ai = any(k in q for k in ["ai ", "ai/", "llm", "gpu", "openai", "anthropic", "compute", "inference", "api credit"])
    wants_cloud = any(k in q for k in ["cloud", "aws", "azure", "gcp", "google cloud", "hosting", "kubernetes", "infrastructure"])
    wants_accel = any(k in q for k in ["accelerator", "incubator", "cohort"])
    wants_govt = any(k in q for k in ["government", "govt", "ministry", "scheme", "subsidy", "guarantee"])
    wants_partners = any(k in q for k in ["lending partner", "channel partner", "sca", "bank", "where to apply", "locator"])

    stop_words = {
        "which", "what", "are", "is", "the", "for", "can", "available", "offer", "offers",
        "give", "gives", "free", "startup", "startups", "founders", "founder", "entrepreneurs",
        "entrepreneur", "companies", "access", "get", "me", "find", "show", "tell", "about",
        "with", "without", "how", "and", "in", "to", "of", "a", "an", "that",
    }
    keywords = [
        tok for tok in re.findall(r"[a-z0-9]+", q)
        if len(tok) > 1 and tok not in stop_words
    ]
    return {
        "wants_india": wants_india,
        "wants_sc": wants_sc,
        "wants_women": wants_women,
        "wants_unregistered": wants_unregistered,
        "wants_grants": wants_grants,
        "wants_loans": wants_loans,
        "wants_ai": wants_ai,
        "wants_cloud": wants_cloud,
        "wants_accel": wants_accel,
        "wants_govt": wants_govt,
        "wants_partners": wants_partners,
        "keywords": keywords,
    }


def _retrieve_grounded_records(
    conn: sqlite3.Connection,
    question: str,
    profile: dict[str, Any] | None = None,
    limit: int = 8,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    intent = _extract_query_intent(question)
    rows = conn.execute("SELECT * FROM opportunities").fetchall()

    scored: list[tuple[float, dict[str, Any]]] = []
    for r in rows:
        d = dict(r)
        s = 0.0
        name = (d["name"] or "").lower()
        provider = (d["provider"] or "").lower()
        desc = (d["short_description"] or "").lower() + " " + (d["full_description"] or "").lower()
        elig = (d["eligibility_summary"] or "").lower()
        cat = d["category_slug"]
        social = [x.lower() for x in parse_json_field(d["social_categories_json"], [])]

        # Country filter/boost
        if intent["wants_india"] and not d["india_eligible"]:
            continue
        if intent["wants_india"] and d["india_eligible"]:
            s += 10
        if intent["wants_india"] and "IN" in parse_json_field(d["countries_json"], []):
            s += 12

        # Category focus boosts / gates
        if intent["wants_sc"]:
            if "sc" in social or d["is_marginalized_focus"]:
                s += 45
            else:
                s -= 15
        if intent["wants_women"] and ("women" in social or "women" in (name + " " + elig)):
            s += 30
        if intent["wants_grants"]:
            if cat == "grants-funding":
                s += 35
            elif "grant" in name or "grant" in (d["program_type"] or "").lower():
                s += 25
            elif not intent["wants_loans"]:
                s -= 10
        if intent["wants_loans"]:
            if cat == "business-loans":
                s += 35
            elif "loan" in name or "credit" in name:
                s += 18
        if intent["wants_ai"]:
            if cat == "ai-credits":
                s += 38
            elif any(k in (name + " " + desc) for k in ["ai ", "llm", "gpu", "inference"]):
                s += 20
        if intent["wants_cloud"]:
            if cat == "cloud-credits":
                s += 38
            elif "cloud" in (name + " " + desc):
                s += 20
        if intent["wants_accel"] and cat == "accelerators-incubators":
            s += 35
        if intent["wants_govt"]:
            if d["is_govt"]:
                s += 25
            else:
                s -= 12

        # Unregistered startup filter/boost
        if intent["wants_unregistered"]:
            if d["dpiit_required"] or d["registration_required"] == 1:
                s -= 30
            elif d["registration_required"] == 0 or (not d["partner_required"] and d["category_slug"] in ("cloud-credits", "ai-credits", "startup-credits")):
                s += 25
            if "self-serve" in elig or "any startup" in elig or "anyone" in elig or "unregistered" in elig:
                s += 15

        # Keyword matches
        for kw in intent["keywords"]:
            if kw in name:
                s += 14
            elif kw in provider:
                s += 10
            elif kw in desc or kw in elig:
                s += 5

        if d["is_featured"]:
            s += 4
        if d["value_usd"]:
            s += min(10.0, float(d["value_usd"]) / 50000.0)

        if s > 12:
            if profile:
                d["match"] = evaluate_opportunity(profile, d)
            scored.append((s, d))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_opps = [item[1] for item in scored[:limit]]

    partners: list[dict[str, Any]] = []
    if intent["wants_sc"] or intent["wants_loans"] or intent["wants_partners"]:
        p_rows = conn.execute(
            "SELECT * FROM lending_partners LIMIT 6"
        ).fetchall()
        partners = [dict(p) for p in p_rows]

    return intent, top_opps, partners


def _optional_llm_summary(
    question: str, opps: list[dict[str, Any]], partners: list[dict[str, Any]]
) -> tuple[str | None, str | None]:
    """Use OpenRouter (OPENROUTER_API_KEY) or Gemini (GEMINI_API_KEY) strictly grounded in SQLite records."""
    if not opps:
        return None, None

    context_items = [
        {
            "name": o["name"],
            "provider": o["provider"],
            "category": o["category_slug"],
            "value": o["value_text"],
            "eligibility": o["eligibility_summary"],
            "regions": o["regions_text"],
            "apply_url": o["apply_url"],
            "source_url": o["source_url"],
        }
        for o in opps[:6]
    ]
    partner_items = [
        {"name": p["name"], "type": p["partner_type"], "state": p["state"], "address": p["address"]}
        for p in partners[:4]
    ]
    prompt = (
        "You are Searchfyi's grounded opportunity assistant. Answer the user's question concisely "
        "in plain readable bullet points using ONLY the verified records below. "
        "Do NOT invent eligibility conditions, monetary amounts, or URLs. "
        "Always cite official programme names and key eligibility requirements directly from the context.\n\n"
        f"User question: {question}\n\n"
        f"Verified database records:\n{json.dumps(context_items, indent=2)}"
        + (f"\n\nAuthorized lending partners:\n{json.dumps(partner_items, indent=2)}" if partner_items else "")
    )

    or_key = _get_secret("OPENROUTER_API_KEY")
    if or_key:
        for model in [
            os.environ.get("OPENROUTER_MODEL", "").strip() or "openrouter/free",
            "nvidia/nemotron-3.5-super-vl:free",
            "google/gemma-4-26b-a4b-it:free",
        ]:
            try:
                resp = requests.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {or_key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "http://localhost:5050",
                        "X-Title": "Searchfyi",
                    },
                    json={
                        "model": model,
                        "messages": [
                            {
                                "role": "system",
                                "content": "You are a concise, accurate startup and government scheme assistant. Rely strictly on the provided verified database context.",
                            },
                            {"role": "user", "content": prompt},
                        ],
                        "max_tokens": 900,
                        "temperature": 0.2,
                    },
                    timeout=20,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    msg = (data.get("choices") or [{}])[0].get("message", {})
                    content = (msg.get("content") or "").strip()
                    if content:
                        return content, "grounded_openrouter"
            except Exception:
                continue

    gem_key = _get_secret("GEMINI_API_KEY")
    if gem_key:
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={gem_key}",
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                if text:
                    return text, "grounded_llm"
        except Exception:
            pass
    return None, None


def answer_question(
    conn: sqlite3.Connection,
    question: str,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a grounded, cited response from verified SQLite records."""
    q_clean = (question or "").strip()
    if not q_clean:
        return {
            "answer": "Ask a question about startup grants, Indian government schemes, SC/ST enterprise loans, cloud credits, or AI API credits.",
            "mode": "grounded_db",
            "opportunities": [],
            "partners": [],
        }

    intent, opps, partners = _retrieve_grounded_records(conn, q_clean, profile=profile, limit=8)

    llm_answer, llm_mode = _optional_llm_summary(q_clean, opps, partners)
    if llm_answer and llm_mode:
        mode = llm_mode
        answer = llm_answer
    else:
        mode = "grounded_db"
        if not opps:
            answer = (
                "No verified programmes in the local database directly matched all terms in your query. "
                "Try broadening your keywords or exploring the Opportunity Directory categories."
            )
        else:
            bullets = []
            for o in opps[:5]:
                val = f" ({o['value_text']})" if o.get("value_text") else ""
                elig = o.get("eligibility_summary") or "Check official programme terms"
                if len(elig) > 160:
                    elig = elig[:157] + "..."
                bullets.append(f"• {o['name']} by {o['provider']}{val} — {elig}")
            prefix = "Based on verified Searchfyi records"
            if intent["wants_sc"]:
                prefix += " (including Scheduled Caste & marginalized entrepreneur schemes)"
            elif intent["wants_unregistered"]:
                prefix += " (highlighting self-serve / unregistered-friendly options)"
            elif intent["wants_india"]:
                prefix += " (available in India)"
            answer = f"{prefix}, here are {len(opps)} matching verified opportunities:\n\n" + "\n".join(bullets)
            if intent["wants_sc"] and partners:
                answer += (
                    "\n\nNote: Concessional NSFDC SC schemes require applying through an authorized "
                    "State Channelizing Agency (SCA), bank partner, or the PM-SURAJ portal (pmsuraj.dosje.gov.in)."
                )

    formatted_opps = []
    for o in opps:
        formatted_opps.append(
            {
                "id": o["id"],
                "slug": o["slug"],
                "name": o["name"],
                "provider": o["provider"],
                "category_slug": o["category_slug"],
                "value_text": o["value_text"],
                "eligibility_summary": o["eligibility_summary"],
                "regions_text": o["regions_text"],
                "apply_url": o["apply_url"],
                "source_url": o["source_url"],
                "attributions": parse_json_field(o.get("attributions_json"), []),
                "is_govt": bool(o["is_govt"]),
                "is_marginalized_focus": bool(o["is_marginalized_focus"]),
                "match": o.get("match"),
            }
        )

    return {
        "answer": answer,
        "mode": mode,
        "opportunities": formatted_opps,
        "partners_hint_count": len(partners),
    }
