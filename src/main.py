import asyncio
import json
import os
import re
from datetime import datetime, timezone
from typing import Any

import httpx

try:
    from apify import Actor
    HAS_APIFY = True
except ImportError:
    HAS_APIFY = False

STOPWORDS = {
    "will", "the", "be", "in", "on", "at", "by", "of", "to", "a", "an", "for",
    "or", "and", "is", "are", "was", "before", "after", "above", "below",
    "than", "more", "less", "over", "under", "does", "do", "has", "have",
    "2025", "2026", "2027", "this", "that", "what", "who", "when", "which",
}


def tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter < 3:
        return 0.0
    return inter / len(a | b)


async def fetch_polymarket(client: httpx.AsyncClient, limit: int, query: str, min_vol: float) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    fetch_lim = min(max(limit * 3, 100), 500)
    url = f"https://gamma-api.polymarket.com/markets?closed=false&active=true&limit={fetch_lim}&order=volume24hr&ascending=false"
    resp = await client.get(url)
    resp.raise_for_status()
    items = resp.json()
    q_low = query.lower().strip()
    for m in items:
        question = (m.get("question") or "").strip()
        if not question:
            continue
        if q_low and q_low not in question.lower():
            continue
        vol = float(m.get("volumeNum") or m.get("volume") or 0.0)
        if vol < min_vol:
            continue
        yes_prob = None
        no_prob = None
        prices = m.get("outcomePrices")
        if isinstance(prices, str):
            try:
                prices = json.loads(prices)
            except Exception:
                prices = []
        if isinstance(prices, list) and len(prices) >= 2:
            try:
                yes_prob = round(float(prices[0]), 4)
                no_prob = round(float(prices[1]), 4)
            except Exception:
                pass
        slug = m.get("slug") or ""
        results.append({
            "recordType": "market",
            "platform": "polymarket",
            "marketId": str(m.get("id") or ""),
            "question": question,
            "yesProb": yes_prob,
            "noProb": no_prob,
            "volumeUsd": round(vol, 2),
            "volume24hUsd": round(float(m.get("volume24hr") or 0.0), 2),
            "liquidityUsd": round(float(m.get("liquidityNum") or m.get("liquidity") or 0.0), 2),
            "closeTime": m.get("endDate") or m.get("endDateIso"),
            "url": f"https://polymarket.com/event/{slug}" if slug else "https://polymarket.com",
            "scrapedAt": datetime.now(timezone.utc).isoformat(),
        })
        if len(results) >= limit:
            break
    return results


