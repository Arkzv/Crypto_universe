import asyncio
import errno
import socket
import ssl
import unittest
from http.client import IncompleteRead
from unittest.mock import AsyncMock, call, patch
from urllib.error import HTTPError, URLError

from crypto_universe import common, spot_universe, spot_universe_kucoin, withdrawal_fee_kucoin


def unreachable():
    return URLError(OSError(errno.ENETUNREACH, "Network is unreachable"))


class PublicRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_temporary_outage_retries_only_affected_kucoin_requests(self):
        symbols = spot_universe_kucoin.SYMBOLS_URL
        tickers = spot_universe_kucoin.TICKERS_URL
        currencies = withdrawal_fee_kucoin.CURRENCIES_URL
        responses = {
            symbols: [unreachable(), {"code": "200000", "data": [
                {"symbol": "A-USDT", "baseCurrency": "A", "quoteCurrency": "USDT", "enableTrading": True}
            ]}],
            tickers: [{"code": "200000", "data": {"ticker": [{"symbol": "A-USDT", "volValue": "10"}]}}],
            currencies: [unreachable(), {"code": "200000", "data": [
                {"currency": "A", "chains": [{"chainName": "ETH"}]}
            ]}],
        }

        def request(url, timeout, **kwargs):
            result = responses[url].pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        with (
            patch.object(common, "fetch_json_sync", side_effect=request) as fetch,
            patch.object(asyncio, "sleep", new_callable=AsyncMock) as sleep,
            self.assertLogs(common.logger, level="WARNING") as logs,
        ):
            spot, fees = await asyncio.gather(
                spot_universe.fetch_requested_exchanges(["kucoin"], 5),
                withdrawal_fee_kucoin.fetch_withdrawal_fees(5),
            )
        self.assertEqual(fetch.call_count, 5)
        self.assertEqual(sleep.await_args_list, [call(1), call(1)])
        self.assertEqual(spot[0]["pairs"][0]["volume_24h"]["quote_volume"], "10")
        self.assertEqual(fees["currencies"][0]["currency"], "A")
        self.assertIn("api.kucoin.com/api/v2/symbols", " ".join(logs.output))
        self.assertIn("api.kucoin.com/api/v3/currencies", " ".join(logs.output))

    async def test_persistent_failure_stops_after_three_attempts(self):
        with (
            patch.object(common, "fetch_json_sync", side_effect=unreachable()) as fetch,
            patch.object(asyncio, "sleep", new_callable=AsyncMock) as sleep,
            self.assertLogs(common.logger, level="WARNING") as logs,
            self.assertRaisesRegex(URLError, "Network is unreachable"),
        ):
            await common.fetch_json("https://example.test/markets?token=private", 2)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(sleep.await_args_list, [call(1), call(2)])
        self.assertNotIn("private", " ".join(logs.output))

    def test_only_transient_network_errors_qualify(self):
        for error in (TimeoutError(), URLError(socket.gaierror(socket.EAI_AGAIN, "temporary")),
                      IncompleteRead(b"partial"), ConnectionResetError(), unreachable()):
            self.assertTrue(common.is_transient_network_error(error))
        for error in (HTTPError("test", 403, "forbidden", {}, None),
                      URLError(ssl.SSLCertVerificationError("certificate failed")), PermissionError()):
            self.assertFalse(common.is_transient_network_error(error))

    async def test_spot_failure_reports_each_missing_exchange(self):
        fetchers = {"kucoin": AsyncMock(side_effect=unreachable()),
                    "gate": AsyncMock(side_effect=TimeoutError("timeout")),
                    "bybit": AsyncMock(return_value={"exchange": "bybit"})}
        with patch.dict(spot_universe.EXCHANGE_FETCHERS, fetchers):
            with self.assertRaisesRegex(RuntimeError, r"kucoin: .*Network is unreachable.*gate: timeout"):
                await spot_universe.fetch_requested_exchanges(["KuCoin", "bybit", "gate", "kucoin"], 5)
        for fetch in fetchers.values():
            fetch.assert_awaited_once_with(5)
