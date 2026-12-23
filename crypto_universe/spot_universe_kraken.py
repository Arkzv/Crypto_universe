from __future__ import annotations

import asyncio
from decimal import Decimal, DecimalException
from typing import Any

from . import kraken
from .common import (
    build_output_parser,
    clean_output_dir,
    fetch_json,
    generated_at_utc,
    pair_key,
    price_tick,
    string_or_none,
    validate_common_args,
    write_json,
)

EXCHANGE = kraken.EXCHANGE


def normalize_kraken_pair(key: str, row: dict[str, Any]) -> dict[str, Any] | None:
    status = str(row.get("status") or "")
    if status not in kraken.SPOT_TRADING_STATUSES:
        return None
    try:
        native_base, native_quote = kraken.split_wsname(row.get("wsname"))
    except ValueError:
        return None
    if kraken.is_mirror_token(native_base):
        return None
    base, quote = kraken.spot_asset(native_base), kraken.spot_asset(native_quote)
    return {
        "exchange": EXCHANGE,
        "pair": pair_key(base, quote),
        "base_asset": base,
        "quote_asset": quote,
        # The websocket name keeps Kraken's own asset codes, e.g. XBT/USD.
        "symbol": f"{native_base}/{native_quote}",
        "price_tick": price_tick(row.get("tick_size")),
        "flags": {
            "status": status.upper(),
            "pair_id": key,
            "asset_class": row.get("aclass_base"),
        },
    }


def _decimal(values: Any, index: int) -> Decimal | None:
    try:
        value = Decimal(str(values[index]))
    except (DecimalException, IndexError, KeyError, TypeError):
        return None
    return value if value.is_finite() and value >= 0 else None


def build_kraken_volume_by_symbol(payload: Any) -> dict[str, dict[str, Any]]:
    """Ticker arrays hold [today, last 24 hours]; v is base volume, p is VWAP."""
    volumes = {}
    for key, row in kraken.response_result(payload).items():
        base_volume, vwap = _decimal(row.get("v"), 1), _decimal(row.get("p"), 1)
        if base_volume == 0:
            quote_volume = Decimal(0)
        elif base_volume is not None and vwap is not None:
            # Volume-weighted average price times base volume is the quote turnover.
            quote_volume = base_volume * vwap
        else:
            quote_volume = None
        trades = row.get("t")
        volumes[key] = {
            "symbol": key,
            "last_price": string_or_none((row.get("c") or [None])[0]),
            "bid_price": string_or_none((row.get("b") or [None])[0]),
            "ask_price": string_or_none((row.get("a") or [None])[0]),
            "base_volume": str(base_volume) if base_volume is not None else None,
            "quote_volume": str(quote_volume) if quote_volume is not None else None,
            "quote_volume_method": "base_volume_times_vwap",
            "open_time_ms": None,
            "close_time_ms": None,
            "trade_count": trades[1] if isinstance(trades, list) and len(trades) > 1 and type(trades[1]) is int else None,
        }
    return volumes


async def fetch_exchange_universe(timeout_seconds: float = 20.0) -> dict[str, Any]:
    urls = (kraken.SPOT_PAIRS_URL, kraken.SPOT_TICKERS_URL,
            kraken.TOKENIZED_PAIRS_URL, kraken.TOKENIZED_TICKERS_URL)
    pairs_raw, tickers_raw, tokenized_pairs_raw, tokenized_tickers_raw = await asyncio.gather(
        *(fetch_json(url, timeout_seconds) for url in urls))
    rows = {**kraken.response_result(pairs_raw), **kraken.response_result(tokenized_pairs_raw)}
    volume_by_symbol = {**build_kraken_volume_by_symbol(tickers_raw),
                        **build_kraken_volume_by_symbol(tokenized_tickers_raw)}

    pairs: dict[str, dict[str, Any]] = {}
    skipped = duplicates = 0
    for key, row in rows.items():
        pair = normalize_kraken_pair(key, row)
        if pair is None:
            skipped += 1
            continue
        if pair["pair"] in pairs:
            duplicates += 1
            continue
        pair["volume_24h"] = volume_by_symbol.get(key)
        pairs[pair["pair"]] = pair

    return {
        "schema_version": 1,
        "universe_type": "spot",
        "exchange": EXCHANGE,
        "generated_at": generated_at_utc(),
        "source": {
            "exchange_info_url": kraken.SPOT_PAIRS_URL,
            "ticker_24hr_url": kraken.SPOT_TICKERS_URL,
            "tokenized_exchange_info_url": kraken.TOKENIZED_PAIRS_URL,
            "tokenized_ticker_24hr_url": kraken.TOKENIZED_TICKERS_URL,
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
    parser = build_output_parser("Fetch Kraken tradable spot pairs.", "spot_universe_kraken")
    args = parser.parse_args()
    validate_common_args(args)
    clean_output_dir()
    payload = asyncio.run(fetch_exchange_universe(args.timeout_seconds))
    output = write_json(payload, args.output, args.indent)
    if output != "stdout":
        print(f"Kraken spot: {len(payload['pairs'])} tradable pairs in {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
