# OSRS Price Movers Feed

This repository publishes the JSON feed for the OSRS Price Movers Glance app.
GitHub Actions refreshes it hourly from the
[OSRS Wiki Prices API](https://prices.runescape.wiki/). It checks the 100
highest-turnover items with 24-hour hourly history and publishes the 20 largest
absolute price changes.

The feed also contains 12x12 pixel sprites derived from item icons hosted by
the [Old School RuneScape Wiki](https://oldschool.runescape.wiki/). Item art
belongs to Jagex; this is an unofficial, non-commercial fan project and is
not affiliated with Jagex.

The public feed is at
[`data/movers.json`](https://raw.githubusercontent.com/C-Bridge17/osrs-price-movers-feed/main/data/movers.json).

The updater makes requests sequentially with a delay to respect the Wiki API.
No API keys or other secrets are needed.
