import unittest
from unittest.mock import AsyncMock, patch

from crypto_universe import (
    common,
    spot_universe as spot,
    spot_universe_bitfinex as bitfinex,
    spot_universe_bitget as bitget,
    spot_universe_bybit as bybit,
    spot_universe_coinw as coinw,
    spot_universe_cryptocom as cryptocom,
    spot_universe_gate as gate,
    spot_universe_htx as htx,
    spot_universe_kucoin as kucoin,
    spot_universe_okx as okx,
    spot_universe_upbit as upbit,
)


class SpotSpreadTests(unittest.TestCase):
    def test_bulk_tickers_use_best_prices_not_sizes_or_last_trade(self):
        bid_ask = {"symbol": "S", "bid1Price": "99", "ask1Price": "101", "lastPrice": "110"}
        cases = {
            "binance/mexc": common.build_volume_by_symbol([
                {"symbol": "S", "bidPrice": "99", "askPrice": "101"},
            ]),
            "bitfinex": bitfinex.build_bitfinex_volume_by_symbol([
                ["tS", 99, 2, 101, 3, 0, 0, 110, 0, 120, 90],
            ]),
            "bitget": bitget.build_bitget_volume_by_symbol({"code": "00000", "data": [bid_ask]}, set()),
            "bybit": bybit.build_bybit_volume_by_symbol({"result": {"list": [bid_ask]}}),
            "coinw": coinw.build_coinw_volume_by_symbol({
                "code": "200", "data": {"S": {"highestBid": "99", "lowestAsk": "101"}},
            }),
            "cryptocom": cryptocom.build_cryptocom_volume_by_symbol({
                "code": 0, "result": {"data": [{"i": "S", "a": "110", "b": "99", "k": "101"}]},
            }, {"S"}),
            "gate": gate.build_gate_volume_by_pair([
                {"currency_pair": "S", "highest_bid": "99", "lowest_ask": "101"},
            ]),
            "htx": htx.build_htx_volume_by_symbol({
                "status": "ok", "data": [{"symbol": "s", "bid": 99, "ask": 101}],
            }),
            "kucoin": kucoin.build_kucoin_volume_by_symbol({
                "code": "200000", "data": {"ticker": [{"symbol": "S", "buy": "99", "sell": "101"}]},
            }),
            "okx": okx.build_okx_volume_by_inst({
                "code": "0", "data": [{"instId": "S", "bidPx": "99", "askPx": "101"}],
            }),
        }
        for exchange, tickers in cases.items():
            with self.subTest(exchange=exchange):
                ticker, = tickers.values()
                self.assertEqual((ticker["bid_price"], ticker["ask_price"]), ("99", "101"))
                self.assertEqual(spot.bid_offer_spread_bps(ticker), 200)

    def test_missing_invalid_or_crossed_quotes_are_unavailable_but_locked_quotes_are_zero(self):
        self.assertIsNone(spot.bid_offer_spread_bps(None))
        self.assertIsNone(spot.bid_offer_spread_bps({"last_price": 99}))
        for bid, ask in [(None, 1), (1, ""), (0, 1), (-1, 1), (2, 1), ("bad", 1),
                         ("NaN", 1), (1, "Infinity"), (True, 1)]:
            with self.subTest(bid=bid, ask=ask):
                self.assertIsNone(spot.bid_offer_spread_bps({"bid_price": bid, "ask_price": ask}))
        self.assertEqual(spot.bid_offer_spread_bps({"bid_price": "1.0", "ask_price": 1}), 0)

    def test_spread_follows_its_venue_after_volume_sort_and_conversion(self):
        def payload(exchange, ticker):
            return {"exchange": exchange, "summary": {"tradable_spot_pair_count": 1}, "source": {},
                    "pairs": [{"pair": "A/BTC", "base_asset": "A", "quote_asset": "BTC",
                               "symbol": "ABTC", "flags": {}, "volume_24h": ticker}]}

        combined = spot.build_combined_payload([
            payload("binance", {"quote_volume": "0", "bid_price": "0.00009999999", "ask_price": "0.00010000001"}),
            payload("coinbase", {"quote_volume": "3", "last_price": "10"}),
            payload("bybit", {"quote_volume": "5", "bid_price": "199.9", "ask_price": "200.1"}),
        ])
        spot.enrich_with_usdt_volume(combined, {"BTC": 50_000})
        venues = spot.build_combined_json_payload(combined)["pairs"][0]["venues"]
        self.assertEqual([(v["exchange"], v["volume_pct"], v["bos_bps"]) for v in venues],
                         [("bybit", 62.5, 10), ("coinbase", 37.5, None), ("binance", 0, 0.002)])


