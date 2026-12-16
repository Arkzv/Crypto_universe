from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from crypto_universe import (
    fut_universe,
    futures_volume,
    kraken,
    spot_universe,
    spot_universe_kraken as spot,
    transfer_networks,
)


def ok(result):
    return {"error": [], "result": result}


def asset_pair(wsname, status="online", aclass="currency"):
    return {"wsname": wsname, "status": status, "aclass_base": aclass}


def ticker(last, volume, vwap, bid=None, ask=None, trades=0):
    return {"c": [last, "1"], "v": ["0", volume], "p": ["0", vwap], "t": [0, trades],
            "b": [bid or last, "1", "1"], "a": [ask or last, "1", "1"]}


SPOT_RESPONSES = {
    kraken.SPOT_PAIRS_URL: ok({
        "XXBTZUSD": asset_pair("XBT/USD"),
        "XDGEUR": asset_pair("XDG/EUR"),
        "XETHXXBT": asset_pair("ETH/XBT"),
        "LUNAUSD": asset_pair("LUNA/USD"),
        "ONEUSD": asset_pair("ONE/USD"),
        "LITUSD": asset_pair("LIT/USD"),
        "NEWUSD": asset_pair("NEW/USD", status="post_only"),
        "OLDUSD": asset_pair("OLD/USD", status="cancel_only"),
        "LIMUSD": asset_pair("LIM/USD", status="limit_only"),
        "XBTUSD.dup": asset_pair("XBT/USD"),
        "BROKEN": asset_pair(None),
    }),
    kraken.SPOT_TICKERS_URL: ok({
        "XXBTZUSD": ticker("50000.5", "2", "49000", bid="50000", ask="50001", trades=7),
        "XDGEUR": ticker("0.1", "0", "0"),
        "XETHXXBT": ticker("0.03", "10", "0.031"),
        # Tickers also list markets missing from AssetPairs, e.g. XBTUSD:BTNL.
        "XBTUSD:BTNL": ticker("50000", "1", "50000"),
    }),
    kraken.TOKENIZED_PAIRS_URL: ok({
        "AAPLxUSD": asset_pair("AAPLx/USD", aclass="tokenized_asset"),
        "AAPLSPVUSD": asset_pair("AAPLSPV/USD", aclass="tokenized_asset"),
    }),
    kraken.TOKENIZED_TICKERS_URL: ok({
        "AAPLxUSD": ticker("300", "4", "301"),
        "AAPLSPVUSD": ticker("300", "4", "301"),
    }),
}


def instrument(symbol, base, **extra):
    return {"symbol": symbol, "base": base, "quote": "USD", "tradeable": True, "suspended": False,
            "postOnly": False, "isExpired": False, **extra}


def futures_ticker(symbol, volume_quote, rate=None, predicted=None):
    row = {"symbol": symbol, "volumeQuote": volume_quote}
    if rate is not None:
        row.update(relativeFundingRate=rate, relativeFundingRatePrediction=predicted, fundingRate=rate * 50000)
    return row


FUTURES_RESPONSES = {
    kraken.FUTURES_INSTRUMENTS_URL: {"result": "success", "instruments": [
        instrument("PF_XBTUSD", "BTC"),
        instrument("PF_LUNA2USD", "LUNA2"),
        instrument("PF_AAPLXUSD", "AAPLx"),
        instrument("PF_NEWUSD", "NEW", postOnly=True),
        instrument("PF_HALTUSD", "HALT", suspended=True),
        instrument("FF_XBTUSD_261225", "BTC", lastTradingTime="2026-12-25T08:00:00Z"),
        instrument("OI_XBTUSD", "BTC"),
        instrument("PF_XBTUSD", "BTC"),
    ]},
    kraken.FUTURES_TICKERS_URL: {"result": "success", "tickers": [
        futures_ticker("PF_XBTUSD", 1000000.5, 6.5e-07, -1.1e-05),
        futures_ticker("PF_LUNA2USD", 0, -2e-05, 0),
        futures_ticker("PF_AAPLXUSD", 800, 0),
        futures_ticker("FF_XBTUSD_261225", 2000),
    ]},
}


def fake_fetch(responses, failures=()):
    async def fetch(url, timeout):
        if url in failures:
            raise TimeoutError(f"{url} unavailable")
        return responses[url]
    return fetch


