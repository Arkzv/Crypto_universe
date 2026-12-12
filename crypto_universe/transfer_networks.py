"""Per-exchange deposit and withdrawal status for the bases in the spot universe."""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict

from . import bitfinex
from .common import fetch_json, generated_at_utc, normalize_text, transfer_enabled
from .spot_universe_bitget import COINS_URL as BITGET_URL
from .spot_universe_bitget import extract_data_list as bitget_coins

PUBLIC_URLS = {
    "binance": "https://www.binance.com/bapi/capital/v1/public/capital/getNetworkCoinAll",
    "bitfinex": (f"{bitfinex.API_URL}/conf/pub:info:tx:status,pub:map:tx:method,pub:map:currency:sym,"
                 "pub:map:currency:pool,pub:map:tx:method:currency,pub:map:currency:label"),
    "bitget": BITGET_URL,
    "coinbase": "https://api.exchange.coinbase.com/currencies",
    "coinw": "https://api.coinw.com/api/v1/public?command=returnCurrencies",
    "cryptocom": "https://crypto.com/fe-ex-api/common/supported_coins",
    "gate": "https://api.gateio.ws/api/v4/spot/currencies",
    "htx": "https://api.huobi.pro/v2/reference/currencies",
    "okx": "https://www.okx.com/v2/asset/currency/status",
    "upbit": "https://ccx.upbit.com/api/v1/status/network/wallet",
}


def response_data(payload, success_code):
    if str(payload.get("code")) != success_code:
        raise ValueError(f"unexpected currency response code {payload.get('code')!r}")
    return payload["data"]


def fee_networks(payload):
    for coin in payload["currencies"]:
        chains = coin["chains"]
        names = Counter(c.get("network") or c.get("chain_name") for c in chains)
        for chain in chains:
            name = chain.get("network") or chain.get("chain_name")
            if name and names[name] > 1 and chain.get("chain_id"):
                name = f"{name} ({chain['chain_id']})"
            name = name or chain.get("chain_id")
            yield coin["currency"], name, chain.get("is_deposit_enabled"), chain.get("is_withdraw_enabled")


def bitfinex_networks(payload):
    statuses, methods, symbols, protocols, route_codes, labels = bitfinex.extract_config(payload, 6)
    flags = {method: (deposit, withdraw) for method, deposit, withdraw, *_ in statuses}
    aliases = bitfinex.currency_map(symbols)
    underlying = bitfinex.currency_map(protocols)
    codes = dict(route_codes)
    names = dict(labels)
    for method, currencies in methods:
        if method == "WIRE":
            continue
        for coin in currencies:
            # USE and USDT2ETH both settle UST on Ethereum, but have independent flags.
            native = codes.get(method, [])
            network = method
            if len(native) == 1:
                code = native[0]
                label_code = underlying.get(code, code) if code == coin else code
                network = names.get(label_code, label_code)
            yield aliases.get(coin, coin), network, *flags.get(method, (None, None))


