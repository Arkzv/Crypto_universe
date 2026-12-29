# Futures availability and 24h volume

`universe.html` reads the active spot venues from
`output/spot_universe_combined.json` and loads
`output/fut_universe_<exchange>.json` for each exchange in that file's scope.
The two exchange columns do not depend on trading volume. Multiple active
contracts for one pair appear as a single exchange name.

Pairs match by underlying asset **and** quote currency. USD, USDT and USDC
remain distinct. An exchange can appear in the futures column even if it
doesn't offer that spot pair.

## Multiplier contracts

`universe.html` matches known denominations of the same asset when it builds
the futures column, ranks volumes and applies **Exclude futures**. For example,
selecting Binance under **Exclude futures** hides `PEPE/USDT` when
`1000PEPEUSDT` is active. Hover over the exchange in the futures column to
see the native symbols contributing to its total.

| Contract base examples | Matching base | Scope |
| --- | --- | --- |
| [`1000PEPE`](https://www.binance.com/kk-KZ/support/announcement/detail/41993e3389654713946bcb6b9b032eaf), `1000BONK` | `PEPE`, `BONK` | All exchanges |
| `1000SHIB`, `SHIB1000` | `SHIB` | All exchanges |
| `1000SATS`, `10000SATS` | `SATS` | All exchanges |
| `10000NEX`, [`10000REKT`](https://www.kucoin.com/announcement/pt-kucoin-futures-new-listing-10000rektusdt-perpetual-contract-with-up-to-8x-leverage) | `NEX`, `REKT` | All exchanges |
| `1000MOG`, `1000000MOG` | `MOG` | All exchanges |
| `1000000BABYDOGE`, `1MBABYDOGE` | `BABYDOGE` | All exchanges |
| `1000CHEEMS`, [`1MCHEEMS`](https://www.bitget.com/support/articles/12560603818766) | `CHEEMS` | All exchanges |
| [`MBABYDOGE`](https://www.gate.com/pt/announcements/article/23492) | `BABYDOGE` | Gate futures |
| [`kPEPE`, `kBONK`](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/margin-tiers) | `PEPE`, `BONK` | Hyperliquid native futures |

Spot rows keep their own symbols, links, spot volumes and transfer
information. When both `SATS/USDT` and `1000SATS/USDT` exist, they
show the same futures total. Each contract contributes its USDT turnover once
per row, with no multiplier applied to that amount. Summing those two rows
would count the same futures twice. The inventories and Funding Rate Explorer
keep the original contract identifiers.

See `MULTIPLIER_BASES`, `HYPERLIQUID_K_BASES` and `futuresPairKey` in
[universe.html](../universe.html) for the full list. Unrecognized bases match
only their own spelling after case and whitespace normalization. For example,
Binance's [`1000000BOB`](https://www.binance.com/en/support/announcement/detail/9d12cbfb72bb46e6835313471b6b3c85)
tracks Build On BNB, a different asset from [KuCoin's spot `BOB`](https://www.kucoin.com/announcement/en-bob-bob-gets-listed-on-kucoin-world-premiere).
To add a denomination, verify its underlying against the exchange listing,
add the exact alias with the appropriate exchange scope and cover it in
[`tests/test_universe.cjs`](../tests/test_universe.cjs).

## Exchange conventions

KuCoin's native `XBT` asset is normalized to `BTC`, while its contract symbols
remain unchanged.

OKX's USD-margined families use `USD_UM` and `USD_UM_XPERP` product labels;
their quote currency is normalized to `USD`. Native symbols and settlement
currencies are retained, and `USDC` families remain distinct. See the
[OKX instrument-family definitions](https://www.okx.com/docs-v5/log_en/).

Bitfinex's perpetual assets are mapped to their underlying currencies and API
aliases (e.g. `tBTCF0:USTF0` → `BTC/USDT`), preserving native contract symbols.
Paper-trading assets (`TEST*`) are excluded before applying the alias mappings.
The `F0` suffix is removed when a new contract is not yet in the
underlying map. Fiat USD and Tether USDT remain distinct.

Hyperliquid’s [native perps](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/contract-specifications)
settle in USDC. The matching quote follows the oracle denomination, USDT for
BTC and most other assets, USDC for HYPE and PURR. Native symbols keep their
case, including the multiplier in `kPEPE`. The collector also queries each
[HIP-3 market](https://hyperliquid.gitbook.io/hyperliquid-docs/hyperliquid-improvement-proposals-hips/hip-3-builder-deployed-perpetuals)
listed by `perpDexs`. For these contracts the report uses the DEX collateral
token as the quote and keeps the DEX prefix on the base, e.g. `XYZ:COIN/USDC`.
This keeps independently defined contracts with similar tickers separate.

Hyperliquid’s `metaAndAssetCtxs` response aligns contracts and contexts by
position, including delisted rows. The collector takes 24h turnover from
`dayNtlVlm` and writes the current [hourly funding rate](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/funding)
from `funding` to `fut_funding_rates_hyperliquid.json` for tradable contracts.
The Funding Rate Explorer displays rates for the exchange’s own interval.

BingX’s USDT-M list covers USDT- and USDC-margined perpetuals; the collector
also reads coin-margined `-USD` perpetuals, which settle in the base asset. Its
TradFi perps use internal codes such as `NCSKTSLA2USD` (stocks), `NCFXEUR2USD`
(forex), `NCCOGOLD2USD` (commodities) and `NCSISP5002USD` (indices). Their pairs
use BingX’s display ticker, e.g. `TSLA/USDT`, `EURUSD/USDT` and `XAU/USDT` from
`GOLD(XAU)`. Stocks that share a crypto ticker keep BingX’s `US` suffix, such as
`AMDUS`. Crypto contracts use the same asset aliases as BingX spot (see the
README). Native symbols are kept for links. BingX intervals differ by contract,
mostly 8h or 4h, some 1h. `fut_funding_rates_bingx.json` stores the predicted
`lastFundingRate` from `premiumIndex` with each contract’s
`funding_interval_hours` and `next_funding_time_ms`. The Funding Rate Explorer
shows both when you hover over a rate. Coin-M rows have no interval field.

Kraken Futures lists USD flexible futures: perpetuals (`PF_`) and dated
futures (`FF_`), including tokenized stocks, equities, forex and commodities.
Contracts are multi-collateral and settle in USD. Pairs use the instrument's
`base` field, which already shows display tickers (`PF_XBTUSD` → `BTC/USD`),
except `LUNA2`, which is mapped to `LUNA`. Each contract trades one unit of
the base asset, and 24h turnover comes from `volumeQuote` in USD. Funding is
paid hourly. `fut_funding_rates_kraken.json` stores each perpetual's current
`relativeFundingRate`, the hourly rate as a fraction of the index price, with
`funding_interval_hours` = 1. The ticker's absolute `fundingRate` is the same
rate in USD per contract. The predicted rate for the next hour is kept in the
futures snapshot as `ticker_24h.predicted_funding_rate`.

The inventories contain perpetual and dated futures where exposed by the
public APIs below; spot instruments and options are excluded. Coinbase coverage
is the Global Derivatives perpetual and dated futures inventory. Exchange status describes
the public market, not account-specific or regional eligibility.

Coinbase moved international derivatives to its Deribit-powered gateway on
October 1, 2026. The collector uses `drb.coinbase.com` with `currency=any`,
`kind=future`, and `expired=false`, and reads the JSON-RPC `result` list,
replacing the old INTX instruments endpoint. Native instrument names
such as `BTC_USDC-PERPETUAL` are preserved, and base, quote, and settlement
currencies come from the instrument fields. See Coinbase's
[migration guide](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/guides/derivatives/technical).

| Exchange | Markets queried | Active status | API reference |
| --- | --- | --- | --- |
| Binance | USD-M and coin-M | `status` or `contractStatus` = `TRADING` | [Exchange information](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Exchange-Information) |
| BingX | USDT-M (USDT and USDC margin) and coin-M perpetuals | `status` = 1; `is_tradable` also needs `apiStateOpen` = `true` | [API docs](https://bingx-api.github.io/docs/) |
| Bitfinex | Public perpetual inventory | Listed in `pub:list:pair:futures`, excluding paper trading; platform status = 1 | [Configurations](https://docs.bitfinex.com/reference/rest-public-conf), [Platform status](https://docs.bitfinex.com/reference/rest-public-platform-status) |
| Bitget | USDT, USDC, coin futures | `symbolStatus` = `normal` or `restrictedAPI` | [Contract config](https://www.bitget.com/docs/catalog/classic-contract-market/classic-contract-market) |
| Bybit | Linear and inverse, all cursor pages | `status` = `Trading`, not pre-listing | [Instruments info](https://bybit-exchange.github.io/docs/v5/market/instrument) |
| Coinbase | Global perpetuals and dated futures, all currencies | `kind` = `future`, `is_active` = true, `state` = `open` when present, unexpired | [Instruments](https://docs.cdp.coinbase.com/api-reference/market-data/public-get_instruments) |
| CoinW | Perpetual inventory | `status` = `online` | [Instrument info](https://www.coinw.com/api-doc/en/futures-trading/market/get-instrument-information) |
| Crypto.com | Perpetual swaps and futures | `tradable` = true | [Instruments](https://exchange-docs.crypto.com/exchange/v1/rest-ws/index.html#public-get-instruments) |
| Gate | USDT, BTC, USD1 perpetuals; USDT delivery, all offset pages | `status` = `trading`, no delisting or pre-market; delivery contracts must be unexpired and not delisting | [Contracts](https://www.gate.com/docs/developers/apiv4/en/futures/) |
| HTX | Linear swaps/futures, inverse swaps, coin delivery | `contract_status` = 1 | [Contract info](https://huobiapi.github.io/docs/usdt_swap/v1/en/#get-contract-info) |
| Hyperliquid | Native and builder-deployed perpetuals | Listed with `isDelisted` absent or false | [Perpetuals Info API](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals) |
| Kraken | Flexible perpetual and dated futures | `tradeable` = `true`, not `suspended` or expired; `is_tradable` also needs `postOnly` = `false` | [Instruments](https://docs.kraken.com/api/docs/futures-api/trading/get-instruments) |
| KuCoin | Active futures inventory | `status` = `Open`, normal market stage | [Symbols](https://www.kucoin.com/docs-new/rest/futures-trading/market-data/get-all-symbols) |
| MEXC | Contract inventory | `state` = 0, `type` = 1, not pre-market | [Contract detail](https://www.mexc.com/api-docs/futures/market-endpoints/get-contract-info) |
| OKX | Swaps and dated futures | `state` = `live` | [Instruments](https://www.okx.com/docs-v5/en/#public-data-rest-api-get-instruments) |
| Upbit | No public futures inventory configured | `unsupported` | [Public API scope](https://global-docs.upbit.com/reference/api-overview) |

## Volume calculation

Each snapshot stores `volume_24h` per contract. The object contains
`quote_volume`, `quote_volume_currency`, `quote_volume_method` and
`usdt_volume`. A missing ticker or unusable amount gives `volume_24h: null`.
A missing conversion rate leaves only `usdt_volume` null. Zero stays zero.
The collector joins bulk tickers by market and native contract identifier.
The page sums the converted amounts by exchange for each matching underlying
and quote, using active contracts only.
Each cell shows the sum across exchanges followed by venues in descending
volume order. The column header sorts pairs by this total. Missing volumes
sort last in both directions. Totals use unrounded values and carry forward
estimate and partial coverage indicators.

- Binance linear, BingX USDT-M, Bitget, Bybit linear, Coinbase, Crypto.com, Gate, HTX linear,
  Kraken, KuCoin linear and MEXC linear use reported turnover. KuCoin already supplies
  it in the active contracts response. Coinbase book summaries are requested
  by settlement currency.
- Bybit and KuCoin inverse markets report quote units in their volume fields.
  For Binance, HTX, MEXC and OKX inverse contracts, multiply the contract count
  by the face value in the quote currency. BingX coin-M tickers report
  contracts in `volume` and coins in `quoteVolume`; the face value is
  `minTradeValue` (100 USD for BTC, 10 USD otherwise).
- Bitfinex, CoinW and linear OKX report base volume. The page marks estimates
  using the last trade price with **≈**.
- CoinW's 24h base volume is `turnover_24h.value`. The field is undocumented
  and labels its unit `usdt`, but it matches the 24h sum of hourly kline
  volumes. `total_volume` changes with each trade and is not a 24h total.

The combined run uses the spot snapshot’s USDT rates. As in the spot report,
1 USD is treated as 1 USDT. For missing rates and futures-only runs, a single
Binance spot price request supplies direct or inverse USDT rates. Each output
stores the rates used in `usdt_rates`.

Ticker failures and missing rates appear under `volume_errors` and cause a
nonzero exit. Inventory status stays independent. A dash beside an exchange
means none of its active contracts have priced volume. **(partial)** means
the number covers only the contracts with a known USDT value.

## Inventory status

Each normalized contract has `flags.is_active` for the exchange list and
`flags.is_tradable` for API trading. MEXC's existing API permission requirement
and funding-rate output are retained. Bitget's `restrictedAPI` status can be
active on the exchange while disallowing API trading. The same applies to
BingX contracts with `apiStateOpen` = `false`. Missing or unrecognized
statuses do not qualify as active.

Each snapshot includes its timestamp and a `collection_status`:

- `ok`: every configured endpoint completed successfully.
- `partial`: some contracts were collected but an endpoint or row failed.
- `error`: collection failed without usable contracts.
- `unsupported`: no public futures inventory is configured for that exchange.

Failures overwrite the current snapshot with an explicit failure record rather
than silently presenting an older successful snapshot as current. Successful
contracts in a partial snapshot remain visible. Missing, malformed, and failed
files show incomplete coverage in the explorer; `Unknown` or `+ ?` indicates
that absence cannot be confirmed. A dash means no active match among
the covered futures markets. Snapshot dates are shown separately from the spot
timestamp.

An incomplete exchange affects every pair whose absence cannot be confirmed:
`Unknown` means no active match was found in the successful snapshots, while
`+ ?` follows known exchange names when another inventory is incomplete. Upbit's
`unsupported` status is expected and does not cause these unknown indicators.

The main collector uses the same `--exchanges` scope for spot and futures,
writes all futures files before publishing, and stages/commits only `output/`.
If spot collection fails, the collected futures are still saved and published;
existing spot snapshots retain their original timestamps and the command returns
a nonzero status.
The futures-only command writes locally and does not run Git. Both commands
return a nonzero status if any requested futures inventory is incomplete.
