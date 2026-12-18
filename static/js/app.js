/* Searchfyi Frontend Application — Vanilla JS + Tailwind + Chart.js + Leaflet + localStorage */

const LS_KEYS = {
  SESSION: "searchfyi_session_key",
  USER: "searchfyi_user",
  PROFILE: "searchfyi_profile",
  SAVED_SLUGS: "searchfyi_saved_slugs",
  CALC_STATE: "searchfyi_calc_state",
  RECENT_SEARCHES: "searchfyi_recent_searches",
};

function getSessionKey() {
  let key = localStorage.getItem(LS_KEYS.SESSION);
  if (!key) {
    key = "founder-" + Math.random().toString(36).slice(2, 10) + "-" + Date.now().toString(36);
    localStorage.setItem(LS_KEYS.SESSION, key);
  }
  return key;
}

async function apiFetch(url, options = {}) {
  const headers = {
    "X-Session-Key": getSessionKey(),
    ...(options.headers || {}),
  };
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(url, { ...options, headers });
  if (!resp.ok) {
    const text = await resp.text();
    let msg = `HTTP ${resp.status}: ${text}`;
    try {
      const parsed = JSON.parse(text);
      if (parsed && parsed.error) msg = parsed.error;
    } catch {}
    throw new Error(msg);
  }
  return resp.json();
}

function esc(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeUrl(url) {
  if (!url) return "#";
  try {
    const u = new URL(url);
    return u.protocol === "http:" || u.protocol === "https:" ? url : "#";
  } catch {
    return "#";
  }
}

const USD_TO_INR = 85;

function formatINR(num) {
  return "₹" + Math.round(Number(num || 0)).toLocaleString("en-IN");
}

function formatCompactINR(inrVal) {
  const n = Number(inrVal || 0);
  if (!n || n <= 0) return "₹0";
  if (n >= 1e7) {
    const cr = n / 1e7;
    return `₹${Number.isInteger(cr) || cr >= 10 ? Math.round(cr * 10) / 10 : cr.toFixed(1)} Cr`;
  }
  if (n >= 1e5) {
    const lk = n / 1e5;
    return `₹${Number.isInteger(lk) || lk >= 10 ? Math.round(lk * 10) / 10 : lk.toFixed(1)}L`;
  }
  return `₹${Math.round(n).toLocaleString("en-IN")}`;
}

function toINRText(str) {
  if (!str) return "";
  return String(str).replace(
    /(?:US\s*)?\$\s*(\d[\d,]*(?:\.\d+)?)(?:\s+(billion|million|bn|mn)|([kmb]))?\b/gi,
    (match, numStr, wordUnit, letterUnit) => {
      const base = parseFloat(numStr.replace(/,/g, ""));
      if (Number.isNaN(base)) return match;
      const u = (wordUnit || letterUnit || "").toLowerCase();
      let mult = 1;
      if (u === "k") mult = 1e3;
      else if (u === "m" || u === "mn" || u === "million") mult = 1e6;
      else if (u === "b" || u === "bn" || u === "billion") mult = 1e9;
      return formatCompactINR(base * mult * USD_TO_INR);
    }
  );
}

const state = {
  activeView: "home",
  categories: [],
  landingFilters: {
    category: "all",
    q: "",
    govt_only: false,
    marginalized_only: false,
    no_partner_only: false,
    unregistered_only: false,
    page: 1,
  },
  dirFilters: {
    category: "all",
    q: "",
    source: "",
    match_filter: "",
    sort: "relevance",
    india_only: false,
    govt_only: false,
    marginalized_only: false,
    unregistered_only: false,
    no_partner_only: false,
    page: 1,
  },
  profile: null,
  user: null,
  pendingAuthRedirect: null,
  calcPresets: [],
  donutChart: null,
  barChart: null,
  map: null,
  mapLayerGroup: null,
  partnersCache: [],
  partnerFilters: {
    scope: "all",
    region: "all",
    q: "",
    page: 1,
  },
};

const CATEGORY_LABELS = {
  "government-schemes": "Government schemes",
  "grants-funding": "Grants and funding",
  "business-loans": "Business loans",
  "startup-credits": "Startup credits",
  "ai-credits": "AI credits",
  "cloud-credits": "Cloud credits",
  "software-discounts": "Software discounts",
  "accelerators-incubators": "Accelerators and incubators",
};

function getProviderDomain(provider, applyUrl) {
  const p = (provider || "").toLowerCase();
  if (p.includes("nsfdc")) return "nsfdc.nic.in";
  if (p.includes("dpiit") || p.includes("startup india")) return "startupindia.gov.in";
  if (p.includes("google")) return "cloud.google.com";
  if (p.includes("amazon") || p.includes("aws")) return "aws.amazon.com";
  if (p.includes("microsoft") || p.includes("azure")) return "azure.microsoft.com";
  if (p.includes("nvidia")) return "nvidia.com";
  if (p.includes("anthropic")) return "anthropic.com";
  if (p.includes("openai")) return "openai.com";
  if (p.includes("datadog")) return "datadoghq.com";
  if (p.includes("cloudflare")) return "cloudflare.com";
  if (p.includes("sidbi")) return "sidbi.in";
  if (p.includes("cgtmse")) return "cgtmse.in";
  try {
    if (applyUrl) {
      const u = new URL(applyUrl);
      if (u.hostname) return u.hostname.replace(/^www\./, "");
    }
  } catch {}
  return "";
}

function providerLogoHtml(provider, applyUrl, sizeCls = "w-8 h-8 rounded-lg") {
  const domain = getProviderDomain(provider, applyUrl);
  const initial = (provider || "S").trim().charAt(0).toUpperCase();
  if (!domain) {
    return `<span class="${sizeCls} border border-neutral-200 bg-neutral-50 text-neutral-800 font-bold text-xs flex items-center justify-center shrink-0">${esc(initial)}</span>`;
  }
  const src = `https://www.google.com/s2/favicons?domain=${encodeURIComponent(domain)}&sz=64`;
  return `
    <span class="${sizeCls} border border-neutral-200 bg-white flex items-center justify-center overflow-hidden shrink-0">
      <img src="${src}" alt="" class="w-5 h-5 object-contain" loading="lazy" onerror="this.style.display='none';this.nextElementSibling.style.display='flex'" />
      <span style="display:none" class="w-full h-full items-center justify-center bg-neutral-50 text-neutral-800 font-bold text-xs">${esc(initial)}</span>
    </span>
  `;
}

const HERO_BRANDS = [
  { name: "Google Cloud", domain: "cloud.google.com" },
  { name: "NSFDC", domain: "nsfdc.nic.in" },
  { name: "Startup India", domain: "startupindia.gov.in" },
  { name: "AWS Activate", domain: "aws.amazon.com" },
  { name: "Anthropic", domain: "anthropic.com" },
  { name: "NVIDIA", domain: "nvidia.com" },
  { name: "Microsoft Azure", domain: "azure.microsoft.com" },
  { name: "Datadog", domain: "datadoghq.com" },
];

let heroRotatorStarted = false;
function startHeroRotator() {
  const iconEl = document.getElementById("hero-brand-icon");
  const nameEl = document.getElementById("hero-brand-name");
  const wrapEl = document.getElementById("hero-rotator");
  if (!iconEl || !nameEl || !wrapEl) return;

  let idx = 0;
  const renderBrand = (b) => {
    const src = `https://www.google.com/s2/favicons?domain=${encodeURIComponent(b.domain)}&sz=64`;
    iconEl.innerHTML = `<img src="${src}" alt="${esc(b.name)}" class="w-6 h-6 object-contain" onerror="this.style.display='none';this.nextElementSibling.style.display='flex'" /><span style="display:none" class="text-sm font-bold text-neutral-800">${esc(b.name.charAt(0))}</span>`;
    nameEl.textContent = b.name;
  };
  renderBrand(HERO_BRANDS[0]);

  if (heroRotatorStarted) return;
  heroRotatorStarted = true;
  setInterval(() => {
    if (state.activeView !== "home") return;
    wrapEl.style.opacity = "0";
    wrapEl.style.transform = "translateY(4px)";
    setTimeout(() => {
      idx = (idx + 1) % HERO_BRANDS.length;
      renderBrand(HERO_BRANDS[idx]);
      wrapEl.style.opacity = "1";
      wrapEl.style.transform = "translateY(0)";
    }, 220);
  }, 2600);
}

function matchBadgeHtml(match) {
  if (!match) return "";
  const map = {
    "Potential Match": "badge-emerald",
    "Partially Matched": "badge-blue",
    "Needs Verification": "badge-amber",
    "Not Eligible": "badge-rose",
  };
  const cls = map[match.match_status] || "badge-slate";
  return `<span class="badge ${cls}" title="${esc((match.match_reasons || []).join(' · '))}">${esc(match.match_status)}</span>`;
}

function renderOpportunityCard(opp) {
  const catLabel = CATEGORY_LABELS[opp.category_slug] || opp.category_slug;
  const attrs = (opp.attributions || [])
    .map((a) => `<a href="${safeUrl(a.url)}" target="_blank" rel="noopener" class="underline hover:text-slate-800">${esc(a.name)}</a>`)
    .join(" · ");

  const savedClass = opp.is_saved
    ? "bg-slate-900 text-white border-slate-900"
    : "bg-white text-slate-600 border-slate-200 hover:bg-slate-50";

  const matchLine = opp.match
    ? (opp.match.match_reasons[0]
        ? `<div class="text-xs text-emerald-700 truncate">+ ${esc(opp.match.match_reasons[0])}</div>`
        : opp.match.missing_requirements[0]
          ? `<div class="text-xs text-amber-700 truncate">! ${esc(opp.match.missing_requirements[0])}</div>`
          : "")
    : "";

  return `
    <article class="card-base p-6 flex flex-col justify-between gap-4" data-slug="${esc(opp.slug)}">
      <div class="space-y-3">
        <div class="flex items-start justify-between gap-2">
          <div class="flex flex-wrap gap-1.5">
            <span class="badge badge-slate">${esc(catLabel)}</span>
            ${opp.is_govt ? `<span class="badge badge-indigo">Govt</span>` : ""}
            ${opp.is_marginalized_focus ? `<span class="badge badge-emerald">SC / Marginalized</span>` : ""}
            ${matchBadgeHtml(opp.match)}
          </div>
          <button onclick="toggleSaveOpportunity(${opp.id}, '${esc(opp.slug)}', this)" class="px-2.5 py-1 rounded-md border text-xs font-medium shrink-0 transition ${savedClass}" title="Save programme">
            ${opp.is_saved ? "Saved" : "Save"}
          </button>
        </div>

        <div class="flex items-start gap-3">
          ${providerLogoHtml(opp.provider, opp.apply_url, "w-9 h-9 rounded-xl mt-0.5")}
          <div class="min-w-0">
            <h3 class="font-semibold text-base text-neutral-950 leading-snug">${esc(toINRText(opp.name))}</h3>
            <div class="text-xs text-neutral-500 mt-0.5 truncate">${esc(opp.provider)}</div>
          </div>
        </div>

        ${
          opp.value_text
            ? `<div class="text-sm font-semibold text-neutral-950 border-l-2 border-neutral-950 pl-3 py-0.5">${esc(toINRText(opp.value_text))}</div>`
            : ""
        }

        <p class="text-xs text-neutral-600 leading-relaxed line-clamp-2">${esc(toINRText(opp.short_description || opp.full_description))}</p>

        ${matchLine}
      </div>

      <div class="pt-3 border-t border-neutral-100 space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-neutral-500">
          <span>${esc(opp.regions_text || "Global")}</span>
          <span>${esc(opp.deadline_status || "Rolling")}${opp.last_verified ? ` · ${esc(opp.last_verified)}` : ""}</span>
        </div>

        <div class="text-[11px] text-neutral-400 truncate">
          Source: ${attrs || esc(opp.primary_source)}
        </div>

        <div class="flex items-center gap-2.5">
          <button onclick="openOppModal('${esc(opp.slug)}')" class="flex-1 py-2 px-3 rounded-lg border border-neutral-200 text-xs font-medium text-neutral-700 hover:bg-neutral-50">
            Details &amp; Rules
          </button>
          <a href="${safeUrl(opp.apply_url)}" target="_blank" rel="noopener" class="flex-1 py-2 px-3 rounded-lg bg-neutral-950 text-white text-xs font-medium text-center hover:bg-neutral-800">
            Apply &nearr;
          </a>
        </div>
      </div>
    </article>
  `;
}

function shortValueLabel(opp) {
  if (opp.value_inr && opp.value_inr > 0) {
    return formatCompactINR(opp.value_inr);
  }
  if (opp.value_usd && opp.value_usd > 0) {
    return formatCompactINR(opp.value_usd * USD_TO_INR);
  }
  if (opp.value_text) {
    const converted = toINRText(opp.value_text);
    if (converted.length <= 22) return converted;
  }
  return opp.is_govt ? "Govt Support" : "Perks";
}

function accessLabelHtml(opp) {
  if (opp.is_marginalized_focus) {
    return `<span class="text-xs font-medium text-emerald-700">SC / Marginalized</span>`;
  }
  if (opp.dpiit_required) {
    return `<span class="text-xs text-slate-600">DPIIT required</span>`;
  }
  if (opp.partner_required) {
    return `<span class="text-xs text-slate-500">Needs an investor</span>`;
  }
  if (opp.registration_required === 0 || (!opp.is_govt && !opp.partner_required)) {
    return `<span class="text-xs font-medium text-emerald-700">Apply directly</span>`;
  }
  return `<span class="text-xs text-slate-500">${opp.is_govt ? "Govt portal" : "Check eligibility"}</span>`;
}

// ---------------- Navigation & Sidebar ----------------
function navigateTo(viewName, updateHash = true) {
  const valid = ["home", "overview", "directory", "profile", "dashboard", "calculator", "partners", "assistant", "sources"];
  const target = valid.includes(viewName) ? viewName : "home";
  state.activeView = target;

  const landingEl = document.getElementById("landing-home");
  const portalEl = document.getElementById("portal-shell");

  if (target === "home") {
    landingEl.classList.remove("hidden");
    portalEl.classList.add("hidden");
    if (updateHash) window.location.hash = "home";
    loadLandingHome();
    window.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }

  landingEl.classList.add("hidden");
  portalEl.classList.remove("hidden");

  document.querySelectorAll(".view-section").forEach((el) => el.classList.add("hidden"));
  const sec = document.getElementById("view-" + target);
  if (sec) sec.classList.remove("hidden");

  document.querySelectorAll("[data-nav]").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-nav") === target);
  });

  if (updateHash) {
    window.location.hash = target;
  }

  closeMobileSidebar();

  if (target === "overview") loadOverview();
  else if (target === "directory") loadDirectory();
  else if (target === "dashboard") loadDashboard();
  else if (target === "profile") loadProfileForm();
  else if (target === "calculator") loadCalculator();
  else if (target === "partners") loadPartners();
  else if (target === "sources") loadSources();

  window.scrollTo({ top: 0, behavior: "smooth" });
}

