from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from crypto_universe import (
    common,
    fut_universe,
    futures_volume,
    hyperliquid,
    spot_universe,
    spot_universe_hyperliquid as spot,
    transfer_networks,
)


def spot_response():
    return [
        {
            "tokens": [
                {"index": 150, "name": "HYPE"}, {"index": 0, "name": "USDC"},
                {"index": 1, "name": "PURR"}, {"index": 197, "name": "UBTC"},
                {"index": 268, "name": "USDT0"}, {"index": 360, "name": "USDH"},
            ],
            "universe": [
                {"index": 0, "name": "PURR/USDC", "tokens": [1, 0]},
                {"index": 107, "name": "@107", "tokens": [150, 0], "isCanonical": False},
                {"index": 142, "name": "@142", "tokens": [197, 0]},
                {"index": 166, "name": "@166", "tokens": [268, 0]},
                {"index": 230, "name": "@230", "tokens": [360, 0]},
                {"index": 232, "name": "@232", "tokens": [150, 360]},
            ],
        },
        [
            {"coin": "PURR/USDC", "dayNtlVlm": "0"},
            {"coin": "#123", "dayNtlVlm": "999999"},
            {"coin": "@142", "dayNtlVlm": "300", "dayBaseVlm": "0.01", "markPx": "30001"},
            {"coin": "@166", "dayNtlVlm": "100", "markPx": "0.99"},
            {"coin": "@107", "dayNtlVlm": "50", "dayBaseVlm": "1", "midPx": "51", "markPx": "52"},
            {"coin": "@232", "dayNtlVlm": "23"},
            {"coin": "@230", "dayNtlVlm": "10", "markPx": "0.98"},
        ],
    ]


def perp_response():
    return [
        {"collateralToken": 0, "universe": [
            {"name": "BTC"}, {"name": "OLD", "isDelisted": True},
            {"name": "HYPE"}, {"name": "PURR"}, {"name": "kPEPE"},
        ]},
        [
            {"dayNtlVlm": "100", "funding": "0.0000125"},
            {"dayNtlVlm": "999", "funding": "1"},
            {"dayNtlVlm": "20", "funding": "-0.0001"},
            {"dayNtlVlm": "0", "funding": "0"},
            {"dayNtlVlm": "NaN"},
        ],
    ]


