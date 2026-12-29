from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from crypto_universe import fut_universe, fut_universe_mexc, futures_volume


class VolumeTests(unittest.TestCase):
    def test_contract_units_and_reported_turnover(self):
        cases = [
            ("binance", "linear", {}, {"volume": "5", "quoteVolume": "50"}, 50),
            ("binance", "inverse", {"contractSize": 100}, {"volume": "2", "baseVolume": "0.01"}, 200),
            ("bitget", "USDC-FUTURES", {}, {"quoteVolume": "40", "usdtVolume": "41"}, 40),
            ("bybit", "linear", {}, {"volume24h": "3", "turnover24h": "60"}, 60),
            ("bybit", "inverse", {}, {"volume24h": "60", "turnover24h": "3"}, 60),
            ("coinbase", "global", {}, {"volume": 5, "volume_usd": 12}, 12),
            ("coinw", "perpetual", {}, {"total_volume": 0.1, "contract_size": 0.1, "last_price": 5,
                                         "turnover_24h": {"unit": "usdt", "value": '"3"'}}, 15),
            ("cryptocom", "derivatives", {}, {"v": "5", "vv": "20"}, 20),
            ("gate", "delivery/usdt", {}, {"volume_24h": "3", "volume_24h_quote": "100"}, 100),
            ("htx", "linear", {}, {"vol": 20, "trade_turnover": 32}, 32),
            ("htx", "delivery", {"contract_size": 10}, {"amount": 1.5, "vol": 2}, 20),
            ("kucoin", "linear", {"volumeOf24h": 3, "turnoverOf24h": 15}, {}, 15),
            ("kucoin", "inverse", {"volumeOf24h": 30, "turnoverOf24h": 2}, {}, 30),
            ("mexc", "linear", {}, {"amount24": "500", "volume24": 5}, 500),
            ("mexc", "inverse", {"contractSize": 100}, {"amount24": 0.01, "volume24": 5}, 500),
            ("okx", "SWAP", {}, {"volCcy24h": "2", "vol24h": "500", "last": "4.5"}, 9),
            ("okx", "FUTURES", {"ctVal": "100", "ctValCcy": "USD"}, {"vol24h": "1.5"}, 150),
        ]
        for exchange, market, instrument, ticker, expected in cases:
            with self.subTest(exchange=exchange, market=market):
                pair = {"exchange": exchange, "market": market, "base_asset": "BTC",
                        "quote_asset": "USD", "settle_asset": "BTC" if market == "inverse" else "USD"}
                self.assertEqual(futures_volume.normalize_volume(pair, instrument, ticker)["quote_volume"], expected)

    def test_estimates_require_valid_base_and_price_but_zero_needs_no_price(self):
        pair = {"exchange": "okx", "market": "SWAP", "quote_asset": "USDT"}
        for qty, price in [(None, 2), (-2, 1), ("NaN", 1), (False, 1), (2, 0), (3, None), (1, "inf")]:
            self.assertIsNone(futures_volume.normalize_volume(pair, {}, {"volCcy24h": qty, "last": price}))
        self.assertEqual(futures_volume.normalize_volume(pair, {}, {"volCcy24h": "0"})["usdt_volume"], 0)

    def test_coinw_never_reports_last_trade_size_as_daily_volume(self):
        pair = {"exchange": "coinw", "market": "perpetual", "quote_asset": "USDT"}
        for turnover in (None, {}, {"unit": "usdt", "value": '""'}):
            ticker = {"total_volume": 0.1, "last_price": 5, "turnover_24h": turnover}
            self.assertIsNone(futures_volume.normalize_volume(pair, {}, ticker))


