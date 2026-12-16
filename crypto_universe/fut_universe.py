"""Public futures instrument inventories for the exchanges in the spot universe.

Keep native contract symbols, but match spot using normalized base/quote assets.
Failed endpoints are recorded explicitly: an unavailable inventory is not an
empty inventory. No ticker/volume threshold is used to decide availability.
"""
from __future__ import annotations

import argparse
import asyncio
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from . import bingx, bitfinex, funding_rates, hyperliquid, kraken
from .common import (
    coerce_bool,
    fetch_json,
    generated_at_utc,
    int_or_none,
    normalize_symbol,
    normalize_text,
    pair_key,
    string_or_none,
    today_output_dir,
    validate_common_args,
    write_json,
)
from . import fut_universe_mexc
from .futures_volume import instrument_key, normalize_volume, price_volumes, ticker_key
from .spot_universe_bitfinex import build_bitfinex_volume_by_symbol


@dataclass(frozen=True)
class Endpoint:
    market: str
    url: str
    rows_path: tuple[str, ...] = ()
    code_field: str | None = None
    success_code: str = "0"
    pagination: str | None = None
    ticker_url: str | None = None


ENDPOINTS: dict[str, tuple[Endpoint, ...]] = {
    "binance": (
        Endpoint("linear", "https://fapi.binance.com/fapi/v1/exchangeInfo", ("symbols",),
                 ticker_url="https://fapi.binance.com/fapi/v1/ticker/24hr"),
        Endpoint("inverse", "https://dapi.binance.com/dapi/v1/exchangeInfo", ("symbols",),
                 ticker_url="https://dapi.binance.com/dapi/v1/ticker/24hr"),
    ),
    "bitget": tuple(
        Endpoint(product, f"https://api.bitget.com/api/v2/mix/market/contracts?productType={product}",
                 ("data",), "code", "00000",
                 ticker_url=f"https://api.bitget.com/api/v2/mix/market/tickers?productType={product}")
        for product in ("USDT-FUTURES", "USDC-FUTURES", "COIN-FUTURES")
    ),
    "bybit": tuple(
        Endpoint(category, f"https://api.bybit.com/v5/market/instruments-info?category={category}&limit=1000",
                 ("result", "list"), "retCode", pagination="cursor",
                 ticker_url=f"https://api.bybit.com/v5/market/tickers?category={category}")
        for category in ("linear", "inverse")
    ),
    "coinbase": (
        Endpoint("global", "https://drb.coinbase.com/api/v2/public/get_instruments"
                 "?currency=any&kind=future&expired=false", ("result",), "jsonrpc", "2.0"),
    ),
    "coinw": (
        Endpoint("perpetual", "https://api.coinw.com/v1/perpum/instruments", ("data",), "code",
                 ticker_url="https://api.coinw.com/v1/perpumPublic/tickers"),
    ),
    "cryptocom": (
        Endpoint("derivatives", "https://api.crypto.com/exchange/v1/public/get-instruments",
                 ("result", "data"), "code",
                 ticker_url="https://api.crypto.com/exchange/v1/public/get-tickers"),
    ),
    "gate": tuple(
        Endpoint(f"{kind}/{settle}", f"https://api.gateio.ws/api/v4/{kind}/{settle}/contracts",
                 pagination="offset" if kind == "futures" else None,
                 ticker_url=f"https://api.gateio.ws/api/v4/{kind}/{settle}/tickers")
        for kind, settle in (("futures", "usdt"), ("futures", "btc"),
                             ("futures", "usd1"), ("delivery", "usdt"))
    ),
    "htx": (
        Endpoint("linear", "https://api.hbdm.com/linear-swap-api/v1/swap_contract_info",
                 ("data",), "status", "ok",
                 ticker_url="https://api.hbdm.com/linear-swap-ex/market/detail/batch_merged"),
        Endpoint("inverse", "https://api.hbdm.com/swap-api/v1/swap_contract_info",
                 ("data",), "status", "ok",
                 ticker_url="https://api.hbdm.com/swap-ex/market/detail/batch_merged"),
        Endpoint("delivery", "https://api.hbdm.com/api/v1/contract_contract_info",
                 ("data",), "status", "ok",
                 ticker_url="https://api.hbdm.com/market/detail/batch_merged"),
    ),
    "kucoin": (
        Endpoint("futures", "https://api-futures.kucoin.com/api/v1/contracts/active",
                 ("data",), "code", "200000"),
    ),
    "okx": tuple(
        Endpoint(kind, f"https://www.okx.com/api/v5/public/instruments?instType={kind}",
                 ("data",), "code",
                 ticker_url=f"https://www.okx.com/api/v5/market/tickers?instType={kind}")
        for kind in ("SWAP", "FUTURES")
    ),
}
UNSUPPORTED_EXCHANGES = {
    "upbit": "Upbit's public market API covers spot; no futures inventory is available.",
}
EXCHANGES = tuple(sorted({*ENDPOINTS, "bingx", "bitfinex", "hyperliquid", "kraken", "mexc", *UNSUPPORTED_EXCHANGES}))


