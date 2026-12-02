import unittest
from unittest.mock import AsyncMock, patch

from crypto_universe import transfer_networks as transfers


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    def test_directional_flags_from_exchange_formats(self):
        cases = {
            "binance": {"code": "000000", "data": [{"coin": "A", "networkList": [
                {"name": "Net", "depositEnable": True, "withdrawEnable": False}]}]},
            "bitfinex": [[["METHOD", 1, 0]], [["METHOD", ["AAA"]]], [["AAA", "A"]], [], [["METHOD", ["SIDE"]]], [["SIDE", "Net"]]],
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