def public_networks(exchange, payload):
    if exchange == "bitfinex":
        yield from bitfinex_networks(payload)
    elif exchange == "binance":
        for coin in response_data(payload, "000000"):
            for chain in coin.get("networkList") or []:
                yield (coin["coin"], chain.get("name") or chain["network"],
                       chain.get("depositEnable"), chain.get("withdrawEnable"))
    elif exchange == "bitget":
        for coin in bitget_coins(payload):
            for chain in coin.get("chains") or []:
                yield coin["coin"], chain["chain"], chain.get("rechargeable"), chain.get("withdrawable")
    elif exchange == "cryptocom":
        for coin, data in response_data(payload, "0")["symbols"].items():
            for chain in data["networks"]:
                yield (coin, chain.get("networkDisplayName") or chain["network"],
                       chain.get("deposit_open"), chain.get("withdraw_open"))
    elif exchange == "gate":
        enabled = {True: False, False: True}
        for coin in payload:
            for chain in coin.get("chains") or []:
                yield (coin["currency"], chain["name"], enabled.get(transfer_enabled(chain.get("deposit_disabled"))),
                       enabled.get(transfer_enabled(chain.get("withdraw_disabled"))))
    elif exchange == "htx":
        enabled = {"allowed": True, "prohibited": False}
        for coin in response_data(payload, "200"):
            for chain in coin.get("chains") or []:
                yield (coin["currency"], chain.get("displayName") or chain["chain"],
                       enabled.get(chain.get("depositStatus")), enabled.get(chain.get("withdrawStatus")))
    elif exchange == "okx":
        for coin in payload:
            symbol = coin["symbol"]
            for key in ("subCurrencyList", "depositSubCurrencyList", "withdrawSubCurrencyList"):
                for chain in coin.get(key) or []:
                    yield (symbol, chain["symbol"].removeprefix(symbol + "-"),
                           chain.get("rechargeable"), chain.get("withdrawable"))
    elif exchange == "upbit":
        directions = {"working": (True, True), "deposit_only": (True, False),
                      "withdraw_only": (False, True), "paused": (False, False), "unsupported": (False, False)}
        for coin in payload:
            yield (coin["currency"], coin.get("network_name") or coin["net_type"],
                   *directions.get(coin.get("wallet_state"), (None, None)))
    elif exchange == "coinbase":
        for coin in payload:
            for chain in coin.get("supported_networks") or []:
                # The network's overall online status does not distinguish directions.
                yield coin["id"], chain.get("name") or chain["id"], None, None
    elif exchange == "coinw":
        for coin in response_data(payload, "200").values():
            # A coin-wide suspension closes every route. An enabled coin
            # does not confirm that any particular network is available.
            deposit = False if transfer_enabled(coin.get("recharge")) is False else None
            withdraw = False if transfer_enabled(coin.get("withDraw")) is False else None
            for name in (coin.get("chain") or "").split("@"):
                yield coin["symbol"], name, deposit, withdraw


async def okx_currencies(timeout):
    rows = []
    seen = set()
    for page in range(1, 101):
        payload = await fetch_json(f"{PUBLIC_URLS['okx']}?page={page}", timeout)
        batch = response_data(payload, "0")
        if not isinstance(batch, list):
            raise ValueError("invalid OKX currency page")
        rows.extend(batch)
        if len(batch) < (30 if page == 1 else 20):
            return rows
        symbols = {row["symbol"] for row in batch}
        if symbols <= seen:
            raise ValueError("repeated OKX currency page")
        seen.update(symbols)
    raise ValueError("OKX currency pagination limit reached")


def index_networks(rows, bases):
    assets = {}
    for currency, network, deposit, withdraw in rows:
        base = normalize_text(currency)
        if base not in bases or not isinstance(network, str) or not network.strip():
            continue
        routes = assets.setdefault(base, {})
        flags = {"deposit": transfer_enabled(deposit), "withdraw": transfer_enabled(withdraw)}
        name = network.strip()
        if name in routes:
            # Conflicting observations for an indistinguishable route are unknown.
            flags = {k: v if routes[name][k] == v else None for k, v in flags.items()}
        routes[name] = flags
    return {base: dict(sorted(routes.items())) for base, routes in sorted(assets.items())}


async def collect_transfer_networks(spot, currency_payloads, timeout):
    listed = defaultdict(set)
    for pair in spot["pairs"]:
        for venue in pair["venues"]:
            listed[venue["exchange"]].add(pair["base_asset"])

    async def collect(exchange, bases):
        if exchange in ("bybit", "kucoin", "mexc"):
            payload = currency_payloads.get(exchange)
            if not payload or payload.get("exchange") != exchange:
                return None
            return {"as_of": payload["generated_at"], "assets": index_networks(fee_networks(payload), bases)}
        if exchange == "okx":
            payload = await okx_currencies(timeout)
        elif exchange == "bitget" and exchange in currency_payloads:
            payload = currency_payloads[exchange]
        elif exchange not in PUBLIC_URLS:
            return None
        else:
            payload = await fetch_json(PUBLIC_URLS[exchange], timeout)
        return {"as_of": generated_at_utc(), "assets": index_networks(public_networks(exchange, payload), bases)}

    snapshots = await asyncio.gather(*(collect(ex, bases) for ex, bases in listed.items()), return_exceptions=True)
    by_exchange = {}
    for exchange, snapshot in zip(listed, snapshots):
        if isinstance(snapshot, Exception):
            print(f"{exchange} transfer networks unavailable: {snapshot}")
        elif snapshot is not None:
            by_exchange[exchange] = snapshot
    return dict(sorted(by_exchange.items()))