def extract_rows(payload: Any, endpoint: Endpoint) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and payload.get("error") is not None:
        raise ValueError(f"unsuccessful API response for {endpoint.market}: {payload['error']}")
    if endpoint.code_field:
        if not isinstance(payload, dict) or str(payload.get(endpoint.code_field)) != endpoint.success_code:
            raise ValueError(f"unsuccessful API response for {endpoint.market}")
    rows = payload
    for key in endpoint.rows_path:
        if not isinstance(rows, dict) or key not in rows:
            raise ValueError(f"missing {'.'.join(endpoint.rows_path)} in {endpoint.market} response")
        rows = rows[key]
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"expected a list of objects for {endpoint.market}")
    return rows


async def fetch_endpoint(endpoint: Endpoint, timeout_seconds: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor = ""
    seen_cursors: set[str] = set()
    seen_symbols: set[str] = set()
    offset = 0
    while True:
        params: dict[str, Any] = {}
        if endpoint.pagination == "cursor" and cursor:
            params["cursor"] = cursor
        elif endpoint.pagination == "offset":
            params = {"limit": 100, "offset": offset}
        url = endpoint.url
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)
        payload = await fetch_json(url, timeout_seconds)
        page = extract_rows(payload, endpoint)
        rows.extend(page)
        if endpoint.pagination == "cursor":
            cursor = str(payload["result"].get("nextPageCursor") or "")
            if not cursor:
                break
            if cursor in seen_cursors:
                raise ValueError("repeated instruments pagination cursor")
            seen_cursors.add(cursor)
        elif endpoint.pagination == "offset":
            if len(page) < 100:
                break
            symbols = {str(row.get("name")) for row in page}
            if not symbols - seen_symbols:
                raise ValueError("instruments pagination made no progress")
            seen_symbols.update(symbols)
            offset += len(page)
        else:
            break
    return rows


