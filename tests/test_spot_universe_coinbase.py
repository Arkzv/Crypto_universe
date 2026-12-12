import unittest
from unittest.mock import AsyncMock, call, patch

from crypto_universe import spot_universe_coinbase as coinbase


def product(base, status="online"):
    return {"id": f"{base}-USD", "base_currency": base, "quote_currency": "USD", "status": status}


class CoinbaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_bulk_request_uses_24h_stats_for_active_products(self):
        products = [product("A"), product("B"), product("C"), product("D", "offline")]
        stats = {
            "A-USD": {"stats_24hour": {"last": "1.5", "volume": "5"}, "stats_30day": {"volume": "90"}},
            "B-USD": {"stats_24hour": {"last": "7", "volume": "0"}},
            "C-USD": {"stats_30day": {"volume": "8"}},
            "D-USD": {"stats_24hour": {"last": "4", "volume": "10"}},
        }
        fetch = AsyncMock(side_effect=[products, stats])
        with patch.object(coinbase, "fetch_json", fetch):
            data = await coinbase.fetch_exchange_universe(3)
        self.assertEqual(fetch.await_args_list, [call(coinbase.PRODUCTS_URL, 3), call(coinbase.TICKERS_URL, 3)])
        self.assertEqual(data["source"]["ticker_24hr_url"], "https://api.exchange.coinbase.com/products/stats")
        volumes = {pair["symbol"]: pair["volume_24h"] for pair in data["pairs"]}
        self.assertEqual(set(volumes), {"A-USD", "B-USD", "C-USD"})
        self.assertEqual(volumes["A-USD"]["quote_volume"], "7.5")
        self.assertEqual(volumes["B-USD"]["quote_volume"], "0.0")
        self.assertIsNone(volumes["C-USD"])
        self.assertEqual(data["summary"]["pairs_with_24h_volume_count"], 2)

    async def test_unrecognized_stats_response_cannot_zero_out_the_exchange(self):
        fetch = AsyncMock(side_effect=[[product("A")], {"message": "unavailable"}])
        with patch.object(coinbase, "fetch_json", fetch), self.assertRaisesRegex(ValueError, "Coinbase stats"):
            await coinbase.fetch_exchange_universe()
