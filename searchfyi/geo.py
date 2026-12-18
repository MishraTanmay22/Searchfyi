"""Verified country/region hub coordinates for worldwide opportunity mapping."""

from __future__ import annotations

import math

# Verified country & region geographic centroids (latitude, longitude, display label)
REGION_COORDS: dict[str, tuple[float, float, str]] = {
    "IN": (22.9734, 78.6569, "India"),
    "INDIA": (22.9734, 78.6569, "India"),
    "US": (39.8283, -98.5795, "United States"),
    "UNITED STATES": (39.8283, -98.5795, "United States"),
    "GB": (54.7024, -3.2766, "United Kingdom"),
    "UK": (54.7024, -3.2766, "United Kingdom"),
    "UNITED KINGDOM": (54.7024, -3.2766, "United Kingdom"),
    "CA": (56.1304, -106.3468, "Canada"),
    "CANADA": (56.1304, -106.3468, "Canada"),
    "DE": (51.1657, 10.4515, "Germany"),
    "GERMANY": (51.1657, 10.4515, "Germany"),
    "FR": (46.2276, 2.2137, "France"),
    "FRANCE": (46.2276, 2.2137, "France"),
    "NL": (52.1326, 5.2913, "Netherlands"),
    "NETHERLANDS": (52.1326, 5.2913, "Netherlands"),
    "SG": (1.3521, 103.8198, "Singapore"),
    "SINGAPORE": (1.3521, 103.8198, "Singapore"),
    "AU": (-25.2744, 133.7751, "Australia"),
    "AUSTRALIA": (-25.2744, 133.7751, "Australia"),
    "JP": (36.2048, 138.2529, "Japan"),
    "JAPAN": (36.2048, 138.2529, "Japan"),
    "KR": (35.9078, 127.7669, "South Korea"),
    "SOUTH KOREA": (35.9078, 127.7669, "South Korea"),
    "EU": (50.1109, 8.6821, "European Union"),
    "EUROPE": (50.1109, 8.6821, "Europe"),
    "EUROPEAN UNION": (50.1109, 8.6821, "European Union"),
    "IE": (53.1424, -7.6921, "Ireland"),
    "IRELAND": (53.1424, -7.6921, "Ireland"),
    "CH": (46.8182, 8.2275, "Switzerland"),
    "SWITZERLAND": (46.8182, 8.2275, "Switzerland"),
    "SE": (60.1282, 18.6435, "Sweden"),
    "SWEDEN": (60.1282, 18.6435, "Sweden"),
    "FI": (61.9241, 25.7482, "Finland"),
    "FINLAND": (61.9241, 25.7482, "Finland"),
    "ES": (40.4637, -3.7492, "Spain"),
    "SPAIN": (40.4637, -3.7492, "Spain"),
    "IT": (41.8719, 12.5674, "Italy"),
    "ITALY": (41.8719, 12.5674, "Italy"),
    "AE": (25.2048, 55.2708, "United Arab Emirates"),
    "UNITED ARAB EMIRATES": (25.2048, 55.2708, "United Arab Emirates"),
    "UAE": (25.2048, 55.2708, "United Arab Emirates"),
    "NG": (9.0820, 8.6753, "Nigeria"),
    "NIGERIA": (9.0820, 8.6753, "Nigeria"),
    "KE": (-0.0236, 37.9062, "Kenya"),
    "KENYA": (-0.0236, 37.9062, "Kenya"),
    "ZA": (-30.5595, 22.9375, "South Africa"),
    "SOUTH AFRICA": (-30.5595, 22.9375, "South Africa"),
    "GH": (7.9465, -1.0232, "Ghana"),
    "GHANA": (7.9465, -1.0232, "Ghana"),
    "BR": (-14.2350, -51.9253, "Brazil"),
    "BRAZIL": (-14.2350, -51.9253, "Brazil"),
    "CL": (-33.4489, -70.6693, "Chile"),
    "CHILE": (-33.4489, -70.6693, "Chile"),
    "MY": (4.2105, 101.9758, "Malaysia"),
    "MALAYSIA": (4.2105, 101.9758, "Malaysia"),
    "NZ": (-40.9006, 174.8860, "New Zealand"),
    "NEW ZEALAND": (-40.9006, 174.8860, "New Zealand"),
    "IL": (31.0461, 34.8516, "Israel"),
    "ISRAEL": (31.0461, 34.8516, "Israel"),
    "APAC": (12.9716, 103.8198, "Asia-Pacific"),
    "ASIA": (20.5937, 78.9629, "Asia"),
}

# Major global hubs across continents for distributing "GLOBAL" worldwide programs cleanly on the map
GLOBAL_ECOSYSTEM_HUBS: list[tuple[float, float, str]] = [
    (12.9716, 77.5946, "Global (Bengaluru · India & Worldwide)"),
    (28.6139, 77.2090, "Global (New Delhi · India & Worldwide)"),
    (19.0760, 72.8777, "Global (Mumbai · India & Worldwide)"),
    (37.7749, -122.4194, "Global (San Francisco · Worldwide)"),
    (40.7128, -74.0060, "Global (New York · Worldwide)"),
    (51.5074, -0.1278, "Global (London · Worldwide)"),
    (52.5200, 13.4050, "Global (Berlin · Worldwide)"),
    (48.8566, 2.3522, "Global (Paris · Worldwide)"),
    (1.3521, 103.8198, "Global (Singapore · Worldwide)"),
    (35.6762, 139.6503, "Global (Tokyo · Worldwide)"),
    (-33.8688, 151.2093, "Global (Sydney · Worldwide)"),
    (43.6532, -79.3832, "Global (Toronto · Worldwide)"),
    (25.2048, 55.2708, "Global (Dubai · Worldwide)"),
    (-23.5505, -46.6333, "Global (São Paulo · Worldwide)"),
    (6.5244, 3.3792, "Global (Lagos · Worldwide)"),
]


def resolve_opportunity_coords(
    countries: list[str],
    regions_text: str,
    item_index: int,
) -> tuple[float, float, str]:
    """Return verified regional hub coordinates + subtle spiral offset so markers never overlap."""
    upper_codes = [c.strip().upper() for c in countries if c and c.strip()]
    base_lat, base_lon, label = None, None, "Global"

    # Prefer explicit single/primary non-GLOBAL country first so country-specific schemes stay on their country
    non_global = [c for c in upper_codes if c not in ("GLOBAL", "WORLDWIDE", "NOT SPECIFIED")]
    for c in non_global:
        if c in REGION_COORDS:
            base_lat, base_lon, label = REGION_COORDS[c]
            break

    if base_lat is None:
        # Check regions_text tokens
        r_up = (regions_text or "").upper()
        for k, v in REGION_COORDS.items():
            if len(k) > 2 and k in r_up:
                base_lat, base_lon, label = v
                break

    if base_lat is None:
        hub = GLOBAL_ECOSYSTEM_HUBS[item_index % len(GLOBAL_ECOSYSTEM_HUBS)]
        base_lat, base_lon, label = hub

    # Deterministic small spiral offset (~0.08 to 1.8 deg depending on ring) to separate markers cleanly
    angle = (item_index * 137.508) * (math.pi / 180.0)
    radius = 0.12 + ((item_index % 17) * 0.09)
    lat = round(max(-60.0, min(72.0, base_lat + radius * math.sin(angle))), 4)
    lon = round(max(-170.0, min(175.0, base_lon + radius * math.cos(angle))), 4)
    return lat, lon, label
