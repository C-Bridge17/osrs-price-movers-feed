#!/usr/bin/env python3
"""Build a low-frequency, attributed OSRS top-movers feed for the Glance app."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from urllib.parse import quote, urlparse

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
FEED_PATH = ROOT / "data" / "movers.json"
API = "https://prices.runescape.wiki/api/v1/osrs"
IMAGE_BASE = "https://oldschool.runescape.wiki/images/"
USER_AGENT = (
    "OSRS Price Movers Feed "
    "(https://github.com/C-Bridge17/osrs-price-movers-feed)"
)

CANDIDATE_LIMIT = 100
MOVER_LIMIT = 20
HISTORY_HOURS = 24
BASELINE_TOLERANCE_HOURS = 26
REQUEST_INTERVAL_SECONDS = 1.05
MAX_ICON_BYTES = 2_000_000
MAX_ICON_DIMENSION = 1024
SPRITE_SIZE = 12


class PoliteClient:
    def __init__(self) -> None:
        self.last_request_by_host: dict[str, float] = {}
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def get(self, url: str, params: dict[str, str] | None = None) -> requests.Response:
        host = urlparse(url).netloc
        last_request = self.last_request_by_host.get(host)
        if last_request is not None:
            delay = REQUEST_INTERVAL_SECONDS - (time.monotonic() - last_request)
            if delay > 0:
                time.sleep(delay)

        for attempt in range(3):
            response = self.session.get(url, params=params, timeout=30)
            self.last_request_by_host[host] = time.monotonic()
            if response.status_code != 429 or attempt == 2:
                return response

            retry_after = response.headers.get("Retry-After", "2")
            try:
                delay = max(float(retry_after), REQUEST_INTERVAL_SECONDS)
            except ValueError:
                delay = 2.0
            time.sleep(delay)
            self.last_request_by_host[host] = time.monotonic()

        raise RuntimeError("OSRS Wiki API retry loop ended unexpectedly")

    def json(self, url: str, params: dict[str, str] | None = None) -> dict | list:
        response = self.get(url, params)
        response.raise_for_status()
        return response.json()


def number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def mid_price(row: dict) -> float | None:
    high = number(row.get("avgHighPrice"))
    low = number(row.get("avgLowPrice"))
    if high is not None and low is not None and high > 0 and low > 0:
        return (high + low) / 2
    if high is not None and high > 0:
        return high
    if low is not None and low > 0:
        return low
    return None


def candidate_items(mapping: list, snapshot: dict) -> list[dict]:
    names: dict[str, dict] = {}
    for item in mapping:
        if isinstance(item, dict) and "id" in item and isinstance(item.get("name"), str):
            names[str(item["id"])] = item

    candidates = []
    for item_id, row in snapshot.items():
        info = names.get(str(item_id))
        if info is None or not isinstance(row, dict):
            continue
        price = mid_price(row)
        high_volume = number(row.get("highPriceVolume")) or 0
        low_volume = number(row.get("lowPriceVolume")) or 0
        volume = max(0, high_volume) + max(0, low_volume)
        if price is None or price <= 0 or volume <= 0:
            continue
        icon = info.get("icon")
        if not isinstance(icon, str) or not icon:
            continue
        candidates.append({
            "id": str(item_id),
            "name": info["name"],
            "icon": icon,
            "turnover": price * volume,
        })
    candidates.sort(key=lambda item: item["turnover"], reverse=True)
    return candidates[:CANDIDATE_LIMIT]


def history_mover(client: PoliteClient, candidate: dict) -> dict | None:
    response = client.get(
        API + "/timeseries",
        params={"id": candidate["id"], "timestep": "1h"},
    )
    if response.status_code == 404:
        print(f"Skipping {candidate['name']}: no hourly history")
        return None
    response.raise_for_status()
    body = response.json()
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise ValueError(f"Unexpected hourly history for item {candidate['id']}")

    points = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        timestamp = number(row.get("timestamp"))
        price = mid_price(row)
        if timestamp is not None and price is not None and price > 0:
            points.append({"timestamp": timestamp, "price": price})
    points.sort(key=lambda point: point["timestamp"])
    if len(points) < 2:
        return None

    latest = points[-1]
    target = latest["timestamp"] - HISTORY_HOURS * 60 * 60
    baseline_index = -1
    for index, point in enumerate(points):
        if point["timestamp"] <= target:
            baseline_index = index
        else:
            break
    if baseline_index < 0:
        return None

    baseline = points[baseline_index]
    elapsed = latest["timestamp"] - baseline["timestamp"]
    if elapsed > BASELINE_TOLERANCE_HOURS * 60 * 60 or baseline["price"] <= 0:
        return None

    return {
        "id": candidate["id"],
        "name": candidate["name"],
        "icon": candidate["icon"],
        "price": latest["price"],
        "change": (latest["price"] / baseline["price"] - 1) * 100,
        "chart": [point["price"] for point in points[baseline_index:]],
        "turnover": candidate["turnover"],
    }


def image_sprite(client: PoliteClient, icon: str) -> dict | None:
    filename = quote(icon.replace(" ", "_"), safe="()'")
    response = client.get(IMAGE_BASE + filename)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    if len(response.content) > MAX_ICON_BYTES:
        raise ValueError(f"Item icon is too large: {icon}")

    with Image.open(io.BytesIO(response.content)) as source:
        if source.width > MAX_ICON_DIMENSION or source.height > MAX_ICON_DIMENSION:
            raise ValueError(f"Item icon dimensions are too large: {icon}")
        resized = source.convert("RGBA").resize(
            (SPRITE_SIZE, SPRITE_SIZE), Image.Resampling.NEAREST
        )

    rgb = Image.new("RGB", resized.size)
    rgb.putdata([
        resized.getpixel((x, y))[:3]
        for y in range(SPRITE_SIZE)
        for x in range(SPRITE_SIZE)
    ])
    quantized = rgb.quantize(colors=7, method=Image.Quantize.MEDIANCUT)
    palette = quantized.getpalette()
    chars = "ABCDEFG"
    color_chars: dict[int, str] = {}
    legend: dict[str, str] = {}
    rows = []

    for y in range(SPRITE_SIZE):
        row_chars = []
        for x in range(SPRITE_SIZE):
            red, green, blue, alpha = resized.getpixel((x, y))
            if alpha < 32:
                row_chars.append(".")
                continue
            color_index = int(quantized.getpixel((x, y)))
            if color_index not in color_chars:
                character = chars[len(color_chars)]
                color_chars[color_index] = character
                offset = color_index * 3
                r, g, b = palette[offset:offset + 3]
                legend[character] = f"#{r:02X}{g:02X}{b:02X}"
            row_chars.append(color_chars[color_index])
        rows.append("".join(row_chars))

    return {"sprite": "\n".join(rows), "palette": legend}


def previous_market_timestamp() -> int | None:
    if not FEED_PATH.exists():
        return None
    previous = json.loads(FEED_PATH.read_text(encoding="utf-8"))
    value = previous.get("market_timestamp") if isinstance(previous, dict) else None
    return value if isinstance(value, int) else None


def build_feed(client: PoliteClient) -> dict | None:
    market = client.json(API + "/1h")
    if not isinstance(market, dict) or not isinstance(market.get("data"), dict):
        raise ValueError("Unexpected hourly OSRS market snapshot")
    timestamp = market.get("timestamp")
    if not isinstance(timestamp, int):
        raise ValueError("Hourly market snapshot is missing its timestamp")
    if timestamp == previous_market_timestamp():
        print("Hourly market snapshot has not changed; feed is already current")
        return None

    mapping = client.json(API + "/mapping")
    if not isinstance(mapping, list):
        raise ValueError("Unexpected OSRS item mapping")

    candidates = candidate_items(mapping, market["data"])
    if not candidates:
        raise ValueError("No actively traded OSRS items were returned")

    movers = []
    for index, candidate in enumerate(candidates):
        print(f"Checking 24-hour history {index + 1}/{len(candidates)}: {candidate['name']}")
        mover = history_mover(client, candidate)
        if mover is not None:
            movers.append(mover)
    movers.sort(key=lambda item: abs(item["change"]), reverse=True)

    selected = []
    for mover in movers:
        if len(selected) >= MOVER_LIMIT:
            break
        print(f"Preparing Wiki sprite: {mover['name']}")
        art = image_sprite(client, mover["icon"])
        if art is None:
            print(f"Skipping {mover['name']}: item icon was not found")
            continue
        selected.append({
            "id": mover["id"],
            "name": mover["name"],
            "price": round(mover["price"], 2),
            "change": round(mover["change"], 2),
            "chart": [round(value, 2) for value in mover["chart"]],
            "sprite": art["sprite"],
            "palette": art["palette"],
        })

    if len(selected) < MOVER_LIMIT:
        raise ValueError(
            f"Only {len(selected)} movers have valid 24-hour data and item sprites; "
            f"need {MOVER_LIMIT}"
        )
    return {
        "market_timestamp": timestamp,
        "source": "OSRS Wiki Prices API and Old School RuneScape Wiki item sprites",
        "movers": selected,
    }


def main() -> None:
    FEED_PATH.parent.mkdir(parents=True, exist_ok=True)
    client = PoliteClient()
    feed = build_feed(client)
    if feed is None:
        return
    FEED_PATH.write_text(
        json.dumps(feed, ensure_ascii=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(feed['movers'])} movers to {FEED_PATH}")


if __name__ == "__main__":
    main()
