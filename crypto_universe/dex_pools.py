"""Shared token matching, rate limiting, coverage and snapshots for DEX pool listings."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import tempfile
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError

from .common import fetch_json, fetch_json_sync, generated_at_utc, today_output_dir
from .spot_universe_bitget import COINS_URL as BITGET_URL

FEE_EXCHANGES = ("bybit", "kucoin", "mexc")
# Network slug, display name and withdrawal-network aliases. Uniswap uses bnb for BSC.
CHAINS = {
    56: ("bsc", "BNB Chain", ("BSC", "BEP20")),
    1: ("ethereum", "Ethereum", ("ETH", "ERC20", "ETHEREUM")),
    8453: ("base", "Base", ("BASE",)),
    42161: ("arbitrum", "Arbitrum One", ("ARB", "ARBI", "ARBITRUM", "ARBITRUMONE")),
    324: ("zksync", "ZKsync Era", ("ZKSYNCERA", "ZKS20", "ZKV2")),
    204: ("opbnb", "opBNB", ("OPBNB",)),
    59144: ("linea", "Linea", ("LINEA",)),
    143: ("monad", "Monad", ("MONAD",)),
    4663: ("robinhood", "Robinhood", ("ROBINHOOD",)),
    5042: ("arc", "Arc", ("ARC",)),
    10: ("optimism", "Optimism", ("OP", "OPTIMISM")),
    130: ("unichain", "Unichain", ("UNICHAIN",)),
    137: ("polygon", "Polygon", ("MATIC", "POLYGON", "POLYGON POS")),
    196: ("xlayer", "X Layer", ("XLAYER",)),
    480: ("worldchain", "World Chain", ("WORLDCHAIN", "WORLD CHAIN", "WLD")),
    1868: ("soneium", "Soneium", ("SONEIUM",)),
    4326: ("megaeth", "MegaETH", ("MEGAETH", "MEGA")),
    42220: ("celo", "Celo", ("CELO",)),
    43114: ("avalanche", "Avalanche", ("AVAX_CCHAIN", "AVAXC-CHAIN", "AVAX C-CHAIN", "CAVAX")),
    57073: ("ink", "Ink", ("INK",)),
    7777777: ("zora", "Zora", ("ZORA",)),
    99901: ("elysium", "Elysium", ("ELYSIUM",)),
    8000001001: ("sol", "Solana", ("SOL", "SOLANA")),
}
SOL = 8000001001
NETWORK_IDS = {name: cid for cid, (_, _, names) in CHAINS.items() for name in names}
ZERO = "0x" + "0" * 40
# Canonical wrapped native contracts, scoped to each exchange's networks.
WRAPPED_NATIVE = {
    56: ("BNB", "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"),
    204: ("BNB", "0x4200000000000000000000000000000000000006"),
    1: ("ETH", "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"),
    42161: ("ETH", "0x82af49447d8a07e3bd95bd0d56f35241523fbab1"),
    324: ("ETH", "0x5aea5775959fbc2557cc8789bc1bf90a239d9a91"),
    59144: ("ETH", "0xe5d7c2a44ffddf6b295a15c148167daaaf5cf34f"),
    4663: ("ETH", "0x0bd7d308f8e1639fab988df18a8011f41eacad73"),
    143: ("MON", "0x3bd359c1119da7da1d913d1c4d2b7c461115433a"),
    5042: ("USDC", "0x3600000000000000000000000000000000000000"),
    99901: ("HYPE", "0xba876237b0f021a6c6d852d6c26e107997cc5e81"),
    137: ("POL", "0x0d500b1d8e8ef31e21c99d1db9a6444d3adf1270"),
    196: ("OKB", "0xe538905cf8410324e03a5a23c1c177a474d59b2b"),
    42220: ("CELO", "0x471ece3750da237f93b8e339c536989b8978a438"),
    43114: ("AVAX", "0xb31f66aa3c1e785363f0875a1b74e27b85fd66c7"),
    **{chain: ("ETH", "0x4200000000000000000000000000000000000006")
       for chain in (10, 130, 480, 1868, 4326, 8453, 57073, 7777777)},
    SOL: ("SOL", "So11111111111111111111111111111111111111112"),
}
EVM_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
EVM_POOL_ID = re.compile(r"0x(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
SOL_ADDRESS = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
MAX_RPM = 50
MAX_PAGES = 2500


def retry_after(value):
    if not value:
        return 0
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return 0


def cooldown(headers, *, throttled=False):
    headers = {name.lower(): value for name, value in (headers or {}).items()}
    delay = retry_after(headers.get("retry-after"))
    remaining = headers.get("ratelimit-remaining", headers.get("x-ratelimit-remaining"))
    if throttled or remaining == "0":
        reset = number(headers.get("ratelimit-reset", headers.get("x-ratelimit-reset")))
        if reset is not None:
            if reset > 1_000_000_000:
                reset = max(0, reset - time.time())
            delay = max(delay, reset)
        elif not delay and remaining == "0":
            delay = 60
    return delay


class Explorer:
    """A single sequential request stream per DEX, including all retries."""

    def __init__(self, timeout_seconds, requests_per_minute=MAX_RPM, *, dex):
        if not 0 < requests_per_minute <= MAX_RPM:
            raise ValueError(f"{dex} requests/minute must be > 0 and <= {MAX_RPM}")
        self.dex = dex
        self.timeout = timeout_seconds
        self.interval = 60 / requests_per_minute
        self.next_request = 0.0
        self.stopped = None
        self._lock = asyncio.Lock()

    def _fetch_page(self, url, headers, body):
        # Executor queue time must not count towards the interval between sends.
        self.next_request = time.monotonic() + self.interval
        return fetch_json_sync(url, self.timeout, response_headers=headers, json_body=body)

    async def request(self, url, *, json_body=None):
        async with self._lock:
            return await self._request_with_retries(url, json_body)

    async def _request_with_retries(self, url, body):
        if self.stopped:
            raise RuntimeError(self.stopped)
        for attempt in range(3):
            await asyncio.sleep(max(0, self.next_request - time.monotonic()))
            try:
                headers = {}
                page = await asyncio.to_thread(self._fetch_page, url, headers, body)
                delay = cooldown(headers)
                if delay > 120:
                    self.stopped = f"{self.dex} requested a cooldown longer than two minutes"
                self.next_request = max(self.next_request, time.monotonic() + delay)
                return page
            except HTTPError as exc:
                if exc.code not in {408, 429, 500, 502, 503, 504}:
                    raise
                delay = max(2 ** (attempt + 1), cooldown(exc.headers, throttled=exc.code == 429))
                if delay > 120 or (exc.code == 429 and attempt == 2):
                    self.stopped = f"HTTP {exc.code}, collection deferred after provider throttling"
                    raise RuntimeError(self.stopped) from exc
                if attempt == 2:
                    self.next_request = max(self.next_request, time.monotonic() + delay)
                    raise
            except (URLError, TimeoutError, ConnectionError, HTTPException):
                if attempt == 2:
                    raise
                delay = 2 ** (attempt + 1)
            self.next_request = max(self.next_request, time.monotonic() + delay)


def token_address(chain, value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if chain == SOL:
        return value if SOL_ADDRESS.fullmatch(value) else None
    return value.lower() if EVM_ADDRESS.fullmatch(value) else None


def address_index(listings, sources, chains):
    """An exchange can identify only a base it lists. Conflicts stay unresolved."""
    candidates = defaultdict(set)
    unsupported = set()
    supported = defaultdict(set)
    for exchange, rows in sources.items():
        for row in rows:
            base = str(row.get("coin" if exchange == "bitget" else "currency") or "").strip().upper()
            if exchange not in listings.get(base, ()):
                continue
            for chain_row in row.get("chains") or []:
                chain_name = chain_row.get("chain") if exchange == "bitget" else chain_row.get("chain_name")
                if not chain_name:
                    continue
                chain = NETWORK_IDS.get(chain_name.upper())
                if chain not in chains:
                    unsupported.add(base)
                    continue
                supported[base].add(chain)
                raw = chain_row.get("contractAddress") if exchange == "bitget" else chain_row.get("contract_address")
                address = token_address(chain, raw)
                if address and address != ZERO:
                    candidates[base, chain].add(address)

    for chain, (base, address) in WRAPPED_NATIVE.items():
        if chain in chains and base in listings:
            candidates[base, chain].add(address)
    by_address = defaultdict(set)
    networks = defaultdict(set)
    conflicts = set()
    for (base, chain), addresses in candidates.items():
        if len(addresses) > 1:
            conflicts.add(base)
            continue
        address, = addresses
        by_address[chain, address].add(base)
        networks[base].add(chain)
        if chain != SOL and WRAPPED_NATIVE.get(chain) == (base, address):
            by_address[chain, ZERO].add(base)
    missing = {base for base, ids in supported.items() if any((base, c) not in candidates for c in ids)}
    return by_address, networks, conflicts, missing, unsupported - supported.keys()


def currency_rows(data):
    if not isinstance(data, list):
        raise ValueError("expected a currency list")
    for row in data:
        if not isinstance(row, dict) or not isinstance(row.get("chains"), list):
            raise ValueError("invalid currency record")
        for chain in row["chains"]:
            if not isinstance(chain, dict) or not isinstance(chain.get("chain_name", chain.get("chain")), str):
                raise ValueError("invalid currency network")
    return data


def number(value):
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (ValueError, OverflowError, TypeError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def match_tokens(chain, tokens, key, by_address):
    addresses = [token_address(chain, token[key]) for token in tokens]
    if None in addresses:
        raise ValueError("invalid pool token address")
    bases = by_address.get((chain, addresses[0]), set()) | by_address.get((chain, addresses[1]), set())
    return addresses, bases


def token_rate(chain, address, by_address, usdt_rates):
    """Price only a verified contract, never a pool's self-reported ticker."""
    native = WRAPPED_NATIVE.get(chain)
    if native and address == native[1]:
        symbol = native[0]
    else:
        symbols = by_address.get((chain, address), set())
        if len(symbols) != 1:
            return None
        symbol, = symbols
    rate = number(1 if symbol == "USDT" else usdt_rates.get(symbol))
    return rate or None


