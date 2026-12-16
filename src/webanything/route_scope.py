"""Site-agnostic route scope classification: Core Product Surface vs Boundary Surface.

Separates core interactive application surfaces (workspaces, editors, feeds, search,
repositories, files, booking funnels, local account settings) from peripheral SaaS /
consumer boundaries so 0-LLM crawlers, Fork-Join wave planners, and P0/P1 Verifier gates
do not burn build budgets or fail whole sites on peripheral marketing, legal, or external
OAuth pages.

Boundary categories:
  - ``non_c_end``: B2B/investor/MCN/analytics/advertising portals (excluded from consumer shards)
  - ``marketing_sales``: Pricing, enterprise sales, webinars, consultants, careers, press, blog
  - ``legal_help``: Legal/terms/privacy/cookies/GDPR/compliance/help-center/FAQ/sitemap docs
  - ``external_auth``: Third-party OAuth/SSO/SAML/OIDC provider handoffs (Google/ORCID/IEEE/Apple/etc.)
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

DEFAULT_NON_C_END_PREFIXES: tuple[str, ...] = (
    "/ir",
    "/huahuo",
    "/mcn",
    "/e",
    "/bdata",
    "/basc",
    "/cc",
    "/trends",
    "/cool",
    "/b",
    "/protocal",
    "/event",
)

DEFAULT_NON_C_END_HOSTS: tuple[str, ...] = (
    "ir.",
    "huahuo.",
    "mcn.",
    "e.",
    "bdata.",
    "cc.",
    "trends.",
    "cool.",
    "cm.",
)

SAAS_MARKETING_HOSTS: tuple[str, ...] = (
    "sales.",
    "enterprise.",
    "business.",
    "partners.",
    "partner.",
    "careers.",
    "jobs.",
    "press.",
    "newsroom.",
    "blog.",
    "events.",
    "about.",
    "trust.",
    "status.",
    "security.",
)

SAAS_LEGAL_HELP_HOSTS: tuple[str, ...] = (
    "help.",
    "support.",
    "legal.",
    "privacy.",
    "terms.",
    "policies.",
)

SAAS_MARKETING_PREFIXES: tuple[str, ...] = (
    "/pricing",
    "/plans",
    "/enterprise",
    "/business",
    "/solutions",
    "/contact",
    "/contact-sales",
    "/sales",
    "/demo",
    "/request-demo",
    "/webinar",
    "/webinars",
    "/customers",
    "/case-studies",
    "/partners",
    "/consultants",
    "/about",
    "/company",
    "/careers",
    "/jobs",
    "/press",
    "/newsroom",
    "/blog",
    "/events",
    "/download",
    "/downloads",
    "/desktop-download",
    "/mobile-app",
    "/brand",
    "/affiliates",
    "/edu",
    "/education",
    "/nonprofits",
    "/startups",
    "/trust",
    "/status",
    "/security",
    "/for-teams",
    "/for-enterprise",
    "/why-",
)

SAAS_LEGAL_HELP_PREFIXES: tuple[str, ...] = (
    "/legal",
    "/terms",
    "/tos",
    "/terms-of-service",
    "/privacy",
    "/privacy-policy",
    "/cookies",
    "/cookie-policy",
    "/gdpr",
    "/compliance",
    "/accessibility",
    "/dmca",
    "/policies",
    "/policy",
    "/help",
    "/support",
    "/faq",
    "/docs/getting-started",
    "/docs/writing-and-editing",
    "/docs/policies",
    "/docs/tutorials",
    "/docs/faq",
    "/kb",
    "/knowledge-base",
    "/sitemap",
    "/abuse",
    "/copyright",
    "/site-terms",
)

EXTERNAL_AUTH_PREFIXES: tuple[str, ...] = (
    "/oauth",
    "/oauth2",
    "/sso",
    "/saml",
    "/oidc",
    "/login/oauth",
    "/signin/sso",
    "/users/auth",
    "/accounts/oauth",
    "/auth/google",
    "/auth/github",
    "/auth/apple",
    "/auth/microsoft",
    "/auth/orcid",
    "/auth/ieee",
    "/auth/facebook",
    "/auth/twitter",
    "/auth/wechat",
    "/auth/sso",
    "/auth/saml",
)

_LOCALE_SEGMENT_RE = re.compile(r"^[a-z]{2}(?:-[a-z]{2,4})?$", re.IGNORECASE)
_MARKETING_AUDIENCE_RE = re.compile(
    r"^/for/(?:teams?|enterprises?|business(?:es)?|universit(?:y|ies)|publishers?|education|students?|startups?|individuals?|government|organizations?|nonprofits?)(?:/|$)",
    re.IGNORECASE,
)
_LEGAL_HELP_FILE_RE = re.compile(
    r"(?:^|/)(?:intl/[^/]+/)?(?:faq|help|support|privacy|terms|legal)(?:\.html?)?(?:/|$)",
    re.IGNORECASE,
)
_EXTERNAL_AUTH_RE = re.compile(
    r"(?:^|/)(?:oauth2?|sso|saml|oidc)(?:/|$)|"
    r"(?:^|/)(?:auth|login|signin|signup|connect)/(?:google|github|gitlab|apple|microsoft|orcid|ieee|facebook|twitter|linkedin|wechat|qq|sso|saml|oidc)(?:/|$)",
    re.IGNORECASE,
)


def _normalize_path(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return "/"
    if "://" in text:
        text = urlparse(text).path or "/"
    text = text.split("?", 1)[0].split("#", 1)[0].strip()
    if not text.startswith("/"):
        text = "/" + text
    norm = text.rstrip("/") or "/"
    # Strip optional leading locale segment (e.g. /en/pricing -> /pricing, /zh-cn/legal -> /legal)
    parts = [p for p in norm.split("/") if p]
    if len(parts) >= 2 and _LOCALE_SEGMENT_RE.match(parts[0]):
        norm = "/" + "/".join(parts[1:])
    return norm.lower()


def _matches_prefix(path: str, prefixes: tuple[str, ...]) -> str | None:
    for pref in prefixes:
        if pref.endswith("-"):
            if path.startswith(pref):
                return pref
        elif path == pref or path.startswith(pref + "/"):
            return pref
    return None


def is_non_c_end_family(family: str, url: str = "") -> bool:
    """Return True if *family* or *url* belongs to a non-C-end B2B/investor/MCN/analytics portal."""
    pu = urlparse(url or "")
    host = (pu.netloc or "").lower()
    if any(host.startswith(h) for h in DEFAULT_NON_C_END_HOSTS):
        return True
    raw_fam = str(family or "").strip()
    if not raw_fam:
        return False
    norm = _normalize_path(raw_fam)
    return _matches_prefix(norm, DEFAULT_NON_C_END_PREFIXES) is not None


def classify_route_scope(route_or_family: str, url: str = "") -> dict[str, Any]:
    """Classify a route or family into Core Product Surface (`core`) vs Boundary (`boundary`).

    Returns:
      {
        "tier": "core" | "boundary",
        "category": "core_app" | "non_c_end" | "marketing_sales" | "legal_help" | "external_auth",
        "gate_priority": "P0" | "P1",
        "reason": str,
      }
    """
    pu = urlparse(url or (route_or_family if "://" in str(route_or_family) else ""))
    host = (pu.netloc or "").lower()
    norm = _normalize_path(route_or_family or pu.path)

    # Host-level boundary checks run BEFORE root path short-circuit (e.g. help.example.com/, ir.example.com/)
    if any(host.startswith(h) for h in DEFAULT_NON_C_END_HOSTS):
        return {
            "tier": "boundary",
            "category": "non_c_end",
            "gate_priority": "P1",
            "reason": f"non_c_end_host:{host}",
        }
    if any(host.startswith(h) for h in SAAS_LEGAL_HELP_HOSTS):
        return {
            "tier": "boundary",
            "category": "legal_help",
            "gate_priority": "P1",
            "reason": f"legal_help_host:{host}",
        }
    if any(host.startswith(h) for h in SAAS_MARKETING_HOSTS):
        return {
            "tier": "boundary",
            "category": "marketing_sales",
            "gate_priority": "P1",
            "reason": f"marketing_host:{host}",
        }

    if norm == "/":
        return {
            "tier": "core",
            "category": "core_app",
            "gate_priority": "P0",
            "reason": "entry_root",
        }

    # 1. External third-party OAuth / SSO / SAML handoffs
    if _matches_prefix(norm, EXTERNAL_AUTH_PREFIXES) or _EXTERNAL_AUTH_RE.search(norm):
        return {
            "tier": "boundary",
            "category": "external_auth",
            "gate_priority": "P1",
            "reason": f"external_auth_path:{norm}",
        }

    # 2. Consumer non-C-end B2B/investor/MCN portals
    if is_non_c_end_family(norm, url):
        return {
            "tier": "boundary",
            "category": "non_c_end",
            "gate_priority": "P1",
            "reason": f"non_c_end:{host or norm}",
        }

    # 3. Legal / policy / help-center documentation portals
    matched_legal = _matches_prefix(norm, SAAS_LEGAL_HELP_PREFIXES)
    if matched_legal:
        return {
            "tier": "boundary",
            "category": "legal_help",
            "gate_priority": "P1",
            "reason": f"legal_help_prefix:{matched_legal}",
        }
    if _LEGAL_HELP_FILE_RE.search(norm):
        return {
            "tier": "boundary",
            "category": "legal_help",
            "gate_priority": "P1",
            "reason": f"legal_help_pattern:{norm}",
        }

    # 4. SaaS marketing, pricing, enterprise sales, webinars, consultants, careers, blog
    matched_mkt = _matches_prefix(norm, SAAS_MARKETING_PREFIXES)
    if matched_mkt:
        return {
            "tier": "boundary",
            "category": "marketing_sales",
            "gate_priority": "P1",
            "reason": f"marketing_prefix:{matched_mkt}",
        }
    if _MARKETING_AUDIENCE_RE.search(norm):
        return {
            "tier": "boundary",
            "category": "marketing_sales",
            "gate_priority": "P1",
            "reason": f"marketing_audience:{norm}",
        }

    return {
        "tier": "core",
        "category": "core_app",
        "gate_priority": "P0",
        "reason": "core_product_surface",
    }


def is_boundary_route(route_or_family: str, url: str = "") -> bool:
    """Return True if the route/family belongs to a peripheral P1 boundary surface."""
    return classify_route_scope(route_or_family, url)["tier"] == "boundary"


def summarize_route_scopes(routes: list[str]) -> dict[str, Any]:
    """Summarize a list of routes/URLs into core vs boundary counts by category."""
    core: list[str] = []
    boundary: list[str] = []
    by_category: dict[str, int] = {}
    for raw in routes:
        s = str(raw or "").strip()
        if not s:
            continue
        info = classify_route_scope(s, s if "://" in s else "")
        cat = str(info["category"])
        by_category[cat] = by_category.get(cat, 0) + 1
        if info["tier"] == "core":
            core.append(s)
        else:
            boundary.append(s)
    return {
        "total": len(core) + len(boundary),
        "core_count": len(core),
        "boundary_count": len(boundary),
        "by_category": by_category,
    }
