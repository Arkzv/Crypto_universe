import json
import unittest
from io import BytesIO
from unittest.mock import AsyncMock, patch

from crypto_universe import dex_pools as dex, uniswap_pools as uni


def addr(i):
    return f"0x{i:040x}"


def pool(volume, *, chain=1, version="V3", pid=42, first=1, second=2, **fields):
    return {
        "pool": {
            "chainId": chain, "poolId": f"0x{pid:064x}" if version == "V4" else addr(pid),
            "protocolVersion": f"PROTOCOL_VERSION_{version}",
            "token0": {"address": addr(first), "symbol": "A"},
            "token1": {"address": addr(second), "symbol": "B"},
            "feeTier": 3000, **fields,
        },
        "stats": {"volume1d": volume, "tvl": 9000},
    }


def page(*rows, cursor=None):
    return {"pools": list(rows), "page": {"nextPageToken": cursor} if cursor else {}}


class UniswapTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.spot = {
            "generated_at": "spot-time", "exchanges": ["mexc"],
            "pairs": [{"base_asset": base, "venues": [{"exchange": "mexc"}]} for base in ("A", "B", "C", "D")],
        }
        self.fees = {"mexc": {"exchange": "mexc", "currencies": [
            {"currency": base, "chains": [{"chain_name": chain, "contract_address": addr(i)}]}
            for base, chain, i in [("A", "ERC20", 1), ("B", "ETH", 2), ("C", "MATIC", 1), ("D", "SOL", 3)]
        ]}}

    async def test_real_request_format_and_empty_lookup(self):
        response = BytesIO(b'{"page":{}}')
        response.headers = {}
        with patch("urllib.request.urlopen", return_value=response) as urlopen:
            data = await uni.collect_pools(self.spot, self.fees)
        request, = urlopen.call_args.args
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, uni.POOLS_URL)
        self.assertEqual(request.get_header("Content-type"), "application/json")
        query = json.loads(request.data)
        self.assertEqual(query["chainIds"], [1, 137])
        self.assertEqual(query["sort"], {"orderBy": "POOLS_ORDER_BY_VOLUME_1D", "ascending": False})
        self.assertEqual(query["page"], {"pageSize": 100})
        self.assertEqual(data["dex"], "Uniswap")
        self.assertEqual(data["spot_generated_at"], "spot-time")
        self.assertEqual(data["assets"]["A"]["status"], "ok")
        self.assertEqual(data["assets"]["D"]["status"], "unsupported")
        self.assertFalse(data["pools"])

    async def test_paginated_versions_both_tokens_chain_scoping_and_deduplication(self):
        pages = [
            page(pool(100, version="V2"), pool(70, chain=137), cursor="next"),
            page(pool(70, chain=137), pool(50, version="V4", effectiveFee=625, feeTier=500),
                 pool(25, pid=44, version="V4", first=8, isDynamicFee=True, feeTier=0x800000),
                 pool(10, pid=45, first=3, second=4), pool(0, pid=46), cursor="unused"),
        ]
        with patch.object(dex.Explorer, "request", AsyncMock(side_effect=pages)) as send:
            data = await uni.collect_pools(self.spot, self.fees)
        self.assertEqual(send.await_count, 2)
        self.assertEqual(send.await_args.kwargs["json_body"]["page"]["pageToken"], "next")
        self.assertEqual(data["collection_status"], "ok")
        self.assertEqual(len(data["pools"]), 4)
        a, b, c = [data["assets"][base]["pool_ids"] for base in "ABC"]
        self.assertEqual(a, b[:2])
        self.assertEqual(c, [f"137:{addr(42)}"])
        v2, v4, dynamic = [data["pools"][key] for key in b]
        self.assertEqual(v2["fee_percent"], 0.3)
        self.assertEqual(v2["tvl_usd"], 9000)
        self.assertEqual(v4["pool_type"], "V4")
        self.assertEqual(v4["fee_percent"], 0.0625)
        self.assertEqual(v4["url"], f"https://app.uniswap.org/explore/pools/ethereum/0x{42:064x}")
        self.assertTrue(dynamic["dynamic_fee"])
        self.assertIsNone(dynamic["fee_percent"])
        self.assertEqual(dynamic["volume_24h_usdt"], 25)

    async def test_native_and_wrapped_tokens_only_on_matching_chain(self):
        self.spot["pairs"].append({"base_asset": "BNB", "venues": [{"exchange": "mexc"}]})
        wrapped = {"address": dex.WRAPPED_NATIVE[56][1], "symbol": "WBNB"}
        rows = page(pool(3, chain=56, token0=wrapped), pool(2, version="V4", chain=56, first=0),
                    pool(1, chain=1, token0=wrapped, second=10))
        with patch.object(dex.Explorer, "request", AsyncMock(return_value=rows)):
            data = await uni.collect_pools(self.spot, self.fees)
        ids = data["assets"]["BNB"]["pool_ids"]
        self.assertEqual(len(ids), 2)
        self.assertTrue(all("/pools/bnb/" in data["pools"][key]["url"] for key in ids))
        self.assertNotIn("opBNB", data["networks"])

    async def test_bad_cursor_and_failed_page_preserve_prior_matches(self):
        for last in [page(pool(8), cursor="a"), page(cursor="b"), TimeoutError("offline")]:
            with self.subTest(last=last), patch.object(dex.Explorer, "request", AsyncMock(
                    side_effect=[page(pool(10), cursor="a"), last])):
                data = await uni.collect_pools(self.spot, self.fees)
                self.assertEqual(data["collection_status"], "partial")
                self.assertEqual(len(data["pools"]), 1)
                self.assertEqual(data["assets"]["A"]["status"], "partial")
                self.assertEqual(data["assets"]["C"]["status"], "error")
                self.assertTrue(data["errors"])

    async def test_missing_turnover_cannot_count_as_successful_empty_result(self):
        with patch.object(dex.Explorer, "request", AsyncMock(return_value=page(pool(None)))):
            data = await uni.collect_pools(self.spot, self.fees)
        self.assertFalse(data["pools"])
        self.assertEqual(data["assets"]["A"]["status"], "partial")
        self.assertEqual(data["assets"]["C"]["status"], "ok")
        self.assertEqual(data["collection_status"], "partial")

    async def test_failed_response_does_not_report_zero(self):
        for response in [{}, {"pools": "invalid"}, page(pool(10, poolId="invalid")), TimeoutError("offline")]:
            with self.subTest(response=response), patch.object(
                    dex.Explorer, "request", AsyncMock(side_effect=[response])):
                data = await uni.collect_pools(self.spot, self.fees)
                self.assertFalse(data["pools"])
                self.assertEqual(data["collection_status"], "error")
                self.assertEqual(data["assets"]["A"]["status"], "error")