@dataclass(frozen=True)
class PoolFeed:
    label: str
    chains: set[int]
    pages: Callable[[Explorer, set[int]], AsyncIterator[list[dict]]]
    read_pool: Callable[[dict, dict, dict], tuple[int, set[str], dict | None]]


async def collect_snapshot(spot, fee_payloads, explorer, feeds):
    chains = set().union(*(feed.chains for feed in feeds))
    listings = defaultdict(set)
    for pair in spot["pairs"]:
        listings[pair["base_asset"]].update(v["exchange"] for v in pair["venues"])
    exchanges = set(spot["exchanges"])
    errors = []
    failed_sources = set()
    sources = {}
    for exchange in FEE_EXCHANGES:
        if exchange not in exchanges:
            continue
        data = fee_payloads.get(exchange)
        try:
            if not isinstance(data, dict) or data.get("exchange") != exchange:
                raise ValueError("currency metadata unavailable")
            sources[exchange] = currency_rows(data.get("currencies"))
        except ValueError as exc:
            failed_sources.add(exchange)
            errors.append(f"{exchange} currency metadata: {exc}")
    if "bitget" in exchanges:
        try:
            result = (fee_payloads["bitget"] if "bitget" in fee_payloads
                      else await fetch_json(BITGET_URL, explorer.timeout))
            if result.get("code") != "00000":
                raise ValueError("invalid Bitget coins response")
            sources["bitget"] = currency_rows(result.get("data"))
        except (OSError, HTTPException, ValueError, TypeError, AttributeError) as exc:
            failed_sources.add("bitget")
            errors.append(f"Bitget currency metadata: {exc}")

    by_address, networks, conflicts, missing, unsupported = address_index(listings, sources, chains)
    pools = {}
    usdt_rates = spot.get("usdt_rates", {})
    pool_ids = defaultdict(set)
    incomplete = set()
    failed_chains = set()
    finished_chains = set()
    chains_needed = {chain for chain, _ in by_address}
    for feed in feeds:
        covered = chains_needed & feed.chains
        if not covered:
            continue
        invalid = 0
        try:
            async for rows in feed.pages(explorer, covered):
                for row in rows:
                    try:
                        chain, bases, pool = feed.read_pool(row, by_address, usdt_rates)
                    except (AttributeError, KeyError, ValueError, TypeError):
                        invalid += 1
                        continue
                    if not pool:
                        incomplete.update(bases)
                        continue
                    pool_key = f"{chain}:{pool['pool_id']}"
                    pools.setdefault(pool_key, pool)
                    for base in bases:
                        pool_ids[base].add(pool_key)
            if invalid:
                raise ValueError(f"{invalid} unclassifiable pool rows")
            finished_chains.update(covered)
        except (OSError, HTTPException, RuntimeError, ValueError, AttributeError, KeyError, TypeError) as exc:
            errors.append(f"{feed.label} pool listing: {exc}")
            failed_chains.update(covered)

    assets = {}
    for base, venues in sorted(listings.items()):
        ids = sorted(pool_ids[base], key=lambda key: (pools[key]["volume_24h_usdt"] is None,
                                                       -(pools[key]["volume_24h_usdt"] or 0), key))
        checked = networks[base] & finished_chains
        issues = venues & failed_sources or networks[base] & failed_chains or base in incomplete
        if issues:
            status = "partial" if ids or checked else "error"
        elif base in conflicts:
            status = "partial" if checked else "ambiguous"
        elif base in missing:
            status = "partial" if checked else "unresolved"
        elif checked:
            status = "ok"
        else:
            status = "unsupported" if base in unsupported else "unresolved"
        assets[base] = {"status": status, "pool_ids": ids}
        if checked:
            assets[base]["checked_networks"] = sorted(CHAINS[c][1] for c in checked)
    if incomplete:
        errors.append(f"24h turnover missing or invalid for pools matching {len(incomplete)} assets")
    status = "ok"
    if errors:
        status = "partial" if finished_chains or pools else "error"
    return {
        "schema_version": 1, "generated_at": generated_at_utc(), "spot_generated_at": spot["generated_at"],
        "collection_status": status, "errors": errors,
        "dex": explorer.dex, "networks": [config[1] for c, config in CHAINS.items() if c in chains],
        "assets": assets, "pools": dict(sorted(pools.items())),
    }