def normalize_contract(exchange: str, market: str, row: dict[str, Any]) -> dict[str, Any] | None:
    """Use affirmative trading statuses; unknown/missing statuses stay inactive."""
    symbol = row.get("symbol")
    base = quote = settle = contract_type = status = None
    active = False
    api_tradable = None
    if exchange == "binance":
        base, quote, settle = row.get("baseAsset"), row.get("quoteAsset"), row.get("marginAsset")
        contract_type = row.get("contractType")
        status = row.get("status") if market == "linear" else row.get("contractStatus")
        active = normalize_text(status) == "TRADING"
    elif exchange == "bitget":
        base, quote = row.get("baseCoin"), row.get("quoteCoin")
        margin_coins = row.get("supportMarginCoins") or []
        settle = margin_coins[0] if len(margin_coins) == 1 else None
        contract_type, status = row.get("symbolType"), row.get("symbolStatus")
        active = normalize_text(status) in {"NORMAL", "RESTRICTEDAPI"}
        api_tradable = normalize_text(status) == "NORMAL"
    elif exchange == "bybit":
        base, quote, settle = row.get("baseCoin"), row.get("quoteCoin"), row.get("settleCoin")
        contract_type, status = row.get("contractType"), row.get("status")
        active = normalize_text(status) == "TRADING" and not coerce_bool(row.get("isPreListing"), False)
    elif exchange == "coinbase":
        # International derivatives moved to Coinbase's Deribit gateway in October 2026.
        if normalize_text(row.get("kind")) != "FUTURE":
            return None
        symbol = row.get("instrument_name")
        base, quote, settle = row.get("base_currency"), row.get("quote_currency"), row.get("settlement_currency")
        contract_type = "PERPETUAL" if normalize_text(row.get("settlement_period")) == "PERPETUAL" else "FUTURES"
        status = row.get("state")
        active = row.get("is_active") is True
        active = active and (status is None or normalize_text(status) == "OPEN")
        active = active and (int_or_none(row.get("expiration_timestamp")) or 0) > time.time() * 1000
    elif exchange == "coinw":
        symbol, base, quote = row.get("name"), row.get("base"), row.get("quote")
        settle, contract_type, status = quote, "PERPETUAL", row.get("status")
        active = normalize_text(status) == "ONLINE"
    elif exchange == "cryptocom":
        contract_type = row.get("inst_type")
        if normalize_text(contract_type) not in {"PERPETUAL_SWAP", "FUTURE"}:
            return None
        base, quote = row.get("base_ccy"), row.get("quote_ccy")
        active = coerce_bool(row.get("tradable"), False)
        status = "TRADING" if active else "NOT_TRADABLE"
    elif exchange == "gate":
        symbol = row.get("name")
        parts = normalize_symbol(symbol).split("_")
        if len(parts) < 2:
            raise ValueError("missing Gate contract base/quote")
        base, quote = parts[:2]
        kind, settle = market.split("/")
        contract_type = "PERPETUAL" if kind == "futures" else "FUTURES"
        status = row.get("status")
        # Delivery contracts expose in_delisting rather than a trading status.
        active = (normalize_text(status) == "TRADING" if status is not None else
                  kind == "delivery" and (int_or_none(row.get("expire_time")) or 0) > time.time())
        active = active and not coerce_bool(row.get("in_delisting"), True)
        active = active and not coerce_bool(row.get("is_pre_market"), False)
    elif exchange == "htx":
        symbol, base = row.get("contract_code"), row.get("symbol")
        if market == "delivery":
            quote, settle = "USD", base
        else:
            parts = normalize_symbol(row.get("pair") or symbol).split("-")
            if len(parts) != 2:
                raise ValueError("missing HTX contract base/quote")
            base, quote = parts
            settle = quote if market == "linear" else base
        contract_type = row.get("contract_type") or "PERPETUAL"
        status = row.get("contract_status")
        active = int_or_none(status) == 1
    elif exchange == "kucoin":
        # XBT is KuCoin futures' native code for the BTC spot asset.
        base, quote, settle = ("BTC" if normalize_symbol(row.get(key)) == "XBT" else row.get(key)
                               for key in ("baseCurrency", "quoteCurrency", "settleCurrency"))
        contract_type = "FUTURES" if row.get("expireDate") else "PERPETUAL"
        status = row.get("status")
        active = normalize_text(status) == "OPEN"
        active = active and normalize_text(row.get("marketStage") or "NORMAL") == "NORMAL"
    elif exchange == "okx":
        symbol = row.get("instId")
        # baseCcy/quoteCcy are empty for derivatives; use the instrument family.
        parts = normalize_symbol(row.get("instFamily") or row.get("uly")).split("-")
        if len(parts) != 2:
            raise ValueError("missing OKX instrument family")
        base, quote = parts
        # USD-margined and X-Perp family suffixes are product labels, not currencies.
        if quote in {"USD_UM", "USD_UM_XPERP"}:
            quote = "USD"
        settle, contract_type, status = row.get("settleCcy"), row.get("instType"), row.get("state")
        active = normalize_text(status) == "LIVE"
    else:
        raise ValueError(f"no futures normalizer for {exchange}")

    symbol, base, quote = normalize_symbol(symbol), normalize_symbol(base), normalize_symbol(quote)
    if not symbol or not base or not quote:
        raise ValueError(f"missing contract identity in {exchange} {market}")
    return {
        "exchange": exchange,
        "symbol": symbol,
        "pair": pair_key(base, quote),
        "base_asset": base,
        "quote_asset": quote,
        "settle_asset": normalize_symbol(settle) or None,
        "contract_type": normalize_text(contract_type) or None,
        "market": market,
        "flags": {
            "status": normalize_text(status) or None,
            "is_active": active,
            "is_tradable": active if api_tradable is None else active and api_tradable,
        },
    }


