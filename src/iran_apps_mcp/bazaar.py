"""Cafe Bazaar (cafebazaar.ir): the JSON behind its web app, `api.cafebazaar.ir/rest-v1/process/<Request>`."""

from datetime import datetime, timezone
from typing import Any

from . import http
from .util import ascii_digits, clip, parse_count, slim, text_of

SITE = "https://cafebazaar.ir"
PAGE = 24  # rows per page of legacy search and list replies

APP_CATEGORIES = [
    "books-reference", "education", "entertainment", "finance", "food-drink", "health-fitness", "kids-apps",
    "lifestyle", "maps-navigation", "medical", "music-audio", "personalization", "photography", "religious",
    "shopping", "social", "sports", "tools", "travel-local", "weather",
]  # fmt: skip
GAME_CATEGORIES = [
    "action", "arcade", "casual", "kids-games", "puzzle", "racing", "simulation", "sports-game", "strategy", "word-trivia",
]  # fmt: skip


def url(package: str) -> str:
    return f"{SITE}/app/{package}"


def card(info: dict[str, Any]) -> dict[str, Any]:
    """Build a compact card from Bazaar app info."""
    pay = info.get("paymentInfo") or {}
    return slim(
        {
            "package": info["packageName"],
            "name": info.get("name"),
            "category": info.get("category"),
            "rating": info.get("rate") or None,
            "installs": parse_count(
                f"{info.get('installCountVerbose', '')} {info.get('installCountVerboseLabel', '')}"
            ),
            "price": pay.get("priceString") if pay.get("price") else None,
            "url": url(info["packageName"]),
        }
    )


def _section_card(item: dict[str, Any], category: str | None) -> dict[str, Any] | None:
    app = item.get("app") or {}
    install = (app.get("action") or {}).get("install") or {}
    package = install.get("package_name")
    if not package or item.get("isAd"):
        return None

    tags = {}
    for tag in app.get("tags") or []:
        icon = tag.get("icon") or {}
        image = icon.get("lightIcon") or icon.get("darkIcon") or ""
        tags[image.rsplit("/", 1)[-1]] = (tag.get("text") or {}).get("text") or ""
    try:
        rating = float(ascii_digits(tags.get("star_neutral.png", "")))
    except ValueError:
        rating = 0
    return card(
        {
            "packageName": package,
            "name": (app.get("title") or {}).get("text") or install.get("name"),
            "category": category or (app.get("subtitle") or {}).get("text"),
            "rate": rating if 0 < rating <= 5 else None,
            "installCountVerbose": tags.get("install_neutral.png", ""),
            "paymentInfo": install.get("payment_info"),
        }
    )


def cards(reply: dict[str, Any], category: str | None = None) -> tuple[list[dict[str, Any]], bool]:
    """Read both page layouts, keeping legacy cards first when they overlap with sections."""
    body = reply.get("pageBody") or {}
    sections = body.get("sections") or []
    items = [r["simpleAppItem"] for r in body.get("rows") or [] if "simpleAppItem" in r]
    apps = [card(i["info"]) for i in items if not i.get("isAd")]
    legacy_packages = {app["package"] for app in apps}
    apps.extend(
        app
        for section in sections
        for item in section.get("items") or []
        if (app := _section_card(item, category)) is not None and app["package"] not in legacy_packages
    )
    return apps, bool(reply.get("hasMore") or any(s.get("next_items_cursor") for s in sections))


async def _page_cards(
    request: str, body: dict[str, Any], page: int, category: str | None = None
) -> tuple[list[dict[str, Any]], bool]:
    reply = await http.bazaar(request, {**body, "offset": 0})
    if page == 1:
        return cards(reply, category)
    sections = (reply.get("pageBody") or {}).get("sections") or []
    if not sections or (reply.get("hasMore") and not any(s.get("next_items_cursor") for s in sections)):
        return cards(await http.bazaar(request, {**body, "offset": (page - 1) * PAGE}), category)

    for _ in range(page - 1):
        sections = [
            {
                "identifier": section["identifier"],
                **await http.bazaar(
                    "getSectionItemsRequest",
                    {"identifier": section["identifier"], "cursor": section["next_items_cursor"]},
                ),
            }
            for section in sections
            if section.get("identifier") and section.get("next_items_cursor")
        ]
        if not sections:
            return [], False
    return cards({"pageBody": {"sections": sections}}, category)


