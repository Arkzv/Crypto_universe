"""Build the funding explorer snapshot from normalized perpetual tickers."""
from __future__ import annotations

import math
from typing import Any


def build_funding_rates_payload(futures_payload: dict[str, Any], *, source: dict[str, Any],
                                status: str) -> dict[str, Any]:
    tradable_pairs: list[dict[str, Any]] = []
    positive_count = 0
    negative_count = 0
    zero_count = 0
    missing_count = 0

    for pair in futures_payload.get("pairs", []):
        if not pair.get("flags", {}).get("is_tradable"):
            continue

        ticker = pair.get("ticker_24h")
        funding_rate = None if not isinstance(ticker, dict) else ticker.get("funding_rate")
        funding_timestamp_ms = None if not isinstance(ticker, dict) else ticker.get("timestamp_ms")
        try:
            rate = float(funding_rate)
        except (TypeError, ValueError, OverflowError):
            rate = None
        if rate is None or not math.isfinite(rate):
            funding_rate = None
            missing_count += 1
        elif rate > 0:
            positive_count += 1
        elif rate < 0:
            negative_count += 1
        else:
            zero_count += 1

        row = {
            "symbol": pair["symbol"],
            "pair": pair["pair"],
            "base_asset": pair["base_asset"],
            "quote_asset": pair["quote_asset"],
            "settle_asset": pair.get("settle_asset"),
            "funding_rate": funding_rate,
            "funding_timestamp_ms": funding_timestamp_ms,
        }
        # Exchanges with per-contract schedules report them with each rate.
        for key in ("next_funding_time_ms", "funding_interval_hours"):
            if isinstance(ticker, dict) and ticker.get(key) is not None:
                row[key] = ticker[key]
        tradable_pairs.append(row)

    tradable_pairs.sort(key=lambda item: item["symbol"])
    summary = futures_payload.get("summary", {})
    return {
        "schema_version": 1,
        "data_type": "futures_funding_rates",
        "collection_status": status,
        "exchange": futures_payload["exchange"],
        "generated_at": futures_payload["generated_at"],
        "source": source,
        "summary": {
            **{key: summary[key] for key in ("contract_detail_rows", "ticker_rows") if key in summary},
            "futures_pair_count": summary.get("futures_pair_count"),
            "tradable_futures_pair_count": len(tradable_pairs),
            "pairs_with_funding_rate_count": len(tradable_pairs) - missing_count,
            "pairs_missing_funding_rate_count": missing_count,
            "positive_funding_rate_count": positive_count,
            "negative_funding_rate_count": negative_count,
            "zero_funding_rate_count": zero_count,
        },
        "pairs": tradable_pairs,
    }