function closeMobileSidebar() {
  const sb = document.getElementById("sidebar");
  const bd = document.getElementById("sidebar-backdrop");
  if (sb && bd) {
    sb.classList.add("-translate-x-full");
    bd.classList.add("hidden");
  }
}

function quickFilter(view, overrides) {
  resetDirectoryFilters(false);
  Object.assign(state.dirFilters, overrides, { page: 1 });
  syncDirectoryInputsFromState();
  navigateTo(view);
}

function runGlobalSearch() {
  const val = document.getElementById("global-search-input")?.value.trim() || "";
  saveRecentSearch(val);
  state.dirFilters.q = val;
  state.dirFilters.page = 1;
  syncDirectoryInputsFromState();
  navigateTo("directory");
}

function saveRecentSearch(q) {
  if (!q) return;
  try {
    const prev = JSON.parse(localStorage.getItem(LS_KEYS.RECENT_SEARCHES) || "[]");
    const next = [q, ...prev.filter((x) => x !== q)].slice(0, 8);
    localStorage.setItem(LS_KEYS.RECENT_SEARCHES, JSON.stringify(next));
  } catch {}
}

// ---------------- Clean Search-First Homepage ----------------
function compactFeaturedTitle(o) {
  const m = o.name.match(/\(([A-Z0-9-]{2,10})\)/);
  if (m) return m[1];
  if (o.name.length <= 20) return o.name;
  const prov = (o.provider || "").split("(")[0].split(",")[0].trim();
  if (prov && prov.length <= 20) return prov;
  return o.name.slice(0, 18).trim();
}

async function loadLandingHome() {
  startHeroRotator();
  try {
    const data = await apiFetch("/api/overview");
    state.categories = data.categories || [];
    const st = data.stats || {};

    const totalEl = document.getElementById("landing-total-hero");
    if (totalEl) totalEl.textContent = (st.total_opportunities || 0).toLocaleString();
    const btnCountEl = document.getElementById("landing-btn-count");
    if (btnCountEl) btnCountEl.textContent = (st.total_opportunities || 0).toLocaleString();

    const featList = [
      ...(data.featured_govt || []).slice(0, 2),
      ...(data.featured_private || []).slice(0, 2),
    ].slice(0, 4);

    const featEl = document.getElementById("landing-featured-cards");
    if (featEl) {
      featEl.innerHTML = featList
        .map((o) => {
          const shortTitle = compactFeaturedTitle(o);
          return `
            <div class="border border-neutral-200 rounded-2xl p-5 flex flex-col justify-between gap-4 bg-white hover:border-neutral-300 hover:shadow-sm transition">
              <div class="space-y-3">
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-2.5 min-w-0">
                    ${providerLogoHtml(o.provider, o.apply_url, "w-7 h-7 rounded-lg")}
                    <span class="font-semibold text-sm text-neutral-950 truncate" title="${esc(o.name)}">${esc(shortTitle)}</span>
                  </div>
                  <span class="badge badge-emerald shrink-0">${esc(shortValueLabel(o))}</span>
                </div>
                <p class="text-[13px] text-neutral-600 leading-relaxed line-clamp-2">${esc(toINRText(o.short_description))}</p>
              </div>
              <button onclick="openOppModal('${esc(o.slug)}')" class="w-full py-2.5 px-3 rounded-xl bg-neutral-950 text-white text-xs font-semibold hover:bg-neutral-800 transition">
                View scheme &rarr;
              </button>
            </div>
          `;
        })
        .join("");
    }

    renderLandingCategoryPills();
    await loadLandingTable();
    lucide.createIcons();
  } catch (err) {
    console.error("Landing load error:", err);
  }
}

function renderLandingCategoryPills() {
  const container = document.getElementById("landing-category-pills");
  if (!container) return;
  const totalSum = state.categories.reduce((acc, c) => acc + (c.count || 0), 0);
  const tabs = [{ slug: "all", name: "All", count: totalSum }, ...state.categories];
  container.innerHTML = tabs
    .map(
      (t) => `
      <button onclick="setLandingCategory('${esc(t.slug)}')" class="cat-tab ${state.landingFilters.category === t.slug ? "active" : ""}">
        <span>${esc(t.name)}</span>
        <span class="opacity-70 text-[11px]">${t.count}</span>
      </button>
    `
    )
    .join("");
}

function setLandingCategory(slug) {
  state.landingFilters.category = slug;
  state.landingFilters.page = 1;
  renderLandingCategoryPills();
  loadLandingTable();
}

function toggleLandingFilter(key) {
  state.landingFilters[key] = !state.landingFilters[key];
  state.landingFilters.page = 1;
  const btnMap = {
    govt_only: "ltog-govt",
    marginalized_only: "ltog-marg",
    no_partner_only: "ltog-nopartner",
    unregistered_only: "ltog-unreg",
  };
  const btn = document.getElementById(btnMap[key]);
  if (btn) {
    const active = state.landingFilters[key];
    btn.className = active
      ? "px-3.5 py-2 rounded-xl border border-slate-900 bg-slate-900 text-white text-xs font-medium transition"
      : "px-3.5 py-2 rounded-xl border border-slate-200 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50 transition";
  }
  loadLandingTable();
}

function openSearchInPortal() {
  state.dirFilters.category = state.landingFilters.category;
  state.dirFilters.q = state.landingFilters.q;
  state.dirFilters.govt_only = state.landingFilters.govt_only;
  state.dirFilters.marginalized_only = state.landingFilters.marginalized_only;
  state.dirFilters.no_partner_only = state.landingFilters.no_partner_only;
  state.dirFilters.unregistered_only = state.landingFilters.unregistered_only;
  state.dirFilters.page = 1;
  syncDirectoryInputsFromState();
  navigateTo("directory");
}