class KuCoinSpotFeeTests(unittest.TestCase):
    def test_ticker_rates_use_their_own_coefficients_independently_of_category(self):
        pair = kucoin.normalize_kucoin_pair({
            "symbol": "A-USDT", "baseCurrency": "A", "quoteCurrency": "USDT",
            "enableTrading": True, "feeCategory": 2,
        })
        ticker = {"symbol": "A-USDT", "makerFeeRate": "0.00095", "makerCoefficient": "2",
                  "takerFeeRate": "0.001", "takerCoefficient": "3"}
        pair["volume_24h"] = kucoin.build_kucoin_volume_by_symbol({
            "code": "200000", "data": {"ticker": [ticker]},
        })["A-USDT"]
        combined = spot.build_combined_payload([{
            "exchange": "kucoin", "source": {}, "summary": {"tradable_spot_pair_count": 1}, "pairs": [pair],
        }])
        venue = spot.build_combined_json_payload(combined)["pairs"][0]["venues"][0]
        self.assertEqual((venue["maker_fee_pct"], venue["taker_fee_pct"]), (0.19, 0.3))

    def test_zero_fees_and_missing_or_invalid_inputs(self):
        self.assertEqual(kucoin.spot_fee_pct({"makerFeeRate": "0", "makerCoefficient": "2"}, "maker"), 0)
        for value in (None, "", "NaN", "Infinity", "-1", "bad"):
            self.assertIsNone(kucoin.spot_fee_pct({"makerFeeRate": "0.001", "makerCoefficient": value}, "maker"))

    def test_fee_category_follows_the_pair_even_without_volume(self):
        pairs = [
            kucoin.normalize_kucoin_pair({
                "symbol": f"A-{quote}", "baseCurrency": "A", "quoteCurrency": quote,
                "enableTrading": True, **fields,
            })
            for quote, fields in [("BTC", {"feeCategory": 2}), ("USDT", {"feeCategory": 3}), ("USDC", {})]
        ]
        combined = spot.build_combined_payload([{
            "exchange": "kucoin", "source": {}, "summary": {"tradable_spot_pair_count": 3}, "pairs": pairs,
        }])
        venues = {p["pair"]: p["venues"][0] for p in spot.build_combined_json_payload(combined)["pairs"]}
        self.assertEqual(venues["A/BTC"]["fee_category"], 2)
        self.assertNotIn("maker_fee_pct", venues["A/BTC"])
        self.assertEqual(venues["A/USDT"]["fee_category"], 3)
        self.assertNotIn("fee_category", venues["A/USDC"])


class UpbitQuoteTests(unittest.IsolatedAsyncioTestCase):
    async def test_best_levels_match_by_market_and_failed_batches_keep_volumes(self):
        markets = [{"market": "KRW-" + base, "acc_trade_price_24h": 3} for base in "ABCD"]
        books = [
            {"market": "KRW-B", "orderbook_units": [{"bid_price": 99, "ask_price": 101},
                                                    {"bid_price": 90, "ask_price": 110}]},
            {"market": "KRW-A", "orderbook_units": []},
        ]
        ticks = [{"market": "KRW-D", "tick_size": "0.10"}, {"market": "KRW-X", "tick_size": "5"}]
        fetch = AsyncMock(side_effect=[markets, markets, books, TimeoutError("offline"),
                                       TimeoutError("offline"), ticks])
        with (
            patch.object(upbit, "fetch_json", fetch),
            patch.object(upbit, "ORDERBOOK_BATCH_SIZE", 2),
            self.assertLogs(upbit.logger, "WARNING"),
        ):
            payload = await upbit.fetch_exchange_universe(5)
        self.assertEqual([call.args[0] for call in fetch.await_args_list[2:]],
                         [upbit.ORDERBOOK_URL + "&markets=KRW-A,KRW-B",
                          upbit.ORDERBOOK_URL + "&markets=KRW-C,KRW-D",
                          upbit.INSTRUMENTS_URL + "?markets=KRW-A,KRW-B",
                          upbit.INSTRUMENTS_URL + "?markets=KRW-C,KRW-D"])
        self.assertEqual([p["price_tick"] for p in payload["pairs"]], [None, None, None, "0.1"])
        tickers = [p["volume_24h"] for p in payload["pairs"]]
        self.assertEqual([spot.bid_offer_spread_bps(t) for t in tickers], [None, 200, None, None])
        self.assertEqual([t["quote_volume"] for t in tickers], ["3"] * 4)