class HyperliquidSpotTests(unittest.IsolatedAsyncioTestCase):
    def test_aliases_do_not_merge_unrelated_tokens(self):
        names = hyperliquid.token_names({"tokens": [
            {"index": 26, "name": "PUMP"}, {"index": 299, "name": "UPUMP"},
            {"index": 999, "name": "UBTC"},
        ]})
        self.assertEqual(names, {26: "PUMP-26", 299: "PUMP", 999: "UBTC"})

    async def test_native_symbols_sparse_token_ids_and_outcome_contexts(self):
        with patch.object(hyperliquid, "fetch_json", AsyncMock(return_value=spot_response())) as fetch:
            payload, = await spot_universe.fetch_requested_exchanges([" Hyperliquid ", "hyperliquid"], 7)
        fetch.assert_awaited_once_with(hyperliquid.INFO_URL, 7, json_body={"type": "spotMetaAndAssetCtxs"})
        pairs = {p["pair"]: p for p in payload["pairs"]}
        self.assertEqual(list(pairs), ["BTC/USDC", "HYPE/USDC", "HYPE/USDH", "PURR/USDC", "USDH/USDC", "USDT/USDC"])
        self.assertEqual(pairs["BTC/USDC"]["symbol"], "@142")
        self.assertEqual(pairs["BTC/USDC"]["volume_24h"]["quote_volume"], "300")
        self.assertEqual(pairs["PURR/USDC"]["volume_24h"]["quote_volume"], "0")
        hype = pairs["HYPE/USDC"]["volume_24h"]
        self.assertEqual((hype["base_volume"], hype["quote_volume"]), ("1", "50"))
        self.assertIsNone(spot_universe.bid_offer_spread_bps(hype))
        combined = spot_universe.build_combined_payload([payload])
        rates = spot_universe.build_usdt_rates(combined)
        self.assertAlmostEqual(rates["USDC"], 1 / 0.99)
        self.assertAlmostEqual(rates["USDH"], 0.98 / 0.99)
        spot_universe.enrich_with_usdt_volume(combined, rates)
        report = spot_universe.build_combined_json_payload(combined)
        self.assertEqual(report["pairs"][2]["total_usdt_volume"], round(23 * 0.98 / 0.99, 2))
        with patch.object(transfer_networks, "fetch_json", AsyncMock()) as fetch:
            self.assertEqual(await transfer_networks.collect_transfer_networks(report, {}, 1), {})
            fetch.assert_not_awaited()

    async def test_unnamed_contexts_duplicates_and_missing_turnover(self):
        meta, _ = spot_response()
        first, second, third = meta["universe"][:3]
        meta["universe"] = [first, second, {**third, "isDelisted": True}, first]
        contexts = [{"dayNtlVlm": 0}, {"dayNtlVlm": "-1"}, {}, {}]
        with patch.object(hyperliquid, "info", AsyncMock(return_value=[meta, contexts])):
            payload = await spot.fetch_exchange_universe()
        self.assertEqual(payload["summary"]["duplicate_pair_rows"], 1)
        self.assertEqual(payload["summary"]["skipped_symbol_rows"], 1)
        self.assertEqual(payload["summary"]["pairs_with_24h_volume_count"], 1)
        self.assertIsNone(payload["pairs"][0]["volume_24h"])
        self.assertEqual(payload["pairs"][1]["volume_24h"]["quote_volume"], "0")

    async def test_invalid_metadata_is_not_a_successful_empty_inventory(self):
        meta, ctx = spot_response()
        for bad in ({"error": "failed"}, [meta], [{"universe": []}, []], [meta, [{}]],
                    [{**meta, "tokens": meta["tokens"][1:]}, ctx]):
            with self.subTest(response=bad), patch.object(hyperliquid, "info", AsyncMock(return_value=bad)):
                with self.assertRaises(ValueError):
                    await spot.fetch_exchange_universe()

    async def test_read_only_post_is_retried_with_the_original_body(self):
        with (patch.object(common, "fetch_json_sync", side_effect=[TimeoutError(), spot_response()]) as request,
              patch.object(asyncio, "sleep", AsyncMock()) as sleep, self.assertLogs(common.logger, "WARNING")):
            await spot.fetch_exchange_universe()
        sleep.assert_awaited_once_with(1)
        self.assertEqual([call.kwargs["json_body"] for call in request.call_args_list],
                         [{"type": "spotMetaAndAssetCtxs"}] * 2)


class HyperliquidPerpTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_and_builder_perps_funding_and_files(self):
        async def fetch(url, timeout, *, json_body):
            self.assertEqual(url, hyperliquid.INFO_URL)
            self.assertEqual(timeout, 4)
            if json_body == {"type": "perpDexs"}:
                return [None, {"name": "xyz"}]
            if json_body == {"type": "spotMeta"}:
                return spot_response()[0]
            if json_body == {"type": "metaAndAssetCtxs", "dex": "xyz"}:
                return [{"collateralToken": 360, "universe": [{"name": "xyz:BTC"}]},
                        [{"dayNtlVlm": "7", "funding": "0.0002"}]]
            self.assertEqual(json_body, {"type": "metaAndAssetCtxs"})
            return perp_response()

        with patch.object(hyperliquid, "fetch_json", fetch):
            payload, = await fut_universe.fetch_requested_exchanges(["Hyperliquid"], 4)
        self.assertEqual(payload["collection_status"], "ok")
        self.assertEqual(payload["summary"]["active_futures_pair_count"], 5)
        await futures_volume.price_volumes([payload], 4, {"USDC": 1.01, "USDH": 0.98})
        pairs = {p["symbol"]: p for p in payload["pairs"]}
        self.assertEqual((pairs["BTC"]["pair"], pairs["BTC"]["settle_asset"]), ("BTC/USDT", "USDC"))
        self.assertEqual(pairs["BTC"]["volume_24h"]["usdt_volume"], 100)
        self.assertFalse(pairs["OLD"]["flags"]["is_active"])
        self.assertEqual(pairs["HYPE"]["pair"], "HYPE/USDC")
        self.assertAlmostEqual(pairs["HYPE"]["volume_24h"]["usdt_volume"], 20.2)
        self.assertEqual(pairs["PURR"]["volume_24h"]["usdt_volume"], 0)
        self.assertEqual(pairs["kPEPE"]["pair"], "KPEPE/USDT")
        self.assertIsNone(pairs["kPEPE"]["volume_24h"])
        self.assertEqual(pairs["xyz:BTC"]["pair"], "XYZ:BTC/USDH")
        self.assertAlmostEqual(pairs["xyz:BTC"]["volume_24h"]["usdt_volume"], 6.86)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            fut_universe.write_universes([payload], directory)
            self.assertTrue((directory / "fut_universe_hyperliquid.json").is_file())
            funding = json.loads((directory / "fut_funding_rates_hyperliquid.json").read_text())
        self.assertEqual(funding["source"]["funding_interval_hours"], 1)
        self.assertEqual({p["symbol"]: p["funding_rate"] for p in funding["pairs"]}, {
            "BTC": "0.0000125", "HYPE": "-0.0001", "PURR": "0", "kPEPE": None, "xyz:BTC": "0.0002",
        })
        self.assertEqual(funding["summary"]["pairs_missing_funding_rate_count"], 1)

    async def test_partial_dex_failure_and_invalid_rows_keep_known_contracts(self):
        meta, contexts = perp_response()
        meta["universe"].extend([{}, {"name": "BTC"}])
        contexts.extend([{}, {}])
        with patch.object(hyperliquid, "info", AsyncMock(side_effect=[
            [None, {"name": "xyz"}], [meta, contexts], TimeoutError("unavailable"),
        ])):
            payload = await fut_universe.fetch_exchange_universe("hyperliquid")
        self.assertEqual(payload["collection_status"], "partial")
        self.assertEqual(len(payload["errors"]), 2)
        self.assertEqual(payload["summary"]["duplicate_symbol_rows"], 1)
        self.assertEqual(payload["summary"]["active_futures_pair_count"], 4)

    async def test_misaligned_contexts_keep_listings_without_misattributing_volume(self):
        meta, contexts = perp_response()
        with patch.object(hyperliquid, "info", AsyncMock(side_effect=[[None], [meta, contexts[1:]]])):
            payload = await fut_universe.fetch_exchange_universe("hyperliquid")
        self.assertEqual(payload["collection_status"], "ok")
        self.assertTrue(payload["volume_errors"])
        self.assertEqual(len(payload["pairs"]), 5)
        self.assertTrue(all(p["volume_24h"] is None for p in payload["pairs"]))

    async def test_unavailable_builder_list_and_null_ticker_preserve_native_inventory(self):
        meta, contexts = perp_response()
        contexts[0] = None
        with patch.object(hyperliquid, "info", AsyncMock(side_effect=[TimeoutError(), [meta, contexts]])):
            payload = await fut_universe.fetch_exchange_universe("hyperliquid")
        self.assertEqual(payload["collection_status"], "partial")
        pairs = {p["symbol"]: p for p in payload["pairs"]}
        self.assertTrue(pairs["BTC"]["flags"]["is_active"])
        self.assertIsNone(pairs["BTC"]["volume_24h"])
        self.assertEqual(pairs["HYPE"]["volume_24h"]["quote_volume"], 20)

    async def test_network_failure_marks_inventory_unavailable(self):
        with patch.object(hyperliquid, "info", AsyncMock(side_effect=TimeoutError("offline"))):
            payload = await fut_universe.fetch_exchange_universe("hyperliquid")
        self.assertEqual(payload["collection_status"], "error")
        self.assertIn("offline", payload["errors"][0]["message"])
        self.assertEqual(payload["pairs"], [])
