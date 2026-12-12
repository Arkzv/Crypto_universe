"""Public Hyperliquid Info queries and mainnet token identities."""
from __future__ import annotations

from typing import Any

from .common import fetch_json, pair_key

EXCHANGE = "hyperliquid"
INFO_URL = "https://api.hyperliquid.xyz/info"

# The trading app maps selected HyperCore tokens to display names. Match both
# index and L1 name: e.g. PUMP and UPUMP are different assets on the same book feed.
# https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
SPOT_ALIASES = {
    (19, "ANSEM"): "ANSEM-19",
    (26, "PUMP"): "PUMP-26",
    (71, "PEAR"): "PEAR-71",
    (164, "MON"): "MONPRO",
    (197, "UBTC"): "BTC",
    (221, "UETH"): "ETH",
    (246, "WMNT"): "MNT",
    (254, "USOL"): "SOL",
    (268, "USDT0"): "USDT",
    (269, "UFART"): "FARTCOIN",
    (292, "HPENGU"): "PENGU",
    (293, "PAIR"): "PEAR",
    (297, "XAUT0"): "XAUT",
    (299, "UPUMP"): "PUMP",
    (319, "UUUSPX"): "SPX",
    (320, "UBONK"): "BONK",
    (338, "UENA"): "ENA",
    (343, "UXPL"): "XPL",
    (361, "UDZ"): "2Z",
    (383, "UMON"): "MON",
    (395, "MMOVE"): "MOVE",
    (419, "UZEC"): "ZEC",
    (437, "HSEI"): "SEI",
    (443, "UVIRT"): "VIRTUAL",
    (451, "UAVAX"): "AVAX",
    (513, "ONEAR"): "NEAR",
    (842, "HNIL"): "NIL",
}


async def info(query: str, timeout_seconds: float, **params: str) -> Any:
    return await fetch_json(INFO_URL, timeout_seconds, json_body={"type": query, **params})


def unpack_contexts(payload: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if (not isinstance(payload, list) or len(payload) != 2 or not isinstance(payload[0], dict)
            or not isinstance(payload[0].get("universe"), list) or not isinstance(payload[1], list)
            or any(ctx is not None and not isinstance(ctx, dict) for ctx in payload[1])):
        raise ValueError("invalid Hyperliquid metadata or asset contexts")
    # Missing tickers must still occupy their position in the market array.
    return payload[0], [ctx or {} for ctx in payload[1]]


def token_names(meta: dict[str, Any]) -> dict[int, str]:
    if not isinstance(meta, dict) or not isinstance(meta.get("tokens"), list):
        raise ValueError("missing Hyperliquid tokens")
    names = {}
    for token in meta["tokens"]:
        if not isinstance(token, dict) or type(token.get("index")) is not int:
            raise ValueError("invalid Hyperliquid token index")
        index, name = token["index"], token.get("name")
        if index in names or not isinstance(name, str) or not name.strip():
            raise ValueError(f"invalid or duplicate Hyperliquid token at index {index}")
        name = name.strip().upper()
        names[index] = SPOT_ALIASES.get((index, name), name)
    return names


def perp_dexes(payload: Any) -> list[str]:
    # The first (validator-operated) market is represented by null.
    if not isinstance(payload, list) or not payload or payload[0] is not None:
        raise ValueError("invalid Hyperliquid perpDexs response")
    names = []
    for dex in payload[1:]:
        if not isinstance(dex, dict) or not isinstance(dex.get("name"), str) or not dex["name"].strip():
            raise ValueError("invalid Hyperliquid perp DEX name")
        names.append(dex["name"])
    return list(dict.fromkeys(names))


def normalize_perp(row: dict[str, Any], dex: str, collateral: str) -> dict[str, Any]:
    if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip():
        raise ValueError("missing Hyperliquid contract name")
    symbol = row["name"].strip()
    if dex and not symbol.startswith(dex + ":"):
        raise ValueError(f"unexpected contract {symbol} in {dex}")
    # Keep HIP-3 identities qualified. Builders can use the same ticker for
    # different assets, including stocks with the same symbol as a crypto token.
    base = symbol.upper()
    # Validator-operated perps use USDT oracles except HYPE and PURR.
    # https://hyperliquid.gitbook.io/hyperliquid-docs/trading/contract-specifications
    quote = collateral if dex else ("USDC" if base in {"HYPE", "PURR"} else "USDT")
    delisted = row.get("isDelisted", False)
    if not isinstance(delisted, bool):
        raise ValueError(f"invalid isDelisted flag for {symbol}")
    return {
        "exchange": EXCHANGE,
        "pair": pair_key(base, quote),
        "base_asset": base,
        "quote_asset": quote,
        "settle_asset": collateral,
        "symbol": symbol,
        "contract_type": "PERPETUAL",
        "market": dex or "perpetual",
        "flags": {
            "status": "DELISTED" if delisted else "TRADING",
            "is_active": not delisted,
            "is_tradable": not delisted,
        },
    }
