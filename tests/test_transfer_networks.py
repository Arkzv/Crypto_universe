import unittest
from unittest.mock import AsyncMock, patch

from crypto_universe import transfer_networks as transfers


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    def test_directional_flags_from_exchange_formats(self):
        cases = {
            "binance": {"code": "000000", "data": [{"coin": "A", "networkList": [
                {"name": "Net", "depositEnable": True, "withdrawEnable": False}]}]},
            "bitfinex": [[["METHOD", 1, 0]], [["METHOD", ["AAA"]]], [["AAA", "A"]], [], [["METHOD", ["SIDE"]]], [["SIDE", "Net"]],
                         []],
            "bitget": {"code": "00000", "data": [{"coin": "A", "chains": [
                {"chain": "Net", "rechargeable": "true", "withdrawable": "false"}]}]},
            "cryptocom": {"code": "0", "data": {"symbols": {"A": {"networks": [
                {"network": "Net", "deposit_open": 1, "withdraw_open": 0}]}}}},
            "gate": [{"currency": "A", "chains": [
                {"name": "Net", "deposit_disabled": False, "withdraw_disabled": True}]}],
            "htx": {"code": 200, "data": [{"currency": "a", "chains": [
                {"chain": "Net", "depositStatus": "allowed", "withdrawStatus": "prohibited"}]}]},
            "okx": [{"symbol": "A", "withdrawSubCurrencyList": [], "depositSubCurrencyList": [
                {"symbol": "A-Net", "rechargeable": True, "withdrawable": False}]}],
            "upbit": [{"currency": "A", "net_type": "Net", "wallet_state": "deposit_only"}],
        }
        for exchange, payload in cases.items():
            with self.subTest(exchange=exchange):
                assets = transfers.index_networks(transfers.public_networks(exchange, payload), {"A"})
                self.assertEqual(assets["A"], {"Net": {"deposit": True, "withdraw": False}})

    def test_withdrawal_fees_from_exchange_formats(self):
        cases = {
            "binance": ({"code": "000000", "data": [{"coin": "A", "networkList": [
                {"name": "Net", "withdrawFee": "100"}]}]}, {"withdraw_fee": "100"}),
            # Fees are keyed by currency, or by route code when the currency has none (UST -> USE).
            "bitfinex": ([[], [["M1", ["AAA"]], ["M2", ["UST"]]], [["AAA", "A"], ["UST", "USDT"]], [],
                          [["M1", ["AAA"]], ["M2", ["USE"]]], [["AAA", "Net"], ["USE", "USDt (ETH)"]],
                          [["AAA", [0, 6e-05]], ["USE", [0, 2.1479]], ["UST", "bad"]]],
                         {"withdraw_fee": "0.00006"}),
            "bitget": ({"code": "00000", "data": [{"coin": "A", "chains": [
                {"chain": "Net", "withdrawFee": "1.60", "extraWithdrawFee": "0.002"}]}]},
                       {"withdraw_fee": "1.6", "withdraw_fee_rate": "0.002"}),
            "cryptocom": ({"code": "0", "data": {"symbols": {"A": {"networks": [
                {"network": "Net", "withdrawalFees": "0.0004", "require_quoted_withdrawal_fee": True}]}}}},
                          {"withdraw_fee": "0.0004", "withdraw_fee_estimate": True}),
            "htx": ({"code": 200, "data": [{"currency": "a", "chains": [
                {"chain": "Net", "withdrawFeeType": "fixed", "transactFeeWithdraw": "0.10"}]}]},
                    {"withdraw_fee": "0.1"}),
        }
        for exchange, (payload, fee) in cases.items():
            with self.subTest(exchange=exchange):
                route = transfers.index_networks(transfers.public_networks(exchange, payload), {"A", "USDT"})["A"]["Net"]
                self.assertEqual({k: v for k, v in route.items() if k.startswith("withdraw_fee")}, fee)
        bitfinex = transfers.public_networks("bitfinex", cases["bitfinex"][0])
        self.assertEqual(transfers.index_networks(bitfinex, {"USDT"})["USDT"]["USDt (ETH)"]["withdraw_fee"], "2.1479")

    def test_htx_rate_fees_keep_bounds_and_unknown_types_are_unreported(self):
        chains = [
            {"chain": "Ratio", "withdrawFeeType": "ratio", "transactFeeRateWithdraw": "0.035",
             "minTransactFeeWithdraw": "10"},
            {"chain": "Range", "withdrawFeeType": "circulated", "minTransactFeeWithdraw": "1",
             "maxTransactFeeWithdraw": "5"},
            {"chain": "Other", "withdrawFeeType": "new", "transactFeeWithdraw": "1"},
        ]
        rows = transfers.public_networks("htx", {"code": 200, "data": [{"currency": "a", "chains": chains}]})
        routes = transfers.index_networks(rows, {"A"})["A"]
        self.assertEqual(routes["Ratio"], {"deposit": None, "withdraw": None,
                                           "withdraw_fee_rate": "0.035", "withdraw_fee_min": "10"})
        self.assertEqual(routes["Range"], {"deposit": None, "withdraw": None,
                                           "withdraw_fee_min": "1", "withdraw_fee_max": "5"})
        self.assertEqual(routes["Other"], {"deposit": None, "withdraw": None})

    def test_collected_fee_payloads_distinguish_minimum_and_additive_rates(self):
        chain = {"chain_name": "Net", "withdrawal_min_fee": "1E+2", "withdraw_fee_rate": "0.005"}
        flat = {"chain_name": "Flat", "withdrawal_min_fee": "100", "withdraw_fee_rate": "0"}
        payload = {"currencies": [{"currency": "FIGHT", "chains": [chain, flat]}]}
        expected = {
            "kucoin": {"withdraw_fee_rate": "0.005", "withdraw_fee_min": "100"},
            "bybit": {"withdraw_fee": "100", "withdraw_fee_rate": "0.005"},
        }
        for exchange, fee in expected.items():
            with self.subTest(exchange=exchange):
                routes = transfers.index_networks(transfers.fee_networks({**payload, "exchange": exchange}), {"FIGHT"})
                self.assertEqual(routes["FIGHT"]["Net"], {"deposit": None, "withdraw": None, **fee})
                self.assertEqual(routes["FIGHT"]["Flat"]["withdraw_fee"], "100")

    def test_invalid_fees_are_omitted_and_conflicting_fees_are_unknown(self):
        for value in (None, "", "-1", "NaN", "inf", True, "n/a"):
            with self.subTest(value=value):
                self.assertIsNone(transfers.withdrawal_fee(value))
        self.assertEqual(transfers.withdrawal_fee("0"), {"withdraw_fee": "0"})
        rows = [("A", "Net", True, True, {"withdraw_fee": "1"}), ("A", "Net", True, True, {"withdraw_fee": "2"}),
                ("A", "Same", True, True, {"withdraw_fee": "1"}), ("A", "Same", True, True, None)]
        routes = transfers.index_networks(rows, {"A"})["A"]
        self.assertEqual(routes["Net"], {"deposit": True, "withdraw": True})
        self.assertEqual(routes["Same"], {"deposit": True, "withdraw": True, "withdraw_fee": "1"})

    def test_network_lists_without_directional_flags(self):
        cases = {
            "coinbase": [{"id": "A", "supported_networks": [{"name": "N", "status": "online"}, {"id": "M"}]}],
            "coinw": {"code": "200", "data": {"A": {"symbol": "A", "chain": "N@M", "recharge": "1", "withDraw": "1"}}},
        }
        for exchange, payload in cases.items():
            with self.subTest(exchange=exchange):
                assets = transfers.index_networks(transfers.public_networks(exchange, payload), {"A"})
                self.assertEqual(assets["A"], dict.fromkeys(["N", "M"], {"deposit": None, "withdraw": None}))

    def test_coinwide_suspension_applies_to_every_network(self):
        coins = {"code": "200", "data": {"A": {"symbol": "A", "chain": "N@M", "recharge": "0", "withDraw": "1"}}}
        rows = transfers.public_networks("coinw", coins)
        self.assertEqual(transfers.index_networks(rows, {"A"})["A"],
                         dict.fromkeys(["N", "M"], {"deposit": False, "withdraw": None}))

    async def test_okx_collects_networks_beyond_first_status_page(self):
        first = [{"symbol": str(i)} for i in range(30)]
        pages = [{"code": 0, "data": first}, {"code": 0, "data": [{"symbol": "LAST"}]}]
        with patch.object(transfers, "fetch_json", AsyncMock(side_effect=pages)) as fetch:
            self.assertEqual((await transfers.okx_currencies(1))[-1]["symbol"], "LAST")
        self.assertEqual([call.args[0].split("?")[-1] for call in fetch.await_args_list], ["page=1", "page=2"])

    def test_same_network_name_with_distinct_route_ids_and_missing_flags(self):
        payload = {"currencies": [{"currency": "A", "chains": [
            {"chain_name": "TON", "chain_id": "ton", "is_deposit_enabled": True, "is_withdraw_enabled": False},
            {"chain_name": "TON", "chain_id": "ton2", "is_withdraw_enabled": "unreported"},
        ]}]}
        assets = transfers.index_networks(transfers.fee_networks(payload), {"A"})
        self.assertEqual(assets["A"], {"TON (ton)": {"deposit": True, "withdraw": False},
                                       "TON (ton2)": {"deposit": None, "withdraw": None}})

    async def test_unavailable_source_isolated_and_spot_scope_respected(self):
        spot = {"pairs": [{"base_asset": "A", "venues": [{"exchange": "gate"}, {"exchange": "bitget"}]}]}
        bitget = {"code": "00000", "data": [{"coin": c, "chains": [{"chain": "N", "withdrawable": "false"}]}
                                            for c in ("A", "B")]}
        with patch.object(transfers, "fetch_json", AsyncMock(side_effect=TimeoutError())) as fetch:
            result = await transfers.collect_transfer_networks(spot, {"bitget": bitget}, 1)
        fetch.assert_awaited_once_with(transfers.PUBLIC_URLS["gate"], 1)
        self.assertEqual(set(result), {"bitget"})
        self.assertEqual(result["bitget"]["assets"], {"A": {"N": {"deposit": None, "withdraw": False}}})
