# Crypto Universe

Daily overview of tradable spot crypto pairs and their 24h volume distribution across major exchanges.

- [Volume Distribution Explorer](https://arkzv.github.io/Crypto_universe/universe.html) — GUI Interactive table with sorting and filtering
- [Funding Rate Explorer](https://arkzv.github.io/Crypto_universe/funding_universe.html) — GUI overview of futures funding rates by exchange
- [Report (Markdown)](output/README.md) — Plain text volume distribution report
- [Combined Data (JSON)](output/spot_universe_combined.json) — Machine-readable structured data
- [Futures inventories](crypto_universe/FUTURES.md) — Active contracts and 24h USDT volume by exchange




Exchanges: Binance, BingX, Bitfinex, Bitget, Bybit, Coinbase, CoinW, Crypto.com, Gate, HTX, Hyperliquid, Kraken, KuCoin, MEXC, OKX, Upbit

BingX is included in the default spot and futures collections. To refresh only
its files, run `python -m crypto_universe.spot_universe_bingx` and
`python -m crypto_universe.fut_universe --exchanges bingx`. The futures command
also writes `fut_funding_rates_bingx.json` for the Funding Rate Explorer.
Spot covers markets with `status` = 1 from the public
[symbols](https://bingx-api.github.io/docs/) and 24h ticker feeds,
excluding `TEST*` markets. API buy and sell permissions are stored in
`flags`, since some markets accept app orders only. BingX labels some assets
with internal codes, such as `TRUMPSOL` and `MONAD`. Its app shows display
tickers, but some name a different asset: `CROSS` appears as `ONE`, and
`SPORTFUN` as `FUN`. The collector maps only codes whose BingX price matches
the display ticker on other exchanges, e.g. `TRUMPSOL` → `TRUMP`,
`MONAD` → `MON`, `LIGHTER` → `LIT`. See `ASSET_ALIASES` in
`crypto_universe/bingx.py`. Trading links use native symbols. BingX publishes
wallet network status only through signed endpoints, so transfer networks
are unavailable.

Kraken is included in the default spot and futures collections. To refresh
only its files, run `python -m crypto_universe.spot_universe_kraken` and
`python -m crypto_universe.fut_universe --exchanges kraken`. The futures command
also writes hourly rates to `fut_funding_rates_kraken.json` for the Funding
Rate Explorer. Spot covers crypto pairs and tokenized stocks (xStocks such as
`AAPLx`) from the public [AssetPairs](https://docs.kraken.com/api/docs/rest-api/get-tradable-asset-pairs)
and [Ticker](https://docs.kraken.com/api/docs/rest-api/get-ticker-information)
feeds. Pairs count when their status is `online`, `limit_only` or
`reduce_only`; `post_only` and `cancel_only` books do not match orders.
Kraken also lists each xStock as an SPV-issued mirror (`AAPLSPV`) whose ticker
repeats the xStock's trades, so mirrors are excluded to count volume once.
Quote volume is the 24h base volume × 24h VWAP. Kraken uses its own codes for
some assets. The collector maps `XBT` → `BTC` and `XDG` → `DOGE`. It also maps
codes whose Kraken price matches a different ticker on other exchanges:
`LUNA` → `LUNC` (Terra Classic), and `ONE` → `CROSS` (ONEchain, formerly
CROSS, not Harmony). Kraken's `LIT` is Litentry. It trades at a different price
from both Lighter (`LIT`) and the migrated Heima token (`HEI`), so it is
listed as `LITENTRY`. See `SPOT_ALIASES` in `crypto_universe/kraken.py`.
Symbols keep Kraken's codes, e.g. `XBT/USD`. Trading links use Kraken Pro's
display tickers. xStocks have no Kraken Pro page, so they are not linked.
Kraken reports wallet status only through signed endpoints, so transfer
networks are unavailable.

Hyperliquid is included in the default spot and futures collections. To refresh
only its files without replacing the combined report, run
`python -m crypto_universe.spot_universe_hyperliquid` and
`python -m crypto_universe.fut_universe --exchanges hyperliquid`. The latter
also writes hourly rates for the Funding Rate Explorer. To build a combined
report scoped to Hyperliquid, use
`python -m crypto_universe --exchanges hyperliquid --no-push`.

The [Hyperliquid spot feed](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/spot)
provides token indices, market symbols and 24h turnover. The collector matches
each listed market to its native symbol, such as `@107` for HYPE/USDC. It
excludes outcome markets and uses the trading app’s
[display names](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint)
for known mainnet tokens, including `UBTC` → `BTC` and `USDT0` → `USDT`.
When a direct or inverse USDT trade price is missing, Hyperliquid’s USDC
market marks supply conversion rates for its quote tokens. Its bulk feed
omits best bid, best ask and transfer status, so those fields stay unavailable.

Bitfinex spot and perpetual inventories use its public V2 API, including its
currency mappings (`UST` → `USDT`, `UDC` → `USDC`, `DSH` → `DASH`). Paper-trading
pairs are excluded before mapping currencies. Pairs must be in the current
exchange/derivatives configuration and the platform must be operative to count
as active. Native symbols are retained for trading links. Bitfinex reports 24h
base volume; quote volume is estimated as base volume × last price and marked
with `quote_volume_method` in the spot snapshot. Zero-volume markets remain in
the universe. See [Bitfinex configurations](https://docs.bitfinex.com/reference/rest-public-conf),
[platform status](https://docs.bitfinex.com/reference/rest-public-platform-status),
and [tickers](https://docs.bitfinex.com/reference/rest-public-tickers).

Run `python -m crypto_universe --exchanges bitfinex --no-push` to collect Bitfinex
spot and futures snapshots locally, or `python -m crypto_universe.spot_universe_bitfinex`
for spot only (`crypto-universe-bitfinex` after installation). The default full
run includes Bitfinex and publishes its snapshots through the existing output
commit/push flow.

Bitget uses the V3 spot API. For Reality stock tokens (`isReality=yes`, such as
`rILMN`), the displayed volume comes from `platformTurnover24h`, which measures
trading on Bitget. The general stock-market turnover can be billions even when
Bitget's platform volume is zero. Other Bitget spot pairs use `turnover24h`.
The collector preserves zero platform volume and rejects missing platform
turnover instead of substituting stock-market volume. Platform base volume is
unavailable for Reality tokens and is stored as `null`.
See [Bitget's volume field definitions](https://www.bitget.com/docs/catalog/market/market-data).

Coinbase spot uses the [bulk product statistics feed](https://api.exchange.coinbase.com/products/stats)
to fetch all 24-hour volumes in one request. Quote volume is estimated as
24-hour base volume × last price. Missing statistics remain unavailable.

### Features
- Spot crypto pairs
    - Conversion of traded volumes to USDT
    - Spot venues in the volume distribution and a futures exchange list for each pair, including zero-volume markets
    - Spot exchange filters: include pairs listed on any or all selected exchanges, and exclude pairs listed on any excluded exchange
    - Futures exchange filter: exclude spot pairs with active futures on any selected exchange
    - USDT volume sorting by the total across all exchanges or by a specific exchange
- Crypto withdrawal fees
- Historical exchange and trading pair specific traded volume

In `universe.html`, each base coin gets one rank. **Base 24h** sums the known
USDT volumes of its matching spot pairs and sorts highest first. For example,
`HYPE/USDT` and `HYPE/USDC` both contribute to HYPE. **Pair 24h** shows the
individual pair's volume. The busiest pair appears first by default. Use
**+ more** to see the other quotes under the same rank.

The page shows up to 50 bases at a time. Search and filters apply to all pairs
before the page recalculates totals and ranks. Sorting by a pair column keeps
each base together and orders the groups by their first pair in that sort order.
Expand a venue summary to see the full spot or futures breakdown.

Open **Exchange filters**, select exchanges under **Include spot** and choose **any** or
**all**. Pairs may also be listed on other exchanges. Use **Exclude spot** to hide
pairs listed on any of those exchanges; for example, include Bitget and exclude
Binance. An empty Include spot selection allows all pairs, so exclusion-only
searches also work. Selecting an exchange in one spot group clears it from the other.

**Futures exchanges** shows the pair’s 24h USDT total above the exchanges,
ranked by volume from highest to lowest. Click the header to sort pairs by
that total. Click again to reverse the pair order.
The page sums active perpetual and dated contracts for the same underlying
asset and quote. For example, `PEPE/USDT` includes Binance’s `1000PEPEUSDT`
and Hyperliquid’s `kPEPE`. Binance’s `1000PEPEUSDC` appears on the `PEPE/USDC` row.
Hover over a futures venue for its amount, contract count and native symbols.
**≈** marks estimates based on the last price, **(partial)** marks a subtotal,
and **—** beside an exchange means volume is unavailable. The spot volume
columns remain separate.

Use **Exclude futures** to hide spot pairs with active futures on any selected
exchange; selecting Binance and KuCoin excludes pairs with futures on either.
This selection is independent of the spot groups, so you can include an exchange's
spot pairs while excluding its futures. The filter uses the same
[multiplier matching rules](crypto_universe/FUTURES.md#multiplier-contracts)
as the futures column. Only known active listings are excluded. Pairs with
unknown availability remain visible with the incomplete coverage indicator.

**Reset exchange filters** clears all three groups and restores **any**, while keeping
the pair search, quote, and primary exchange filters.

Use **Spot volume** to choose **All exchanges (total)** or a single exchange
such as **Bybit**. Both spot volume columns use that source's USDT values,
including converted quotes. Selecting an exchange restores descending base
volume order. Click **Base 24h** to reverse it. A **partial** total covers only
the priced pairs listed on the selected source. Missing volumes show **—**
and sort last in either direction. Reported zeroes remain **0**.
**Reset exchange filters** keeps the volume selection.

**Volume Distribution** lists one spot exchange per row, ranked by 24h
volume, with its share and **BOS (bps)**. The bid–offer spread is a single
snapshot estimate calculated as `10,000 × (best ask − best bid) / midpoint`,
where the midpoint is the average of those two prices. A dash means either
price was missing or invalid, or the bid exceeded the ask. Equal prices
produce zero. The combined JSON stores this as `bos_bps` per venue and
`bos_as_of` for the collection time.

The KuCoin row shows the pair’s **VIP 0 spot fee** before discounts. Equal
maker and taker fees appear once. The collector multiplies each [public ticker](https://www.kucoin.com/docs-new/api-3470167)
fee rate by its corresponding coefficient and 100. The combined JSON stores
these percentages as `maker_fee_pct` and `taker_fee_pct` alongside `fee_category`.
Missing rates or coefficients leave that fee unavailable.

The collector uses each exchange's existing ticker quotes when available.
Upbit supplies its best prices separately through [batched order books](https://docs.upbit.com/kr/kr/reference/list-orderbooks).
Coinbase's bulk statistics omit bid and ask, so its spread stays unavailable.

**Min tick (bps)** is the smallest price step the exchange accepts, in the pair's
quote currency, with its size in basis points of the price in parentheses. Each
exchange file and the combined JSON store the tick as `price_tick`, a plain
decimal string. The combined JSON adds `price_tick_bps`, the tick relative
to the bid–offer midpoint (or the last or mark price without valid quotes).
`price_tick_varies` marks ticks that change with the price, shown with `*`; their
value applies at collection time.

| Exchange | Source |
|---|---|
| Binance, BingX, Bybit, Coinbase, Crypto.com, Kraken, KuCoin, OKX | Published tick size |
| Bitget, CoinW, Gate, HTX, MEXC | Published number of price decimals |
| Upbit | [Order book instruments](https://docs.upbit.com/kr/reference/list-orderbook-instruments). KRW and USDT ticks follow the last trade's price band, which can differ from the current quotes on thinly traded pairs |
| Bitfinex | Calculated from its [5 significant digits, 8 decimals](https://docs.bitfinex.com/docs/introduction) limit |
| Hyperliquid | Calculated from its [5 significant figures and size decimals](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/tick-and-lot-size) limit |

Some order books hold prices finer than the published tick, e.g. Bitget stock
tokens below $1 and a few Kraken pairs. The published value is kept.

Hover or keyboard-focus an exchange name in **Volume Distribution** to see
the base asset’s transfer networks on that exchange. Each row shows deposit
and withdrawal status at the displayed UTC snapshot time. ✓ means enabled,
✕ means disabled, and ? means unreported. The daily collector stores these
records once per exchange and base in `spot_universe_combined.json`.
Coinbase reports overall network status. CoinW reports coin-wide transfer
flags, so only a coin-wide suspension confirms a direction is closed on every
network. [Coinbase currencies](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/currencies/get-all-known-currencies)
and [CoinW transfer flags](https://www.coinw.com/api-doc/en/spot-trading/market/get-coin-deposits-withdrawal-limits).

Icons beside the exchange name summarize the same records. **D** means deposits
are closed on every network and **W** means withdrawals are. A faded icon means
only some networks are closed. **?** means the status of one or both directions
is not confirmed. No icon means both directions are open on every listed
network. BingX, Kraken and Hyperliquid have no public transfer data, and
Coinbase does not report directions separately, so they always show **?**.
CoinW confirms only coin-wide suspensions, so any other direction shows **?**.

The same tooltip shows each network's withdrawal fee in the base asset with
an indicative USDT value in parentheses, e.g. `0.001 ETH (≈ 2.5 USDT)` at
2,500 USDT per ETH. Fixed fees and limits use the combined spot snapshot's
`usdt_rates`. If a rate is missing, the page checks the exchange's saved last
price against a quote with a known USDT rate. Unpriced amounts stay in the
base asset. Percentage charges depend on the withdrawal amount.

Routes store the fixed fee as `withdraw_fee` in `transfer_networks`. Some
exchanges charge a percentage of the withdrawn amount instead or in addition,
stored as `withdraw_fee_rate`
(`0.002` = 0.2%). `withdraw_fee_min` and `withdraw_fee_max` bound percentage
fees: KuCoin's flat fee becomes the minimum when its rate applies, and HTX
reports bounds directly. Bybit and Bitget add their rate to the flat fee, as
for tokens with transfer taxes. Fees come from Binance, Bitfinex, Bitget,
Crypto.com and HTX public currency feeds and from the Bybit, KuCoin and MEXC
withdrawal fee snapshots; Bybit and MEXC need the read-only keys described in
`crypto_universe/BYBIT_WITHDRAWAL_FEES.md` and `MEXC_WITHDRAWAL_FEES.md`.
Crypto.com re-quotes some fees when a withdrawal is placed; these are marked
`withdraw_fee_estimate` and shown with **≈**. A **?** means that route's fee
is unreported. Coinbase, CoinW, Gate, OKX and Upbit publish no withdrawal fees
in their public feeds, so their tooltips say fees are unavailable.

Run `python -m crypto_universe` to refresh spot data, futures inventories, and
withdrawal fees. The collector saves `output/fut_universe_<exchange>.json` for
each requested exchange and includes those files in its automatic output commit
and GitHub push. `--exchanges binance bybit okx` limits both spot and futures to
those exchanges. Add `--no-push` to write locally without committing or pushing.

For temporary network failures, the collector retries a failed public GET
or read-only Hyperliquid Info POST
after one second and again after two seconds. If any requested spot exchange
still fails, the log names the affected exchanges and the command exits with
a nonzero status. The previous spot report and DEX snapshots stay in place.
Futures and successful withdrawal fee updates are saved independently.

Run `python -m crypto_universe.fut_universe` to refresh futures inventories and 24h volumes
without committing or pushing. This command also accepts `--exchanges` and
`--output-dir`. Collection failures are saved explicitly and return a nonzero
exit status; the explorer marks the affected coverage as incomplete.

### DEX pools

The **DEX pools** column combines active PancakeSwap, Uniswap, and Aero pools for the
spot row's base asset across all counter-assets. Click the header to sort by
combined 24-hour USDT volume. Expand the summary once per base for the count
per DEX and each pool's exchange, chain, token pair, pool type, swap fee,
liquidity, 24-hour volume, and link. Pools appear in descending volume order
in groups of up to 100.

Only pools with positive 24-hour turnover qualify. The total counts each
DEX, chain and pool ID once and converts reported USD turnover to USDT at 1:1.
If Solana reports turnover only in its quote token, the collector uses the
spot snapshot's USDT rate for the verified quote mint, treating wrapped SOL as
SOL. With no suitable rate, the pool keeps its quote-token volume and the
USDT total covers only priced pools. PancakeSwap Infinity and Uniswap V4 pools
can charge dynamic fees. A missing fee is shown as unknown.

The daily refresh collects [PancakeSwap](output/pancakeswap_pools.json),
[Uniswap](output/uniswap_pools.json), and [Aero](output/aero_pools.json)
in parallel. The browser loads each
snapshot once and checks its spot timestamp. If one is missing or stale, the
other confirmed pools remain visible with an incomplete coverage warning.

Run `python -m crypto_universe.pancakeswap_pools`,
`python -m crypto_universe.uniswap_pools`, or
`python -m crypto_universe.aero_pools` for a standalone local refresh
using the saved spot universe and withdrawal metadata. `--output-dir` selects
the directory for inputs and the snapshot. The daily command accepts
`--pancakeswap-requests-per-minute`, `--uniswap-requests-per-minute`, and
`--aero-requests-per-minute`
(each 1–50, default 50). Each standalone command accepts its own rate option.
The collector sends requests serially per DEX, including retries, and respects
server cooldowns from `Retry-After` and rate-limit reset headers. It stops after
repeated throttling or a requested wait over two minutes. Incomplete collections
retain confirmed pools, record the errors, and return a nonzero exit status.

On EVM networks PancakeSwap and Uniswap follow descending-volume pages until zero
turnover or the end of the listing. PancakeSwap covers BNB Chain, Ethereum,
Base, Arbitrum One, ZKsync Era, opBNB, Linea, Monad, Robinhood, and Arc.
It also reads the Solana Explorer's numbered
concentrated-liquidity pool pages separately.
[PancakeSwap pool explorer](https://pancakeswap.finance/liquidity/pools)
and [Explorer API reference](https://github.com/pancakeswap/pancakeswap-ai/blob/main/packages/plugins/pancakeswap-driver/skills/liquidity-planner/references/data-providers.md#pancakeswap-explorer-api).

[Uniswap Explore](https://support.uniswap.org/hc/en-us/articles/9818094509453-How-to-use-the-Uniswap-Explore-page)
provides V2, V3 and V4 pools through its
[`ListPools` feed](https://github.com/Uniswap/interface/blob/main/apps/web/src/features/Liquidity/utils/getPoolsListParams.ts).
The scan excludes flagged spam and includes small pools below Explore's default
discovery thresholds. It covers Ethereum, BNB Chain, Base, Arbitrum One,
ZKsync Era, Linea, Monad, Robinhood, Arc, Optimism, Unichain, Polygon, X Layer,
World Chain, Soneium, MegaETH, Celo, Avalanche, Ink, and Zora.

[Aero](https://app.aero.xyz/liquidity/pools) covers Basic Stable, Basic Volatile,
and Slipstream concentrated liquidity pools on Base, Ethereum, Arbitrum One,
Optimism, Robinhood, Arc, Ink, and Elysium. The scanner reads the current Aero
`LpSugar` contracts through public RPC endpoints, using one block per network.
It requests a 24-hour window even though the Aero app displays 48 hours.
Each fee is the rate reported at that block and may change.

The scanner values each side of an Aero swap using the saved spot USDT rates
for verified token addresses. It averages the two values to count each swap
once, or uses the single priced side. With neither side priced, the report
shows token volume and excludes the pool from the USDT total. **TVL ≈**
estimates both reserves using spot rates and, if one is missing, the pool's
current exchange rate. The scanner uses the
[Slipstream price](https://github.com/dromos-labs/metadex-slipstream-public/blob/main/contracts/core/interfaces/pool/ICLPoolState.sol)
or the [stable](https://github.com/dromos-labs/metadex-public/blob/main/V3/src/pools/StablePool.sol)
or [volatile](https://github.com/dromos-labs/metadex-public/blob/main/V3/src/pools/VolatilePool.sol)
pool's reserve formula.

By default, Aero links select the exact chain and pool address on the liquidity
page. Installing the optional `aero` extra with `python -m pip install '.[aero]'`
adds PyCryptodome for [checksummed addresses](https://eips.ethereum.org/EIPS/eip-55)
so newly generated links open the pool detail page directly.

Asset matching uses chain and contract address. Bybit, KuCoin, and MEXC supply
addresses in their withdrawal snapshots, and Bitget supplies them through its
public coin metadata. An exchange supplies evidence only for bases it lists.
Known native tokens also match their canonical wrapped contracts, including
BNB/WBNB and SOL/WSOL. A completed lookup with zero pools means zero on the
checked networks in that snapshot. Unresolved or conflicting addresses,
unsupported networks, and incomplete or failed lookups have separate statuses.
[Bitget coin metadata](https://www.bitget.com/docs/catalog/market/market-data).

Checks: `python -m unittest discover -s tests` and `node --test tests/test_universe.cjs`.
