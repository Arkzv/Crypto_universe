from __future__ import annotations

import asyncio
from typing import Any

from . import hyperliquid
from .common import (
    build_output_parser,
    clean_output_dir,
    generated_at_utc,
    nonnegative_number,
    pair_key,
    price_tick_from_significant_digits,
    reference_price,
    validate_common_args,
    write_json,
)

EXCHANGE = hyperliquid.EXCHANGE
QUERY = "spotMetaAndAssetCtxs"
# https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/tick-and-lot-size
PRICE_SIGNIFICANT_DIGITS = 5
PRICE_MAX_DECIMALS = 8


def spot_price_tick(ticker: dict[str, Any] | None, size_decimals: Any) -> str | None:
    if type(size_decimals) is not int or not 0 <= size_decimals <= PRICE_MAX_DECIMALS:
        return None
    price = reference_price(ticker)
    if price is not None and price >= 10 ** PRICE_SIGNIFICANT_DIGITS:
        return "1"  # Integer prices are always allowed.
    return price_tick_from_significant_digits(
        price, PRICE_SIGNIFICANT_DIGITS, PRICE_MAX_DECIMALS - size_decimals)


def spot_volume(symbol: str, ctx: dict[str, Any]) -> dict[str, Any] | None:
    if nonnegative_number(ctx.get("dayNtlVlm")) is None:
        return None
    mark, volume = ctx.get("markPx"), ctx.get("dayBaseVlm")
    return {
        "symbol": symbol,
        "last_price": None,
        "mark_price": str(mark) if nonnegative_number(mark) else None,
        "bid_price": None,
        "ask_price": None,
        "base_volume": str(volume) if nonnegative_number(volume) is not None else None,
        "quote_volume": str(ctx["dayNtlVlm"]),
        "open_time_ms": None,
        "close_time_ms": None,
        "trade_count": None,
    }


async def fetch_exchange_universe(timeout_seconds: float = 20.0) -> dict[str, Any]:
    meta, contexts = hyperliquid.unpack_contexts(await hyperliquid.info(QUERY, timeout_seconds))
    tokens = hyperliquid.token_names(meta)
    size_decimals = {token["index"]: token.get("szDecimals") for token in meta["tokens"]}
    rows = meta["universe"]
    # Spot indices have gaps. The live feed also contains unrelated outcome
    # contexts. Only use positional matching for the documented, unnamed arrays.
    by_symbol = {}
    for ctx in contexts:
        if ctx.get("coin"):
            by_symbol.setdefault(ctx["coin"], ctx)
    positional = bool(contexts) and not by_symbol
    if positional and len(contexts) != len(rows):
        raise ValueError("ambiguous Hyperliquid spot context order")

    pairs = {}
    skipped = duplicates = 0
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip():
            raise ValueError("invalid Hyperliquid spot market")
        symbol = row["name"]
        if row.get("isDelisted", False) is not False:
            skipped += 1
            continue
        indices = row.get("tokens")
        if (not isinstance(indices, list) or len(indices) != 2
                or any(type(i) is not int or i not in tokens for i in indices)):
            raise ValueError(f"invalid Hyperliquid token references for {symbol}")
        base, quote = (tokens[i] for i in indices)
        key = pair_key(base, quote)
        if key in pairs:
            duplicates += 1
            continue
        ctx = contexts[index] if positional else by_symbol.get(symbol, {})
        volume = spot_volume(symbol, ctx)
        pairs[key] = {
            "exchange": EXCHANGE,
            "pair": key,
            "base_asset": base,
            "quote_asset": quote,
            "symbol": symbol,
            "token_indices": indices,
            "flags": {"status": "TRADING", "is_active": True, "is_tradable": True},
            "volume_24h": volume,
            "price_tick": spot_price_tick(volume, size_decimals[indices[0]]),
            "price_tick_varies": True,
        }

    return {
        "schema_version": 1,
        "universe_type": "spot",
        "exchange": EXCHANGE,
        "generated_at": generated_at_utc(),
        "source": {"exchange_info_url": hyperliquid.INFO_URL, "request_type": QUERY},
        "summary": {
            "exchange_info_symbol_rows": len(rows),
            "ticker_24hr_rows": len(contexts),
            "tradable_spot_pair_count": len(pairs),
            "pairs_with_24h_volume_count": sum(p["volume_24h"] is not None for p in pairs.values()),
            "skipped_symbol_rows": skipped,
            "duplicate_pair_rows": duplicates,
        },
        "pairs": [pairs[key] for key in sorted(pairs)],
    }


def main() -> int:
    parser = build_output_parser("Fetch Hyperliquid tradable spot pairs.", "spot_universe_hyperliquid")
    args = parser.parse_args()
    validate_common_args(args)
    clean_output_dir()
    payload = asyncio.run(fetch_exchange_universe(args.timeout_seconds))
    output = write_json(payload, args.output, args.indent)
    if output != "stdout":
        print(f"Hyperliquid spot: {len(payload['pairs'])} tradable pairs in {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
