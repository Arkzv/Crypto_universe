import unittest
from unittest.mock import AsyncMock, patch

from crypto_universe import aero_pools as aero, dex_pools as dex


def words(*values):
    return "".join(f"{value % 2**256:064x}" for value in values)


def result(data):
    return {"jsonrpc": "2.0", "id": 1, "result": "0x" + data}


def page(*rows):
    offsets = []
    offset = 32 * len(rows)
    for row in rows:
        offsets.append(offset)
        offset += len(row) // 2
    return result(words(32, len(rows), *offsets) + "".join(rows))


def pool(pid, kind=50, first=1, second=2, volumes=(1000, 3_000_000), fee=500, window=86400):
    fields = [0] * 40
    fields[0], fields[1], fields[4], fields[6] = pid, 40 * 32, kind, 2**96
    fields[7:9] = first, 5000
    fields[10:12] = second, 20_000_000
    fields[21] = fee
    fields[27:29] = 100, 100 + window
    fields[32:34] = volumes
    return words(*fields, 0)


def token(address, symbol, decimals):
    encoded = symbol.encode()
    return (words(address, 256, 320, decimals, 1, 0, 0, 0, len(encoded))
            + encoded.hex().ljust(64, "0") + words(0))


BLOCK = result("123")
TOKENS = page(token(1, "A", 2), token(2, "B", 6))


class AeroTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.spot = {
            "generated_at": "spot-time", "exchanges": ["mexc"], "usdt_rates": {"A": 1, "B": 4},
            "pairs": [{"base_asset": base, "venues": [{"exchange": "mexc"}]} for base in "ABC"],
        }
        self.fees = {"mexc": {"exchange": "mexc", "currencies": [
            {"currency": base, "chains": [{"chain_name": chain, "contract_address": f"0x{i:040x}"}]}
            for base, chain, i in [("A", "BASE", 1), ("B", "Base", 2), ("C", "BSC", 1)]
        ]}}

    async def collect(self, *responses):
        with patch.object(dex.Explorer, "request", AsyncMock(side_effect=responses)) as send:
            data = await aero.collect_pools(self.spot, self.fees)
        self.requests = send.await_args_list
        return data

    async def test_pinned_block_pagination_and_both_sides_of_each_pool(self):
        with patch.object(aero, "PAGE_SIZE", 2):
            data = await self.collect(
                BLOCK, result(words(5)),
                page(pool(10, -1, fee=30), pool(11, volumes=(0, 0))), TOKENS,
                page(pool(12, 0, fee=5), pool(13, volumes=(2000, 5_000_000))),
                page(pool(14, first=3, second=4)), page(token(3, "A", 2), token(4, "B", 6)),
            )
        self.assertEqual(data["collection_status"], "ok")
        self.assertEqual(data["dex"], "Aero")
        self.assertEqual(data["spot_generated_at"], "spot-time")
        self.assertEqual(data["assets"]["C"]["status"], "unsupported")
        ids = data["assets"]["A"]["pool_ids"]
        self.assertEqual(ids, data["assets"]["B"]["pool_ids"])
        self.assertEqual(ids, [f"8453:0x{i:040x}" for i in [13, 10, 12]])
        cl, volatile, stable = [data["pools"][key] for key in ids]
        self.assertEqual([p["pool_type"] for p in (cl, volatile, stable)],
                         ["Slipstream CL50", "Basic Volatile", "Basic Stable"])
        self.assertEqual([p["fee_percent"] for p in (cl, volatile, stable)], [0.05, 0.3, 0.05])
        self.assertEqual(volatile["volume_24h_usdt"], 11)
        self.assertEqual(cl["volume_24h_usdt"], 20)
        self.assertEqual(cl["tvl_usd"], 130)
        self.assertEqual(cl["url"], aero.pool_url(8453, cl["pool_id"]))
        calls = [r.kwargs["json_body"] for r in self.requests]
        self.assertEqual(calls[0]["method"], "eth_blockNumber")
        self.assertTrue(all(r["method"] == "eth_call" and r["params"][1] == "0x123" for r in calls[1:]))
        self.assertEqual([r["params"][0]["data"] for r in calls[1:]], [
            "0x06661abd", "0x814b0f0c" + words(2, 0, 86400, 0),
            "0xe10ef5e8" + words(0, 0, 0, 128, 2, 1, 2),
            "0x814b0f0c" + words(2, 2, 86400, 0), "0x814b0f0c" + words(1, 4, 86400, 0),
            "0xe10ef5e8" + words(0, 0, 0, 128, 2, 3, 4),
        ])

    def test_links_select_the_exact_chain_and_pool(self):
        pool_id = "0xc85d5cb72d1aad6f152a8decad228ae4a59ac9b3"
        if aero.keccak is not None:
            self.assertEqual(aero.pool_url(8453, pool_id),
                             "https://app.aero.xyz/pools/8453-0xc85D5CB72d1aaD6f152A8decAd228AE4A59Ac9B3")
        with patch.object(aero, "keccak", None):
            self.assertEqual(aero.pool_url(8453, pool_id),
                             f"https://app.aero.xyz/liquidity/pools?chainIds=%5B8453%5D&query={pool_id}")

    async def test_native_token_and_chain_failure_are_isolated(self):
        self.spot["pairs"].append({"base_asset": "HYPE", "venues": [{"exchange": "mexc"}]})
        self.spot["usdt_rates"]["HYPE"] = 20
        wrapped = int(dex.WRAPPED_NATIVE[99901][1], 16)
        data = await self.collect(
            {"error": {"message": "offline"}}, BLOCK, result(words(1)),
            page(pool(10, second=wrapped, volumes=(100, 2 * 10**18))),
            page(token(1, "B", 2), token(wrapped, "WHYPE", 18)),
        )
        self.assertEqual(data["collection_status"], "partial")
        self.assertIn("Base", data["errors"][0])
        self.assertEqual(data["assets"]["A"]["status"], "error")
        self.assertEqual(data["assets"]["HYPE"]["checked_networks"], ["Elysium"])
        key, = data["assets"]["HYPE"]["pool_ids"]
        self.assertEqual(data["pools"][key]["volume_24h_usdt"], 40)
        self.assertEqual(data["pools"][key]["chain"], "Elysium")

    async def test_unpriced_turnover_and_invalid_window(self):
        self.spot["usdt_rates"] = {}
        data = await self.collect(BLOCK, result(words(2)), page(pool(10), pool(11, window=172800)), TOKENS)
        self.assertEqual(data["collection_status"], "partial")
        self.assertEqual(data["assets"]["A"]["status"], "partial")
        active, = data["pools"].values()
        self.assertIsNone(active["volume_24h_usdt"])
        self.assertEqual(active["volume_24h_quote"], 3)
        self.assertEqual(active["volume_quote_symbol"], "B")
        self.assertIsNone(active["tvl_usd"])

    async def test_pool_price_only_estimates_reserves_and_never_adds_volume(self):
        self.spot["usdt_rates"] = {"A": 1}
        data = await self.collect(BLOCK, result(words(3)), page(pool(10), pool(11, -1), pool(12, 0)), TOKENS)
        cl, volatile, stable = data["pools"].values()
        self.assertEqual(cl["volume_24h_usdt"], 10)
        self.assertEqual(cl["tvl_usd"], 200050)  # 1:1 in raw units with unequal token decimals
        self.assertEqual(volatile["tvl_usd"], 100)
        self.assertAlmostEqual(stable["tvl_usd"], 50 + 50 * (50**2 + 3*20**2) / (3*50**2 + 20**2))
        self.assertTrue(all(p["tvl_estimated"] for p in data["pools"].values()))

    async def test_failed_or_repeated_page_preserves_prior_matches(self):
        for last in [TimeoutError("offline"), page(pool(10)), page(), result("abcd")]:
            with self.subTest(last=type(last)), patch.object(aero, "PAGE_SIZE", 1):
                data = await self.collect(BLOCK, result(words(2)), page(pool(10)), TOKENS, last)
                self.assertEqual(data["collection_status"], "partial")
                self.assertEqual(data["assets"]["A"]["status"], "partial")
                self.assertEqual(len(data["pools"]), 1)

    async def test_invalid_data_does_not_count_as_successful_empty_lookup(self):
        for responses in [
            [{"error": {"message": "bad call"}}], [result("0x")], [result("00")],
            [result(words(1)), page(pool(0))], [result(words(1)), page(pool(10)), page()],
            [result(words(1)), page(pool(10)), page(token(1, "A", 256), token(2, "B", 6))],
        ]:
            with self.subTest(response=responses[-1].get("result", "")[:10]):
                data = await self.collect(BLOCK, *responses)
                self.assertEqual(data["collection_status"], "error")
                self.assertEqual(data["assets"]["A"]["status"], "error")
        empty = await self.collect(BLOCK, result(words(0)))
        self.assertEqual(empty["assets"]["A"]["status"], "ok")
        self.assertFalse(empty["pools"])