async def fetch_kalshi(client: httpx.AsyncClient, limit: int, query: str, min_vol: float) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    # Use /events?with_nested_markets=true to get clean single-event prediction markets (skipping sports parlays)
    url = "https://api.elections.kalshi.com/trade-api/v2/events?status=open&with_nested_markets=true&limit=100"
    resp = await client.get(url)
    resp.raise_for_status()
    events = resp.json().get("events") or []
    items = []
    for ev in events:
        ev_title = (ev.get("title") or "").strip()
        for m in (ev.get("markets") or []):
            if m.get("mve_collection_ticker"):
                continue
            m["_event_title"] = ev_title
            items.append(m)

    def _f(v: Any) -> float:
        try:
            return float(v) if v is not None else 0.0
        except Exception:
            return 0.0

    items.sort(key=lambda x: _f(x.get("volume_fp") or x.get("volume")), reverse=True)
    q_low = query.lower().strip()
    for m in items:
        sub = (m.get("yes_sub_title") or m.get("subtitle") or "").strip()
        base_title = (m.get("title") or m.get("_event_title") or "").strip()
        question = f"{base_title} ({sub})" if (sub and sub.lower() not in base_title.lower()) else base_title
        if not question:
            continue
        if q_low and q_low not in question.lower():
            continue
        vol = _f(m.get("volume_fp") or m.get("volume"))
        if vol < min_vol:
            continue
        # Kalshi v2 supports *_dollars (0.00-1.00) or legacy cents (0-100)
        yb_d = m.get("yes_bid_dollars")
        ya_d = m.get("yes_ask_dollars")
        lp_d = m.get("last_price_dollars")
        if yb_d is not None and ya_d is not None and (_f(yb_d) > 0 or _f(ya_d) > 0):
            yes_prob = round((_f(yb_d) + _f(ya_d)) / 2.0, 4)
        elif lp_d is not None and _f(lp_d) > 0:
            yes_prob = round(_f(lp_d), 4)
        elif m.get("yes_bid") is not None and m.get("yes_ask") is not None:
            yes_prob = round((_f(m.get("yes_bid")) + _f(m.get("yes_ask"))) / 200.0, 4)
        elif m.get("last_price") is not None:
            yes_prob = round(_f(m.get("last_price")) / 100.0, 4)
        else:
            yes_prob = None
        no_prob = round(1.0 - yes_prob, 4) if yes_prob is not None else None
        ticker = m.get("ticker") or ""
        event_ticker = m.get("event_ticker") or ticker
        results.append({
            "recordType": "market",
            "platform": "kalshi",
            "marketId": ticker,
            "question": question,
            "yesProb": yes_prob,
            "noProb": no_prob,
            "volumeUsd": round(vol, 2),
            "volume24hUsd": round(_f(m.get("volume_24h_fp") or m.get("volume_24h")), 2),
            "liquidityUsd": round(_f(m.get("open_interest_fp") or m.get("liquidity")), 2),
            "closeTime": m.get("close_time") or m.get("expected_expiration_time"),
            "url": f"https://kalshi.com/markets/{event_ticker.lower()}" if event_ticker else "https://kalshi.com",
            "scrapedAt": datetime.now(timezone.utc).isoformat(),
        })
        if len(results) >= limit:
            break
    return results


async def fetch_manifold(client: httpx.AsyncClient, limit: int, query: str, min_vol: float) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if query.strip():
        url = "https://api.manifold.markets/v0/search-markets"
        params = {"term": query.strip(), "filter": "open", "sort": "liquidity", "limit": min(limit * 2, 200)}
        resp = await client.get(url, params=params)
    else:
        url = "https://api.manifold.markets/v0/search-markets"
        params = {"filter": "open", "sort": "24-hour-vol", "limit": min(limit * 2, 200)}
        resp = await client.get(url, params=params)
    resp.raise_for_status()
    items = resp.json()
    for m in items:
        if m.get("outcomeType") != "BINARY":
            continue
        vol = float(m.get("volume") or 0.0)
        if vol < min_vol:
            continue
        prob = m.get("probability")
        yes_prob = round(float(prob), 4) if prob is not None else None
        no_prob = round(1.0 - yes_prob, 4) if yes_prob is not None else None
        close_ms = m.get("closeTime")
        close_iso = datetime.fromtimestamp(close_ms / 1000.0, tz=timezone.utc).isoformat() if close_ms else None
        results.append({
            "recordType": "market",
            "platform": "manifold",
            "marketId": str(m.get("id") or ""),
            "question": (m.get("question") or "").strip(),
            "yesProb": yes_prob,
            "noProb": no_prob,
            "volumeUsd": round(vol, 2),
            "volume24hUsd": round(float(m.get("volume24Hours") or 0.0), 2),
            "liquidityUsd": round(float(m.get("totalLiquidity") or 0.0), 2),
            "closeTime": close_iso,
            "url": m.get("url") or "https://manifold.markets",
            "scrapedAt": datetime.now(timezone.utc).isoformat(),
        })
        if len(results) >= limit:
            break
    return results


