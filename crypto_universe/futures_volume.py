"""Normalize rolling futures turnover before converting it with spot rates."""
from __future__ import annotations

from typing import Any

from .common import fetch_json, nonnegative_number, normalize_symbol

SPOT_PRICES_URL = "https://api.binance.com/api/v3/ticker/price"


def scaled(quantity: Any, multiplier: Any) -> float | None:
    amount, factor = nonnegative_number(quantity), nonnegative_number(multiplier)
    if amount == 0:
        return 0.0
    return nonnegative_number(amount * factor) if amount is not None and factor else None


def ticker_key(exchange: str, market: str, row: dict[str, Any]) -> str:
    if exchange == "coinw":
        return normalize_symbol(row.get("contract_id"))
    if exchange == "htx" and market != "delivery":
        return normalize_symbol(row.get("contract_code"))
    key = {"coinbase": "instrument_name", "cryptocom": "i", "gate": "contract", "okx": "instId"}
    return normalize_symbol(row.get(key.get(exchange, "symbol")))


def instrument_key(pair: dict[str, Any], row: dict[str, Any]) -> str:
    if pair["exchange"] == "coinw":
        # Inventory names omit USDT, whereas the ticker includes it.
        return normalize_symbol(row.get("id"))
    if pair["exchange"] == "htx" and pair["market"] == "delivery":
        suffix = {"THIS_WEEK": "CW", "NEXT_WEEK": "NW", "QUARTER": "CQ", "NEXT_QUARTER": "NQ"}
        return f'{pair["base_asset"]}_{suffix.get(pair["contract_type"], "")}'
    return pair["symbol"]


def normalize_volume(pair: dict[str, Any], instrument: dict[str, Any],
                     ticker: dict[str, Any]) -> dict[str, Any] | None:
    """Volumes can be quote turnover, base quantities, or counts of fixed-face contracts."""
    exchange, market = pair["exchange"], pair.get("market")
    currency = pair["quote_asset"]
    method = "reported"
    if exchange == "binance" and market == "inverse":
        amount = scaled(ticker.get("volume"), instrument.get("contractSize"))
        method = "contracts_times_face_value"
    elif exchange == "bingx" and market == "coinm":
        # Coin-M volume counts contracts, each worth minTradeValue USD (100 for BTC, otherwise 10).
        amount = scaled(ticker.get("volume"), instrument.get("minTradeValue"))
        method = "contracts_times_face_value"
    elif exchange in {"binance", "bingx", "bitget"}:
        amount = nonnegative_number(ticker.get("quoteVolume"))
        if exchange == "bitget" and amount is None:
            amount, currency = nonnegative_number(ticker.get("usdtVolume")), "USDT"
    elif exchange == "bybit":
        amount = nonnegative_number(ticker.get("volume24h" if market == "inverse" else "turnover24h"))
    elif exchange == "coinbase":
        amount = nonnegative_number(ticker.get("volume_notional"))
        if amount is None:
            amount, currency = nonnegative_number(ticker.get("volume_usd")), "USD"
    elif exchange == "coinw":
        # total_volume stopped being a 24h figure in December 2026. The 24h base quantity is
        # now in turnover_24h.value, a quoted string whose "usdt" unit label is wrong.
        turnover = ticker.get("turnover_24h")
        value = turnover.get("value") if isinstance(turnover, dict) else None
        amount = scaled(value.strip('"') if isinstance(value, str) else value, ticker.get("last_price"))
        method = "base_volume_times_last_price"
    elif exchange == "cryptocom":
        amount, currency = nonnegative_number(ticker.get("vv")), "USD"
    elif exchange == "gate":
        amount = nonnegative_number(ticker.get("volume_24h_quote"))
    elif exchange == "htx":
        if market == "linear":
            amount = nonnegative_number(ticker.get("trade_turnover"))
        else:
            amount = scaled(ticker.get("vol"), instrument.get("contract_size"))
            method = "contracts_times_face_value"
    elif exchange == "hyperliquid":
        amount = nonnegative_number(ticker.get("dayNtlVlm"))
    elif exchange == "kraken":
        # Flexible futures trade one unit of the base asset per contract.
        amount = nonnegative_number(ticker.get("volumeQuote"))
    elif exchange == "kucoin":
        # These fields are already included in the active contracts response.
        inverse = pair["settle_asset"] == pair["base_asset"]
        amount = nonnegative_number(instrument.get("volumeOf24h" if inverse else "turnoverOf24h"))
    elif exchange == "mexc":
        if pair["settle_asset"] == pair["base_asset"]:
            # Inverse amount24 is settled in coins. Each contract has a USD face value.
            amount = scaled(ticker.get("volume24"), instrument.get("contractSize"))
            method = "contracts_times_face_value"
        else:
            amount = nonnegative_number(ticker.get("amount24"))
    elif exchange == "okx":
        if normalize_symbol(instrument.get("ctValCcy")) == currency:
            amount = scaled(ticker.get("vol24h"), instrument.get("ctVal"))
            method = "contracts_times_face_value"
        else:
            amount = scaled(ticker.get("volCcy24h"), ticker.get("last"))
            method = "base_volume_times_last_price"
    elif exchange == "bitfinex":
        amount = nonnegative_number(ticker.get("quote_volume"))
        method = "base_volume_times_last_price"
    else:
        raise ValueError(f"unknown futures exchange: {exchange}")

    if amount is None:
        return None
    return {
        "quote_volume": amount,
        "quote_volume_currency": currency,
        "quote_volume_method": method,
        "usdt_volume": amount if currency in {"USD", "USDT"} or amount == 0 else None,
    }


