"""Active Aero pools from the LpSugar contracts used by app.aero.xyz."""

from __future__ import annotations

import asyncio
import re
from functools import partial
from urllib.parse import urlencode

try:
    from Crypto.Hash import keccak
except ImportError:
    keccak = None

from .dex_pools import (
    CHAINS, MAX_PAGES, MAX_RPM, Explorer, PoolFeed, collect_snapshot, match_tokens,
    number, run_cli, save_snapshot, token_rate,
)

DEX = "Aero"
# Public RPC and the Aero LpSugar deployment on each chain.
DEPLOYMENTS = {
    8453: ("https://mainnet.base.org", "0x082965f28c1aF8c7e236F8A8909596B01D8C6e72"),
    10: ("https://mainnet.optimism.io", "0x81538A32F7C98796132dE4F700EAbDbE773BE5BE"),
    42161: ("https://arb1.arbitrum.io/rpc", "0x52B6F22bcFfA44fb52c532892F08cF842fadBC15"),
    1: ("https://ethereum-rpc.publicnode.com", "0x5Abf49C0d418C626685BaC92Cf8C20BB920fE23A"),
    57073: ("https://rpc-gel.inkonchain.com", "0x624dF05C4584c1CfC1cb22f4B205AF9E08eBd5d4"),
    4663: ("https://rpc.mainnet.chain.robinhood.com", "0x548245396B5a74c416590580434b9E4bc4CFe3b6"),
    5042: ("https://rpc.mainnet.arc.io", "0x7b308986982153940A8c6B346730121fA83e682a"),
    99901: ("https://rpc.elysium.kinetiq.xyz", "0xB1d0DFFe6260982164B53EdAcD3ccd58B081889d"),
}
COUNT = "0x06661abd"   # count()
ALL = "0x814b0f0c"     # all(uint256 limit, uint256 offset, uint48 window, uint8 filter)
TOKENS = "0xe10ef5e8"  # tokens(uint256 limit, uint256 offset, uint8 filter, address[] addresses)
PAGE_SIZE = 100
DAY = 86400


def pool_url(chain, pool_id):
    # Aero's detail route compares the entire EIP-55 address case-sensitively.
    # Without Keccak, its liquidity page can still select this exact pool.
    if keccak is None:
        query = urlencode({"chainIds": f"[{chain}]", "query": pool_id})
        return f"https://app.aero.xyz/liquidity/pools?{query}"
    raw = pool_id[2:]
    digest = keccak.new(digest_bits=256, data=raw.encode("ascii")).hexdigest()
    checksum = "".join(c.upper() if int(h, 16) >= 8 else c for c, h in zip(raw, digest))
    return f"https://app.aero.xyz/pools/{chain}-0x{checksum}"


async def rpc(explorer, chain, method, params):
    payload = await explorer.request(DEPLOYMENTS[chain][0], json_body={
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
    })
    if "error" in payload:
        raise ValueError(f"{method}: {payload['error']}")
    result = payload.get("result")
    if not isinstance(result, str) or not re.fullmatch(r"0x[0-9a-fA-F]+", result):
        raise ValueError(f"invalid {method} result")
    return result


async def call(explorer, chain, block, selector, *args):
    data = selector + "".join(f"{arg:064x}" for arg in args)
    result = await rpc(explorer, chain, "eth_call", [{"to": DEPLOYMENTS[chain][1], "data": data}, block])
    return bytes.fromhex(result[2:])


def word(data, index, *, signed=False):
    return int.from_bytes(data[index * 32:(index + 1) * 32], signed=signed)


def address(data, index):
    value = word(data, index)
    if not 0 < value < 2 ** 160:
        raise ValueError("invalid Aero contract address")
    return f"0x{value:040x}"


def records(data, count, head_words):
    """Decode the ABI offsets of Lp[] or Token[]. Both have symbol as field 1."""
    if len(data) % 32 or word(data, 0) != 32 or word(data, 1) != count:
        raise ValueError("invalid Aero page or unexpected record count")
    # Offsets are relative to the first word after the array length.
    offsets = [64 + word(data, i + 2) for i in range(count)] + [len(data)]
    if offsets[0] != 64 + count * 32:
        raise ValueError("invalid Aero array offset")
    for start, end in zip(offsets, offsets[1:]):
        row = data[start:end]
        if (end > len(data) or end % 32 or len(row) < (head_words + 1) * 32
                or word(row, 1) != head_words * 32):
            raise ValueError("invalid Aero record layout")
        yield row


def decode_pool(row):
    # Lp.poolType is signed. The two windowVolume fields are in raw token units.
    return {
        "pool_id": address(row, 0), "type": word(row, 4, signed=True), "sqrt_price_x96": word(row, 6),
        "addresses": (address(row, 7), address(row, 10)),
        "reserves": (word(row, 8), word(row, 11)), "fee": word(row, 21),
        "window": word(row, 28) - word(row, 27),
        "volumes": (word(row, 32), word(row, 33)),
    }