def build_payload(exchange: str, pairs: list[dict[str, Any]], *, status: str = "ok",
                  sources: list[str] | None = None, errors: list[dict[str, str]] | None = None,
                  skipped: int = 0, duplicates: int = 0) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "universe_type": "futures",
        "exchange": exchange,
        "generated_at": generated_at_utc(),
        "collection_status": status,
        "source": {"instrument_urls": sources or []},
        "errors": errors or [],
        "summary": {
            "futures_pair_count": len(pairs),
            "active_futures_pair_count": sum(p["flags"]["is_active"] for p in pairs),
            "tradable_futures_pair_count": sum(p["flags"]["is_tradable"] for p in pairs),
            "skipped_instrument_rows": skipped,
            "duplicate_symbol_rows": duplicates,
        },
        "pairs": sorted(pairs, key=lambda p: (p["pair"], p["symbol"], p["market"])),
    }


def normalize_bitfinex_contract(symbol: Any, aliases: dict[str, str], underlyings: dict[str, str],
                               *, operative: bool) -> dict[str, Any] | None:
    base, quote = bitfinex.split_pair(symbol)
    if any(asset.startswith("TEST") for asset in (base, quote)):
        return None
    if not all(asset.endswith("F0") for asset in (base, quote)):
        return None
    base_asset, quote_asset = (bitfinex.derivative_asset(asset, aliases, underlyings)
                              for asset in (base, quote))
    return {
        "exchange": "bitfinex",
        "symbol": bitfinex.native_symbol(base, quote),
        "pair": pair_key(base_asset, quote_asset),
        "base_asset": base_asset,
        "quote_asset": quote_asset,
        "settle_asset": quote_asset,
        "contract_type": "PERPETUAL",
        "market": "perpetual",
        "flags": {
            "status": "TRADING" if operative else "MAINTENANCE",
            "is_active": operative,
            "is_tradable": operative,
        },
    }


def ticker_endpoints(exchange: str, endpoints: tuple[Endpoint, ...],
                     inventories: list[Any]) -> list[Endpoint]:
    requests = []
    for endpoint, rows in zip(endpoints, inventories):
        if isinstance(rows, BaseException) or not rows:
            continue
        if exchange == "coinbase":
            # The summary API requires one settlement currency per request.
            currencies = {normalize_symbol(row.get("settlement_currency")) for row in rows
                          if normalize_text(row.get("kind")) == "FUTURE"}
            for currency in sorted(currencies - {""}):
                url = ("https://drb.coinbase.com/api/v2/public/get_book_summary_by_currency?"
                       + urlencode({"currency": currency, "kind": "future"}))
                requests.append(replace(endpoint, url=url))
        elif endpoint.ticker_url:
            path = {"binance": (), "htx": ("ticks",)}.get(exchange, endpoint.rows_path)
            requests.append(replace(endpoint, url=endpoint.ticker_url, rows_path=path, pagination=None))
    return requests


async def fetch_tickers(
    exchange: str, endpoints: list[Endpoint], timeout_seconds: float,
) -> tuple[dict[tuple[str, str], dict[str, Any]], list[dict[str, str]]]:
    results = await asyncio.gather(*(fetch_json(e.url, timeout_seconds) for e in endpoints),
                                   return_exceptions=True)
    tickers = {}
    errors = []
    for endpoint, result in zip(endpoints, results):
        try:
            if isinstance(result, BaseException):
                raise result
            for row in extract_rows(result, endpoint):
                key = ticker_key(exchange, endpoint.market, row)
                if key:
                    tickers[endpoint.market, key] = row
        except Exception as exc:
            errors.append({"url": endpoint.url, "message": str(exc)})
    return tickers, errors


