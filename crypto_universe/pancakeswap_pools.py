"""Daily positive-volume PancakeSwap pools matched by chain and token address."""

from __future__ import annotations

import asyncio
from functools import partial
from urllib.parse import urlencode

from .dex_pools import (
    CHAINS, EVM_POOL_ID, MAX_PAGES, MAX_RPM, SOL, SOL_ADDRESS, WRAPPED_NATIVE,
    Explorer, PoolFeed, collect_snapshot, match_tokens, number, run_cli, save_snapshot,
)

DEX = "PancakeSwap"
EVM_CHAINS = {56, 1, 8453, 42161, 324, 204, 59144, 143, 4663, 5042}
EVM_URL = "https://explorer.pancakeswap.com/api/cached/pools/list"
SOL_URL = "https://sol-explorer.pancakeswap.com/api/cached/v1/pools/info/list"
PROTOCOLS = {
    "v2": "V2", "v3": "V3", "stable": "StableSwap", "infinityCl": "Infinity CL",
    "infinityBin": "Infinity Bin", "infinityStable": "Infinity StableSwap",
}


async def pool_pages(explorer, chains, *, solana):
    if solana:
        args = [("poolType", "concentrated"), ("poolSortField", "default"),
                ("order", "desc"), ("pageSize", 100)]
    else:
        args = [("protocols", name) for name in PROTOCOLS]
        args += [("chains", config[0]) for chain, config in CHAINS.items() if chain in chains]
        args.append(("orderBy", "volumeUSD24h"))
    cursor = None
    seen = set()
    for page in range(1, MAX_PAGES + 1):
        if solana:
            payload = await explorer.request(SOL_URL + "?" + urlencode([*args, ("page", page)]))
            page_info = payload["pagination"]
            if (payload.get("success") is not True or not isinstance(payload["data"], list)
                    or page_info["page"] != page or type(page_info["totalPages"]) is not int):
                raise ValueError("invalid Solana pool page")
            rows = payload["data"]
            yield rows
            if page >= page_info["totalPages"]:
                return
            if not rows:
                raise ValueError("empty intermediate Solana pool page")
        else:
            query = args if cursor is None else [*args, ("after", cursor)]
            payload = await explorer.request(EVM_URL + "?" + urlencode(query))
            rows = payload["rows"]
            if not isinstance(rows, list) or type(payload["hasNextPage"]) is not bool:
                raise ValueError("invalid EVM pool page")
            yield rows
            # The listing is sorted by descending 24h USD volume.
            if not payload["hasNextPage"] or (rows and number(rows[-1]["volumeUSD24h"]) == 0):
                return
            cursor = payload.get("endCursor")
            if not rows or not isinstance(cursor, str) or not cursor or cursor in seen:
                raise ValueError("invalid or repeated EVM pool cursor")
            seen.add(cursor)
    raise ValueError("PancakeSwap pagination limit reached")


def solana_quote_rate(mint, by_address, usdt_rates):
    if mint == WRAPPED_NATIVE[SOL][1]:
        symbol = "SOL"
    else:
        symbols = by_address.get((SOL, mint), set())
        if len(symbols) != 1:
            return None
        symbol, = symbols
    rate = number(1 if symbol == "USDT" else usdt_rates.get(symbol))
    return rate if rate else None


def read_pool(row, by_address, usdt_rates, *, solana):
    """Return the chain, matched bases and one pool, or raise if we can't classify a row."""
    chain = SOL if solana else row["chainId"]
    if not solana and chain not in EVM_CHAINS:
        raise ValueError(f"unexpected pool chain {chain!r}")
    volume = number(row["day"].get("volume") if solana else row.get("volumeUSD24h"))
    quote_volume = number(row["day"].get("volumeQuote")) if solana else None
    if (volume == 0 and not quote_volume) or (volume is None and quote_volume == 0):
        return chain, set(), None
    first, second = (row["mintA"], row["mintB"]) if solana else (row["token0"], row["token1"])
    key = "address" if solana else "id"
    addresses, bases = match_tokens(chain, (first, second), key, by_address)
    if not bases:
        return chain, set(), None
    if volume is None and not quote_volume:
        return chain, bases, None
    pool_id = row["id"]
    pattern = SOL_ADDRESS if solana else EVM_POOL_ID
    if not isinstance(pool_id, str) or not pattern.fullmatch(pool_id):
        raise ValueError("invalid pool ID")
    slug, display, _ = CHAINS[chain]
    if solana:
        pool_type = "V3"
        fee = number(row.get("feeRate"))
        fee_percent = None if fee is None else fee * 100
        dynamic = False
    else:
        pool_id = pool_id.lower()
        pool_type = PROTOCOLS[row["protocol"]]
        dynamic = row.get("isDynamicFee") is True
        fee = number(row.get("feeTier"))
        # StableSwap's list response uses zero even for fee-bearing pools.
        if row["protocol"] == "stable" and fee == 0:
            fee = None
        fee_percent = None if dynamic or fee is None else fee / 10_000
    native_turnover = {}
    if not volume and quote_volume:
        rate = solana_quote_rate(addresses[1], by_address, usdt_rates)
        volume = (number(quote_volume * rate) or None) if rate else None
        native_turnover = {"volume_24h_quote": quote_volume,
                           "volume_quote_symbol": second.get("symbol") or addresses[1]}
    return chain, bases, {
        "chain": display, "pool_id": pool_id,
        "token0": first.get("symbol") or addresses[0], "token1": second.get("symbol") or addresses[1],
        "pool_type": pool_type, "fee_percent": fee_percent, "dynamic_fee": dynamic,
        "volume_24h_usdt": volume, "tvl_usd": number(row.get("tvl") if solana else row.get("tvlUSD")),
        **native_turnover,
        "url": f"https://pancakeswap.finance/liquidity/pool/{slug}/{pool_id}",
    }


async def collect_pools(spot, fee_payloads, timeout_seconds=20, requests_per_minute=MAX_RPM):
    explorer = Explorer(timeout_seconds, requests_per_minute, dex=DEX)
    feeds = [
        PoolFeed("EVM", EVM_CHAINS, partial(pool_pages, solana=False), partial(read_pool, solana=False)),
        PoolFeed("Solana", {SOL}, partial(pool_pages, solana=True), partial(read_pool, solana=True)),
    ]
    return await collect_snapshot(spot, fee_payloads, explorer, feeds)


save_pools = partial(save_snapshot, dex=DEX)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_cli(DEX, collect_pools)))
