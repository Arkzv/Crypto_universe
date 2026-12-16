from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from crypto_universe import (
    bingx,
    fut_universe,
    futures_volume,
    spot_universe,
    spot_universe_bingx as spot,
    transfer_networks,
)


def ok(data):
    return {"code": 0, "msg": "", "data": data}


def spot_symbol(symbol, status=1, display=None, **extra):
    return {"symbol": symbol, "status": status, "displayName": display or symbol,
            "apiStateBuy": True, "apiStateSell": True, **extra}


SPOT_RESPONSES = {
    bingx.SPOT_SYMBOLS_URL: ok({"symbols": [
        spot_symbol("BTC-USDT"),
        spot_symbol("TRUMPSOL-USDT", display="TRUMP-USDT"),
        # Display tickers can name a different asset; keep the native code.
        spot_symbol("CROSS-USDT", display="ONE-USDT"),
        spot_symbol("KAITO-USDT", apiStateBuy=False, apiStateSell=False),
        spot_symbol("ETH-USDC"),
        spot_symbol("OLD-USDT", status=0),
        spot_symbol("HALT-USDT", status=25),
        spot_symbol("TEST251029-USDT"),
        spot_symbol("BTC-USDT"),
        spot_symbol("NOQUOTE"),
    ]}),
    bingx.SPOT_TICKERS_URL: ok([
        {"symbol": "BTC-USDT", "lastPrice": 50000.5, "bidPrice": 50000, "askPrice": 50001,
         "volume": 2, "quoteVolume": 100001, "openTime": 1, "closeTime": 2},
        {"symbol": "TRUMPSOL-USDT", "lastPrice": 0.8, "volume": 10, "quoteVolume": 8},
        {"symbol": "ETH-USDC", "lastPrice": 2000, "volume": 0, "quoteVolume": 0},
        {"symbol": "HALT-USDT", "lastPrice": 1, "quoteVolume": 99},
    ]),
}


def coinm_url(url):
    return url.startswith(bingx.COINM_CONTRACTS_URL + "?timestamp=")


def contract(symbol, status=1, display=None, api="true"):
    base, quote = symbol.rsplit("-", 1)
    return {"symbol": symbol, "asset": base, "currency": quote, "status": status,
            "apiStateOpen": api, "apiStateClose": api, "displayName": display or symbol}


FUTURES_RESPONSES = {
    bingx.SWAP_CONTRACTS_URL: ok([
        contract("BTC-USDT"),
        contract("BTC-USDC"),
        contract("TRUMPSOL-USDT", display="TRUMP-USDT"),
        contract("NCCOGOLD2USD-USDT", display="GOLD(XAU)-USDT"),
        contract("NCSKAMD2USD-USDT", display="AMDUS-USDT"),
        contract("NCSIDXY2USD-USDT", display="US Dollar Index (DXY)-USDT"),
        contract("NCSINIKKEI2252USD-USDT", display="Nikkei 225-USDT"),
        contract("POWER-USDT", api="false"),
        contract("GONE-USDT", status=25),
        {**contract("BAD-USDT"), "asset": "OTHER"},
    ]),
    bingx.SWAP_TICKERS_URL: ok([
        {"symbol": "BTC-USDT", "volume": "2", "quoteVolume": "100000", "lastPrice": "50000"},
        {"symbol": "BTC-USDC", "volume": "1", "quoteVolume": "50000", "lastPrice": "50000"},
        {"symbol": "NCCOGOLD2USD-USDT", "quoteVolume": "0"},
        {"symbol": "POWER-USDT", "quoteVolume": "12"},
    ]),
    bingx.SWAP_FUNDING_URL: ok([
        {"symbol": "BTC-USDT", "lastFundingRate": "0.0001", "nextFundingTime": 1797436800000,
         "fundingIntervalHours": 8},
        {"symbol": "TRUMPSOL-USDT", "lastFundingRate": "-0.00002", "nextFundingTime": 1797422400000,
         "fundingIntervalHours": 4},
        {"symbol": "POWER-USDT", "lastFundingRate": "0.003", "fundingIntervalHours": 1},
    ]),
    "coinm": ok([
        {"symbol": "BTC-USD", "status": 1, "minTradeValue": "100", "displayName": "BTC-USD"},
        {"symbol": "TRUMPSOL-USD", "status": 1, "minTradeValue": "10", "displayName": "TRUMPSOL-USD"},
    ]),
    bingx.COINM_TICKERS_URL: ok([
        # Coin-M tickers count contracts in volume and coins in quoteVolume.
        {"symbol": "BTC-USD", "volume": "350", "quoteVolume": "0.7", "lastPrice": "50000"},
        {"symbol": "TRUMPSOL-USD", "volume": "3", "quoteVolume": "37.5", "lastPrice": "0.8"},
    ]),
    bingx.COINM_FUNDING_URL: ok([{"symbol": "BTC-USD", "lastFundingRate": "0.00005",
                                  "nextFundingTime": 1797436800000}]),
}