async def fetch_bitfinex_universe(timeout_seconds: float) -> dict[str, Any]:
    sources = [bitfinex.FUTURES_CONFIG_URL, bitfinex.PLATFORM_STATUS_URL]
    try:
        config_raw, status_raw = await asyncio.gather(*(fetch_json(url, timeout_seconds) for url in sources))
        rows, aliases_raw, underlyings_raw = bitfinex.extract_config(config_raw, 3)
        aliases, underlyings = bitfinex.currency_map(aliases_raw), bitfinex.currency_map(underlyings_raw)
        operative = bitfinex.platform_is_operational(status_raw)
    except Exception as exc:
        return build_payload("bitfinex", [], status="error", sources=sources, errors=[{"message": str(exc)}])

    ticker_errors = []
    try:
        volumes = build_bitfinex_volume_by_symbol(await fetch_json(bitfinex.TICKERS_URL, timeout_seconds))
    except Exception as exc:
        volumes = {}
        ticker_errors.append({"url": bitfinex.TICKERS_URL, "message": str(exc)})

    pairs: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    seen: set[str] = set()
    skipped = duplicates = 0
    for row in rows:
        try:
            pair = normalize_bitfinex_contract(row, aliases, underlyings, operative=operative)
        except ValueError as exc:
            errors.append({"url": bitfinex.FUTURES_CONFIG_URL, "message": str(exc)})
            continue
        if pair is None:
            skipped += 1
            continue
        if pair["symbol"] in seen:
            duplicates += 1
            continue
        seen.add(pair["symbol"])
        pair["volume_24h"] = normalize_volume(pair, {}, volumes.get(pair["symbol"], {}))
        pairs.append(pair)
    status = ("partial" if pairs else "error") if errors else "ok"
    payload = build_payload("bitfinex", pairs, status=status, sources=sources, errors=errors,
                            skipped=skipped, duplicates=duplicates)
    payload["source"]["ticker_urls"] = [bitfinex.TICKERS_URL]
    payload["volume_errors"] = ticker_errors
    return payload


async def fetch_hyperliquid_universe(timeout_seconds: float) -> dict[str, Any]:
    url = hyperliquid.INFO_URL
    errors = []
    volume_errors = []
    try:
        builders = hyperliquid.perp_dexes(await hyperliquid.info("perpDexs", timeout_seconds))
    except Exception as exc:
        builders = []
        errors.append({"url": url, "message": f"perpDexs: {exc}"})

    markets = ["", *builders]
    results = await asyncio.gather(
        hyperliquid.info("metaAndAssetCtxs", timeout_seconds),
        *(hyperliquid.info("metaAndAssetCtxs", timeout_seconds, dex=dex) for dex in builders),
        return_exceptions=True,
    )
    pairs = []
    seen = set()
    duplicates = 0
    tokens = {0: "USDC"}
    looked_up_tokens = False
    for dex, result in zip(markets, results):
        label = dex or "native"
        try:
            if isinstance(result, BaseException):
                raise result
            meta, contexts = hyperliquid.unpack_contexts(result)
            collateral = meta.get("collateralToken", None if dex else 0)
            if type(collateral) is not int:
                raise ValueError("missing or invalid collateral token")
            if collateral not in tokens and not looked_up_tokens:
                looked_up_tokens = True
                tokens.update(hyperliquid.token_names(await hyperliquid.info("spotMeta", timeout_seconds)))
            if collateral not in tokens:
                raise ValueError(f"unknown collateral token {collateral}")
        except Exception as exc:
            errors.append({"url": url, "message": f"{label}: {exc}"})
            continue

        rows = meta["universe"]
        # Perp contexts have no symbols. Never shift ticker data onto another
        # contract if one is missing. Delisted rows also occupy a position.
        if len(contexts) != len(rows):
            volume_errors.append({"url": url, "message": f"{label}: mismatched Hyperliquid context count"})
            contexts = []
        for index, row in enumerate(rows):
            try:
                pair = hyperliquid.normalize_perp(row, dex, tokens[collateral])
            except ValueError as exc:
                errors.append({"url": url, "message": f"{label} row {index}: {exc}"})
                continue
            if pair["symbol"] in seen:
                duplicates += 1
                continue
            seen.add(pair["symbol"])
            ctx = contexts[index] if contexts else {}
            pair["volume_24h"] = normalize_volume(pair, row, ctx)
            pair["ticker_24h"] = {"funding_rate": string_or_none(ctx.get("funding"))}
            pairs.append(pair)

    status = ("partial" if pairs else "error") if errors else "ok"
    payload = build_payload("hyperliquid", pairs, status=status, sources=[url], errors=errors,
                            duplicates=duplicates)
    payload["source"].update(ticker_urls=[url], request_type="metaAndAssetCtxs", perp_dexes=markets)
    payload["volume_errors"] = volume_errors
    return payload