class VolumeCollectionTests(unittest.IsolatedAsyncioTestCase):
    def test_native_keys_match_the_right_contracts(self):
        examples = [
            ("coinw", "perpetual", {"id": 148, "name": "BTC_USDC", "base": "btc", "quote": "usdc"},
             {"contract_id": 148, "name": "BTCUSDC"}),
            ("htx", "delivery", {"contract_code": "BTC261218", "symbol": "BTC", "contract_type": "this_week"},
             {"symbol": "BTC_CW"}),
            ("gate", "delivery/usdt", {"name": "BTC_USDT_20261218"}, {"contract": "BTC_USDT_20261218"}),
            ("cryptocom", "derivatives",
             {"symbol": "BTCUSD-PERP", "inst_type": "PERPETUAL_SWAP", "base_ccy": "BTC", "quote_ccy": "USD"},
             {"i": "BTCUSD-PERP"}),
        ]
        for exchange, market, instrument, ticker in examples:
            pair = fut_universe.normalize_contract(exchange, market, instrument)
            key = futures_volume.instrument_key(pair, instrument)
            self.assertTrue(key)
            self.assertEqual(key, futures_volume.ticker_key(exchange, market, ticker))

    async def test_spot_rates_take_priority_and_missing_rate_stays_unknown(self):
        pairs = [{"volume_24h": {"quote_volume_currency": currency, "quote_volume": volume}}
                 for currency, volume in [("USDC", 10), ("BTC", 2), ("XYZ", 2), ("ABC", 0), ("USD", 20)]]
        payload = {"pairs": pairs, "summary": {}}
        fetch = AsyncMock(return_value=[{"symbol": "USDCUSDT", "price": "1"}, {"symbol": "BTCUSDT", "price": "50000"}])
        with patch.object(futures_volume, "fetch_json", fetch):
            await futures_volume.price_volumes([payload], 2, {"USDC": 0.98, "USD": 0.99})
        fetch.assert_awaited_once_with(futures_volume.SPOT_PRICES_URL, 2)
        self.assertEqual([p["volume_24h"]["usdt_volume"] for p in pairs], [9.8, 100000, None, 0, 20])
        self.assertEqual(payload["summary"]["pairs_with_24h_usdt_volume_count"], 4)
        self.assertIn("XYZ", payload["volume_errors"][0]["message"])

    async def test_known_rates_need_no_separate_lookup(self):
        volume = {"quote_volume": 100, "quote_volume_currency": "USDC"}
        payload = {"pairs": [{"volume_24h": volume}], "summary": {}}
        with patch.object(futures_volume, "fetch_json", AsyncMock()) as fetch:
            await futures_volume.price_volumes([payload], 2, {"USDC": 1.01})
        fetch.assert_not_awaited()
        self.assertEqual(volume["usdt_volume"], 101)
        self.assertEqual(payload["usdt_rates"], {"USDC": 1.01})

    async def test_ticker_outage_keeps_markets_and_successful_volumes(self):
        linear = {"symbol": "BTCUSDT", "baseCoin": "BTC", "quoteCoin": "USDT", "status": "Trading"}
        inverse = {**linear, "symbol": "BTCUSD", "quoteCoin": "USD"}
        with (patch.object(fut_universe, "fetch_endpoint", AsyncMock(side_effect=[[linear], [inverse]])),
              patch.object(fut_universe, "fetch_json", AsyncMock(side_effect=[
                  TimeoutError("offline"), {"retCode": 0, "result": {"list": [{"symbol": "BTCUSD", "volume24h": 7}]}},
              ]))):
            payload = await fut_universe.fetch_exchange_universe("bybit")
        self.assertEqual(payload["collection_status"], "ok")
        self.assertEqual(payload["summary"]["active_futures_pair_count"], 2)
        self.assertEqual(payload["volume_errors"][0]["message"], "offline")
        self.assertEqual(payload["pairs"][0]["volume_24h"]["usdt_volume"], 7)
        self.assertIsNone(payload["pairs"][1]["volume_24h"])

    async def test_mexc_ticker_error_preserves_active_listing(self):
        row = {"symbol": "BTC_USDT", "baseCoin": "BTC", "quoteCoin": "USDT", "state": 0, "type": 1}
        fetch = AsyncMock(side_effect=[{"success": True, "code": 0, "data": [row]}, TimeoutError("offline")])
        with patch.object(fut_universe_mexc, "fetch_json", fetch):
            payload = await fut_universe.fetch_exchange_universe("mexc")
        self.assertEqual(payload["summary"]["active_futures_pair_count"], 1)
        self.assertTrue(payload["volume_errors"])
        self.assertIsNone(payload["pairs"][0]["volume_24h"])
        self.assertEqual(fut_universe_mexc.build_funding_rates_payload(payload)["collection_status"], "error")
