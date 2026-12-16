"""Public BingX market data and asset identities shared by spot and futures."""
from __future__ import annotations

import re
from typing import Any

from .common import normalize_symbol, pair_key

EXCHANGE = "bingx"
API_URL = "https://open-api.bingx.com/openApi"
SPOT_SYMBOLS_URL = f"{API_URL}/spot/v1/common/symbols"
SPOT_TICKERS_URL = f"{API_URL}/spot/v1/ticker/24hr"
SWAP_CONTRACTS_URL = f"{API_URL}/swap/v2/quote/contracts"
SWAP_TICKERS_URL = f"{API_URL}/swap/v2/quote/ticker"
SWAP_FUNDING_URL = f"{API_URL}/swap/v2/quote/premiumIndex"
COINM_CONTRACTS_URL = f"{API_URL}/cswap/v1/market/contracts"
COINM_TICKERS_URL = f"{API_URL}/cswap/v1/market/ticker"
COINM_FUNDING_URL = f"{API_URL}/cswap/v1/market/premiumIndex"

# BingX gives some assets internal codes and shows a shorter ticker in its
# app (`displayName`). Display tickers can name unrelated assets, e.g. CROSS
# is displayed as ONE and SPORTFUN as FUN. Only codes whose BingX prices match
# the display ticker on other exchanges are mapped.
ASSET_ALIASES = {
    "AEONBSC": "AEON",
    "BELDEX": "BDX",
    "BNLIFE": "币安人生",
    "CITREA": "CTR",
    "DATANETWORK": "DATA",
    "GENSYN": "AI",
    "GRAMTON": "GRAM",
    "HAJIMI": "哈基米",
    "HUMANITY": "H",
    "LIGHTER": "LIT",
    "LONGXIA": "龙虾",
    "MIRANETWORK": "MIRA",
    "MONAD": "MON",
    "NIUBI": "牛逼",
    "NIULAI": "牛来",
    "NOMINA": "NOM",
    "OPENLEDGER": "OPEN",
    "PHAROS": "PROS",
    "PLAYSOUT": "PLAY",
    "RAINPROTOCOL": "RAIN",
    "TRUMPSOL": "TRUMP",
    "USECORN": "CORN",
    "WOTAMALAILE": "我踏马来了",
}

# Synthetic TradFi perps: forex (NCFX), stocks (NCSK), commodities (NCCO)
# and indices (NCSI). BingX's display tickers avoid crypto names, e.g. AMDUS.
SYNTHETIC_PREFIXES = ("NCFX", "NCSK", "NCCO", "NCSI")


def response_data(payload: Any, *path: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("code") != 0:
        code = payload.get("code") if isinstance(payload, dict) else None
        raise ValueError(f"unsuccessful BingX response code {code!r}")
    rows = payload.get("data")
    for key in path:
        rows = rows.get(key) if isinstance(rows, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("expected a list of BingX objects")
    return rows


def split_symbol(symbol: Any) -> tuple[str, str]:
    base, _, quote = normalize_symbol(symbol).rpartition("-")
    if not base or not quote:
        raise ValueError(f"invalid BingX symbol {symbol!r}")
    return base, quote


def synthetic_ticker(display_name: Any) -> str | None:
    """Display ticker of a TradFi perp, e.g. GOLD(XAU)-USDT -> XAU."""
    name = str(display_name or "").rpartition("-")[0].strip()
    match = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", name)
    if match:
        outer, code = match[1], match[2].strip()
        # Short codes in brackets are instrument tickers; long ones are labels.
        name = code if re.fullmatch(r"[A-Za-z]{2,4}", code) else outer
    ticker = re.sub(r"\s+", "", name).upper()
    return ticker if ticker.isascii() and ticker.isalnum() else None


def asset(code: str, display_name: Any = None) -> str:
    if code.startswith(SYNTHETIC_PREFIXES):
        return synthetic_ticker(display_name) or code
    return ASSET_ALIASES.get(code, code)


def normalize_perp(row: dict[str, Any], market: str) -> dict[str, Any]:
    """USDT-M rows name their asset and margin currency. Coin-M rows only have a symbol."""
    if not isinstance(row, dict):
        raise ValueError("invalid BingX contract")
    symbol = str(row.get("symbol") or "").strip()
    native_base, quote = split_symbol(symbol)
    base = asset(native_base, row.get("displayName"))
    # Status 25 contracts are suspended and absent from the ticker feed.
    active = row.get("status") == 1
    if market == "coinm":
        settle = base
        api_tradable = True
    else:
        if normalize_symbol(row.get("asset")) != native_base or normalize_symbol(row.get("currency")) != quote:
            raise ValueError(f"inconsistent BingX contract {symbol}")
        settle = quote
        # apiStateOpen=false: positions can be opened in the app, not via API.
        api_tradable = str(row.get("apiStateOpen")).lower() == "true"
    return {
        "exchange": EXCHANGE,
        "symbol": symbol,
        "pair": pair_key(base, quote),
        "base_asset": base,
        "quote_asset": quote,
        "settle_asset": settle,
        "contract_type": "PERPETUAL",
        "market": market,
        "flags": {
            "status": "TRADING" if active else "SUSPENDED",
            "is_active": active,
            "is_tradable": active and api_tradable,
        },
    }