async def pool_pages(explorer, chains):
    chain, = chains
    # Pin all pages and token metadata to the same block and rolling window.
    block = await rpc(explorer, chain, "eth_blockNumber", [])
    read = partial(call, explorer, chain, block)
    raw_count = await read(COUNT)
    count = int.from_bytes(raw_count)
    if len(raw_count) != 32 or count > PAGE_SIZE * MAX_PAGES:
        raise ValueError("invalid Aero pool count or pagination limit reached")
    tokens = {}
    seen = set()
    for offset in range(0, count, PAGE_SIZE):
        size = min(PAGE_SIZE, count - offset)
        data = await read(ALL, size, offset, DAY, 0)
        active = []
        for record in records(data, size, 40):
            pool = decode_pool(record)
            if pool["pool_id"] in seen:
                raise ValueError("repeated Aero pool in listing")
            seen.add(pool["pool_id"])
            if any(pool["volumes"]):
                active.append(pool)
        missing = sorted({a for pool in active for a in pool["addresses"]} - tokens.keys())
        if missing:
            # A zero limit requests just the explicit address array, with no catalog rows.
            data = await read(TOKENS, 0, 0, 0, 128, len(missing), *(int(a, 16) for a in missing))
            for record in records(data, len(missing), 8):
                addr = address(record, 0)
                length, decimals = word(record, 8), word(record, 3)
                if length > len(record) - 9 * 32 or decimals > 255:
                    raise ValueError("invalid Aero token metadata")
                symbol = record[9 * 32:9 * 32 + length].decode(errors="replace")
                tokens[addr] = {"address": addr, "symbol": symbol or addr, "decimals": decimals}
        yield [{**pool, "chain": chain, "tokens": [tokens[a] for a in pool["addresses"]]} for pool in active]


def estimate_tvl(row, units, rates):
    """Value both reserves. Use the pool's marginal price only for a missing side."""
    if not any(rates):
        return None
    r0, r1 = row["reserves"]
    # Work in raw units, as used by sqrtPriceX96 and the reserve balances.
    p0, p1 = (rate / unit if rate else None for rate, unit in zip(rates, units))
    if not (p0 and p1):
        if row["type"] > 0:
            ratio = row["sqrt_price_x96"] ** 2 / 2 ** 192
        elif not r0 or not r1:
            return None
        elif row["type"] == -1:
            ratio = r1 / r0
        else:
            # Stable pools use x³y + xy³ with decimal-normalized reserves.
            x, y = r0 * units[1], r1 * units[0]
            ratio = r1 * (3*x*x + y*y) / (r0 * (x*x + 3*y*y))
        if not ratio:
            return None
        if p0:
            p1 = p0 / ratio
        else:
            p0 = p1 * ratio
    return number(r0 * p0 + r1 * p1)


def read_pool(row, by_address, usdt_rates):
    chain, tokens = row["chain"], row["tokens"]
    addresses, bases = match_tokens(chain, tokens, "address", by_address)
    if not bases or not any(row["volumes"]):
        return chain, set(), None
    if not 0 < row["window"] <= DAY:
        return chain, bases, None
    kind = row["type"]
    pool_type = f"Slipstream CL{kind}" if kind > 0 else {-1: "Basic Volatile", 0: "Basic Stable"}[kind]
    rates = [token_rate(chain, a, by_address, usdt_rates) for a in addresses]
    units = [10 ** t["decimals"] for t in tokens]
    volumes = [v / unit for v, unit in zip(row["volumes"], units)]
    # Each swap is recorded on both sides. Average the priced sides to count it once.
    values = [v * rate for v, rate in zip(volumes, rates) if v and rate]
    volume = number(sum(values) / len(values)) if values else None
    pool_id = row["pool_id"]
    pool = {
        "chain": CHAINS[chain][1], "pool_id": pool_id,
        "token0": tokens[0]["symbol"], "token1": tokens[1]["symbol"],
        "pool_type": pool_type, "fee_percent": row["fee"] / (10_000 if kind > 0 else 100),
        "dynamic_fee": None, "volume_24h_usdt": volume,
        "tvl_usd": estimate_tvl(row, units, rates), "tvl_estimated": True,
        "url": pool_url(chain, pool_id),
    }
    if not volume:
        side = 1 if volumes[1] else 0
        pool.update(volume_24h_quote=volumes[side], volume_quote_symbol=tokens[side]["symbol"])
    return chain, bases, pool


async def collect_pools(spot, fee_payloads, timeout_seconds=20, requests_per_minute=MAX_RPM):
    explorer = Explorer(timeout_seconds, requests_per_minute, dex=DEX)
    feeds = [PoolFeed(CHAINS[chain][1], {chain}, pool_pages, read_pool) for chain in DEPLOYMENTS]
    return await collect_snapshot(spot, fee_payloads, explorer, feeds)


save_pools = partial(save_snapshot, dex=DEX)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_cli(DEX, collect_pools)))