def save_snapshot(payload, directory, indent, *, dex):
    path = directory / f"{dex.lower()}_pools.json"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as out:
        tmp = Path(out.name)
        try:
            json.dump(payload, out, indent=indent, allow_nan=False)
            out.write("\n")
            out.close()
            tmp.chmod(0o644)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    print(f"{dex}: {len(payload['pools'])} active pools ({payload['collection_status']}) in {path}")
    for error in payload["errors"]:
        print(f"{dex}: {error}")


def add_rate_argument(parser, dex):
    parser.add_argument(f"--{dex.lower()}-requests-per-minute", type=int, default=MAX_RPM,
                        choices=range(1, MAX_RPM + 1), metavar=f"1..{MAX_RPM}",
                        help=f"Maximum serial {dex} Explorer requests per minute, including retries")


async def run_cli(dex, collect_pools):
    parser = argparse.ArgumentParser(description=f"Collect active {dex} pools for the saved spot universe")
    parser.add_argument("--output-dir", type=Path, default=today_output_dir(),
                        help="Directory containing spot and withdrawal snapshots")
    parser.add_argument("--timeout-seconds", type=float, default=20)
    parser.add_argument("--indent", type=int, default=2)
    add_rate_argument(parser, dex)
    args = parser.parse_args()
    if args.timeout_seconds <= 0 or args.indent < 0:
        parser.error("timeout must be positive and indentation must be nonnegative")
    directory = args.output_dir
    spot = json.loads((directory / "spot_universe_combined.json").read_text())
    fees = {}
    for exchange in FEE_EXCHANGES:
        path = directory / f"crypto_withdrawal_fee_{exchange}.json"
        try:
            fees[exchange] = json.loads(path.read_text())
        except (OSError, ValueError):
            pass  # collect_pools reports missing or malformed metadata for in-scope venues.
    payload = await collect_pools(spot, fees, args.timeout_seconds, getattr(args, f"{dex.lower()}_requests_per_minute"))
    save_snapshot(payload, directory, args.indent, dex=dex)
    return int(payload["collection_status"] != "ok")