async def search(query: str, page: int) -> tuple[list[dict[str, Any]], bool]:
    return await _page_cards(
        "searchBodyV2Request", {"query": query, "entities": "", "language": "fa", "scope": "app"}, page
    )


async def listing(path: str, page: int) -> tuple[list[dict[str, Any]], bool]:
    """A vitrin list such as `list~app~automatic~APP_BEST~tools`."""
    prefix, _, slug = path.rpartition("~")
    category = slug if prefix.endswith(("~APP_BEST", "~APP_NEW")) else None
    return await _page_cards("getPageBodyRequest", {"path": path}, page, category)


def list_path(kind: str, category: str) -> str:
    """Path of the "best" or "new" list of a category."""
    return f"list~app~automatic~{'APP_BEST' if kind == 'best' else 'APP_NEW'}~{category}"


def _iso(epoch: str | None) -> str | None:
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%d") if epoch and epoch.isdigit() else None


async def detail(package: str) -> dict[str, Any]:
    a = await http.bazaar("appDetailsRequest", {"packageName": package, "referrer": ""})
    return parse_detail(a)


def parse_detail(a: dict[str, Any]) -> dict[str, Any]:
    pkg, stats, price = a.get("package") or {}, a.get("stats") or {}, a.get("price") or {}
    size = pkg.get("packageSize")
    return slim(
        {
            "store": "bazaar",
            "package": a["packageName"],
            "name": a.get("name"),
            "version": pkg.get("versionName"),
            "version_code": pkg.get("versionCode"),
            "rating": stats.get("rate") or None,
            "rating_count": stats.get("reviewCount"),
            "rating_histogram": [stats.get(f"rate{i}Count") for i in range(1, 6)] if stats.get("reviewCount") else None,
            "installs": parse_count(stats.get("installCountRange")),
            "size_mb": round(int(size) / 1e6, 1) if size and size.isdigit() else None,
            "updated": _iso(pkg.get("lastUpdatedTimeFromEpoch")),
            "category": a.get("categoryName"),
            "category_slug": a.get("categorySlug"),
            "is_game": a.get("isGame"),
            "developer": a.get("authorName"),
            "price": int(price.get("price") or 0) // 10,  # Bazaar sends Rial (20000 = "2000 Tomans")
            "price_text": price.get("priceString") if price.get("price") else None,
            "in_app_purchase": a.get("hasInAppPurchase") or None,
            "homepage": a.get("homepage"),
            "summary": a.get("shortDescription"),
            "description": clip(text_of(a.get("description") or ""), 1500),
            "changelog": clip(text_of(pkg.get("changeLog") or ""), 600),
            "permissions": len(pkg.get("permissions") or []),
            "icon": a.get("icon"),
            "url": url(a["packageName"]),
        }
    )


async def related(package: str) -> list[dict[str, Any]]:
    """Related-app groups of an app: [{title, apps}]."""
    a = await http.bazaar("appDetailsRequest", {"packageName": package, "referrer": ""})
    groups = []
    for row in (a.get("relatedPage") or {}).get("commonRows") or []:
        apps = [
            slim(
                {
                    "package": i["packageName"],
                    "name": i.get("name"),
                    "rating": i.get("rate") or None,
                    "developer": i.get("authorName"),
                    "url": url(i["packageName"]),
                }
            )
            for i in (row.get("appList") or {}).get("appList") or []
        ]
        if apps:
            groups.append({"title": row.get("title") or "", "apps": apps})
    return groups