def fake_fetch(responses, failures=()):
    async def fetch(url, timeout):
        key = "coinm" if coinm_url(url) else url
        if key in failures:
            raise TimeoutError(f"{key} unavailable")
        return responses[key]
    return fetch


class BingxAssetTests(unittest.TestCase):
    def test_synthetic_display_tickers(self):
        cases = {
            "GOLD(XAU)-USDT": "XAU", "SILVER(XAG)-USDT": "XAG", "Natural Gas(NG)-USDT": "NG",
            "US Dollar Index (DXY)-USDT": "DXY", "ANTUS(ANTHROPIC)-USDT": "ANTUS",
            "Nikkei 225-USDT": "NIKKEI225", "XAUAUD -USDT": "XAUAUD", "EURUSD-USDT": "EURUSD",
            "牛来-USDT": None, "$1-USDT": None, None: None,
        }
        for display, expected in cases.items():
            with self.subTest(display=display):
                self.assertEqual(bingx.synthetic_ticker(display), expected)
        self.assertEqual(bingx.asset("NCSKFOO2USD", "$-USDT"), "NCSKFOO2USD")
        # Only TradFi codes use display names; crypto codes need a verified alias.
        self.assertEqual(bingx.asset("CROSS", "ONE-USDT"), "CROSS")
        self.assertEqual(bingx.asset("MONAD", "MON-USDT"), "MON")

    def test_unsuccessful_response_is_an_error(self):
        for payload in ({"code": 100413, "msg": "Missing API key"}, ok({"symbols": None}), ok([1]), []):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                bingx.response_data(payload, "symbols")


class BingxSpotTests(unittest.IsolatedAsyncioTestCase):
    async def test_online_markets_aliases_and_volume(self):
        with patch.object(spot, "fetch_json", fake_fetch(SPOT_RESPONSES)):
            payload, = await spot_universe.fetch_requested_exchanges(["BingX"], 3)
        pairs = {p["pair"]: p for p in payload["pairs"]}
        self.assertEqual(list(pairs), ["BTC/USDT", "CROSS/USDT", "ETH/USDC", "KAITO/USDT", "TRUMP/USDT"])
        self.assertEqual(payload["summary"]["skipped_symbol_rows"], 4)
        self.assertEqual(payload["summary"]["duplicate_pair_rows"], 1)
        self.assertEqual(payload["summary"]["pairs_with_24h_volume_count"], 3)
        self.assertEqual(pairs["TRUMP/USDT"]["symbol"], "TRUMPSOL-USDT")
        self.assertEqual(pairs["KAITO/USDT"]["flags"],
                         {"status": "ONLINE", "api_buy_enabled": False, "api_sell_enabled": False})
        self.assertIsNone(pairs["KAITO/USDT"]["volume_24h"])
        btc = pairs["BTC/USDT"]["volume_24h"]
        self.assertEqual((btc["last_price"], btc["quote_volume"], btc["close_time_ms"]), ("50000.5", "100001", 2))
        self.assertAlmostEqual(spot_universe.bid_offer_spread_bps(btc), 0.2, places=4)
        self.assertEqual(pairs["ETH/USDC"]["volume_24h"]["quote_volume"], "0")

        combined = spot_universe.build_combined_payload([payload])
        rates = spot_universe.build_usdt_rates(combined)
        self.assertEqual(rates["BTC"], 50000.5)
        report = spot_universe.build_combined_json_payload(combined)
        self.assertEqual(report["exchanges"], ["bingx"])
        # Wallet network status needs a signed request, so none is collected.
        with patch.object(transfer_networks, "fetch_json", AsyncMock()) as fetch:
            self.assertEqual(await transfer_networks.collect_transfer_networks(report, {}, 1), {})
            fetch.assert_not_awaited()

    async def test_failed_symbol_list_fails_the_exchange(self):
        responses = {**SPOT_RESPONSES, bingx.SPOT_SYMBOLS_URL: {"code": 100500, "msg": "busy"}}
        with patch.object(spot, "fetch_json", fake_fetch(responses)):
            with self.assertRaises(RuntimeError) as raised:
                await spot_universe.fetch_requested_exchanges(["bingx"], 3)
        self.assertIn("bingx", str(raised.exception))