def find_arbitrage_pairs(markets: list[dict[str, Any]], min_spread_pct: float) -> list[dict[str, Any]]:
    tokenized = [(m, tokenize(m["question"])) for m in markets if m.get("yesProb") is not None]
    pairs: list[dict[str, Any]] = []
    n = len(tokenized)
    for i in range(n):
        m1, t1 = tokenized[i]
        for j in range(i + 1, n):
            m2, t2 = tokenized[j]
            if m1["platform"] == m2["platform"]:
                continue
            sim = jaccard(t1, t2)
            if sim >= 0.45:
                spread_pct = round(abs(m1["yesProb"] - m2["yesProb"]) * 100.0, 2)
                if spread_pct >= min_spread_pct:
                    pairs.append({
                        "recordType": "arbitrage_opportunity",
                        "similarityScore": round(sim, 3),
                        "spreadPct": spread_pct,
                        "buyYesOn": m1["platform"] if m1["yesProb"] < m2["yesProb"] else m2["platform"],
                        "buyNoOn": m2["platform"] if m1["yesProb"] < m2["yesProb"] else m1["platform"],
                        "legA": {
                            "platform": m1["platform"],
                            "question": m1["question"],
                            "yesProb": m1["yesProb"],
                            "volumeUsd": m1["volumeUsd"],
                            "url": m1["url"],
                        },
                        "legB": {
                            "platform": m2["platform"],
                            "question": m2["question"],
                            "yesProb": m2["yesProb"],
                            "volumeUsd": m2["volumeUsd"],
                            "url": m2["url"],
                        },
                        "scrapedAt": datetime.now(timezone.utc).isoformat(),
                    })
    pairs.sort(key=lambda x: x["spreadPct"], reverse=True)
    return pairs[:50]


async def run_scraper(inp: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    platforms = inp.get("platforms") or ["polymarket", "kalshi", "manifold"]
    query = inp.get("query") or ""
    limit = int(inp.get("maxMarketsPerPlatform") or 50)
    min_vol = float(inp.get("minVolumeUsd") or 1000)
    detect_arb = bool(inp.get("detectArbitrage", True))
    min_spread = float(inp.get("minSpreadPct") or 5.0)

    headers = {"User-Agent": "TableSnapPredictionMarketActor/1.0"}
    async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
        tasks = []
        if "polymarket" in platforms:
            tasks.append(fetch_polymarket(client, limit, query, min_vol))
        if "kalshi" in platforms:
            tasks.append(fetch_kalshi(client, limit, query, min_vol))
        if "manifold" in platforms:
            tasks.append(fetch_manifold(client, limit, query, min_vol))

        raw_lists = await asyncio.gather(*tasks, return_exceptions=True)

    all_markets: list[dict[str, Any]] = []
    for res in raw_lists:
        if isinstance(res, list):
            all_markets.extend(res)
        else:
            print(f"[WARN] platform fetch error: {res}")

    arbs = find_arbitrage_pairs(all_markets, min_spread) if detect_arb else []
    return all_markets, arbs


async def main() -> None:
    if os.environ.get("APIFY_IS_AT_HOME") or os.environ.get("APIFY_TOKEN") or os.environ.get("APIFY_DEFAULT_DATASET_ID"):
        from apify import Actor  # fail loudly in Apify cloud if SDK import breaks
        async with Actor:
            inp = await Actor.get_input() or {}
            markets, arbs = await run_scraper(inp)
            if markets:
                await Actor.push_data(markets)
            if arbs:
                await Actor.push_data(arbs)
            Actor.log.info(f"Pushed {len(markets)} markets and {len(arbs)} arbitrage opportunities.")
    else:
        inp = {"platforms": ["polymarket", "kalshi", "manifold"], "maxMarketsPerPlatform": 30, "minVolumeUsd": 1000, "detectArbitrage": True, "minSpreadPct": 3.0}
        markets, arbs = await run_scraper(inp)
        by_plat: dict[str, int] = {}
        for m in markets:
            by_plat[m["platform"]] = by_plat.get(m["platform"], 0) + 1
        print(f"LOCAL TEST OK | total_markets={len(markets)} | breakdown={by_plat} | arb_pairs={len(arbs)}")
        if markets:
            print("SAMPLE MARKET:", json.dumps(markets[0], ensure_ascii=False))
        if arbs:
            print("SAMPLE ARB:", json.dumps(arbs[0], ensure_ascii=False))
