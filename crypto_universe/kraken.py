"""Public Kraken spot and Kraken Futures market data and asset identities."""
from __future__ import annotations

from typing import Any

from .common import normalize_symbol, pair_key

EXCHANGE = "kraken"
SPOT_API_URL = "https://api.kraken.com/0/public"
SPOT_PAIRS_URL = f"{SPOT_API_URL}/AssetPairs"
SPOT_TICKERS_URL = f"{SPOT_API_URL}/Ticker"
# Tokenized equities (xStocks) are a separate asset class, omitted by default.
TOKENIZED_PAIRS_URL = f"{SPOT_PAIRS_URL}?aclass_base=tokenized_asset"
TOKENIZED_TICKERS_URL = f"{SPOT_TICKERS_URL}?asset_class=tokenized_asset"
FUTURES_API_URL = "https://futures.kraken.com/derivatives/api/v3"
FUTURES_INSTRUMENTS_URL = f"{FUTURES_API_URL}/instruments"
FUTURES_TICKERS_URL = f"{FUTURES_API_URL}/tickers"

# Kraken spot uses its own codes for some assets. Each mapping was checked
# against the asset's price on other exchanges:
# - XBT and XDG are Kraken's codes for BTC and DOGE.
# - LUNA is Terra Classic, listed elsewhere as LUNC.
# - ONE is ONEchain, formerly CROSS, which other exchanges still list as CROSS.
#   It is unrelated to Harmony (ONE).
# - LIT is Litentry, which migrated to Heima (HEI) elsewhere. Kraken's LIT
#   trades at a different price from both HEI and Lighter (LIT), so it gets
#   its own identity.
SPOT_ALIASES = {
    "LIT": "LITENTRY",
    "LUNA": "LUNC",
    "ONE": "CROSS",
    "XBT": "BTC",
    "XDG": "DOGE",
}
# Kraken Futures names its assets with display tickers, except Terra 2.0.
FUTURES_ALIASES = {"LUNA2": "LUNA"}

# Pairs in these states match orders. post_only books accept resting orders
# without matching, usually before a listing opens, and cancel_only books
# only accept cancellations.
SPOT_TRADING_STATUSES = {"online", "limit_only", "reduce_only"}


def response_result(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("invalid Kraken response")
    if payload.get("error"):
        raise ValueError(f"unsuccessful Kraken response: {', '.join(map(str, payload['error']))}")
    result = payload.get("result")
    if not isinstance(result, dict) or any(not isinstance(row, dict) for row in result.values()):
        raise ValueError("expected a Kraken result object")
    return result


def futures_rows(payload: Any, key: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("result") != "success":
        raise ValueError(f"unsuccessful Kraken Futures response: {payload.get('error') if isinstance(payload, dict) else None!r}")
    rows = payload.get(key)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"expected a list of Kraken Futures {key}")
    return rows


def spot_asset(code: str) -> str:
    return SPOT_ALIASES.get(code, code).upper()


def split_wsname(wsname: Any) -> tuple[str, str]:
    """Kraken's websocket names use asset altnames, e.g. XBT/USD for XXBTZUSD."""
    base, _, quote = str(wsname or "").strip().partition("/")
    if not base or not quote or "/" in quote:
        raise ValueError(f"invalid Kraken pair name {wsname!r}")
    return base, quote


def is_mirror_token(code: str) -> bool:
    # Kraken lists each tokenized stock twice: as the xStock (AAPLx) and as an
    # SPV-issued mirror (AAPLSPV) whose ticker reports the xStock's trades.
    # Keep the xStock, which other exchanges also list, so volume is counted once.
    return code.endswith("SPV")


def normalize_futures_contract(instrument: dict[str, Any]) -> dict[str, Any]:
    symbol = str(instrument.get("symbol") or "").strip()
    base = normalize_symbol(FUTURES_ALIASES.get(str(instrument.get("base") or ""), instrument.get("base")))
    quote = normalize_symbol(instrument.get("quote"))
    if not symbol or not base or not quote:
        raise ValueError(f"missing Kraken Futures contract identity {symbol!r}")
    perpetual = symbol.startswith("PF_")
    if not perpetual and not symbol.startswith("FF_"):
        raise ValueError(f"unknown Kraken Futures contract type {symbol}")
    suspended = instrument.get("suspended") is True
    active = instrument.get("tradeable") is True and not suspended and instrument.get("isExpired") is not True
    # Post-only contracts accept resting orders but do not match them.
    post_only = instrument.get("postOnly") is True
    status = "SUSPENDED" if suspended else ("POST_ONLY" if post_only else ("TRADING" if active else "NOT_TRADABLE"))
    return {
        "exchange": EXCHANGE,
        "symbol": symbol,
        "pair": pair_key(base, quote),
        "base_asset": base,
        "quote_asset": quote,
        # Flexible futures are margined with multiple collaterals and settle in USD.
        "settle_asset": "USD",
        "contract_type": "PERPETUAL" if perpetual else "FUTURES",
        "market": "perpetual" if perpetual else "fixed_maturity",
        "flags": {
            "status": status,
            "is_active": active,
            "is_tradable": active and not post_only,
        },
    }