async def price_volumes(payloads: list[dict[str, Any]], timeout_seconds: float,
                        spot_rates: dict[str, float] | None = None) -> None:
    # Follow the combined spot report's USD convention. Futures-only runs and
    # limited exchange scopes may lack a direct rate for a contract's quote.
    rates = {**(spot_rates or {}), "USD": 1.0, "USDT": 1.0}
    currencies = {v["quote_volume_currency"] for payload in payloads for pair in payload["pairs"]
                  if (v := pair.get("volume_24h")) and v["quote_volume"] > 0}
    missing = {currency for currency in currencies if not nonnegative_number(rates.get(currency))}
    if missing:
        try:
            prices = await fetch_json(SPOT_PRICES_URL, timeout_seconds)
            by_symbol = {r["symbol"]: nonnegative_number(r.get("price")) for r in prices
                         if isinstance(r, dict) and isinstance(r.get("symbol"), str)}
            for currency in missing:
                if rate := by_symbol.get(currency + "USDT"):
                    rates[currency] = rate
                elif reverse := by_symbol.get("USDT" + currency):
                    rates[currency] = 1 / reverse
        except Exception as exc:
            print(f"Futures spot rate lookup failed: {exc}")

    for payload in payloads:
        if payload.get("collection_status") in {"unsupported", "error"}:
            continue
        used = {}
        known = priced = 0
        unpriced = set()
        for pair in payload["pairs"]:
            volume = pair.get("volume_24h")
            if volume is None:
                continue
            known += 1
            currency = volume["quote_volume_currency"]
            rate = nonnegative_number(rates.get(currency))
            if rate:
                used[currency] = rate
            volume["usdt_volume"] = scaled(volume["quote_volume"], rate)
            if volume["usdt_volume"] is None:
                unpriced.add(currency)
            else:
                priced += 1
        if unpriced:
            payload.setdefault("volume_errors", []).append({
                "url": SPOT_PRICES_URL,
                "message": f"Missing USDT rate for {', '.join(sorted(unpriced))}",
            })
        payload["usdt_rates"] = dict(sorted(used.items()))
        payload["summary"]["pairs_with_24h_volume_count"] = known
        payload["summary"]["pairs_with_24h_usdt_volume_count"] = priced
