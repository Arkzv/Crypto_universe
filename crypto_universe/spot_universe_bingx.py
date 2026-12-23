from __future__ import annotations

import asyncio
import re
from typing import Any

from . import bingx
from .common import (
    build_output_parser,
    clean_output_dir,
    fetch_json,
    generated_at_utc,
    int_or_none,
    pair_key,
    price_tick,
    string_or_none,
    validate_common_args,
    write_json,
)

EXCHANGE = bingx.EXCHANGE
ONLINE = 1


def normalize_bingx_pair(row: dict[str, Any]) -> dict[str, Any] | None:
    # Other statuses are offline, pre-open, suspended or being delisted.
    if row.get("status") != ONLINE:
        return None
    symbol = str(row.get("symbol") or "").strip()
    try:
        native_base, quote = bingx.split_symbol(symbol)
    except ValueError:
        return None
    if re.fullmatch(r"TEST\d*", native_base):
        return None
    base = bingx.asset(native_base, row.get("displayName"))
    return {
        "exchange": EXCHANGE,
        "pair": pair_key(base, quote),
        "base_asset": base,
        "quote_asset": quote,
        "symbol": symbol,
        "price_tick": price_tick(row.get("tickSize")),
        "flags": {
            "status": "ONLINE",
            # Markets can trade in the app while API orders are disabled.
            "api_buy_enabled": row.get("apiStateBuy") is True,
            "api_sell_enabled": row.get("apiStateSell") is True,
        },
    }


def build_bingx_volume_by_symbol(payload: Any) -> dict[str, dict[str, Any]]:
    volume_by_symbol = {}
    for row in bingx.response_data(payload):
        symbol = string_or_none(row.get("symbol"))
        if not symbol:
            continue
        volume_by_symbol[symbol] = {
            "symbol": symbol,
            "last_price": string_or_none(row.get("lastPrice")),
            "bid_price": string_or_none(row.get("bidPrice")),
            "ask_price": string_or_none(row.get("askPrice")),
            "base_volume": string_or_none(row.get("volume")),
            "quote_volume": string_or_none(row.get("quoteVolume")),
            "open_time_ms": int_or_none(row.get("openTime")),
            "close_time_ms": int_or_none(row.get("closeTime")),
            "trade_count": None,
        }
    return volume_by_symbol


async def fetch_exchange_universe(timeout_seconds: float = 20.0) -> dict[str, Any]:
    symbols_raw, tickers_raw = await asyncio.gather(
        fetch_json(bingx.SPOT_SYMBOLS_URL, timeout_seconds),
        fetch_json(bingx.SPOT_TICKERS_URL, timeout_seconds),
    )
    rows = bingx.response_data(symbols_raw, "symbols")
    volume_by_symbol = build_bingx_volume_by_symbol(tickers_raw)

    pairs: dict[str, dict[str, Any]] = {}
    skipped = duplicates = 0
    for row in rows:
        pair = normalize_bingx_pair(row)
        if pair is None:
            skipped += 1
            continue
        if pair["pair"] in pairs:
            duplicates += 1
            continue
        pair["volume_24h"] = volume_by_symbol.get(pair["symbol"])
        pairs[pair["pair"]] = pair

    return {
        "schema_version": 1,
        "universe_type": "spot",
        "exchange": EXCHANGE,
        "generated_at": generated_at_utc(),
        "source": {
            "exchange_info_url": bingx.SPOT_SYMBOLS_URL,
            "ticker_24hr_url": bingx.SPOT_TICKERS_URL,
        },
        "summary": {
            "exchange_info_symbol_rows": len(rows),
            "ticker_24hr_rows": len(volume_by_symbol),
            "tradable_spot_pair_count": len(pairs),
            "pairs_with_24h_volume_count": sum(p["volume_24h"] is not None for p in pairs.values()),
            "skipped_symbol_rows": skipped,
            "duplicate_pair_rows": duplicates,
        },
        "pairs": [pairs[key] for key in sorted(pairs)],
    }


def main() -> int:
    parser = build_output_parser("Fetch BingX tradable spot pairs.", "spot_universe_bingx")
    args = parser.parse_args()
    validate_common_args(args)
    clean_output_dir()
    payload = asyncio.run(fetch_exchange_universe(args.timeout_seconds))
    output = write_json(payload, args.output, args.indent)
    if output != "stdout":
        print(f"BingX spot: {len(payload['pairs'])} tradable pairs in {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
