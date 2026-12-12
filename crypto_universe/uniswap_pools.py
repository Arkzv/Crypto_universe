"""Daily positive-volume V2, V3 and V4 pools from Uniswap Explore."""

from __future__ import annotations

import asyncio
from functools import partial

from .dex_pools import (
    CHAINS, EVM_POOL_ID, MAX_PAGES, MAX_RPM,
    Explorer, PoolFeed, collect_snapshot, match_tokens, number, run_cli, save_snapshot,
)

DEX = "Uniswap"
POOLS_URL = "https://entry-gateway.backend-prod.api.uniswap.org/data.v2.DataApiService/ListPools"
EVM_CHAINS = {
    1, 10, 56, 130, 137, 143, 196, 324, 480, 1868, 4326, 4663, 5042, 8453,
    42161, 42220, 43114, 57073, 59144, 7777777,
}
PROTOCOLS = {f"PROTOCOL_VERSION_{version}": version for version in ("V2", "V3", "V4")}


async def pool_pages(explorer, chains):
    # Skip Explore's featured-pool TVL/discovery thresholds, keeping spam filtering.
    query = {
        "chainIds": sorted(chains),
        "sort": {"orderBy": "POOLS_ORDER_BY_VOLUME_1D", "ascending": False},
        "filter": {"includeSpam": False, "applyTopLevelFilters": False},
    }
    page = {"pageSize": 100}
    seen = set()
    for _ in range(MAX_PAGES):
        payload = await explorer.request(POOLS_URL, json_body={**query, "page": page})
        # The protobuf JSON response omits the repeated field for an empty listing.
        if payload == {"page": {}}:
            return
        rows = payload["pools"]
        if not isinstance(rows, list):
            raise ValueError("invalid Uniswap pool page")
        yield rows
        cursor = payload.get("page", {}).get("nextPageToken")
        if cursor is None or (rows and number(rows[-1]["stats"].get("volume1d")) == 0):
            return
        if not rows or not isinstance(cursor, str) or not cursor or cursor in seen:
            raise ValueError("invalid or repeated Uniswap pool cursor")
        seen.add(cursor)
        page = {"pageSize": 100, "pageToken": cursor}
    raise ValueError("Uniswap pagination limit reached")


def read_pool(row, by_address, usdt_rates):
    pool = row["pool"]
    stats = row["stats"]
    chain = pool["chainId"]
    if type(chain) is not int or chain not in EVM_CHAINS:
        raise ValueError("unexpected Uniswap chain")
    volume = number(stats.get("volume1d"))
    if volume == 0:
        return chain, set(), None
    tokens = pool["token0"], pool["token1"]
    if any(token.get("chainId", chain) != chain for token in tokens):
        raise ValueError("pool token on wrong chain")
    addresses, bases = match_tokens(chain, tokens, "address", by_address)
    if not bases or volume is None:
        return chain, bases, None

    version = PROTOCOLS[pool["protocolVersion"]]
    pool_id = pool["poolId"]
    if not EVM_POOL_ID.fullmatch(pool_id) or len(pool_id) != (66 if version == "V4" else 42):
        raise ValueError("invalid Uniswap pool ID")
    pool_id = pool_id.lower()
    # V4's effective fee includes the protocol fee. Dynamic pools use a flag in feeTier.
    dynamic = pool.get("isDynamicFee") is True or pool.get("feeTier") == 0x800000
    fee = number(pool.get("effectiveFee", pool.get("feeTier")))
    slug, display, _ = CHAINS[chain]
    if chain == 56:
        slug = "bnb"
    return chain, bases, {
        "chain": display, "pool_id": pool_id,
        "token0": tokens[0].get("symbol") or addresses[0], "token1": tokens[1].get("symbol") or addresses[1],
        "pool_type": version, "fee_percent": None if dynamic or fee is None else fee / 10_000,
        "dynamic_fee": dynamic, "volume_24h_usdt": volume, "tvl_usd": number(stats.get("tvl")),
        "url": f"https://app.uniswap.org/explore/pools/{slug}/{pool_id}",
    }


async def collect_pools(spot, fee_payloads, timeout_seconds=20, requests_per_minute=MAX_RPM):
    explorer = Explorer(timeout_seconds, requests_per_minute, dex=DEX)
    return await collect_snapshot(spot, fee_payloads, explorer, [PoolFeed(DEX, EVM_CHAINS, pool_pages, read_pool)])


save_pools = partial(save_snapshot, dex=DEX)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_cli(DEX, collect_pools)))