class KrakenAssetTests(unittest.TestCase):
    def test_spot_aliases(self):
        cases = {"XBT": "BTC", "XDG": "DOGE", "LUNA": "LUNC", "ONE": "CROSS", "LIT": "LITENTRY",
                 "ETH": "ETH", "AAPLx": "AAPLX"}
        for code, expected in cases.items():
            with self.subTest(code=code):
                self.assertEqual(kraken.spot_asset(code), expected)

    def test_unsuccessful_responses_are_errors(self):
        for payload in ({"error": ["EGeneral:Too many requests"]}, ok(None), ok({"X": 1}), []):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                kraken.response_result(payload)
        for payload in ({"result": "error", "error": "apiLimitExceeded"},
                        {"result": "success", "instruments": None}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                kraken.futures_rows(payload, "instruments")


class KrakenSpotTests(unittest.IsolatedAsyncioTestCase):
    async def test_trading_pairs_aliases_and_volume(self):
        with patch.object(spot, "fetch_json", fake_fetch(SPOT_RESPONSES)):
            payload, = await spot_universe.fetch_requested_exchanges(["Kraken"], 3)
        pairs = {p["pair"]: p for p in payload["pairs"]}
        self.assertEqual(list(pairs), ["AAPLX/USD", "BTC/USD", "CROSS/USD", "DOGE/EUR", "ETH/BTC",
                                       "LIM/USD", "LITENTRY/USD", "LUNC/USD"])
        # post_only, cancel_only, an unnamed pair and the SPV mirror are skipped.
        self.assertEqual(payload["summary"]["skipped_symbol_rows"], 4)
        self.assertEqual(payload["summary"]["duplicate_pair_rows"], 1)
        self.assertEqual(payload["summary"]["pairs_with_24h_volume_count"], 4)
        btc = pairs["BTC/USD"]
        self.assertEqual(btc["symbol"], "XBT/USD")
        self.assertEqual(btc["flags"], {"status": "ONLINE", "pair_id": "XXBTZUSD", "asset_class": "currency"})
        volume = btc["volume_24h"]
        self.assertEqual((volume["last_price"], volume["base_volume"], volume["quote_volume"], volume["trade_count"]),
                         ("50000.5", "2", "98000", 7))
        self.assertAlmostEqual(spot_universe.bid_offer_spread_bps(volume), 0.2, places=4)
        self.assertEqual(pairs["DOGE/EUR"]["volume_24h"]["quote_volume"], "0")
        self.assertEqual(pairs["ETH/BTC"]["volume_24h"]["quote_volume"], "0.310")
        self.assertEqual(pairs["AAPLX/USD"]["symbol"], "AAPLx/USD")
        self.assertEqual(pairs["AAPLX/USD"]["volume_24h"]["quote_volume"], "1204")
        self.assertIsNone(pairs["CROSS/USD"]["volume_24h"])
        self.assertEqual(pairs["LUNC/USD"]["symbol"], "LUNA/USD")

        combined = spot_universe.build_combined_payload([payload])
        report = spot_universe.build_combined_json_payload(combined)
        self.assertEqual(report["exchanges"], ["kraken"])
        # Wallet network status needs a signed request, so none is collected.
        with patch.object(transfer_networks, "fetch_json", AsyncMock()) as fetch:
            self.assertEqual(await transfer_networks.collect_transfer_networks(report, {}, 1), {})
            fetch.assert_not_awaited()

    async def test_failed_feed_fails_the_exchange(self):
        responses = {**SPOT_RESPONSES, kraken.TOKENIZED_PAIRS_URL: {"error": ["EService:Unavailable"]}}
        with patch.object(spot, "fetch_json", fake_fetch(responses)):
            with self.assertRaises(RuntimeError) as raised:
                await spot_universe.fetch_requested_exchanges(["kraken"], 3)
        self.assertIn("kraken", str(raised.exception))


class KrakenFuturesTests(unittest.IsolatedAsyncioTestCase):
    async def test_perpetual_and_dated_contracts_with_hourly_funding(self):
        with patch.object(fut_universe, "fetch_json", fake_fetch(FUTURES_RESPONSES)):
            payload, = await fut_universe.fetch_requested_exchanges(["kraken"], 3)
        self.assertEqual(payload["collection_status"], "partial")
        self.assertEqual(payload["errors"], [{"url": kraken.FUTURES_INSTRUMENTS_URL,
                                              "message": "unknown Kraken Futures contract type OI_XBTUSD"}])
        self.assertEqual(payload["summary"]["duplicate_symbol_rows"], 1)
        await futures_volume.price_volumes([payload], 3)
        pairs = {p["symbol"]: p for p in payload["pairs"]}
        self.assertEqual(len(pairs), 6)

        btc = pairs["PF_XBTUSD"]
        self.assertEqual((btc["pair"], btc["settle_asset"], btc["contract_type"], btc["market"]),
                         ("BTC/USD", "USD", "PERPETUAL", "perpetual"))
        self.assertEqual(btc["volume_24h"], {"quote_volume": 1000000.5, "quote_volume_currency": "USD",
                                             "quote_volume_method": "reported", "usdt_volume": 1000000.5})
        self.assertEqual(btc["ticker_24h"], {"funding_rate": "6.5e-07", "predicted_funding_rate": "-1.1e-05",
                                             "funding_interval_hours": 1})
        self.assertEqual(pairs["PF_LUNA2USD"]["pair"], "LUNA/USD")
        self.assertEqual(pairs["PF_AAPLXUSD"]["pair"], "AAPLX/USD")
        self.assertEqual(pairs["PF_NEWUSD"]["flags"], {"status": "POST_ONLY", "is_active": True,
                                                       "is_tradable": False})
        self.assertEqual(pairs["PF_HALTUSD"]["flags"], {"status": "SUSPENDED", "is_active": False,
                                                        "is_tradable": False})
        self.assertIsNone(pairs["PF_NEWUSD"]["volume_24h"])
        dated = pairs["FF_XBTUSD_261225"]
        self.assertEqual((dated["pair"], dated["contract_type"], dated["market"]),
                         ("BTC/USD", "FUTURES", "fixed_maturity"))
        self.assertEqual(dated["volume_24h"]["usdt_volume"], 2000)
        self.assertNotIn("ticker_24h", dated)

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            fut_universe.write_universes([payload], directory)
            self.assertTrue((directory / "fut_universe_kraken.json").is_file())
            funding = json.loads((directory / "fut_funding_rates_kraken.json").read_text())
        self.assertEqual(funding["collection_status"], "partial")
        self.assertEqual(funding["source"]["funding_rate_source"], "tickers.relativeFundingRate")
        self.assertEqual(funding["source"]["funding_interval_hours"], 1)
        rows = {p["symbol"]: p for p in funding["pairs"]}
        self.assertEqual(list(rows), ["PF_AAPLXUSD", "PF_LUNA2USD", "PF_XBTUSD"])
        self.assertEqual(rows["PF_XBTUSD"]["funding_rate"], "6.5e-07")
        self.assertEqual(rows["PF_AAPLXUSD"]["funding_rate"], "0")
        self.assertEqual(funding["summary"]["negative_funding_rate_count"], 1)

    async def test_feed_failures(self):
        tickers_url = kraken.FUTURES_TICKERS_URL
        with patch.object(fut_universe, "fetch_json", fake_fetch(FUTURES_RESPONSES, {tickers_url})):
            payload = await fut_universe.fetch_exchange_universe("kraken", 3)
        self.assertEqual([e["url"] for e in payload["volume_errors"]], [tickers_url])
        btc = next(p for p in payload["pairs"] if p["symbol"] == "PF_XBTUSD")
        self.assertIsNone(btc["volume_24h"])
        self.assertIsNone(btc["ticker_24h"]["funding_rate"])
        with tempfile.TemporaryDirectory() as tmp:
            fut_universe.write_universes([payload], Path(tmp))
            funding = json.loads((Path(tmp) / "fut_funding_rates_kraken.json").read_text())
        self.assertEqual(funding["collection_status"], "error")

        with patch.object(fut_universe, "fetch_json",
                          fake_fetch(FUTURES_RESPONSES, {kraken.FUTURES_INSTRUMENTS_URL})):
            payload = await fut_universe.fetch_exchange_universe("kraken", 3)
        self.assertEqual(payload["collection_status"], "error")
        self.assertEqual(payload["pairs"], [])


if __name__ == "__main__":
    unittest.main()