async def fetch_bingx_universe(timeout_seconds: float) -> dict[str, Any]:
    # The coin-margined contract list rejects requests without a timestamp.
    stamp = urlencode({"timestamp": int(time.time() * 1000)})
    markets = (
        ("perpetual", bingx.SWAP_CONTRACTS_URL, bingx.SWAP_TICKERS_URL, bingx.SWAP_FUNDING_URL),
        ("coinm", f"{bingx.COINM_CONTRACTS_URL}?{stamp}", bingx.COINM_TICKERS_URL, bingx.COINM_FUNDING_URL),
    )
    urls = [url for _, *market_urls in markets for url in market_urls]
    results = iter(await asyncio.gather(*(fetch_json(url, timeout_seconds) for url in urls),
                                        return_exceptions=True))
    pairs: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    # Failed ticker and funding feeds leave contracts listed without those values.
    volume_errors: list[dict[str, str]] = []
    seen: set[str] = set()
    duplicates = 0
    for market, contracts_url, tickers_url, funding_url in markets:
        responses = {}
        for url, failures in ((contracts_url, errors), (tickers_url, volume_errors), (funding_url, volume_errors)):
            result = next(results)
            try:
                if isinstance(result, BaseException):
                    raise result
                responses[url] = bingx.response_data(result)
            except Exception as exc:
                failures.append({"url": url, "message": str(exc)})
        if contracts_url not in responses:
            continue
        tickers, funding = ({row.get("symbol"): row for row in responses.get(url, [])}
                            for url in (tickers_url, funding_url))
        for row in responses[contracts_url]:
            try:
                pair = bingx.normalize_perp(row, market)
            except ValueError as exc:
                errors.append({"url": contracts_url, "message": str(exc)})
                continue
            if pair["symbol"] in seen:
                duplicates += 1
                continue
            seen.add(pair["symbol"])
            pair["volume_24h"] = normalize_volume(pair, row, tickers.get(pair["symbol"], {}))
            rate = funding.get(pair["symbol"], {})
            pair["ticker_24h"] = {
                "funding_rate": string_or_none(rate.get("lastFundingRate")),
                "next_funding_time_ms": int_or_none(rate.get("nextFundingTime")),
                "funding_interval_hours": int_or_none(rate.get("fundingIntervalHours")),
            }
            pairs.append(pair)

    status = ("partial" if pairs else "error") if errors else "ok"
    payload = build_payload("bingx", pairs, status=status, errors=errors, duplicates=duplicates,
                            sources=[bingx.SWAP_CONTRACTS_URL, bingx.COINM_CONTRACTS_URL])
    payload["source"].update(ticker_urls=[m[2] for m in markets], funding_urls=[m[3] for m in markets])
    payload["volume_errors"] = volume_errors
    return payload