class BingxFuturesTests(unittest.IsolatedAsyncioTestCase):
    async def test_usdt_coin_and_tradfi_perps_with_funding(self):
        with patch.object(fut_universe, "fetch_json", fake_fetch(FUTURES_RESPONSES)):
            payload, = await fut_universe.fetch_requested_exchanges(["bingx"], 3)
        self.assertEqual(payload["collection_status"], "partial")
        self.assertEqual(payload["errors"], [{"url": bingx.SWAP_CONTRACTS_URL,
                                              "message": "inconsistent BingX contract BAD-USDT"}])
        self.assertEqual(payload["volume_errors"], [])
        await futures_volume.price_volumes([payload], 3, {"USDC": 1.001})
        pairs = {p["symbol"]: p for p in payload["pairs"]}
        self.assertEqual(len(pairs), 11)

        btc = pairs["BTC-USDT"]
        self.assertEqual((btc["pair"], btc["settle_asset"], btc["market"]), ("BTC/USDT", "USDT", "perpetual"))
        self.assertEqual(btc["volume_24h"]["usdt_volume"], 100000)
        self.assertAlmostEqual(pairs["BTC-USDC"]["volume_24h"]["usdt_volume"], 50050)
        self.assertEqual(pairs["TRUMPSOL-USDT"]["pair"], "TRUMP/USDT")
        self.assertIsNone(pairs["TRUMPSOL-USDT"]["volume_24h"])
        self.assertEqual(pairs["NCCOGOLD2USD-USDT"]["pair"], "XAU/USDT")
        self.assertEqual(pairs["NCCOGOLD2USD-USDT"]["volume_24h"]["usdt_volume"], 0)
        self.assertEqual(pairs["NCSKAMD2USD-USDT"]["pair"], "AMDUS/USDT")
        self.assertEqual(pairs["NCSIDXY2USD-USDT"]["pair"], "DXY/USDT")
        self.assertEqual(pairs["NCSINIKKEI2252USD-USDT"]["pair"], "NIKKEI225/USDT")
        self.assertEqual(pairs["POWER-USDT"]["flags"], {"status": "TRADING", "is_active": True, "is_tradable": False})
        self.assertEqual(pairs["GONE-USDT"]["flags"], {"status": "SUSPENDED", "is_active": False,
                                                       "is_tradable": False})

        coin = pairs["BTC-USD"]
        self.assertEqual((coin["pair"], coin["settle_asset"], coin["market"]), ("BTC/USD", "BTC", "coinm"))
        self.assertEqual(coin["volume_24h"], {"quote_volume": 35000, "quote_volume_currency": "USD",
                                              "quote_volume_method": "contracts_times_face_value",
                                              "usdt_volume": 35000})
        self.assertEqual(pairs["TRUMPSOL-USD"]["pair"], "TRUMP/USD")
        self.assertEqual(pairs["TRUMPSOL-USD"]["volume_24h"]["quote_volume"], 30)

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            fut_universe.write_universes([payload], directory)
            self.assertTrue((directory / "fut_universe_bingx.json").is_file())
            funding = json.loads((directory / "fut_funding_rates_bingx.json").read_text())
        self.assertEqual(funding["collection_status"], "partial")
        self.assertEqual(funding["source"]["funding_rate_source"], "premiumIndex.lastFundingRate")
        self.assertNotIn("funding_interval_hours", funding["source"])
        rows = {p["symbol"]: p for p in funding["pairs"]}
        self.assertNotIn("POWER-USDT", rows)
        self.assertNotIn("GONE-USDT", rows)
        self.assertEqual(rows["BTC-USDT"]["funding_rate"], "0.0001")
        self.assertEqual(rows["BTC-USDT"]["funding_interval_hours"], 8)
        self.assertEqual(rows["TRUMPSOL-USDT"]["next_funding_time_ms"], 1797422400000)
        self.assertEqual(rows["BTC-USD"]["funding_rate"], "0.00005")
        self.assertNotIn("funding_interval_hours", rows["BTC-USD"])
        self.assertIsNone(rows["BTC-USDC"]["funding_rate"])

    async def test_feed_failures_keep_inventories_and_mark_funding(self):
        responses = {**FUTURES_RESPONSES, bingx.SWAP_CONTRACTS_URL: ok([contract("BTC-USDT")])}
        failures = {"coinm", bingx.SWAP_TICKERS_URL, bingx.SWAP_FUNDING_URL}
        with patch.object(fut_universe, "fetch_json", fake_fetch(responses, failures)):
            payload = await fut_universe.fetch_exchange_universe("bingx", 3)
        self.assertEqual(payload["collection_status"], "partial")
        self.assertTrue(coinm_url(payload["errors"][0]["url"]))
        self.assertEqual([e["url"] for e in payload["volume_errors"]],
                         [bingx.SWAP_TICKERS_URL, bingx.SWAP_FUNDING_URL])
        btc, = payload["pairs"]
        self.assertIsNone(btc["volume_24h"])
        self.assertIsNone(btc["ticker_24h"]["funding_rate"])
        with tempfile.TemporaryDirectory() as tmp:
            fut_universe.write_universes([payload], Path(tmp))
            funding = json.loads((Path(tmp) / "fut_funding_rates_bingx.json").read_text())
        self.assertEqual(funding["collection_status"], "partial")

        with patch.object(fut_universe, "fetch_json", fake_fetch(responses, {"coinm", bingx.SWAP_CONTRACTS_URL})):
            payload = await fut_universe.fetch_exchange_universe("bingx", 3)
        self.assertEqual(payload["collection_status"], "error")
        self.assertEqual(payload["pairs"], [])


if __name__ == "__main__":
    unittest.main()