async function loadLandingTable() {
  const f = state.landingFilters;
  const params = new URLSearchParams({
    category: f.category,
    q: f.q,
    sort: "relevance",
    page: String(f.page),
    per_page: "15",
  });
  if (f.govt_only) params.set("govt_only", "1");
  if (f.marginalized_only) params.set("marginalized_only", "1");
  if (f.no_partner_only) params.set("no_partner_only", "1");
  if (f.unregistered_only) params.set("unregistered_only", "1");

  const tbody = document.getElementById("landing-table-body");
  if (!tbody) return;
  tbody.innerHTML = `<tr><td colspan="4" class="py-10 text-center text-xs text-slate-400">Loading opportunities...</td></tr>`;

  try {
    const data = await apiFetch("/api/opportunities?" + params.toString());
    const metaEl = document.getElementById("landing-table-meta");
    if (metaEl) {
      metaEl.textContent = `${data.total.toLocaleString()} verified programmes${f.q ? ` matching "${f.q}"` : ""}. Click any row for full eligibility & apply links.`;
    }

    if (!data.items.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="py-12 text-center text-sm text-slate-500">No programmes matched your search. Try another term or open the full portal.</td></tr>`;
    } else {
      tbody.innerHTML = data.items
        .map((o) => {
          return `
            <tr onclick="openOppModal('${esc(o.slug)}')" class="hover:bg-neutral-50 cursor-pointer transition">
              <td class="py-4 pr-4 align-top">
                <div class="flex items-start gap-3">
                  ${providerLogoHtml(o.provider, o.apply_url, "w-8 h-8 rounded-lg mt-0.5")}
                  <div class="min-w-0">
                    <div class="font-semibold text-neutral-950 leading-snug">${esc(o.provider)}</div>
                    <div class="text-xs text-neutral-500 mt-0.5 line-clamp-1">${esc(toINRText(o.name))}</div>
                  </div>
                </div>
              </td>
              <td class="py-4 px-4 align-top">
                <div class="text-sm text-neutral-700 leading-snug line-clamp-2">${esc(toINRText(o.value_text || o.short_description))}</div>
              </td>
              <td class="py-4 px-4 align-top whitespace-nowrap">${accessLabelHtml(o)}</td>
              <td class="py-4 pl-4 align-top text-right font-semibold text-neutral-950 whitespace-nowrap">${esc(shortValueLabel(o))}</td>
            </tr>
          `;
        })
        .join("");
    }

    const pagEl = document.getElementById("landing-pagination");
    if (pagEl) {
      pagEl.innerHTML = `
        <span>Page ${data.page} of ${data.total_pages}</span>
        <button ${data.page <= 1 ? "disabled" : ""} onclick="goLandingPage(${data.page - 1})" class="px-2.5 py-1 rounded border border-slate-200 disabled:opacity-40 hover:bg-slate-50">Prev</button>
        <button ${data.page >= data.total_pages ? "disabled" : ""} onclick="goLandingPage(${data.page + 1})" class="px-2.5 py-1 rounded border border-slate-200 disabled:opacity-40 hover:bg-slate-50">Next</button>
      `;
    }
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="4" class="py-8 text-center text-xs text-rose-600">Error loading data: ${esc(err.message)}</td></tr>`;
  }
}

function goLandingPage(p) {
  state.landingFilters.page = Math.max(1, p);
  loadLandingTable();
}

// ---------------- Overview / Portal ----------------
async function loadOverview() {
  try {
    const data = await apiFetch("/api/overview");
    state.categories = data.categories || [];
    const st = data.stats || {};

    document.getElementById("topbar-count-pill").textContent = `${(st.total_opportunities || 0).toLocaleString()} verified opportunities`;
    document.getElementById("topbar-saved-count").textContent = st.saved_count || 0;

    document.getElementById("home-kpis").innerHTML = `
      <div>
        <div class="text-2xl font-bold text-slate-900">${(st.total_opportunities || 0).toLocaleString()}</div>
        <div class="text-xs text-slate-500">Deduplicated Opportunities</div>
      </div>
      <div>
        <div class="text-2xl font-bold text-slate-900">${(st.govt_opportunities || 0).toLocaleString()}</div>
        <div class="text-xs text-slate-500">Govt Schemes &amp; Loans</div>
      </div>
      <div>
        <div class="text-2xl font-bold text-emerald-700">${(st.marginalized_opportunities || 0).toLocaleString()}</div>
        <div class="text-xs text-slate-500">SC / Marginalized Focused</div>
      </div>
      <div>
        <div class="text-2xl font-bold text-slate-900">${(st.lending_partners || 0).toLocaleString()}</div>
        <div class="text-xs text-slate-500">Authorized Lending Partners</div>
      </div>
    `;

    document.getElementById("home-categories-grid").innerHTML = state.categories
      .map(
        (cat) => `
        <button onclick="quickFilter('directory', {category: '${esc(cat.slug)}'})" class="card-base p-5 text-left hover:border-blue-400 group">
          <div class="flex items-center justify-between mb-3">
            <span class="w-9 h-9 rounded-lg bg-slate-100 text-slate-700 group-hover:bg-blue-50 group-hover:text-blue-600 flex items-center justify-center transition">
              <i data-lucide="${esc(cat.icon)}" class="w-4 h-4"></i>
            </span>
            <span class="badge badge-slate">${cat.count}</span>
          </div>
          <div class="font-semibold text-sm text-slate-900">${esc(cat.name)}</div>
          <p class="text-xs text-slate-500 mt-1 line-clamp-2">${esc(cat.description)}</p>
        </button>
      `
      )
      .join("");

    document.getElementById("home-featured-govt").innerHTML = (data.featured_govt || []).map(renderOpportunityCard).join("");
    document.getElementById("home-featured-private").innerHTML = (data.featured_private || []).map(renderOpportunityCard).join("");
    lucide.createIcons();
  } catch (err) {
    console.error("Failed loading overview:", err);
  }
}

// ---------------- Opportunity Directory ----------------
function renderCategoryTabs() {
  const container = document.getElementById("dir-category-tabs");
  if (!container) return;
  const tabs = [{ slug: "all", name: "All Opportunities" }, ...state.categories];
  container.innerHTML = tabs
    .map(
      (t) => `
      <button onclick="setDirectoryCategory('${esc(t.slug)}')" class="cat-tab ${state.dirFilters.category === t.slug ? "active" : ""}">
        <span>${esc(t.name)}</span>
        ${t.count !== undefined ? `<span class="opacity-75 text-[11px]">(${t.count})</span>` : ""}
      </button>
    `
    )
    .join("");
}

function setDirectoryCategory(slug) {
  state.dirFilters.category = slug;
  state.dirFilters.page = 1;
  loadDirectory();
}

function syncDirectoryInputsFromState() {
  const f = state.dirFilters;
  const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
  const setChk = (id, v) => { const el = document.getElementById(id); if (el) el.checked = !!v; };
  setVal("dir-search", f.q);
  setVal("dir-source", f.source);
  setVal("dir-match-filter", f.match_filter);
  setVal("dir-sort", f.sort);
  setChk("chk-india", f.india_only);
  setChk("chk-govt", f.govt_only);
  setChk("chk-marginalized", f.marginalized_only);
  setChk("chk-unregistered", f.unregistered_only);
  setChk("chk-nopartner", f.no_partner_only);
}

function resetDirectoryFilters(reload = true) {
  state.dirFilters = {
    category: "all",
    q: "",
    source: "",
    match_filter: "",
    sort: "relevance",
    india_only: false,
    govt_only: false,
    marginalized_only: false,
    unregistered_only: false,
    no_partner_only: false,
    page: 1,
  };
  syncDirectoryInputsFromState();
  if (reload) loadDirectory();
}

async function loadDirectory() {
  if (!state.categories.length) {
    try {
      const c = await apiFetch("/api/categories");
      state.categories = c.categories || [];
    } catch {}
  }
  renderCategoryTabs();

  const f = state.dirFilters;
  const params = new URLSearchParams({
    category: f.category,
    q: f.q,
    source: f.source,
    match_filter: f.match_filter,
    sort: f.sort,
    page: String(f.page),
    per_page: "15",
  });
  if (f.india_only) params.set("india_only", "1");
  if (f.govt_only) params.set("govt_only", "1");
  if (f.marginalized_only) params.set("marginalized_only", "1");
  if (f.unregistered_only) params.set("unregistered_only", "1");
  if (f.no_partner_only) params.set("no_partner_only", "1");

  const grid = document.getElementById("dir-grid");
  grid.innerHTML = `<div class="col-span-full py-12 text-center text-sm text-slate-500">Searching verified opportunities...</div>`;

  try {
    const data = await apiFetch("/api/opportunities?" + params.toString());
    document.getElementById("dir-total-label").textContent = `${data.total.toLocaleString()} opportunities found`;

    if (!data.items.length) {
      grid.innerHTML = `
        <div class="col-span-full card-base p-10 text-center space-y-2">
          <div class="font-semibold text-slate-900">No matching opportunities found</div>
          <p class="text-xs text-slate-500">Try clearing one or more filters or broadening your search keywords.</p>
          <button onclick="resetDirectoryFilters()" class="mt-2 px-4 py-1.5 rounded-lg bg-slate-900 text-white text-xs font-medium">Reset Filters</button>
        </div>`;
    } else {
      grid.innerHTML = data.items.map(renderOpportunityCard).join("");
    }

    renderPagination(data.page, data.total_pages, data.total);
    lucide.createIcons();
  } catch (err) {
    grid.innerHTML = `<div class="col-span-full p-6 text-sm text-rose-600">Error loading directory: ${esc(err.message)}</div>`;
  }
}

function renderPagination(page, totalPages, total) {
  const el = document.getElementById("dir-pagination");
  if (!el) return;
  el.innerHTML = `
    <div class="text-xs text-slate-500">Page ${page} of ${totalPages} (${total.toLocaleString()} total)</div>
    <div class="flex items-center gap-2">
      <button ${page <= 1 ? "disabled" : ""} onclick="goDirPage(${page - 1})" class="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-medium disabled:opacity-40 hover:bg-slate-50">Previous</button>
      <button ${page >= totalPages ? "disabled" : ""} onclick="goDirPage(${page + 1})" class="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-medium disabled:opacity-40 hover:bg-slate-50">Next</button>
    </div>
  `;
}

function goDirPage(p) {
  state.dirFilters.page = Math.max(1, p);
  loadDirectory();
}

// ---------------- Save / Bookmark (SQLite + localStorage) ----------------
async function toggleSaveOpportunity(oppId, slug, btnEl) {
  let savedSlugs = [];
  try {
    savedSlugs = JSON.parse(localStorage.getItem(LS_KEYS.SAVED_SLUGS) || "[]");
  } catch {}

  const isSaved = btnEl.textContent.trim() === "Saved";
  try {
    if (isSaved) {
      await apiFetch(`/api/saved/${oppId}`, { method: "DELETE" });
      savedSlugs = savedSlugs.filter((s) => s !== slug);
      btnEl.textContent = "Save";
      btnEl.className = "px-2.5 py-1 rounded-md border text-xs font-medium shrink-0 transition bg-white text-slate-700 border-slate-200 hover:bg-slate-50";
    } else {
      await apiFetch("/api/saved", { method: "POST", body: JSON.stringify({ opportunity_id: oppId }) });
      if (!savedSlugs.includes(slug)) savedSlugs.push(slug);
      btnEl.textContent = "Saved";
      btnEl.className = "px-2.5 py-1 rounded-md border text-xs font-medium shrink-0 transition bg-slate-900 text-white border-slate-900";
    }
    localStorage.setItem(LS_KEYS.SAVED_SLUGS, JSON.stringify(savedSlugs));
    const badge = document.getElementById("topbar-saved-count");
    if (badge) badge.textContent = savedSlugs.length;
    if (state.activeView === "dashboard") loadDashboard();
  } catch (err) {
    console.error("Bookmark toggle failed:", err);
  }
}

// ---------------- Opportunity Detail Modal ----------------
async function openOppModal(slug) {
  const modal = document.getElementById("opp-modal");
  modal.classList.remove("hidden");
  document.getElementById("modal-title").textContent = "Loading...";
  document.getElementById("modal-body").innerHTML = "";

  try {
    const { opportunity: o } = await apiFetch("/api/opportunities/" + encodeURIComponent(slug));
    const catLabel = CATEGORY_LABELS[o.category_slug] || o.category_slug;
    document.getElementById("modal-badges").innerHTML = `
      <span class="badge badge-slate">${esc(catLabel)}</span>
      ${o.is_govt ? `<span class="badge badge-indigo">Government Scheme</span>` : ""}
      ${o.is_marginalized_focus ? `<span class="badge badge-emerald">SC / Marginalized Focus</span>` : ""}
      ${matchBadgeHtml(o.match)}
    `;
    document.getElementById("modal-title").textContent = toINRText(o.name);
    document.getElementById("modal-provider").textContent = `${o.provider} · Verified ${o.last_verified || "on source"} · ${o.regions_text || "Global"}`;

    const eligList = (o.eligibility || []).length
      ? `<ul class="list-disc pl-5 space-y-1 text-slate-700">${o.eligibility.map((e) => `<li>${esc(toINRText(e))}</li>`).join("")}</ul>`
      : `<p class="text-slate-600">${esc(toINRText(o.eligibility_summary || "See official source terms."))}</p>`;

    const matchBox = o.match
      ? `<div class="p-4 rounded-xl border border-slate-200 bg-slate-50 space-y-2">
           <div class="flex items-center justify-between">
             <span class="font-semibold text-slate-900">Your Eligibility Breakdown</span>
             ${matchBadgeHtml(o.match)}
           </div>
           ${o.match.match_reasons.map((r) => `<div class="text-xs text-emerald-700">+ ${esc(toINRText(r))}</div>`).join("")}
           ${o.match.missing_requirements.map((m) => `<div class="text-xs text-amber-700">! ${esc(toINRText(m))}</div>`).join("")}
         </div>`
      : "";

    const attrs = (o.attributions || [])
      .map((a) => `<a href="${safeUrl(a.url)}" target="_blank" rel="noopener" class="text-blue-600 hover:underline">${esc(a.name)}</a>`)
      .join(" · ");

    document.getElementById("modal-body").innerHTML = `
      ${o.value_text ? `<div class="p-3.5 rounded-xl bg-blue-50/70 border border-blue-200 text-blue-950 font-semibold">${esc(toINRText(o.value_text))}</div>` : ""}
      ${matchBox}
      <div>
        <h4 class="font-semibold text-slate-900 mb-1.5">Overview &amp; Benefits</h4>
        <p class="text-slate-700 whitespace-pre-line leading-relaxed">${esc(toINRText(o.full_description || o.short_description))}</p>
      </div>
      <div>
        <h4 class="font-semibold text-slate-900 mb-1.5">Verified Eligibility Criteria</h4>
        ${eligList}
      </div>
      <div class="grid grid-cols-2 gap-3 text-xs bg-slate-50 p-3.5 rounded-xl border border-slate-200">
        <div><span class="text-slate-500">Availability:</span> <strong class="text-slate-800">${esc(o.regions_text || "Global")}</strong></div>
        <div><span class="text-slate-500">Deadline Status:</span> <strong class="text-slate-800">${esc(o.deadline_status || "Rolling")}</strong></div>
        <div><span class="text-slate-500">Last Verified:</span> <strong class="text-slate-800">${esc(o.last_verified || "N/A")}</strong></div>
        <div><span class="text-slate-500">Attribution:</span> ${attrs}</div>
      </div>
    `;

    const calcBtn = o.calculator_preset
      ? `<button onclick="openPresetInCalculator('${esc(o.slug)}')" class="px-3.5 py-2 rounded-lg border border-slate-300 text-xs font-semibold text-slate-800 hover:bg-white">Estimate Repayment</button>`
      : "";

    const saveCls = o.is_saved
      ? "bg-slate-900 text-white border-slate-900"
      : "bg-white text-slate-700 border-slate-200 hover:bg-slate-50";

    document.getElementById("modal-footer").innerHTML = `
      <div class="flex flex-wrap items-center gap-2">
        <button onclick="toggleSaveOpportunity(${o.id}, '${esc(o.slug)}', this)" class="px-3.5 py-2 rounded-lg border text-xs font-medium transition ${saveCls}">${o.is_saved ? "Saved" : "Save"}</button>
        ${calcBtn}
        <a href="${safeUrl(o.source_url)}" target="_blank" rel="noopener" class="px-3.5 py-2 rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-white">View Source</a>
      </div>
      <a href="${safeUrl(o.apply_url)}" target="_blank" rel="noopener" class="px-4 py-2 rounded-lg bg-slate-900 text-white text-xs font-semibold hover:bg-slate-800">
        Apply on Official Site &nearr;
      </a>
    `;
  } catch (err) {
    document.getElementById("modal-body").innerHTML = `<div class="text-rose-600">${esc(err.message)}</div>`;
  }
}

function closeOppModal() {
  document.getElementById("opp-modal").classList.add("hidden");
}

function openPresetInCalculator(slug) {
  closeOppModal();
  navigateTo("calculator");
  setTimeout(() => {
    const sel = document.getElementById("calc-preset-select");
    if (sel) {
      sel.value = slug;
      applyCalcPreset(slug);
    }
  }, 200);
}

// ---------------- Founder Profile ----------------
function updateSidebarProfileStatus(prof) {
  const badge = document.getElementById("sidebar-profile-badge");
  const hint = document.getElementById("sidebar-profile-hint");
  if (!badge || !hint) return;
  if (prof) {
    badge.className = "badge badge-emerald";
    badge.textContent = "Active";
    const parts = [prof.country, prof.state, prof.stage?.toUpperCase(), prof.social_category && prof.social_category !== "unspecified" ? prof.social_category.toUpperCase() : ""].filter(Boolean);
    hint.textContent = parts.join(" · ") || "Profile saved locally & in SQLite.";
  } else {
    badge.className = "badge badge-slate";
    badge.textContent = "Not set";
    hint.textContent = "Complete your founder profile for deterministic eligibility matching.";
  }
}

function populateProfileForm(prof) {
  if (!prof) return;
  document.getElementById("pf-name").value = prof.full_name || "";
  document.getElementById("pf-country").value = prof.country || "IN";
  document.getElementById("pf-state").value = prof.state || "";
  document.getElementById("pf-district").value = prof.district || "";
  document.getElementById("pf-industry").value = prof.industry || "";
  document.getElementById("pf-stage").value = prof.stage || "idea";
  document.getElementById("pf-reg").value = prof.registration_status || "unregistered";
  document.getElementById("pf-age").value = prof.company_age_years ?? 0;
  document.getElementById("pf-funding-usd").value = Math.round((prof.funding_raised_usd ?? 0) * USD_TO_INR);
  document.getElementById("pf-dpiit").checked = !!prof.dpiit_recognized;
  document.getElementById("pf-udyam").checked = !!prof.udyam_registered;
  document.getElementById("pf-social").value = prof.social_category || "unspecified";
  document.getElementById("pf-income").value = prof.annual_family_income_inr ?? "";
  document.getElementById("pf-req-funding").value = prof.required_funding_inr || "";
  document.getElementById("pf-woman").checked = !!prof.is_woman_founder;
  const reqs = prof.required_benefits || [];
  document.querySelectorAll('input[name="pf-benefit"]').forEach((cb) => {
    cb.checked = reqs.includes(cb.value);
  });
}

async function loadProfileForm() {
  try {
    const data = await apiFetch("/api/profile");
    if (data.profile) {
      state.profile = data.profile;
      localStorage.setItem(LS_KEYS.PROFILE, JSON.stringify(data.profile));
      populateProfileForm(data.profile);
      updateSidebarProfileStatus(data.profile);
    } else {
      const cached = localStorage.getItem(LS_KEYS.PROFILE);
      if (cached) {
        populateProfileForm(JSON.parse(cached));
      }
    }
  } catch {}
}

function applyDemoPersona(type) {
  if (type === "sc_aspiring") {
    populateProfileForm({
      full_name: "Priya Enterprise (Aspiring Founder)",
      country: "IN",
      state: "Maharashtra",
      district: "Pune",
      industry: "Manufacturing & Eco Packaging",
      stage: "idea",
      registration_status: "unregistered",
      company_age_years: 0,
      funding_raised_usd: 0,
      dpiit_recognized: false,
      udyam_registered: false,
      social_category: "sc",
      is_woman_founder: true,
      annual_family_income_inr: 360000,
      required_funding_inr: 500000,
      required_benefits: ["govt_schemes", "loans", "grants", "cloud_credits"],
    });
  } else if (type === "dpiit_saas") {
    populateProfileForm({
      full_name: "Kiran AI Labs Pvt Ltd",
      country: "IN",
      state: "Karnataka",
      district: "Bengaluru",
      industry: "AI & Developer SaaS",
      stage: "early",
      registration_status: "pvt_ltd",
      company_age_years: 1.5,
      funding_raised_usd: 50000,
      dpiit_recognized: true,
      udyam_registered: true,
      social_category: "general",
      is_woman_founder: false,
      annual_family_income_inr: "",
      required_funding_inr: 2000000,
      required_benefits: ["ai_credits", "cloud_credits", "grants", "govt_schemes", "accelerators"],
    });
  }
}

async function submitProfileForm(e) {
  e.preventDefault();
  const reqBenefits = Array.from(document.querySelectorAll('input[name="pf-benefit"]:checked')).map((c) => c.value);
  const payload = {
    full_name: document.getElementById("pf-name").value,
    country: document.getElementById("pf-country").value,
    state: document.getElementById("pf-state").value,
    district: document.getElementById("pf-district").value,
    industry: document.getElementById("pf-industry").value,
    stage: document.getElementById("pf-stage").value,
    registration_status: document.getElementById("pf-reg").value,
    company_age_years: document.getElementById("pf-age").value,
    funding_raised_usd: (Number(document.getElementById("pf-funding-usd").value || 0) / USD_TO_INR).toFixed(2),
    dpiit_recognized: document.getElementById("pf-dpiit").checked,
    udyam_registered: document.getElementById("pf-udyam").checked,
    social_category: document.getElementById("pf-social").value,
    annual_family_income_inr: document.getElementById("pf-income").value,
    required_funding_inr: document.getElementById("pf-req-funding").value,
    is_woman_founder: document.getElementById("pf-woman").checked,
    required_benefits: reqBenefits,
  };

  try {
    const res = await apiFetch("/api/profile", { method: "POST", body: JSON.stringify(payload) });
    state.profile = res.profile;
    localStorage.setItem(LS_KEYS.PROFILE, JSON.stringify(res.profile));
    updateSidebarProfileStatus(res.profile);
    const msg = document.getElementById("profile-save-msg");
    msg.textContent = "Profile saved & matched! Opening Dashboard...";
    setTimeout(() => {
      msg.textContent = "";
      navigateTo("dashboard");
    }, 650);
  } catch (err) {
    alert("Error saving profile: " + err.message);
  }
}

// ---------------- Personalized Dashboard ----------------
async function loadDashboard() {
  try {
    const data = await apiFetch("/api/dashboard");
    const sub = document.getElementById("dash-subtitle");
    sub.textContent = data.has_profile
      ? `Personalized matches computed deterministically for ${data.profile.full_name || "your founder profile"} (${data.profile.country}${data.profile.state ? ", " + data.profile.state : ""}).`
      : "Showing top featured opportunities. Fill out your Founder Profile for personalized eligibility matching.";

    const mc = data.match_counts || {};
    document.getElementById("dash-kpis").innerHTML = `
      <div class="card-base p-4">
        <div class="text-xs text-slate-500">Potential Matches</div>
        <div class="text-2xl font-bold text-emerald-700 mt-1">${data.has_profile ? (mc["Potential Match"] || 0).toLocaleString() : "—"}</div>
      </div>
      <div class="card-base p-4">
        <div class="text-xs text-slate-500">Partially Matched</div>
        <div class="text-2xl font-bold text-blue-700 mt-1">${data.has_profile ? (mc["Partially Matched"] || 0).toLocaleString() : "—"}</div>
      </div>
      <div class="card-base p-4">
        <div class="text-xs text-slate-500">Needs Verification</div>
        <div class="text-2xl font-bold text-amber-700 mt-1">${data.has_profile ? (mc["Needs Verification"] || 0).toLocaleString() : "—"}</div>
      </div>
      <div class="card-base p-4">
        <div class="text-xs text-slate-500">Saved Programmes</div>
        <div class="text-2xl font-bold text-slate-900 mt-1">${(data.saved_programmes || []).length}</div>
      </div>
    `;

    const savedEl = document.getElementById("dash-saved");
    savedEl.innerHTML = (data.saved_programmes || []).length
      ? data.saved_programmes.map(renderOpportunityCard).join("")
      : `<div class="col-span-full p-5 rounded-xl border border-dashed border-slate-300 text-xs text-slate-500">No programmes bookmarked yet. Click "Save" on any opportunity card to bookmark it here (synced with SQLite &amp; localStorage).</div>`;

    document.getElementById("dash-recommended").innerHTML = (data.recommended || []).slice(0, 6).map(renderOpportunityCard).join("");
    document.getElementById("dash-govt").innerHTML = (data.matching_govt_schemes || []).slice(0, 6).map(renderOpportunityCard).join("");
    document.getElementById("dash-credits").innerHTML = (data.matching_credits || []).slice(0, 6).map(renderOpportunityCard).join("");

    const compactRow = (o) => `
      <div class="card-base p-3.5 flex items-center justify-between gap-3">
        <div class="min-w-0">
          <div class="font-medium text-xs text-slate-900 truncate">${esc(o.name)}</div>
          <div class="text-[11px] text-slate-500 truncate">${esc(o.provider)} · ${esc(o.deadline_status)} · Verified ${esc(o.last_verified || "N/A")}</div>
        </div>
        <button onclick="openOppModal('${esc(o.slug)}')" class="px-2.5 py-1 rounded-md border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50 shrink-0">View</button>
      </div>`;

    document.getElementById("dash-deadlines").innerHTML = (data.upcoming_deadlines || []).length
      ? data.upcoming_deadlines.map(compactRow).join("")
      : `<div class="text-xs text-slate-500 p-4 border border-slate-200 rounded-xl">All top matching opportunities currently operate on rolling admissions.</div>`;

    document.getElementById("dash-recent").innerHTML = (data.recently_added || []).map(compactRow).join("");
    lucide.createIcons();
  } catch (err) {
    console.error("Dashboard load error:", err);
  }
}

// ---------------- Financial Calculator ----------------
async function loadCalculator() {
  if (!state.calcPresets.length) {
    try {
      const data = await apiFetch("/api/calculator/presets");
      state.calcPresets = data.presets || [];
      const sel = document.getElementById("calc-preset-select");
      sel.innerHTML = `<option value="">Custom Loan Parameters</option>` +
        state.calcPresets.map((p) => `<option value="${esc(p.slug)}">${esc(p.label || p.name)}</option>`).join("");
    } catch {}
  }

  // Restore saved calculator inputs from localStorage
  try {
    const saved = JSON.parse(localStorage.getItem(LS_KEYS.CALC_STATE) || "null");
    if (saved) {
      if (saved.preset) document.getElementById("calc-preset-select").value = saved.preset;
      if (saved.loan_amount) document.getElementById("calc-amount").value = saved.loan_amount;
      if (saved.annual_rate !== undefined) document.getElementById("calc-rate").value = saved.annual_rate;
      if (saved.tenure_months) document.getElementById("calc-tenure").value = saved.tenure_months;
      if (saved.frequency) document.getElementById("calc-freq").value = saved.frequency;
      if (saved.moratorium_months !== undefined) document.getElementById("calc-moratorium").value = saved.moratorium_months;
      if (saved.moratorium_mode) document.getElementById("calc-mora-mode").value = saved.moratorium_mode;
    } else if (state.calcPresets.length) {
      document.getElementById("calc-preset-select").value = state.calcPresets[0].slug;
      applyCalcPreset(state.calcPresets[0].slug, false);
    }
  } catch {}

  runCalculation();
}

function applyCalcPreset(slug, triggerRun = true) {
  const preset = state.calcPresets.find((p) => p.slug === slug);
  const notesEl = document.getElementById("calc-preset-notes");
  if (!preset) {
    if (notesEl) notesEl.textContent = "";
    return;
  }
  document.getElementById("calc-amount").value = preset.default_amount;
  document.getElementById("calc-rate").value = preset.annual_rate;
  document.getElementById("calc-tenure").value = preset.tenure_months;
  document.getElementById("calc-freq").value = preset.frequency;
  document.getElementById("calc-moratorium").value = preset.moratorium_months;
  if (notesEl) notesEl.textContent = preset.notes || "";
  if (triggerRun) runCalculation();
}

async function runCalculation() {
  const payload = {
    preset: document.getElementById("calc-preset-select").value,
    loan_amount: Number(document.getElementById("calc-amount").value || 0),
    annual_rate: Number(document.getElementById("calc-rate").value || 0),
    tenure_months: Number(document.getElementById("calc-tenure").value || 12),
    frequency: document.getElementById("calc-freq").value,
    moratorium_months: Number(document.getElementById("calc-moratorium").value || 0),
    moratorium_mode: document.getElementById("calc-mora-mode").value,
  };
  localStorage.setItem(LS_KEYS.CALC_STATE, JSON.stringify(payload));

  try {
    const res = await apiFetch("/api/calculator", { method: "POST", body: JSON.stringify(payload) });
    const s = res.summary;
    const freqLabel = payload.frequency === "quarterly" ? "Quarterly" : payload.frequency === "half_yearly" ? "Half-Yearly" : "Monthly";

    document.getElementById("calc-summary-cards").innerHTML = `
      <div class="card-base p-3.5">
        <div class="text-[11px] text-slate-500">Est. ${freqLabel} Installment</div>
        <div class="text-lg font-bold text-slate-900 mt-0.5">${formatINR(s.installment_amount)}</div>
      </div>
      <div class="card-base p-3.5">
        <div class="text-[11px] text-slate-500">Principal Amount</div>
        <div class="text-lg font-bold text-slate-900 mt-0.5">${formatINR(s.principal_amount)}</div>
      </div>
      <div class="card-base p-3.5">
        <div class="text-[11px] text-slate-500">Est. Total Interest</div>
        <div class="text-lg font-bold text-blue-700 mt-0.5">${formatINR(s.total_interest)}</div>
      </div>
      <div class="card-base p-3.5">
        <div class="text-[11px] text-slate-500">Est. Total Repayment</div>
        <div class="text-lg font-bold text-emerald-700 mt-0.5">${formatINR(s.total_repayment)}</div>
      </div>
    `;

    document.getElementById("calc-schedule-meta").textContent = `${s.total_periods} total periods (${s.moratorium_periods} moratorium + ${s.repayment_periods} repayment)`;

    document.getElementById("calc-schedule-body").innerHTML = res.schedule
      .map(
        (row) => `
        <tr class="${row.phase === "Moratorium" ? "bg-amber-50/50" : "hover:bg-slate-50"}">
          <td class="px-4 py-2 font-medium text-slate-800">#${row.period} (M${row.month_end})</td>
          <td class="px-4 py-2"><span class="badge ${row.phase === "Moratorium" ? "badge-amber" : "badge-slate"}">${row.phase}</span></td>
          <td class="px-4 py-2 text-right font-mono">${formatINR(row.opening_balance)}</td>
          <td class="px-4 py-2 text-right font-mono font-semibold text-slate-900">${formatINR(row.installment)}</td>
          <td class="px-4 py-2 text-right font-mono text-emerald-700">${formatINR(row.principal_paid)}</td>
          <td class="px-4 py-2 text-right font-mono text-blue-700">${formatINR(row.interest_paid)}</td>
          <td class="px-4 py-2 text-right font-mono">${formatINR(row.closing_balance)}</td>
        </tr>
      `
      )
      .join("");

    renderCalculatorCharts(s, res.schedule);
  } catch (err) {
    console.error("Calc error:", err);
  }
}

function renderCalculatorCharts(summary, schedule) {
  if (typeof Chart === "undefined") return;
  const donutCtx = document.getElementById("calc-donut-chart");
  const barCtx = document.getElementById("calc-bar-chart");

  if (state.donutChart) state.donutChart.destroy();
  if (state.barChart) state.barChart.destroy();

  state.donutChart = new Chart(donutCtx, {
    type: "doughnut",
    data: {
      labels: ["Principal", "Total Interest"],
      datasets: [
        {
          data: [summary.principal_amount, summary.total_interest],
          backgroundColor: ["#0f172a", "#2563eb"],
          borderWidth: 0,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: "bottom", labels: { boxWidth: 10, font: { size: 11 } } } },
    },
  });

  // Downsample periods if very long (e.g. 120 monthly periods) for readable bar chart
  const step = schedule.length > 36 ? Math.ceil(schedule.length / 30) : 1;
  const sampled = schedule.filter((_, idx) => idx % step === 0 || idx === schedule.length - 1);

  state.barChart = new Chart(barCtx, {
    type: "bar",
    data: {
      labels: sampled.map((r) => `P${r.period}`),
      datasets: [
        {
          label: "Principal",
          data: sampled.map((r) => r.principal_paid),
          backgroundColor: "#059669",
          stack: "pay",
        },
        {
          label: "Interest",
          data: sampled.map((r) => r.interest_paid),
          backgroundColor: "#3b82f6",
          stack: "pay",
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      scales: {
        x: { stacked: true, ticks: { font: { size: 10 } } },
        y: { stacked: true, ticks: { font: { size: 10 } } },
      },
      plugins: { legend: { position: "bottom", labels: { boxWidth: 10, font: { size: 11 } } } },
    },
  });
}

// ---------------- Worldwide Partners & Iconic Map (Leaflet + MarkerCluster) ----------------
const MAP_STYLE_BY_CAT = {
  "lending-partner": {
    color: "#059669",
    label: "NSFDC Partner",
    svg: '<path d="M3 21h18M3 10h18M5 6l7-3 7 3M4 10v11M20 10v11M8 14v3M12 14v3M16 14v3"/>',
  },
  "ai-credits": {
    color: "#7c3aed",
    label: "AI & GPU",
    svg: '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2"/>',
  },
  "cloud-credits": {
    color: "#0284c7",
    label: "Cloud",
    svg: '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>',
  },
  "grants-funding": {
    color: "#d97706",
    label: "Grant",
    svg: '<circle cx="12" cy="8" r="6"/><path d="M15.477 12.89 17 22l-5-3-5 3 1.523-9.11"/>',
  },
  "government-schemes": {
    color: "#4f46e5",
    label: "Govt Scheme",
    svg: '<line x1="3" x2="21" y1="22" y2="22"/><line x1="6" x2="6" y1="18" y2="11"/><line x1="10" x2="10" y1="18" y2="11"/><line x1="14" x2="14" y1="18" y2="11"/><line x1="18" x2="18" y1="18" y2="11"/><polygon points="12 2 20 7 4 7"/>',
  },
  "business-loans": {
    color: "#2563eb",
    label: "Business Loan",
    svg: '<rect width="20" height="12" x="2" y="6" rx="2"/><circle cx="12" cy="12" r="2"/><path d="M6 12h.01M18 12h.01"/>',
  },
  "accelerators-incubators": {
    color: "#e11d48",
    label: "Accelerator",
    svg: '<path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/><path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/>',
  },
  "software-discounts": {
    color: "#475569",
    label: "SaaS Perk",
    svg: '<path d="M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z"/><circle cx="7.5" cy="7.5" r=".5" fill="currentColor"/>',
  },
  "startup-credits": {
    color: "#0f172a",
    label: "Startup Credit",
    svg: '<path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z"/>',
  },
};

function createIconicMarker(pt) {
  const style = MAP_STYLE_BY_CAT[pt.cat] || MAP_STYLE_BY_CAT["startup-credits"];
  const icon = L.divIcon({
    className: "",
    iconSize: [30, 30],
    iconAnchor: [15, 15],
    popupAnchor: [0, -14],
    html: `<div class="iconic-pin" style="background:${style.color};"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">${style.svg}</svg></div>`,
  });

  const valStr = pt.v_inr
    ? formatCompactINR(pt.v_inr)
    : pt.v_usd
      ? formatCompactINR(pt.v_usd * USD_TO_INR)
      : toINRText(pt.val);
  const detailsBtn =
    pt.kind === "opportunity"
      ? `<button onclick="openOppModal('${esc(pt.slug)}')" style="margin-top:6px;padding:4px 8px;border-radius:6px;border:1px solid #cbd5e1;background:#fff;cursor:pointer;font-size:11px;font-weight:600;">Details</button> `
      : "";

  const popupHtml = `
    <div style="min-width:210px;max-width:270px;font-size:12px;line-height:1.4;">
      <div style="display:inline-block;padding:2px 7px;border-radius:999px;font-size:10px;font-weight:700;color:#fff;background:${style.color};margin-bottom:5px;">${esc(style.label)}</div>
      <div style="font-weight:700;color:#0f172a;">${esc(toINRText(pt.name))}</div>
      <div style="color:#64748b;font-size:11px;margin-top:2px;">${esc(pt.provider)} · ${esc(pt.region)}</div>
      ${valStr ? `<div style="margin-top:5px;font-weight:600;color:#0f172a;">${esc(valStr)}</div>` : ""}
      <div style="margin-top:6px;">
        ${detailsBtn}
        <a href="${safeUrl(pt.url)}" target="_blank" rel="noopener" style="display:inline-block;margin-top:4px;padding:4px 10px;border-radius:6px;background:#0f172a;color:#fff;text-decoration:none;font-size:11px;font-weight:600;">Open Portal &nearr;</a>
      </div>
    </div>
  `;
  return L.marker([pt.lat, pt.lon], { icon }).bindPopup(popupHtml);
}

let activeMapTheme = "dark";

function setMapTheme(theme) {
  activeMapTheme = theme;
  ["dark", "clean", "osm"].forEach((t) => {
    const b = document.getElementById("map-theme-" + t);
    if (!b) return;
    b.className =
      t === theme
        ? "px-2.5 py-1 rounded-md bg-neutral-950 text-white transition"
        : "px-2.5 py-1 rounded-md text-neutral-600 hover:text-neutral-950 transition";
  });

  const mapEl = document.getElementById("partner-map");
  if (!mapEl) return;
  mapEl.classList.remove("osm-theme-dark", "osm-theme-clean");
  if (theme === "dark") {
    mapEl.classList.add("osm-theme-dark");
    mapEl.style.background = "#0d0d0d";
  } else if (theme === "clean") {
    mapEl.classList.add("osm-theme-clean");
    mapEl.style.background = "#f5f5f5";
  } else {
    mapEl.style.background = "#e5e5e5";
  }
}

function ensurePartnerMap() {
  if (typeof L === "undefined") return;
  if (!state.map) {
    state.map = L.map("partner-map", { worldCopyJump: true }).setView([22.0, 25.0], 2);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18,
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(state.map);
    setMapTheme(activeMapTheme);
    state.mapLayerGroup = typeof L.markerClusterGroup === "function"
      ? L.markerClusterGroup({ chunkedLoading: true, maxClusterRadius: 48, showCoverageOnHover: false }).addTo(state.map)
      : L.layerGroup().addTo(state.map);
  }
  setTimeout(() => state.map.invalidateSize(), 150);
}

function zoomLocator(target) {
  if (!state.map) return;
  if (target === "india") state.map.setView([22.5937, 78.9629], 5, { animate: true });
  else state.map.setView([22.0, 20.0], 2, { animate: true });
}

function renderPartnerScopeTabs(counts) {
  const container = document.getElementById("partner-scope-tabs");
  if (!container || !counts) return;
  const defs = [
    ["all", "All Worldwide"],
    ["lending-partner", "NSFDC Lending Partners"],
    ["ai-credits", "AI & GPU Credits"],
    ["cloud-credits", "Cloud Credits"],
    ["grants-funding", "Grants & Funding"],
    ["government-schemes", "Govt Schemes"],
    ["business-loans", "Business Loans"],
    ["startup-credits", "Startup Credits"],
    ["software-discounts", "SaaS Discounts"],
    ["accelerators-incubators", "Accelerators"],
  ];
  container.innerHTML = defs
    .map(
      ([key, lbl]) => `
      <button onclick="setPartnerScope('${key}')" class="cat-tab ${state.partnerFilters.scope === key ? "active" : ""}">
        <span>${esc(lbl)}</span>
        <span class="opacity-70 text-[11px]">(${(counts[key] || 0).toLocaleString()})</span>
      </button>
    `
    )
    .join("");
}

function setPartnerScope(scope) {
  state.partnerFilters.scope = scope;
  state.partnerFilters.page = 1;
  loadPartners();
}

function goPartnerPage(p) {
  state.partnerFilters.page = Math.max(1, p);
  loadPartners();
}

async function loadPartners() {
  ensurePartnerMap();
  const pf = state.partnerFilters;
  const params = new URLSearchParams({
    q: pf.q,
    scope: pf.scope,
    region: pf.region,
    page: String(pf.page),
    per_page: "12",
  });

  try {
    const data = await apiFetch("/api/global-partners?" + params.toString());
    renderPartnerScopeTabs(data.counts);

    const regSel = document.getElementById("partner-region");
    if (regSel && regSel.options.length <= 1 && data.regions) {
      data.regions.forEach((r) => {
        const opt = document.createElement("option");
        opt.value = r;
        opt.textContent = r;
        regSel.appendChild(opt);
      });
    }

    document.getElementById("partner-total-label").textContent = `${data.total.toLocaleString()} worldwide partners & opportunities mapped`;

    const listEl = document.getElementById("partner-list");
    if (!data.items.length) {
      listEl.innerHTML = `<div class="card-base p-8 text-center text-sm text-slate-500">No partners or opportunities matched your filter.</div>`;
    } else {
      listEl.innerHTML = data.items
        .map((it) => {
          const st = MAP_STYLE_BY_CAT[it.category_slug] || MAP_STYLE_BY_CAT["startup-credits"];
          const valLine = it.value_inr
            ? formatCompactINR(it.value_inr)
            : it.value_usd
              ? formatCompactINR(it.value_usd * USD_TO_INR)
              : toINRText(it.value_text);
          return `
            <div class="card-base p-4 space-y-2">
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0">
                  <span class="badge text-white mb-1" style="background:${st.color};">${esc(it.badge)}</span>
                  <h3 class="font-semibold text-sm text-slate-900 leading-snug">${esc(toINRText(it.name))}</h3>
                  <div class="text-[11px] text-slate-500">${esc(it.provider)}</div>
                </div>
                <span class="badge badge-slate shrink-0">${esc(it.region)}</span>
              </div>
              ${valLine ? `<div class="text-xs font-semibold text-slate-800">${esc(valLine)}</div>` : ""}
              <p class="text-xs text-slate-600 line-clamp-2">${esc(it.address)}</p>
              <div class="pt-2 border-t border-slate-100 flex items-center justify-between gap-2 text-xs">
                <div class="flex items-center gap-3">
                  ${
                    it.kind === "opportunity"
                      ? `<button onclick="openOppModal('${esc(it.slug)}')" class="text-slate-700 hover:text-slate-900 font-medium underline">Details</button>`
                      : ""
                  }
                  <a href="${safeUrl(it.apply_url)}" target="_blank" rel="noopener" class="text-blue-600 hover:underline font-medium">Portal &nearr;</a>
                </div>
                ${
                  it.coord_verified
                    ? `<button onclick="focusPartnerOnMap(${it.latitude}, ${it.longitude}, '${esc(it.name)}')" class="text-slate-700 hover:text-slate-900 font-medium underline">Show on Map</button>`
                    : `<span class="text-[11px] text-slate-400">Pan-India network</span>`
                }
              </div>
            </div>
          `;
        })
        .join("");
    }

    const pagEl = document.getElementById("partner-pagination");
    if (pagEl) {
      pagEl.innerHTML = `
        <span>Page ${data.page} of ${data.total_pages} (${data.total.toLocaleString()} total)</span>
        <div class="flex gap-2">
          <button ${data.page <= 1 ? "disabled" : ""} onclick="goPartnerPage(${data.page - 1})" class="px-2.5 py-1 rounded border border-slate-200 disabled:opacity-40 hover:bg-slate-50">Prev</button>
          <button ${data.page >= data.total_pages ? "disabled" : ""} onclick="goPartnerPage(${data.page + 1})" class="px-2.5 py-1 rounded border border-slate-200 disabled:opacity-40 hover:bg-slate-50">Next</button>
        </div>
      `;
    }

    if (state.mapLayerGroup) {
      state.mapLayerGroup.clearLayers();
      const markers = (data.map_points || []).map(createIconicMarker);
      if (typeof state.mapLayerGroup.addLayers === "function") {
        state.mapLayerGroup.addLayers(markers);
      } else {
        markers.forEach((m) => m.addTo(state.mapLayerGroup));
      }
      if (pf.scope === "lending-partner" || pf.region === "India") {
        zoomLocator("india");
      }
    }
  } catch (err) {
    console.error("Partners error:", err);
  }
}

function focusPartnerOnMap(lat, lon, name) {
  if (!state.map) return;
  state.map.setView([lat, lon], 7, { animate: true });
}

// ---------------- AI Opportunity Assistant ----------------
function askSample(q) {
  document.getElementById("assistant-input").value = q;
  submitAssistantQuery(q);
}

async function submitAssistantQuery(question) {
  const q = (question || "").trim();
  if (!q) return;
  const container = document.getElementById("assistant-messages");

  const userMsg = document.createElement("div");
  userMsg.className = "ml-auto max-w-2xl p-3.5 rounded-xl bg-slate-900 text-white text-sm";
  userMsg.textContent = q;
  container.appendChild(userMsg);

  const loadingMsg = document.createElement("div");
  loadingMsg.className = "p-4 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-500";
  loadingMsg.textContent = "Querying verified Searchfyi records...";
  container.appendChild(loadingMsg);
  container.scrollTop = container.scrollHeight;

  try {
    const res = await apiFetch("/api/assistant", {
      method: "POST",
      body: JSON.stringify({ question: q }),
    });
    const modeLabel =
      res.mode === "grounded_openrouter"
        ? "AI Assistant (OpenRouter + Verified DB)"
        : res.mode === "grounded_llm"
          ? "AI Assistant (Gemini + Verified DB)"
          : "Grounded SQLite Retrieval";
    const cardsHtml = (res.opportunities || [])
      .map(
        (o) => `
        <div class="p-3 rounded-lg bg-white border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div class="min-w-0">
            <div class="font-semibold text-xs text-slate-900">${esc(toINRText(o.name))} <span class="font-normal text-slate-500">· ${esc(o.provider)}</span></div>
            <div class="text-[11px] text-slate-600 mt-0.5">${esc(toINRText(o.value_text || o.eligibility_summary))}</div>
          </div>
          <div class="flex items-center gap-2 shrink-0">
            <button onclick="openOppModal('${esc(o.slug)}')" class="px-2.5 py-1 rounded border border-slate-200 text-[11px] font-medium text-slate-700 hover:bg-slate-50">Details</button>
            <a href="${safeUrl(o.apply_url)}" target="_blank" rel="noopener" class="px-2.5 py-1 rounded bg-slate-900 text-white text-[11px] font-medium hover:bg-slate-800">Apply &nearr;</a>
          </div>
        </div>`
      )
      .join("");

    loadingMsg.className = "p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-3";
    loadingMsg.innerHTML = `
      <div class="flex items-center justify-between">
        <span class="badge badge-blue">${esc(modeLabel)}</span>
        <span class="text-[11px] text-slate-400">${(res.opportunities || []).length} verified matches</span>
      </div>
      <div class="text-sm text-slate-800 whitespace-pre-line leading-relaxed">${esc(toINRText(res.answer))}</div>
      ${cardsHtml ? `<div class="space-y-2 pt-2">${cardsHtml}</div>` : ""}
    `;
    container.scrollTop = container.scrollHeight;
  } catch (err) {
    loadingMsg.textContent = "Error: " + err.message;
  }
}

// ---------------- Data Sources & Sync ----------------
async function loadSources() {
  try {
    const data = await apiFetch("/api/sources");
    document.getElementById("sources-cards").innerHTML = (data.sources || [])
      .map(
        (s) => `
        <div class="card-base p-5 space-y-2">
          <div class="flex items-center justify-between">
            <span class="badge badge-slate">${esc(s.source_type.replace("_", " "))}</span>
            <span class="badge badge-emerald">${s.record_count} records</span>
          </div>
          <h3 class="font-semibold text-sm text-slate-900">${esc(s.name)}</h3>
          <div class="text-xs text-slate-500">License / Terms: <strong>${esc(s.license)}</strong></div>
          <div class="text-[11px] text-slate-400">Last synced: ${esc(s.last_synced_at || "Never")}</div>
          <a href="${safeUrl(s.attribution_url)}" target="_blank" rel="noopener" class="inline-block text-xs text-blue-600 hover:underline pt-1">${esc(s.attribution_text)} &nearr;</a>
        </div>
      `
      )
      .join("");

    document.getElementById("sync-logs-body").innerHTML = (data.logs || [])
      .map(
        (l) => `
        <tr>
          <td class="px-4 py-2.5 font-medium text-slate-800">${esc(l.source_name || l.source_id)}</td>
          <td class="px-4 py-2.5"><span class="badge ${l.status === "success" ? "badge-emerald" : "badge-rose"}">${esc(l.status)}</span></td>
          <td class="px-4 py-2.5">${l.records_fetched}</td>
          <td class="px-4 py-2.5">${l.records_imported}</td>
          <td class="px-4 py-2.5 text-slate-500">${esc(l.message)}</td>
          <td class="px-4 py-2.5 text-slate-400">${esc(l.finished_at)}</td>
        </tr>
      `
      )
      .join("");
  } catch (err) {
    console.error("Sources load error:", err);
  }
}

async function triggerLiveSync() {
  const btn = document.getElementById("sync-now-btn");
  const banner = document.getElementById("sync-banner");
  btn.disabled = true;
  btn.innerHTML = `<span>Syncing live APIs...</span>`;
  banner.className = "p-3.5 rounded-lg border border-blue-200 bg-blue-50 text-blue-800 text-xs";
  banner.textContent = "Fetching CreditBase, FoundersPrime, StartupPerks, Startup Credits, and re-indexing SQLite...";

  try {
    const res = await apiFetch("/api/sync", { method: "POST", body: JSON.stringify({ refresh: true }) });
    const s = res.summary;
    banner.className = "p-3.5 rounded-lg border border-emerald-200 bg-emerald-50 text-emerald-800 text-xs";
    banner.textContent = `Sync completed! ${s.total_opportunities} deduplicated opportunities (${s.deduped} duplicates merged) and ${s.total_partners} lending partners.`;
    loadSources();
    loadOverview();
  } catch (err) {
    banner.className = "p-3.5 rounded-lg border border-rose-200 bg-rose-50 text-rose-800 text-xs";
    banner.textContent = "Sync failed: " + err.message;
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<i data-lucide="refresh-cw" class="w-4 h-4"></i><span>Sync Live APIs</span>`;
    lucide.createIcons();
  }
}

// ---------------- Account Auth (Login / Signup) ----------------
function updateAuthUI() {
  const landingBox = document.getElementById("landing-auth-actions");
  const portalBox = document.getElementById("portal-auth-box");
  const u = state.user;

  if (landingBox) {
    if (u) {
      landingBox.innerHTML = `
        <button onclick="navigateTo('dashboard')" class="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50 transition">
          ${esc(u.name || u.email)} · Dashboard
        </button>
        <button onclick="logoutUser()" class="px-3 py-1.5 rounded-lg text-xs font-medium text-slate-500 hover:text-slate-800 transition">
          Log out
        </button>
      `;
    } else {
      landingBox.innerHTML = `
        <button onclick="openAuthModal('login')" class="px-3.5 py-1.5 rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50 transition">
          Log in
        </button>
        <button onclick="openAuthModal('signup')" class="px-3.5 py-1.5 rounded-lg bg-slate-900 text-white text-xs font-medium hover:bg-slate-800 transition">
          Sign up
        </button>
      `;
    }
  }

  if (portalBox) {
    if (u) {
      portalBox.innerHTML = `
        <span class="text-xs font-medium text-slate-700 max-w-[130px] truncate">${esc(u.name || u.email)}</span>
        <button onclick="logoutUser()" class="px-2.5 py-1 rounded-md border border-slate-200 text-xs text-slate-600 hover:bg-slate-50">Log out</button>
      `;
    } else {
      portalBox.innerHTML = `
        <button onclick="openAuthModal('login')" class="px-3 py-1.5 rounded-lg border border-slate-200 text-slate-700 font-medium hover:bg-slate-50">Log in</button>
        <button onclick="openAuthModal('signup')" class="px-3 py-1.5 rounded-lg bg-slate-900 text-white font-medium hover:bg-slate-800">Sign up</button>
      `;
    }
  }
}

function handleEligibilityClick() {
  if (!state.user) {
    state.pendingAuthRedirect = "profile";
    openAuthModal("login", "Please log in or sign up before checking your eligibility.");
    return;
  }
  navigateTo("profile");
}

function openAuthModal(tab = "login", subtitle = "") {
  const modal = document.getElementById("auth-modal");
  if (!modal) return;
  const errEl = document.getElementById("auth-error");
  if (errEl) {
    errEl.classList.add("hidden");
    errEl.textContent = "";
  }
  const subEl = document.getElementById("auth-subtitle");
  if (subEl) {
    subEl.textContent = subtitle || "Sign in or create an account to save & check eligibility.";
  }
  switchAuthTab(tab);
  modal.classList.remove("hidden");
  lucide.createIcons();
}

function closeAuthModal() {
  document.getElementById("auth-modal")?.classList.add("hidden");
  state.pendingAuthRedirect = null;
}

function switchAuthTab(tab) {
  const loginForm = document.getElementById("login-form");
  const signupForm = document.getElementById("signup-form");
  const tabLogin = document.getElementById("auth-tab-login");
  const tabSignup = document.getElementById("auth-tab-signup");
  const errEl = document.getElementById("auth-error");
  if (errEl) errEl.classList.add("hidden");

  if (tab === "signup") {
    loginForm.classList.add("hidden");
    signupForm.classList.remove("hidden");
    tabSignup.className = "py-2 rounded-md bg-white text-slate-900 shadow-sm transition";
    tabLogin.className = "py-2 rounded-md text-slate-600 hover:text-slate-900 transition";
  } else {
    signupForm.classList.add("hidden");
    loginForm.classList.remove("hidden");
    tabLogin.className = "py-2 rounded-md bg-white text-slate-900 shadow-sm transition";
    tabSignup.className = "py-2 rounded-md text-slate-600 hover:text-slate-900 transition";
  }
}

function togglePasswordVis(inputId, btn) {
  const input = document.getElementById(inputId);
  if (!input) return;
  const isPass = input.type === "password";
  input.type = isPass ? "text" : "password";
  btn.innerHTML = `<i data-lucide="${isPass ? "eye-off" : "eye"}" class="w-4 h-4"></i>`;
  lucide.createIcons();
}

async function onAuthSuccess(user) {
  state.user = user;
  localStorage.setItem(LS_KEYS.USER, JSON.stringify(user));
  localStorage.setItem(LS_KEYS.SESSION, user.session_key);
  // Clear stale cached profile from previous session before loading this account's profile
  localStorage.removeItem(LS_KEYS.PROFILE);
  state.profile = null;
  updateSidebarProfileStatus(null);
  updateAuthUI();
  await hydrateFromLocalStorage();

  const nextView = state.pendingAuthRedirect;
  closeAuthModal();
  if (nextView) {
    navigateTo(nextView);
  } else if (state.activeView === "home") {
    loadLandingHome();
  } else if (state.activeView === "dashboard") {
    loadDashboard();
  } else if (state.activeView === "directory") {
    loadDirectory();
  }
}

async function submitLogin(e) {
  e.preventDefault();
  const errEl = document.getElementById("auth-error");
  errEl.classList.add("hidden");
  const email = document.getElementById("login-email").value.trim();
  const password = document.getElementById("login-password").value;
  try {
    const res = await apiFetch("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    await onAuthSuccess(res.user);
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  }
}

async function submitSignup(e) {
  e.preventDefault();
  const errEl = document.getElementById("auth-error");
  errEl.classList.add("hidden");
  const name = document.getElementById("signup-name").value.trim();
  const email = document.getElementById("signup-email").value.trim();
  const password = document.getElementById("signup-password").value;
  try {
    const res = await apiFetch("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify({ name, email, password }),
    });
    await onAuthSuccess(res.user);
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  }
}

async function logoutUser() {
  try {
    await apiFetch("/api/auth/logout", { method: "POST" });
  } catch {}
  state.user = null;
  state.profile = null;
  localStorage.removeItem(LS_KEYS.USER);
  localStorage.removeItem(LS_KEYS.PROFILE);
  localStorage.removeItem(LS_KEYS.SAVED_SLUGS);
  localStorage.setItem(LS_KEYS.SESSION, "founder-" + Math.random().toString(36).slice(2, 10) + "-" + Date.now().toString(36));
  updateSidebarProfileStatus(null);
  updateAuthUI();
  navigateTo("home");
}

// ---------------- Boot & Event Listeners ----------------
async function hydrateFromLocalStorage() {
  try {
    const me = await apiFetch("/api/auth/me");
    if (me && me.user) {
      state.user = me.user;
      localStorage.setItem(LS_KEYS.USER, JSON.stringify(me.user));
    } else {
      state.user = null;
      localStorage.removeItem(LS_KEYS.USER);
    }
    updateAuthUI();

    const cachedProfile = JSON.parse(localStorage.getItem(LS_KEYS.PROFILE) || "null");
    const serverProf = await apiFetch("/api/profile");
    if (serverProf.profile) {
      state.profile = serverProf.profile;
      localStorage.setItem(LS_KEYS.PROFILE, JSON.stringify(serverProf.profile));
      updateSidebarProfileStatus(serverProf.profile);
    } else if (cachedProfile) {
      // Push localStorage draft into SQLite for this session
      const saved = await apiFetch("/api/profile", { method: "POST", body: JSON.stringify(cachedProfile) });
      state.profile = saved.profile;
      updateSidebarProfileStatus(saved.profile);
    }

    const savedSlugs = JSON.parse(localStorage.getItem(LS_KEYS.SAVED_SLUGS) || "[]");
    if (Array.isArray(savedSlugs) && savedSlugs.length) {
      await apiFetch("/api/saved", { method: "POST", body: JSON.stringify({ slugs: savedSlugs }) });
    }

    const ov = await apiFetch("/api/overview");
    const st = ov.stats || {};
    const pill = document.getElementById("topbar-count-pill");
    if (pill) pill.textContent = `${(st.total_opportunities || 0).toLocaleString()} verified opportunities`;
    const savedBadge = document.getElementById("topbar-saved-count");
    if (savedBadge) savedBadge.textContent = st.saved_count || 0;
  } catch {}
}

document.addEventListener("DOMContentLoaded", async () => {
  lucide.createIcons();
  await hydrateFromLocalStorage();

  // Auth forms
  document.getElementById("login-form")?.addEventListener("submit", submitLogin);
  document.getElementById("signup-form")?.addEventListener("submit", submitSignup);

  // Sidebar navigation
  document.querySelectorAll("[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-nav");
      if (target === "profile" && !state.user) {
        handleEligibilityClick();
      } else {
        navigateTo(target);
      }
    });
  });

  // Mobile sidebar toggles
  document.getElementById("mobile-menu-btn")?.addEventListener("click", () => {
    document.getElementById("sidebar").classList.remove("-translate-x-full");
    document.getElementById("sidebar-backdrop").classList.remove("hidden");
  });
  document.getElementById("close-sidebar-btn")?.addEventListener("click", closeMobileSidebar);
  document.getElementById("sidebar-backdrop")?.addEventListener("click", closeMobileSidebar);

  // Global & Homepage Search
  document.getElementById("global-search-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runGlobalSearch();
    }
  });
  let landTimer = null;
  const landInput = document.getElementById("landing-search-input");
  landInput?.addEventListener("input", (e) => {
    clearTimeout(landTimer);
    landTimer = setTimeout(() => {
      state.landingFilters.q = e.target.value.trim();
      state.landingFilters.page = 1;
      loadLandingTable();
    }, 200);
  });
  landInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      state.landingFilters.q = landInput.value.trim();
      saveRecentSearch(state.landingFilters.q);
      openSearchInPortal();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && state.activeView === "home" && document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "TEXTAREA") {
      e.preventDefault();
      landInput?.focus();
    }
  });

  // Directory live filters
  let dirTimer = null;
  document.getElementById("dir-search")?.addEventListener("input", (e) => {
    clearTimeout(dirTimer);
    dirTimer = setTimeout(() => {
      state.dirFilters.q = e.target.value.trim();
      state.dirFilters.page = 1;
      loadDirectory();
    }, 240);
  });
  ["dir-source", "dir-match-filter", "dir-sort"].forEach((id) => {
    document.getElementById(id)?.addEventListener("change", (e) => {
      const key = id === "dir-source" ? "source" : id === "dir-match-filter" ? "match_filter" : "sort";
      state.dirFilters[key] = e.target.value;
      state.dirFilters.page = 1;
      loadDirectory();
    });
  });
  [
    ["chk-india", "india_only"],
    ["chk-govt", "govt_only"],
    ["chk-marginalized", "marginalized_only"],
    ["chk-unregistered", "unregistered_only"],
    ["chk-nopartner", "no_partner_only"],
  ].forEach(([id, key]) => {
    document.getElementById(id)?.addEventListener("change", (e) => {
      state.dirFilters[key] = e.target.checked;
      state.dirFilters.page = 1;
      loadDirectory();
    });
  });

  // Profile form
  document.getElementById("profile-form")?.addEventListener("submit", submitProfileForm);

  // Calculator preset & input bindings
  document.getElementById("calc-preset-select")?.addEventListener("change", (e) => {
    applyCalcPreset(e.target.value);
  });

  // Partner filters
  let pTimer = null;
  document.getElementById("partner-search")?.addEventListener("input", (e) => {
    clearTimeout(pTimer);
    pTimer = setTimeout(() => {
      state.partnerFilters.q = e.target.value.trim();
      state.partnerFilters.page = 1;
      loadPartners();
    }, 240);
  });
  document.getElementById("partner-region")?.addEventListener("change", (e) => {
    state.partnerFilters.region = e.target.value;
    state.partnerFilters.page = 1;
    loadPartners();
  });

  // Assistant form
  document.getElementById("assistant-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const input = document.getElementById("assistant-input");
    const q = input.value;
    input.value = "";
    submitAssistantQuery(q);
  });

  // Close modals on backdrop click or Escape
  document.getElementById("opp-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "opp-modal") closeOppModal();
  });
  document.getElementById("auth-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "auth-modal") closeAuthModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeOppModal();
      closeAuthModal();
    }
  });

  // Initial route from hash
  const initialHash = (window.location.hash || "#home").replace("#", "");
  navigateTo(initialHash, false);
});