async def fetch_kraken_universe(timeout_seconds: float) -> dict[str, Any]:
    instruments_url, tickers_url = kraken.FUTURES_INSTRUMENTS_URL, kraken.FUTURES_TICKERS_URL
    instruments_raw, tickers_raw = await asyncio.gather(
        fetch_json(instruments_url, timeout_seconds), fetch_json(tickers_url, timeout_seconds),
        return_exceptions=True)
    try:
        if isinstance(instruments_raw, BaseException):
            raise instruments_raw
        rows = kraken.futures_rows(instruments_raw, "instruments")
    except Exception as exc:
        return build_payload("kraken", [], status="error", sources=[instruments_url],
                             errors=[{"url": instruments_url, "message": str(exc)}])
    # A failed ticker feed leaves contracts listed without volume or funding.
    volume_errors: list[dict[str, str]] = []
    tickers: dict[str, dict[str, Any]] = {}
    try:
        if isinstance(tickers_raw, BaseException):
            raise tickers_raw
        tickers = {row.get("symbol"): row for row in kraken.futures_rows(tickers_raw, "tickers")}
    except Exception as exc:
        volume_errors.append({"url": tickers_url, "message": str(exc)})

    pairs: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    seen: set[str] = set()
    duplicates = 0
    for row in rows:
        try:
            pair = kraken.normalize_futures_contract(row)
        except ValueError as exc:
            errors.append({"url": instruments_url, "message": str(exc)})
            continue
        if pair["symbol"] in seen:
            duplicates += 1
            continue
        seen.add(pair["symbol"])
        ticker = tickers.get(pair["symbol"], {})
        pair["volume_24h"] = normalize_volume(pair, row, ticker)
        if pair["contract_type"] == "PERPETUAL":
            # relativeFundingRate is the hourly rate as a fraction of the index
            # price; fundingRate is the same rate in USD per contract.
            pair["ticker_24h"] = {
                "funding_rate": string_or_none(ticker.get("relativeFundingRate")),
                "predicted_funding_rate": string_or_none(ticker.get("relativeFundingRatePrediction")),
                "funding_interval_hours": 1,
            }
        pairs.append(pair)

    status = ("partial" if pairs else "error") if errors else "ok"
    payload = build_payload("kraken", pairs, status=status, sources=[instruments_url], errors=errors,
                            duplicates=duplicates)
    payload["source"]["ticker_urls"] = [tickers_url]
    payload["volume_errors"] = volume_errors
    return payload


async def fetch_exchange_universe(exchange: str, timeout_seconds: float = 20.0) -> dict[str, Any]:
    if exchange == "bingx":
        return await fetch_bingx_universe(timeout_seconds)
    if exchange == "bitfinex":
        return await fetch_bitfinex_universe(timeout_seconds)
    if exchange == "hyperliquid":
        return await fetch_hyperliquid_universe(timeout_seconds)
    if exchange == "kraken":
        return await fetch_kraken_universe(timeout_seconds)
    if exchange in UNSUPPORTED_EXCHANGES:
        payload = build_payload(exchange, [], status="unsupported")
        payload["reason"] = UNSUPPORTED_EXCHANGES[exchange]
        return payload
    if exchange == "mexc":
        try:
            payload = await fut_universe_mexc.fetch_exchange_universe(timeout_seconds)
            payload["collection_status"] = "ok"
            return payload
        except Exception as exc:
            return build_payload(exchange, [], status="error", errors=[{"message": str(exc)}])

    endpoints = ENDPOINTS[exchange]
    results = await asyncio.gather(*(fetch_endpoint(e, timeout_seconds) for e in endpoints),
                                   return_exceptions=True)
    requests = ticker_endpoints(exchange, endpoints, results)
    tickers, ticker_errors = await fetch_tickers(exchange, requests, timeout_seconds)
    pairs: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    skipped = duplicates = 0
    for endpoint, result in zip(endpoints, results):
        if isinstance(result, BaseException):
            errors.append({"url": endpoint.url, "message": str(result)})
            continue
        for row in result:
            try:
                pair = normalize_contract(exchange, endpoint.market, row)
            except (ValueError, TypeError) as exc:
                errors.append({"url": endpoint.url, "message": str(exc)})
                continue
            if pair is None:
                skipped += 1
                continue
            identity = (pair["symbol"], endpoint.market)
            if identity in seen:
                duplicates += 1
                continue
            seen.add(identity)
            ticker = tickers.get((endpoint.market, instrument_key(pair, row)), {})
            pair["volume_24h"] = normalize_volume(pair, row, ticker)
            pairs.append(pair)
    status = ("partial" if pairs else "error") if errors else "ok"
    payload = build_payload(exchange, pairs, status=status, sources=[e.url for e in endpoints],
                            errors=errors, skipped=skipped, duplicates=duplicates)
    payload["source"]["ticker_urls"] = [e.url for e in requests]
    payload["volume_errors"] = ticker_errors
    return payload


