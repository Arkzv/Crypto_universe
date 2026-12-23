import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch

from crypto_universe import (
    common,
    hyperliquid,
    spot_universe as spot,
    spot_universe_binance as binance,
    spot_universe_bingx as bingx,
    spot_universe_bitfinex as bitfinex,
    spot_universe_bitget as bitget,
    spot_universe_bybit as bybit,
    spot_universe_coinbase as coinbase,
    spot_universe_coinw as coinw,
    spot_universe_cryptocom as cryptocom,
    spot_universe_gate as gate,
    spot_universe_htx as htx,
    spot_universe_hyperliquid as hyperliquid_spot,
    spot_universe_kraken as kraken,
    spot_universe_kucoin as kucoin,
    spot_universe_mexc as mexc,
    spot_universe_okx as okx,
    spot_universe_upbit as upbit,
)


class PriceTickTests(unittest.IsolatedAsyncioTestCase):
    def test_each_exchange_field_becomes_a_plain_decimal_tick(self):
        assets = {"baseAsset": "A", "quoteAsset": "USDT", "symbol": "AUSDT"}
        coins = {"baseCoin": "A", "quoteCoin": "USDT", "symbol": "AUSDT"}
        cases = {
            "binance": (binance.normalize_binance_pair({
                **assets, "status": "TRADING", "isSpotTradingAllowed": True, "filters": [
                    {"filterType": "LOT_SIZE", "stepSize": "5"},
                    {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"}]}), "0.01"),
            "bingx": (bingx.normalize_bingx_pair({"symbol": "A-USDT", "status": 1, "tickSize": 1e-08}), "0.00000001"),
            "bitget": (bitget.normalize_bitget_pair({**coins, "status": "online", "pricePrecision": "2"}), "0.01"),
            "bybit": (bybit.normalize_bybit_pair({
                **coins, "status": "Trading", "priceFilter": {"tickSize": "0.5"}}), "0.5"),
            "coinbase": (coinbase.normalize_coinbase_pair({
                "id": "A-USD", "base_currency": "A", "quote_currency": "USD", "status": "online",
                "quote_increment": "0.00001"}), "0.00001"),
            "coinw": (coinw.normalize_coinw_pair({
                "currencyPair": "A_USDT", "currencyBase": "A", "currencyQuote": "USDT", "state": 1,
                "pricePrecision": 0}), "1"),
            "cryptocom": (cryptocom.normalize_cryptocom_pair({
                "symbol": "A_USDT", "base_ccy": "A", "quote_ccy": "USDT", "tradable": True,
                "price_tick_size": "0.0001"}), "0.0001"),
            "gate": (gate.normalize_gate_pair({
                "id": "A_USDT", "base": "A", "quote": "USDT", "trade_status": "tradable", "precision": 11,
                "amount_precision": 3}), "0.00000000001"),
            "htx": (htx.normalize_htx_pair({
                "symbol": "ausdt", "base-currency": "a", "quote-currency": "usdt", "state": "online",
                "price-precision": 4}), "0.0001"),
            "kraken": (kraken.normalize_kraken_pair("AUSD", {
                "wsname": "A/USD", "status": "online", "tick_size": "0.25", "pair_decimals": 3}), "0.25"),
            "kucoin": (kucoin.normalize_kucoin_pair({
                "symbol": "A-USDT", "baseCurrency": "A", "quoteCurrency": "USDT", "enableTrading": True,
                "priceIncrement": "0.1", "quoteIncrement": "0.000001"}), "0.1"),
            "mexc": (mexc.normalize_mexc_pair({
                **assets, "status": "1", "isSpotTradingAllowed": True, "quotePrecision": 5}), "0.00001"),
            "okx": (okx.normalize_okx_pair({
                "instId": "A-USDT", "baseCcy": "A", "quoteCcy": "USDT", "state": "live", "tickSz": "0.001"}), "0.001"),
        }
        for exchange, (pair, expected) in cases.items():
            with self.subTest(exchange=exchange):
                self.assertEqual(pair["price_tick"], expected)

    def test_missing_disabled_or_invalid_ticks_are_unavailable(self):
        for value in (None, "", "0.00000000", "-1", "NaN", "Infinity", "bad", True):
            self.assertIsNone(common.price_tick(value), value)
        for value in (None, "", "2.5", -1, 31, "bad", True):
            self.assertIsNone(common.price_tick_from_decimals(value), value)
        for filters in (None, [], [None, {"filterType": "LOT_SIZE", "tickSize": "1"}]):
            self.assertIsNone(binance.binance_price_tick(filters))

    def test_bitfinex_limits_significant_digits_and_decimals(self):
        for price, expected in [("7123456", "100"), ("47171", "1"), ("1518.3", "0.1"), ("1", "0.0001"),
                                ("0.99999", "0.00001"), ("0.00011625", "0.00000001"),
                                ("0.00000271", "0.00000001")]:
            self.assertEqual(common.price_tick_from_significant_digits(Decimal(price), 5, 8), expected, price)
        self.assertIsNone(common.price_tick_from_significant_digits(None, 5, 8))

    async def test_bitfinex_uses_the_quote_midpoint(self):
        # A last price of 1 would imply a tick ten times larger.
        responses = [[["BTCUSD", "ETHUSD"], []],
                     [["tBTCUSD", 0.98, 1, 0.99, 1, 0, 0, 1, 5, 1, 1]], [1]]
        with patch.object(bitfinex, "fetch_json", AsyncMock(side_effect=responses)):
            payload = await bitfinex.fetch_exchange_universe()
        self.assertEqual([(p["price_tick"], p["price_tick_varies"]) for p in payload["pairs"]],
                         [("0.00001", True), (None, True)])

    def test_hyperliquid_size_decimals_limit_price_decimals_and_integers_stay_valid(self):
        for price, size_decimals, expected in [("66.356", 2, "0.001"), ("0.003169", 2, "0.000001"),
                                               ("0.0025688", 0, "0.0000001"), ("250000", 5, "1"),
                                               ("1", None, None), (None, 2, None)]:
            with self.subTest(price=price):
                tick = hyperliquid_spot.spot_price_tick({"mark_price": price}, size_decimals)
                self.assertEqual(tick, expected)

    async def test_hyperliquid_reads_size_decimals_from_the_base_token(self):
        meta = {"tokens": [{"index": 0, "name": "USDC", "szDecimals": 8}, {"index": 7, "name": "A", "szDecimals": 2}],
                "universe": [{"name": "@7", "tokens": [7, 0]}]}
        contexts = [{"coin": "@7", "dayNtlVlm": "1", "markPx": "0.05"}]
        with patch.object(hyperliquid, "info", AsyncMock(return_value=[meta, contexts])):
            pair, = (await hyperliquid_spot.fetch_exchange_universe())["pairs"]
        self.assertEqual((pair["price_tick"], pair["price_tick_varies"]), ("0.000001", True))

    def test_only_banded_upbit_markets_vary_with_price(self):
        self.assertEqual([upbit.normalize_upbit_pair({"market": f"{quote}-A"})["price_tick_varies"]
                          for quote in ("KRW", "USDT", "BTC")], [True, True, False])

    def test_combined_venues_keep_their_tick_and_relative_size(self):
        def payload(exchange, ticker, **fields):
            return {"exchange": exchange, "summary": {"tradable_spot_pair_count": 1}, "source": {},
                    "pairs": [{"pair": "A/USDT", "base_asset": "A", "quote_asset": "USDT",
                               "symbol": "A", "flags": {}, "volume_24h": ticker, **fields}]}
        combined = spot.build_combined_payload([
            payload("okx", {"quote_volume": "5", "bid_price": "99", "ask_price": "101", "last_price": "500"},
                    price_tick="0.1"),
            payload("upbit", {"quote_volume": "4", "last_price": "200"}, price_tick="1", price_tick_varies=True),
            payload("gate", None, price_tick="0.01"),
            payload("htx", {"quote_volume": "0", "last_price": "1"}),
        ])
        venues = {v["exchange"]: v for v in spot.build_combined_json_payload(combined)["pairs"][0]["venues"]}
        self.assertEqual({name: (v["price_tick"], v["price_tick_bps"], v.get("price_tick_varies"))
                          for name, v in venues.items()},
                         {"okx": ("0.1", 10, None), "upbit": ("1", 50, True),
                          "gate": ("0.01", None, None), "htx": (None, None, None)})


if __name__ == "__main__":
    unittest.main()