async def fetch_requested_exchanges(exchange_names: list[str], timeout_seconds: float) -> list[dict[str, Any]]:
    names = list(dict.fromkeys(name.strip().lower() for name in exchange_names if name.strip()))
    if not names:
        raise ValueError("at least one exchange must be requested")
    unknown = sorted(set(names) - set(EXCHANGES))
    if unknown:
        raise ValueError(f"unknown futures exchanges: {', '.join(unknown)}")
    return await asyncio.gather(*(fetch_exchange_universe(name, timeout_seconds) for name in names))


def write_universes(payloads: list[dict[str, Any]], out_dir: Path, indent: int = 2) -> None:
    for payload in payloads:
        exchange = payload["exchange"]
        path = write_json(payload, str(out_dir / f"fut_universe_{exchange}.json"), indent)
        count = payload["summary"].get("active_futures_pair_count", 0)
        print(f"{exchange} futures: {count} active contracts ({payload['collection_status']}); {path}")
        for error in payload.get("errors", []) + payload.get("volume_errors", []):
            print(f"  {error.get('url', exchange)}: {error['message']}")
        if exchange == "mexc":
            funding = fut_universe_mexc.build_funding_rates_payload(payload)
        elif exchange == "bingx":
            funding_urls = payload["source"]["funding_urls"]
            failed = sum(e["url"] in funding_urls for e in payload.get("volume_errors", []))
            status = ("partial" if failed < len(funding_urls) else "error") if failed else payload["collection_status"]
            funding = funding_rates.build_funding_rates_payload(
                payload, status=status,
                source={**payload["source"], "funding_rate_source": "premiumIndex.lastFundingRate"},
            )
        elif exchange == "kraken":
            ticker_failed = any(e["url"] in payload["source"]["ticker_urls"] for e in payload.get("volume_errors", []))
            # Dated futures have no funding; keep only perpetuals in the explorer.
            perpetuals = {**payload, "pairs": [p for p in payload["pairs"] if p["contract_type"] == "PERPETUAL"]}
            funding = funding_rates.build_funding_rates_payload(
                perpetuals, status="error" if ticker_failed else payload["collection_status"],
                source={**payload["source"], "funding_rate_source": "tickers.relativeFundingRate",
                        "funding_interval_hours": 1},
            )
        elif exchange == "hyperliquid":
            funding = funding_rates.build_funding_rates_payload(
                payload, status=payload["collection_status"],
                source={**payload["source"], "funding_rate_source": "assetCtx.funding",
                        "funding_interval_hours": 1},
            )
        else:
            continue
        write_json(funding, str(out_dir / f"fut_funding_rates_{exchange}.json"), indent)


async def async_main() -> int:
    parser = argparse.ArgumentParser(description="Collect public futures universes without committing or pushing.")
    parser.add_argument("--exchanges", nargs="+", choices=EXCHANGES, default=list(EXCHANGES))
    parser.add_argument("--output-dir", type=Path, default=today_output_dir())
    parser.add_argument("--timeout-seconds", type=float, default=20.0)
    parser.add_argument("--indent", type=int, default=2)
    args = parser.parse_args()
    validate_common_args(args)
    payloads = await fetch_requested_exchanges(args.exchanges, args.timeout_seconds)
    await price_volumes(payloads, args.timeout_seconds)
    write_universes(payloads, args.output_dir, args.indent)
    return int(any(p["collection_status"] in {"partial", "error"} or p.get("volume_errors") for p in payloads))


def main() -> int:
    return asyncio.run(async_main())


if __name__ == "__main__":
    raise SystemExit(main())
