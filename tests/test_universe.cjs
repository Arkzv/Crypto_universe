const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

const html=fs.readFileSync(path.join(__dirname,'../universe.html'),'utf8');
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];

function venue(exchange,volume=0){
  return {exchange,quote_volume:volume,quote_currency:'USDT',volume_pct:0};
}
function spot(base,quote,venues){
  return {pair:base+'/'+quote,base_asset:base,quote_asset:quote,venues,
    venue_count:venues.length,total_quote_volume:0,total_usdt_volume:0};
}
function contract(base,quote,flags={is_active:true}){
  return {base_asset:base,quote_asset:quote,pair:base+'/'+quote,flags};
}
function futures(exchange,pairs,collection_status='ok'){
  return {exchange,pairs,collection_status,universe_type:'futures',generated_at:'2026-09-25T12:00:00Z'};
}

async function page(data,responses={},pageScript=script){
  const nodes=new Map();
  const requests=[];
  function element(){
    const listeners=new Map();
    const attributes=new Map();
    return {innerHTML:'',textContent:'',value:'',checked:false,style:{},children:[],
      classList:{toggle(){},remove(){}},scrollIntoView(){},
      querySelectorAll(selector){
        if(!selector.endsWith('.pool-cell'))return [];
        // Simulate incremental pool updates after the spot table has rendered.
        const table=this;
        const cells=/<td class="pool-cell">.*?<\/td>/g;
        return [...table.innerHTML.matchAll(cells)].map((_,index)=>({
          set innerHTML(content){
            let i=0;
            table.innerHTML=table.innerHTML.replace(cells,cell=>
              i++===index?'<td class="pool-cell">'+content+'</td>':cell);
          }
        }));
      },
      setAttribute(name,value){attributes.set(name,value);},
      getAttribute(name){return attributes.get(name);},
      addEventListener(type,callback){
        if(!listeners.has(type))listeners.set(type,[]);
        listeners.get(type).push(callback);
      },
      dispatchEvent(event){
        for(const callback of listeners.get(event.type)||[])callback({...event,target:event.target||this});
      },
      replaceChildren(){this.innerHTML='';},
      appendChild(child){this.children.push(child);},insertAdjacentHTML(where,text){this.innerHTML+=text;}};
  }
  const headers=new Map([...html.matchAll(/<th data-col="([^"]+)">/g)].map(([,col])=>{
    const header=element();
    const arrow=element();
    header.dataset={col};
    header.querySelector=selector=>selector==='.arrow'?arrow:null;
    return [col,header];
  }));
  const document={
    getElementById(id){if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);},
    querySelectorAll(selector){
      if(selector==='th[data-col]')return [...headers.values()];
      return [];
    },addEventListener(){},createElement:element,
  };
  const context=vm.createContext({document,URL,AbortController,setTimeout,clearTimeout,
    window:{addEventListener(){},location:{href:'https://example.test/Crypto_universe/universe.html'}},
    async fetch(url){
      const file=new URL(url).pathname.split('/').pop();
      requests.push(file);
      if(file==='spot_universe_combined.json')return {ok:true,json:async()=>data};
      const payload=responses[file];
      if(payload instanceof Error)throw payload;
      return {ok:payload!==undefined,status:payload===undefined?404:200,json:async()=>payload};
    },
  });
  vm.runInContext(pageScript,context);
  // Allow the initial fetch, JSON parsing, and parallel futures requests to settle.
  await new Promise(resolve=>setImmediate(resolve));
  return {context,nodes,headers,requests,evaluate:code=>vm.runInContext(code,context)};
}

test('shows active venues even at zero volume and matches multiplier contracts across exchanges',async()=>{
  const data={generated_at:'today',exchanges:['mexc','okx'],pairs:[
    spot('BTC','USDT',[venue('mexc'),venue('okx')]),
    spot('BTC','USD',[venue('okx')]),
    spot('PEPE','USDT',[venue('mexc')]),
  ]};
  const result=await page(data,{
    'fut_universe_mexc.json':futures('mexc',[
      contract('BTC','USDT'),contract('BTC','USDT'),contract('PEPE','USDT',{is_active:false}),
      contract('1000PEPE','USDT'),contract('BTC','USD',{is_tradable:'true'}),
    ]),
    'fut_universe_okx.json':futures('okx',[
      contract('BTC','USD'),contract('BTC','USDT',{is_active:false,is_tradable:true}),
      contract('PEPE','USDT',{}),
    ]),
  });
  assert.equal(result.evaluate('[...allRows[0]._exchanges].sort().join(",")'),'mexc,okx');
  assert.equal(result.evaluate('allRows[0]._futuresExchanges.join(",")'),'mexc');
  assert.equal(result.evaluate('allRows[1]._futuresExchanges.join(",")'),'okx');
  assert.equal(result.evaluate('allRows[2]._futuresExchanges.join(",")'),'mexc');
  assert.match(result.nodes.get('pairTable').innerHTML,/class="exchange-list"><span class="future-venue" [^>]+>MEXC <span class="vol">—<\/span>/);
  assert.match(result.nodes.get('pairTable').innerHTML,/mexc.com\/exchange\/BTC_USDT/);
  assert.equal(result.nodes.get('tableWrap').style.display,'block');
});

test('multiplier matches keep native symbols, exact quotes and unscaled turnover',async()=>{
  const data={exchanges:['binance','hyperliquid','bybit','coinbase'],pairs:[
    spot('PEPE','USDT',[venue('binance')]),spot('PEPE','USDC',[venue('coinbase')]),
    spot('PEPE','USD',[venue('coinbase')]),spot('SHIB','USDT',[venue('bybit')]),
  ]};
  const priced=(base,symbol,usdt_volume,quote='USDT')=>({
    ...contract(base,quote),symbol,volume_24h:{usdt_volume},
  });
  const binance=priced('1000PEPE','1000PEPEUSDT',125.25);
  const result=await page(data,{
    'fut_universe_binance.json':futures('binance',[
      binance,priced('PEPE','PEPEUSDT_270326',25),contract('1000SHIB','USDT',{is_active:false}),
    ]),
    'fut_universe_hyperliquid.json':futures('hyperliquid',[priced('KPEPE','kPEPE',100)]),
    'fut_universe_bybit.json':futures('bybit',[priced('SHIB1000','SHIB1000USDT',300)]),
    'fut_universe_coinbase.json':futures('coinbase',[priced('1000PEPE','1000PEPE_USDC-PERPETUAL',13,'USDC')]),
  });
  assert.equal(result.evaluate('allRows[0]._futuresExchanges.join(",")'),'binance,hyperliquid');
  assert.equal(result.evaluate('allRows[0]._futuresTotal'),250.25);
  assert.match(result.evaluate('futuresExchangesHTML(allRows[0])'),/2 of 2 active contracts · 1000PEPEUSDT, PEPEUSDT_270326/);
  assert.match(result.evaluate('futuresExchangesHTML(allRows[0])'),/kPEPE/);
  assert.equal(binance.pair,'1000PEPE/USDT');
  assert.equal(binance.base_asset,'1000PEPE');
  assert.equal(result.evaluate('allRows[1]._futuresTotal'),13);
  assert.equal(result.evaluate('allRows[2]._futuresTotal'),null);
  assert.equal(result.evaluate('allRows[3]._futuresExchanges.join(",")'),'bybit');
  result.headers.get('futures').dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result),['SHIB/USDT','PEPE/USDT','PEPE/USDC','PEPE/USD']);
  selectExchange(result,'excludeFutures','hyperliquid');
  assert.deepEqual(shownPairs(result),['SHIB/USDT','PEPE/USDC','PEPE/USD']);
});

test('scaled spot rows retain their identity and share a single sum per underlying and quote',async()=>{
  const bases=['BABYDOGE','1MBABYDOGE','SATS','1000SATS','CHEEMS','1000CHEEMS','CAT','1000CAT','MOG'];
  const data={exchanges:['binance','gate','bingx','bitget','kucoin','bybit'],pairs:
    bases.map(base=>spot(base,'USDT',[venue('binance')]))};
  const priced=base=>({...contract(base,'USDT'),volume_24h:{usdt_volume:10}});
  const result=await page(data,{
    'fut_universe_binance.json':futures('binance',['1MBABYDOGE','1000SATS','1000CHEEMS','1000CAT'].map(priced)),
    'fut_universe_gate.json':futures('gate',['MBABYDOGE','SATS','CHEEMS','CAT'].map(priced)),
    'fut_universe_bingx.json':futures('bingx',['1000000BABYDOGE','10000SATS','1000000MOG'].map(priced)),
    'fut_universe_bitget.json':futures('bitget',[priced('1MCHEEMS')]),
    'fut_universe_kucoin.json':futures('kucoin',[priced('10000CAT')]),
    'fut_universe_bybit.json':futures('bybit',[priced('1000MOG')]),
  });
  assert.deepEqual(Array.from(result.evaluate('allRows.map(r=>r.base_asset)')),bases);
  assert.deepEqual(Array.from(result.evaluate('allRows.map(r=>r._futuresTotal)')),[30,30,30,30,30,30,30,30,20]);
  assert.match(result.nodes.get('pairTable').innerHTML,/binance.com\/en\/trade\/1000SATS_USDT/);
  selectExchange(result,'excludeFutures','gate');
  assert.deepEqual(shownPairs(result),['MOG/USDT']);
});

test('unknown denominations, ordinary tickers and builder namespaces stay distinct',async()=>{
  const {evaluate}=await page({exchanges:[],pairs:[]});
  for(const [exchange,base] of [
    ['binance','1000000BOB'],['binance','1000UNKNOWN'],['bybit','1INCH'],['bybit','2Z'],
    ['gate','METH'],['hyperliquid','KAVA'],['hyperliquid','HYNA:1000PEPE'],
    ['hyperliquid','XYZ:KPEPE'],['mexc','KPEPE'],['mexc','MBABYDOGE'],
  ]){
    assert.equal(evaluate(`futuresPairKey('${base}','USDT','${exchange}')`),base+'/USDT');
  }
});

test('missing and failed snapshots display unknown availability without breaking spot data',async()=>{
  const data={exchanges:['mexc','bybit','okx'],pairs:[spot('BTC','USDT',[venue('mexc')])]};
  const result=await page(data,{
    'fut_universe_mexc.json':futures('mexc',[contract('BTC','USDT')]),
    'fut_universe_okx.json':futures('okx',[],'error'),
  });
  assert.match(result.nodes.get('futuresCoverage').textContent,/Incomplete: Bybit, OKX/);
  assert.match(result.evaluate('futuresExchangesHTML(allRows[0])'),/MEXC.*\+ \?/);
  assert.equal(result.evaluate('allRows.length'),1);
  assert.ok(result.requests.includes('fut_universe_bybit.json'));
});

test('partial snapshots contribute known contracts and unsupported exchanges do not create a gap',async()=>{
  const data={exchanges:['binance','upbit'],pairs:[spot('BTC','USDT',[venue('binance')])]};
  const partial=await page(data,{
    'fut_universe_binance.json':futures('binance',[contract('BTC','USDT')],'partial'),
    'fut_universe_upbit.json':futures('upbit',[],'unsupported'),
  });
  assert.equal(partial.evaluate('allRows[0]._futuresExchanges.join(",")'),'binance');
  assert.match(partial.nodes.get('futuresCoverage').textContent,/Incomplete: Binance/);
  assert.match(partial.nodes.get('futuresCoverage').textContent,/Futures unavailable: Upbit/);
  const unsupported=await page({...data,exchanges:['upbit']},{
    'fut_universe_upbit.json':futures('upbit',[],'unsupported'),
  });
  assert.equal(unsupported.evaluate('futuresIncomplete'),false);
  assert.equal(unsupported.evaluate('futuresExchangesHTML(allRows[0])'),'—');
});

test('mismatched payloads are rejected and only in-scope files are requested',async()=>{
  const data={exchanges:['bybit'],pairs:[spot('BTC','USDT',[venue('bybit')])]};
  const result=await page(data,{'fut_universe_bybit.json':futures('mexc',[contract('BTC','USDT')])});
  assert.equal(result.evaluate('allRows[0]._futuresExchanges.length'),0);
  assert.match(result.evaluate('futuresExchangesHTML(allRows[0])'),/Unknown/);
  assert.deepEqual(result.requests,['spot_universe_combined.json','fut_universe_bybit.json',
    'pancakeswap_pools.json','uniswap_pools.json','aero_pools.json']);
});

test('futures header sorts by unrounded USDT totals, keeping missing values last and venue ranking fixed',async()=>{
  const data={exchanges:['mexc','okx'],pairs:['BTC','ETH','SOL','DOT'].map(base=>spot(base,'USDT',[venue('okx')]))};
  const priced=(base,usdt_volume)=>({...contract(base,'USDT'),volume_24h:{usdt_volume}});
  const result=await page(data,{
    'fut_universe_mexc.json':futures('mexc',[priced('ETH',400),priced('SOL',0)]),
    'fut_universe_okx.json':futures('okx',[priced('ETH',600),priced('BTC',1001),contract('DOT','USDT')]),
  });
  const header=result.headers.get('futures');
  header.dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result),['BTC/USDT','ETH/USDT','SOL/USDT','DOT/USDT']);
  assert.equal(header.getAttribute('aria-sort'),'descending');
  assert.match(result.evaluate('futuresExchangesHTML(allRows[2])'),/Total <span class="vol">0 USDT/);
  assert.equal(result.evaluate('allRows[3]._futuresTotal'),null);
  header.dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result),['SOL/USDT','ETH/USDT','BTC/USDT','DOT/USDT']);
  result.nodes.get('search').value='ETH';
  result.evaluate('applyFilters()');
  assert.deepEqual(shownPairs(result),['ETH/USDT']);
  assert.match(result.nodes.get('pairTable').innerHTML,/Total .*1.0K USDT.*OKX .*600.00 USDT.*MEXC .*400.00 USDT/);
});

test('malformed futures contracts cannot break the spot table',async()=>{
  const result=await page({exchanges:['okx'],pairs:[spot('BTC','USDT',[venue('okx')])]}, {
    'fut_universe_okx.json':futures('okx',[null]),
  });
  assert.equal(result.nodes.get('tableWrap').style.display,'block');
  assert.match(result.nodes.get('futuresCoverage').textContent,/Incomplete: OKX/);
});

test('Bitfinex is listed at zero volume and links use native asset codes',async()=>{
  const data={exchanges:['bitfinex','bybit'],pairs:[
    spot('BTC','USDT',[{...venue('bitfinex'),symbol:'tBTCUST'},venue('bybit',10)]),
    spot('DASH','USDT',[{...venue('bitfinex'),symbol:'tDSHUST'}]),
    spot('LONG','USDC',[{...venue('bitfinex'),symbol:'tLONG:UDC'}]),
    spot('BTC','USD',[venue('bybit')]),
  ]};
  const result=await page(data,{
    'fut_universe_bitfinex.json':futures('bitfinex',[
      contract('BTC','USDT'),contract('DASH','USDT'),contract('BTC','USD',{is_active:false}),
    ]),
    'fut_universe_bybit.json':futures('bybit',[]),
  });
  assert.deepEqual(result.requests,['spot_universe_combined.json','fut_universe_bitfinex.json','fut_universe_bybit.json',
    'pancakeswap_pools.json','uniswap_pools.json','aero_pools.json']);
  assert.match(result.evaluate('buildDistHTML(allRows[0])'),/>Bitfinex<\/a>/);
  assert.match(result.evaluate('futuresExchangesHTML(allRows[0])'),/Bitfinex <span class="vol">—/);
  assert.equal(result.evaluate('futuresExchangesHTML(allRows[3])'),'—');
  for(const [index,native] of [[0,'BTC%3AUST'],[1,'DSH%3AUST'],[2,'LONG%3AUDC']]){
    const link='https://trading.bitfinex.com/t/'+native+'?type=exchange';
    assert.ok(result.evaluate(`buildDistHTML(allRows[${index}])`).includes(link));
  }
  assert.match(result.nodes.get('includeExchanges').innerHTML,/Bitfinex/);
  assert.match(result.nodes.get('excludeExchanges').innerHTML,/Bitfinex/);
});

test('Hyperliquid links use display pairs and the perp filter respects the quote',async()=>{
  const data={exchanges:['hyperliquid','bybit'],pairs:[
    spot('HYPE','USDC',[{...venue('hyperliquid',10),symbol:'@107'}]),
    spot('BTC','USDC',[{...venue('hyperliquid'),symbol:'@142'}]),
    spot('BTC','USDT',[venue('bybit')]),
  ]};
  const result=await page(data,{
    'fut_universe_hyperliquid.json':futures('hyperliquid',[
      contract('BTC','USDT'),{...contract('HYPE','USDC'),volume_24h:{usdt_volume:25}},
    ]),
    'fut_universe_bybit.json':futures('bybit',[]),
  });
  assert.ok(result.evaluate('buildDistHTML(allRows[1])').includes('https://app.hyperliquid.xyz/trade/BTC/USDC'));
  assert.match(result.evaluate('futuresExchangesHTML(allRows[0])'),/Hyperliquid .*25.00 USDT/);
  assert.match(result.nodes.get('excludeFuturesExchanges').innerHTML,/Hyperliquid/);
  selectExchange(result,'include','hyperliquid');
  assert.equal(shownPairs(result).length,2);
  selectExchange(result,'excludeFutures','hyperliquid');
  assert.deepEqual(shownPairs(result),['BTC/USDC']);
});

test('funding explorer loads hourly Hyperliquid rates and preserves native perp symbols',async()=>{
  const funding=fs.readFileSync(path.join(__dirname,'../funding_universe.html'),'utf8');
  const result=await page(null,{
    'fut_funding_rates_hyperliquid.json':{exchange:'hyperliquid',source:{funding_interval_hours:1},pairs:[
      {...contract('HYPE','USDC'),symbol:'HYPE',funding_rate:'0'},
      {...contract('KPEPE','USDT'),symbol:'kPEPE',funding_rate:'-0.0001'},
    ]},
    'spot_universe_hyperliquid.json':{pairs:[spot('HYPE','USDC',[])]},
  },funding.match(/<script>([\s\S]*?)<\/script>/)[1]);
  assert.match(result.nodes.get('headRow').innerHTML,/Hyperliquid \(1h\)/);
  const table=result.nodes.get('tbody').innerHTML;
  assert.ok(table.includes('https://app.hyperliquid.xyz/trade/kPEPE'));
  assert.match(table,/-0.0100%/);
  assert.match(table,/0.0000%/);
  assert.equal(table.match(/class="spot-gap"/g).length,1);
});

test('BingX spot links use native symbols and its perps feed the futures filter',async()=>{
  const data={exchanges:['bingx','bybit'],pairs:[
    spot('BTC','USDT',[{...venue('bingx',10),symbol:'BTC-USDT'},venue('bybit',20)]),
    spot('TRUMP','USDT',[{...venue('bingx',5),symbol:'TRUMPSOL-USDT'}]),
  ]};
  const result=await page(data,{
    'fut_universe_bingx.json':futures('bingx',[
      {...contract('TRUMP','USDT'),volume_24h:{usdt_volume:40}},contract('BTC','USD'),
    ]),
    'fut_universe_bybit.json':futures('bybit',[]),
  });
  assert.ok(result.evaluate('buildDistHTML(allRows[0])').includes('https://bingx.com/en/spot/BTCUSDT'));
  assert.ok(result.evaluate('buildDistHTML(allRows[1])').includes('https://bingx.com/en/spot/TRUMPSOLUSDT'));
  assert.match(result.evaluate('buildDistHTML(allRows[0])'),/>BingX<\/a>/);
  assert.match(result.evaluate('futuresExchangesHTML(allRows[1])'),/BingX .*40.00 USDT/);
  assert.equal(result.evaluate('futuresExchangesHTML(allRows[0])'),'—');
  assert.match(result.nodes.get('excludeFuturesExchanges').innerHTML,/BingX/);
  selectExchange(result,'excludeFutures','bingx');
  assert.deepEqual(shownPairs(result),['BTC/USDT']);
});

test('funding explorer shows per-contract BingX intervals and perpetual links',async()=>{
  const funding=fs.readFileSync(path.join(__dirname,'../funding_universe.html'),'utf8');
  const result=await page(null,{
    'fut_funding_rates_bingx.json':{exchange:'bingx',source:{},pairs:[
      {...contract('TRUMP','USDT'),symbol:'TRUMPSOL-USDT',funding_rate:'-0.00002',
        funding_interval_hours:4,next_funding_time_ms:Date.UTC(2026,11,16,12)},
      {...contract('BTC','USD'),symbol:'BTC-USD',funding_rate:'0.00005'},
    ]},
    'spot_universe_bingx.json':{pairs:[spot('TRUMP','USDT',[])]},
  },funding.match(/<script>([\s\S]*?)<\/script>/)[1]);
  assert.match(result.nodes.get('headRow').innerHTML,/>BingX</);
  const table=result.nodes.get('tbody').innerHTML;
  assert.ok(table.includes('https://bingx.com/en/perpetual/TRUMPSOL-USDT'));
  assert.ok(table.includes('https://bingx.com/en/perpetual/BTC-USD'));
  assert.ok(table.includes('TRUMPSOL-USDT | 4h interval | Next funding 2026-12-16T12:00:00.000Z'));
  assert.match(table,/-0.0020%/);
  assert.equal(table.match(/class="spot-gap"/g).length,1);
});

test('Kraken spot links use display tickers and its USD futures match USD spot pairs',async()=>{
  const data={exchanges:['kraken'],pairs:[
    spot('BTC','USD',[{...venue('kraken',10),symbol:'XBT/USD'}]),
    spot('DOGE','EUR',[{...venue('kraken',5),symbol:'XDG/EUR'}]),
    spot('AAPLX','USD',[{...venue('kraken',3),symbol:'AAPLx/USD'}]),
  ]};
  const result=await page(data,{
    'fut_universe_kraken.json':futures('kraken',[{...contract('BTC','USD'),volume_24h:{usdt_volume:70}}]),
  });
  assert.ok(result.evaluate('buildDistHTML(allRows[0])').includes('https://pro.kraken.com/app/trade/btc-usd'));
  assert.ok(result.evaluate('buildDistHTML(allRows[1])').includes('https://pro.kraken.com/app/trade/doge-eur'));
  // Tokenized stocks have no Kraken Pro page.
  assert.ok(!result.evaluate('buildDistHTML(allRows[2])').includes('kraken.com'));
  assert.match(result.evaluate('futuresExchangesHTML(allRows[0])'),/Kraken .*70.00 USDT/);
  assert.match(result.nodes.get('excludeFuturesExchanges').innerHTML,/Kraken/);
});

test('funding explorer shows hourly Kraken rates with perpetual links',async()=>{
  const funding=fs.readFileSync(path.join(__dirname,'../funding_universe.html'),'utf8');
  const result=await page(null,{
    'fut_funding_rates_kraken.json':{exchange:'kraken',source:{funding_interval_hours:1},pairs:[
      {...contract('BTC','USD'),symbol:'PF_XBTUSD',funding_rate:'-0.00001'},
      {...contract('AAPLX','USD'),symbol:'PF_AAPLXUSD',funding_rate:'0.00002'},
    ]},
    'spot_universe_kraken.json':{pairs:[spot('BTC','USD',[])]},
  },funding.match(/<script>([\s\S]*?)<\/script>/)[1]);
  assert.match(result.nodes.get('headRow').innerHTML,/Kraken \(1h\)/);
  const table=result.nodes.get('tbody').innerHTML;
  assert.ok(table.includes('https://pro.kraken.com/app/trade/futures-btc-usd-perp'));
  assert.ok(table.includes('https://pro.kraken.com/app/trade/futures-aaplx-usd-perp'));
  assert.match(table,/-0.0010%/);
  assert.equal(table.match(/class="spot-gap"/g).length,1);
});

function exchangeFilterPage(){
  return page({exchanges:['binance','bitget','bybit'],pairs:[
    spot('BTC','USDT',[venue('bitget'),venue('binance',10),venue('bybit',20)]),
    spot('ETH','USDT',[venue('bitget',20),venue('bybit',30)]),
    spot('SOL','USDT',[venue('bitget')]),
    spot('BNB','USDT',[venue('binance',8)]),
    spot('XRP','USDT',[venue('bybit',15)]),
    spot('BTC','USD',[venue('bitget',40)]),
    spot('ETH','USD',[venue('binance',10)]),
  ]},{
    // A Binance futures listing must not affect spot inclusion or exclusion.
    'fut_universe_binance.json':futures('binance',[contract('SOL','USDT')]),
    'fut_universe_bitget.json':futures('bitget',[]),
    'fut_universe_bybit.json':futures('bybit',[]),
  });
}

function selectExchange(result,group,exchange,checked=true){
  result.nodes.get(group+'Exchanges').dispatchEvent({
    type:'change',target:{type:'checkbox',value:exchange,checked},
  });
}

function matchMode(result,mode){
  result.nodes.get(mode==='all'?'exchangeMatchAll':'exchangeMatchAny').dispatchEvent({
    type:'change',target:{value:mode,checked:true},
  });
}

function shownPairs(result){
  return Array.from(result.evaluate('groups.flatMap(group=>group.pairs.map(row=>row.pair))'));
}

test('any inclusion keeps pairs on at least one selection, including other venues and zero volume',async()=>{
  const result=await exchangeFilterPage();
  assert.equal(shownPairs(result).length,7);
  selectExchange(result,'include','bitget');
  assert.deepEqual(shownPairs(result),['BTC/USDT','BTC/USD','ETH/USDT','SOL/USDT']);
  selectExchange(result,'include','bybit');
  assert.deepEqual(shownPairs(result),['BTC/USDT','BTC/USD','ETH/USDT','SOL/USDT','XRP/USDT']);
  assert.equal(result.nodes.get('exchangeFilterSummary').textContent,'Listed on any of: Bitget, Bybit · No exclusions');
  selectExchange(result,'include','bitget',false);
  assert.deepEqual(shownPairs(result),['BTC/USDT','ETH/USDT','XRP/USDT']);
});

test('all inclusion requires every selected exchange and allows additional exchanges',async()=>{
  const result=await exchangeFilterPage();
  selectExchange(result,'include','bitget');
  selectExchange(result,'include','bybit');
  matchMode(result,'all');
  assert.deepEqual(shownPairs(result),['BTC/USDT','ETH/USDT']);
  assert.equal(result.nodes.get('exchangeFilterSummary').textContent,'Listed on all of: Bitget, Bybit · No exclusions');
  selectExchange(result,'include','binance');
  assert.deepEqual(shownPairs(result),['BTC/USDT']);
  matchMode(result,'any');
  assert.equal(shownPairs(result).length,7);
});

test('Bitget inclusion and Binance exclusion combine in either inclusion mode',async()=>{
  const result=await exchangeFilterPage();
  selectExchange(result,'include','bitget');
  selectExchange(result,'exclude','binance');
  assert.deepEqual(shownPairs(result),['ETH/USDT','SOL/USDT','BTC/USD']);
  assert.match(result.nodes.get('exchangeFilterSummary').textContent,/Not listed on: Binance/);
  // SOL stays despite its Binance futures listing.
  assert.match(result.nodes.get('pairTable').innerHTML,/class="exchange-list"><span class="future-venue" [^>]+>Binance <span class="vol">—<\/span>/);
  selectExchange(result,'include','bybit');
  matchMode(result,'all');
  assert.deepEqual(shownPairs(result),['ETH/USDT']);
});

test('empty inclusion is unrestricted in both modes and multiple exclusions reject any match',async()=>{
  const result=await exchangeFilterPage();
  matchMode(result,'all');
  assert.equal(shownPairs(result).length,7);
  selectExchange(result,'exclude','binance');
  selectExchange(result,'exclude','bybit');
  assert.deepEqual(shownPairs(result),['SOL/USDT','BTC/USD']);
  matchMode(result,'any');
  assert.deepEqual(shownPairs(result),['SOL/USDT','BTC/USD']);
  selectExchange(result,'exclude','bitget');
  assert.deepEqual(shownPairs(result),[]);
  assert.match(result.nodes.get('pairTable').innerHTML,/colspan="9".*No pairs match these filters/);
  result.nodes.get('resetExchangeFilters').dispatchEvent({type:'click'});
  assert.equal(shownPairs(result).length,7);
  assert.equal(result.nodes.get('exchangeFilterSummary').textContent,'All spot pairs · No exclusions');
});

test('moving an exchange between include and exclude clears the opposite selection',async()=>{
  const result=await exchangeFilterPage();
  selectExchange(result,'include','bitget');
  selectExchange(result,'exclude','bitget');
  assert.equal(result.evaluate('includedExchanges.size'),0);
  assert.deepEqual(shownPairs(result),['BNB/USDT','XRP/USDT','ETH/USD']);
  selectExchange(result,'include','bitget');
  assert.equal(result.evaluate('excludedExchanges.size'),0);
  assert.deepEqual(shownPairs(result),['BTC/USDT','BTC/USD','ETH/USDT','SOL/USDT']);
});

test('Binance and KuCoin exclusions hide active futures including multipliers, independently of spot venues',async()=>{
  const data={exchanges:['binance','bitget','kucoin'],pairs:[
    spot('BTC','USDT',[venue('bitget'),venue('binance')]),
    spot('ETH','USDT',[venue('bitget')]),
    spot('SOL','USDT',[venue('bitget')]),
    spot('BTC','USD',[venue('bitget')]),
    spot('PEPE','USDT',[venue('bitget')]),
    spot('ADA','USDT',[venue('bitget')]),
  ]};
  const result=await page(data,{
    'fut_universe_binance.json':futures('binance',[
      contract('BTC','USDT'),contract('SOL','USDT'),contract('1000PEPE','USDT'),
    ]),
    'fut_universe_kucoin.json':futures('kucoin',[
      contract('BTC','USDT'),contract('ETH','USDT'),
      contract('PEPE','USDT',{is_active:false,is_tradable:true}),
    ]),
    'fut_universe_bitget.json':futures('bitget',[contract('ADA','USDT')]),
  });
  assert.match(html,/<legend>Exclude futures<\/legend>/);
  assert.match(result.nodes.get('excludeFuturesExchanges').innerHTML,/Binance/);
  assert.match(result.nodes.get('excludeFuturesExchanges').innerHTML,/KuCoin/);
  assert.equal(shownPairs(result).length,6);
  selectExchange(result,'excludeFutures','binance');
  assert.deepEqual(shownPairs(result),['ETH/USDT','BTC/USD','ADA/USDT']);
  selectExchange(result,'excludeFutures','kucoin');
  assert.deepEqual(shownPairs(result),['BTC/USD','ADA/USDT']);
  assert.equal(result.nodes.get('exchangeFilterSummary').textContent,
    'All spot pairs · Exclude futures on: Binance, KuCoin');
  assert.match(result.nodes.get('stats').innerHTML,/<b>2<\/b> of <b>6<\/b> pairs/);
  selectExchange(result,'excludeFutures','binance',false);
  assert.deepEqual(shownPairs(result),['SOL/USDT','BTC/USD','PEPE/USDT','ADA/USDT']);
  selectExchange(result,'excludeFutures','kucoin',false);
  assert.equal(shownPairs(result).length,6);
  assert.equal(result.nodes.get('exchangeFilterSummary').textContent,'All spot pairs · No exclusions');
});

test('futures exclusion allows the same exchange in either spot group without clearing selections',async()=>{
  const result=await exchangeFilterPage();
  selectExchange(result,'include','binance');
  selectExchange(result,'excludeFutures','binance');
  assert.deepEqual(shownPairs(result),['BTC/USDT','BNB/USDT','ETH/USD']);
  selectExchange(result,'include','bitget');
  assert.deepEqual(shownPairs(result),['BTC/USDT','BTC/USD','ETH/USDT','ETH/USD','BNB/USDT']);
  matchMode(result,'all');
  assert.deepEqual(shownPairs(result),['BTC/USDT']);
  selectExchange(result,'exclude','binance');
  assert.deepEqual(shownPairs(result),['ETH/USDT','BTC/USD']);
  assert.equal(result.nodes.get('exchangeFilterSummary').textContent,
    'Listed on all of: Bitget · Not listed on: Binance · Exclude futures on: Binance');
  selectExchange(result,'include','binance');
  assert.deepEqual(shownPairs(result),['BTC/USDT']);
  matchMode(result,'any');
  assert.deepEqual(shownPairs(result),['BTC/USDT','BTC/USD','ETH/USDT','ETH/USD','BNB/USDT']);
  selectExchange(result,'excludeFutures','binance',false);
  assert.deepEqual(shownPairs(result),['BTC/USDT','BTC/USD','ETH/USDT','ETH/USD','SOL/USDT','BNB/USDT']);
});

test('futures exclusion uses known partial listings and keeps unknown availability visible',async()=>{
  const result=await page({exchanges:['binance','bitget','bybit','kucoin','upbit'],pairs:[
    spot('BTC','USDT',[venue('bitget')]),spot('ETH','USDT',[venue('bitget')]),
  ]},{
    'fut_universe_binance.json':futures('binance',[contract('BTC','USDT')],'partial'),
    'fut_universe_bitget.json':futures('bitget',[]),
    'fut_universe_kucoin.json':futures('kucoin',[contract('ETH','USDT')],'error'),
    'fut_universe_upbit.json':futures('upbit',[],'unsupported'),
  });
  for(const exchange of ['bybit','kucoin','upbit'])selectExchange(result,'excludeFutures',exchange);
  assert.deepEqual(shownPairs(result),['BTC/USDT','ETH/USDT']);
  selectExchange(result,'excludeFutures','binance');
  assert.deepEqual(shownPairs(result),['ETH/USDT']);
  assert.match(result.nodes.get('pairTable').innerHTML,/Unknown/);
  assert.match(result.nodes.get('futuresCoverage').textContent,/Incomplete: Binance, Bybit, KuCoin/);
  assert.match(result.nodes.get('futuresCoverage').textContent,/Futures unavailable: Upbit/);
});

test('exchange filters compose with search, quote, primary exchange, and sorting; reset preserves other filters',async()=>{
  const result=await exchangeFilterPage();
  selectExchange(result,'include','bitget');
  selectExchange(result,'exclude','binance');
  result.nodes.get('quoteFilter').value='USDT';
  result.nodes.get('quoteFilter').dispatchEvent({type:'change'});
  assert.deepEqual(shownPairs(result),['ETH/USDT','SOL/USDT']);
  result.evaluate("sortCol='pair';sortAsc=false;doSort()");
  assert.deepEqual(shownPairs(result),['SOL/USDT','ETH/USDT']);
  selectExchange(result,'excludeFutures','binance');
  assert.deepEqual(shownPairs(result),['ETH/USDT']);
  result.nodes.get('search').value='eth';
  result.nodes.get('search').dispatchEvent({type:'input'});
  result.nodes.get('primaryExchangeFilter').value='bybit';
  result.nodes.get('primaryExchangeFilter').dispatchEvent({type:'change'});
  assert.deepEqual(shownPairs(result),['ETH/USDT']);
  matchMode(result,'all');
  result.nodes.get('resetExchangeFilters').dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result),['ETH/USDT']);
  assert.equal(result.evaluate('includedExchanges.size+excludedExchanges.size+excludedFuturesExchanges.size'),0);
  assert.equal(result.nodes.get('exchangeMatchAny').checked,true);
  assert.equal(result.nodes.get('exchangeMatchAll').checked,false);
  assert.equal(result.nodes.get('search').value,'eth');
  assert.equal(result.nodes.get('quoteFilter').value,'USDT');
  assert.equal(result.nodes.get('primaryExchangeFilter').value,'bybit');
});

function pairRows(result){
  // Only count cells of the main table, excluding each nested venue table.
  const outer=result.nodes.get('pairTable').innerHTML.replace(/<table\b.*?<\/table>/g,'');
  return [...outer.matchAll(/<tr>(.*?)<\/tr>/g)].map(([,row])=>row);
}

test('pagination limits rendering to one page of bases and filters reset the rank',async()=>{
  const pairs=Array.from({length:601},(_,i)=>spot('A'+i,'USDT',[venue('bybit',i)]));
  const result=await page({pairs});
  const search=result.nodes.get('search');
  const pager=result.nodes.get('topPager');
  assert.equal(pairRows(result).length,50);
  assert.match(pager.innerHTML,/of 13/);
  pager.dispatchEvent({type:'click',target:{dataset:{step:'1'}}});
  assert.equal(pairRows(result).length,50);
  assert.match(pairRows(result)[0],/^<td>51<\/td><td>A50<\/td><td>A50\/USDT/);
  pager.dispatchEvent({type:'change',target:{value:'13'}});
  assert.equal(pairRows(result).length,1);
  assert.match(pairRows(result)[0],/^<td>601<\/td><td>A600<\/td>/);
  search.value='A600/';
  search.dispatchEvent({type:'input'});
  assert.equal(pager.hidden,true);
  assert.match(pairRows(result)[0],/^<td>1<\/td><td>A600<\/td><td>A600\/USDT/);
  search.value='';
  search.dispatchEvent({type:'input'});
  assert.equal(pager.hidden,false);
  assert.equal(pairRows(result).length,50);
});

function openMarkets(result,row,market){
  const details={dataset:{row,market},open:true,childElementCount:1,
    matches:selector=>selector==='details.market-details',
    insertAdjacentHTML(where,html){this.html=html;this.childElementCount++;}};
  result.nodes.get('pairTable').dispatchEvent({type:'toggle',target:details});
  return details.html;
}

test('table omits the spot exchanges column while retaining futures and spot trading links',async()=>{
  const result=await exchangeFilterPage();
  assert.doesNotMatch(html,/<th[^>]*>Spot exchanges<\/th>/);
  assert.equal((html.match(/<th data-col=/g)||[]).length,9);
  const firstRow=pairRows(result)[0];
  assert.equal((firstRow.match(/<td[ >]/g)||[]).length,9);
  assert.match(html,/<th data-col="futures">Futures exchanges<\/th>/);
  assert.match(openMarkets(result,0,'spot'),/www.bitget.com\/spot\/BTCUSDT/);
});

test('spot distribution keeps the venue, restrictions, volume, share and snapshot BOS together',async()=>{
  const result=await page({generated_at:'volume-time',bos_as_of:'quote-time',
    transfer_networks:{bybit:{as_of:spotDate,assets:{BTC:{Bitcoin:{deposit:true,withdraw:false}}}}},
    pairs:[spot('BTC','USDT',[
    {...venue('bybit',1500),volume_pct:75,bos_bps:0.00209},
    {...venue('gate',500),volume_pct:25,bos_bps:10.678},
    {...venue('okx'),bos_bps:0},
    {...venue('coinbase'),bos_bps:null},
    venue('mexc'),
  ])]});
  const dist=result.evaluate('buildDistHTML(allRows[0])');
  assert.ok(!result.nodes.get('pairTable').innerHTML.includes(dist));
  assert.equal(openMarkets(result,0,'spot'),dist);
  assert.match(dist,/<table class="spot-dist" aria-label="BTC\/USDT spot volume distribution">/);
  assert.deepEqual([...dist.matchAll(/<th scope="col"[^>]*>(.*?)<\/th>/g)].map(m=>m[1]),
    ['Exchange','24h volume','Share','BOS (bps)','Min tick (bps)']);
  const rows=[...dist.matchAll(/<tr class="venue">(.*?)<\/tr>/g)].map(m=>m[1]);
  assert.equal(rows.length,5);
  assert.match(rows[0],/Bybit<\/a>.*transfer-badge withdraw.*>1.5K USDT<.*>75%<.*class="bos">0.002</);
  assert.match(rows[1],/Gate<\/a>.*>500.00 USDT<.*>25%<.*class="bos">10.68</);
  assert.match(rows[2],/OKX<\/a>.*>0 USDT<.*class="bos">0.00</);
  for(const row of rows.slice(3))assert.match(row,/class="bos">—</);
  assert.match(result.nodes.get('updated').textContent,/volume-time.*BOS snapshot: quote-time/);
  assert.equal(result.evaluate('fmtBos(0.0001)'),'&lt;0.001');
  assert.equal(result.evaluate('fmtBos(-1)'),'—');
});

test('spot distribution shows each venue minimum price tick in the pair quote currency',async()=>{
  const result=await page({pairs:[spot('A','BTC',[
    {...venue('binance'),price_tick:'0.00000001',price_tick_bps:1.23456},
    {...venue('upbit'),price_tick:'1000',price_tick_bps:224.7,price_tick_varies:true},
    {...venue('bingx'),price_tick:'0.0000000000000005',price_tick_bps:0.0001},
    {...venue('gate'),price_tick:null},
    venue('okx'),
  ])]});
  const cells=[...result.evaluate('buildDistHTML(allRows[0])').matchAll(/<td class="tick".*?<\/td>/g)].map(m=>m[0]);
  assert.deepEqual(cells,[
    '<td class="tick" title="0.00000001 BTC · 1.23456 bps of the price">0.00000001 <small>(1.23)</small></td>',
    '<td class="tick" title="1000 BTC · 224.7 bps of the price · changes with the price">1000* <small>(225)</small></td>',
    '<td class="tick" title="0.0000000000000005 BTC · 0.0001 bps of the price">5e-16 <small>(&lt;0.001)</small></td>',
    '<td class="tick">—</td>','<td class="tick">—</td>',
  ]);
});

test('KuCoin spot percentage replaces the tier in the exchange cell',async()=>{
  const result=await page({pairs:[
    spot('A','USDT',[
      {...venue('kucoin',500),fee_category:2,maker_fee_pct:0.2,taker_fee_pct:0.2},
      {...venue('gate'),maker_fee_pct:0.3,taker_fee_pct:0.3},
    ]),
    spot('B','USDT',[{...venue('kucoin'),fee_category:3}]),
  ],transfer_networks:{kucoin:{as_of:spotDate,assets:{A:{Net:{deposit:false,withdraw:true}}}}}});
  const html=result.nodes.get('pairTable').innerHTML;
  const rows=[...html.matchAll(/<tr class="venue">(.*?)<\/tr>/g)].map(m=>m[1]);
  assert.equal(rows.length,3);
  assert.equal((html.match(/class="spot-fee"/g)||[]).length,1);
  assert.doesNotMatch(html,/Fee tier/);
  const kucoin=rows.find(row=>row.includes('500.00 USDT'));
  assert.equal(kucoin.match(/<td\b/g).length,5);
  assert.match(kucoin.split('</td>')[0],/KuCoin<\/a>.*transfer-badge deposit.*VIP 0.*>0\.20%<\/small>/);
  assert.match(result.evaluate("spotFeeHTML({exchange:'kucoin',maker_fee_pct:0,taker_fee_pct:0.125})"),
    /Maker&nbsp;0\.00% Taker&nbsp;0\.125%/);
  assert.match(result.evaluate("spotFeeHTML({exchange:'kucoin',taker_fee_pct:0.1})"),/>Taker&nbsp;0\.10%</);
});

function baseVolumePage(){
  const pair=(base,quote,total_usdt_volume,usdt_volume)=>({
    ...spot(base,quote,[{...venue('bybit'),usdt_volume}]),
    total_usdt_volume,total_quote_volume:quote==='KRW'?9000000:1,
  });
  return page({pairs:[
    pair('HYPE','KRW',35,6),
    pair('B','USDT',80,70),
    pair('HYPE','USDT',55,14),
    pair('C','USDC',null,null),
    pair('HYPE','INR',null,null),
    pair('ZERO','USD',0,0),
  ]});
}

test('one rank per base sums converted volume and renders extra quotes only on expansion',async()=>{
  const result=await baseVolumePage();
  assert.deepEqual([...result.headers.keys()].slice(0,3),['idx','base','pair']);
  assert.deepEqual(shownPairs(result),['HYPE/USDT','HYPE/KRW','HYPE/INR','B/USDT','ZERO/USD','C/USDC']);
  assert.match(result.nodes.get('stats').innerHTML,/<b>4<\/b> of <b>4<\/b> base coins · <b>6<\/b> of <b>6<\/b> pairs/);
  const rows=pairRows(result);
  assert.equal(rows.length,4);
  assert.match(rows[0],/^<td>1<\/td><td>HYPE<\/td><td>HYPE\/USDT<button .*\+ 2 more.*90.00 .*partial.*55.00/);
  assert.match(rows[1],/^<td>2<\/td><td>B<\/td>/);
  assert.doesNotMatch(rows.join(''),/HYPE\/(KRW|INR)/);
  const body={
    rows:[rows[0]],
    insertAdjacentHTML(where,html){this.rows.push(...html.match(/<tr>.*?<\/tr>/g));},
    deleteRow(index){this.rows.splice(index,1);},
  };
  const button={
    dataset:{index:'0'},expanded:'false',
    closest:selector=>selector==='tbody'?body:button,
    getAttribute(){return this.expanded;},setAttribute(name,value){this.expanded=value;},
  };
  const click=()=>result.nodes.get('pairTable').dispatchEvent({type:'click',target:button});
  click();
  assert.equal(button.expanded,'true');
  assert.equal(body.rows.length,3);
  assert.match(body.rows[1],/<td><\/td><td><\/td><td>HYPE\/KRW<\/td><td><\/td><td>35.00/);
  assert.match(body.rows[2],/HYPE\/INR.*—.*INR/);
  click();
  assert.equal(button.expanded,'false');
  assert.equal(body.rows.length,1);
});

test('base totals follow the chosen venue and matching quotes, with unknown totals last',async()=>{
  const result=await baseVolumePage();
  selectVolumeExchange(result,'bybit');
  assert.deepEqual(shownPairs(result),['B/USDT','HYPE/USDT','HYPE/KRW','HYPE/INR','ZERO/USD','C/USDC']);
  assert.match(pairRows(result)[1],/<td>20.00 .*partial.*<td>14.00/);
  result.headers.get('usdt').dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result),['ZERO/USD','HYPE/USDT','HYPE/KRW','HYPE/INR','B/USDT','C/USDC']);
  selectVolumeExchange(result,'');
  const quote=result.nodes.get('quoteFilter');
  quote.value='USDT';
  quote.dispatchEvent({type:'change'});
  assert.deepEqual(shownPairs(result),['B/USDT','HYPE/USDT']);
  assert.match(pairRows(result)[1],/<td>HYPE\/USDT<\/td><td>55.00<\/td>/);
  assert.doesNotMatch(pairRows(result)[1],/more-pairs|partial/);
});

test('sorting by pair volume keeps all quotes together and promotes the leading pair',async()=>{
  const result=await baseVolumePage();
  const header=result.headers.get('volume');
  header.dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result),['B/USDT','HYPE/USDT','HYPE/KRW','HYPE/INR','ZERO/USD','C/USDC']);
  header.dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result),['ZERO/USD','HYPE/KRW','HYPE/USDT','HYPE/INR','B/USDT','C/USDC']);
  result.headers.get('usdt').dispatchEvent({type:'click'});
  assert.equal(shownPairs(result)[0],'HYPE/USDT');
});

function volumeSortPage(){
  return page({exchanges:['bybit','binance','bitget'],pairs:[
    {...spot('BTC','USDT',[
      {...venue('bybit',100),usdt_volume:100},
      {...venue('binance',900),usdt_volume:900},
    ]),total_usdt_volume:1000},
    {...spot('ETH','USDT',[
      {...venue('bybit',300),usdt_volume:300},
      {...venue('binance',200),usdt_volume:200},
    ]),total_usdt_volume:500},
    {...spot('SOL','BTC',[
      {...venue('bybit',0.01),quote_currency:'BTC',usdt_volume:200},
    ]),total_usdt_volume:200},
    spot('ZERO','USDT',[{...venue('bybit'),usdt_volume:0}]),
    {...spot('MISSING','USDT',[
      {...venue('bybit',9900),usdt_volume:null},
    ]),total_usdt_volume:null},
    {...spot('UNKNOWN','USDT',[venue('bybit',8000)]),total_usdt_volume:null},
    {...spot('OTHER','USDT',[
      {...venue('binance',2000),usdt_volume:2000},
    ]),total_usdt_volume:2000},
  ]},{
    'fut_universe_binance.json':futures('binance',[contract('BTC','USDT')]),
    'fut_universe_bitget.json':futures('bitget',[]),
    'fut_universe_bybit.json':futures('bybit',[]),
  });
}

function selectVolumeExchange(result,exchange){
  const select=result.nodes.get('usdtVolumeExchange');
  select.value=exchange;
  select.dispatchEvent({type:'change'});
}

function displayedUsdtVolumes(result){
  return Object.fromEntries(pairRows(result).map(row=>{
    const cells=[...row.matchAll(/<td[^>]*>(.*?)<\/td>/g)].map(([,value])=>value);
    return [cells[2],cells[4].split('<small>')[0]];
  }));
}

test('Bybit volume selection sorts highest first and displays venue USDT values, including converted quotes',async()=>{
  const result=await volumeSortPage();
  assert.deepEqual(shownPairs(result).slice(0,5),['OTHER/USDT','BTC/USDT','ETH/USDT','SOL/BTC','ZERO/USDT']);
  assert.equal(result.headers.get('usdt').getAttribute('aria-sort'),'descending');
  assert.deepEqual(result.nodes.get('usdtVolumeExchange').children.map(o=>[o.value,o.textContent]),[
    ['binance','Binance'],['bitget','Bitget'],['bybit','Bybit'],
  ]);

  selectVolumeExchange(result,'bybit');
  assert.deepEqual(shownPairs(result).slice(0,4),['ETH/USDT','SOL/BTC','BTC/USDT','ZERO/USDT']);
  assert.equal(shownPairs(result).length,7);
  assert.match(result.nodes.get('stats').innerHTML,/Spot volume on Bybit/);
  assert.deepEqual(displayedUsdtVolumes(result),{
    'ETH/USDT':'300.00','SOL/BTC':'200.00','BTC/USDT':'100.00','ZERO/USDT':'0',
    'OTHER/USDT':'—','MISSING/USDT':'—','UNKNOWN/USDT':'—',
  });
  assert.equal(result.headers.get('usdt').querySelector('.arrow').textContent.trim(),'▼');
});

test('USDT header toggles direction while zero stays numeric and unavailable volumes stay last',async()=>{
  const result=await volumeSortPage();
  selectVolumeExchange(result,'bybit');
  const header=result.headers.get('usdt');
  header.dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result).slice(0,4),['ZERO/USDT','BTC/USDT','SOL/BTC','ETH/USDT']);
  assert.deepEqual(new Set(shownPairs(result).slice(4)),new Set(['OTHER/USDT','MISSING/USDT','UNKNOWN/USDT']));
  assert.equal(header.getAttribute('aria-sort'),'ascending');
  assert.equal(header.querySelector('.arrow').textContent.trim(),'▲');
  assert.equal(displayedUsdtVolumes(result)['MISSING/USDT'],'—');
  header.dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result).slice(0,4),['ETH/USDT','SOL/BTC','BTC/USDT','ZERO/USDT']);
  assert.equal(header.getAttribute('aria-sort'),'descending');
});

test('changing the volume exchange activates volume sorting and all exchanges restores aggregate values',async()=>{
  const result=await volumeSortPage();
  result.headers.get('pair').dispatchEvent({type:'click'});
  assert.equal(result.headers.get('pair').getAttribute('aria-sort'),'ascending');
  selectVolumeExchange(result,'binance');
  assert.deepEqual(shownPairs(result).slice(0,3),['OTHER/USDT','BTC/USDT','ETH/USDT']);
  assert.match(result.nodes.get('stats').innerHTML,/Spot volume on Binance/);
  assert.equal(displayedUsdtVolumes(result)['ETH/USDT'],'200.00');
  assert.equal(result.headers.get('pair').querySelector('.arrow').textContent,'');
  assert.equal(result.headers.get('pair').getAttribute('aria-sort'),'none');
  assert.equal(result.headers.get('usdt').getAttribute('aria-sort'),'descending');
  result.headers.get('usdt').dispatchEvent({type:'click'});
  selectVolumeExchange(result,'');
  assert.deepEqual(shownPairs(result).slice(0,5),['OTHER/USDT','BTC/USDT','ETH/USDT','SOL/BTC','ZERO/USDT']);
  assert.doesNotMatch(result.nodes.get('stats').innerHTML,/Spot volume on/);
  assert.equal(displayedUsdtVolumes(result)['ETH/USDT'],'500.00');
  assert.equal(result.headers.get('usdt').getAttribute('aria-sort'),'descending');
  result.headers.get('usdt').dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result).slice(0,5),['ZERO/USDT','SOL/BTC','ETH/USDT','BTC/USDT','OTHER/USDT']);
  // An in-scope exchange without any spot listings must not hide the other pairs.
  selectVolumeExchange(result,'bitget');
  assert.equal(shownPairs(result).length,7);
  assert.ok(Object.values(displayedUsdtVolumes(result)).every(value=>value==='—'));
});

test('exchange volume sorting composes with spot and futures filters and survives filter reset',async()=>{
  const result=await volumeSortPage();
  selectExchange(result,'include','bybit');
  selectExchange(result,'excludeFutures','binance');
  result.nodes.get('quoteFilter').value='USDT';
  result.nodes.get('quoteFilter').dispatchEvent({type:'change'});
  selectVolumeExchange(result,'bybit');
  assert.deepEqual(shownPairs(result),['ETH/USDT','ZERO/USDT','MISSING/USDT','UNKNOWN/USDT']);
  result.nodes.get('resetExchangeFilters').dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result).slice(0,3),['ETH/USDT','BTC/USDT','ZERO/USDT']);
  assert.equal(shownPairs(result).length,6);
  assert.equal(result.nodes.get('quoteFilter').value,'USDT');
  assert.equal(result.nodes.get('usdtVolumeExchange').value,'bybit');
  assert.match(result.nodes.get('stats').innerHTML,/Spot volume on Bybit/);
  assert.equal(displayedUsdtVolumes(result)['BTC/USDT'],'100.00');
});

const spotDate='2026-11-11T09:49:42Z';
function poolSnapshot(assets,pools={},collection_status='ok'){
  return {schema_version:1,spot_generated_at:spotDate,generated_at:'2026-11-20T09:00:00Z',
    collection_status,assets,pools};
}
const outsideDex={status:'unsupported',pool_ids:[]};
function poolsPage(bases,pancake,uniswap,aero){
  return page({generated_at:spotDate,exchanges:[],pairs:bases.map(([base,quote])=>spot(base,quote,[]))},
    {'pancakeswap_pools.json':pancake,'uniswap_pools.json':uniswap,'aero_pools.json':aero});
}
function openPoolList(result,base){
  const list={childElementCount:0};
  const details={dataset:{base},open:true,matches:selector=>selector==='details.pool-details',querySelector:()=>list};
  result.nodes.get('pairTable').dispatchEvent({type:'toggle',target:details});
  return list.innerHTML;
}

test('base pools share volume across quotes, skip zero, deduplicate pool IDs and expand safely',async()=>{
  const fixed={chain:'BNB Chain',token0:'0G',token1:'USDT',pool_type:'V3',fee_percent:0.05,
    volume_24h_usdt:1000,tvl_usd:3200,url:'https://pancakeswap.finance/info/v3/pairs/0xabc'};
  const dynamic={...fixed,token1:'<WBNB>',pool_type:'Infinity CL',fee_percent:0,dynamic_fee:true,
    volume_24h_usdt:500,url:'javascript:alert(1)'};
  const outside=poolSnapshot({'0G':outsideDex,XYZ:outsideDex});
  const result=await poolsPage([['0G','TRY'],['0G','USDT'],['XYZ','ETH']],poolSnapshot({
    '0G':{status:'ok',pool_ids:['a','a','b','c']},XYZ:{status:'ok',pool_ids:[]},
  },{a:fixed,b:dynamic,c:{...fixed,volume_24h_usdt:0}}),outside,outside);
  const rows=result.nodes.get('pairTable').innerHTML;
  assert.equal((rows.match(/2 pools · ≈ 1.5K USDT/g)||[]).length,1);
  assert.match(rows,/No active pools on checked networks/);
  assert.doesNotMatch(rows,/Infinity CL/);
  const details=openPoolList(result,'0G');
  assert.equal((details.match(/<li>/g)||[]).length,2);
  assert.ok(details.indexOf('0.05% fee')<details.indexOf('Dynamic fee'));
  assert.match(details,/0G \/ &lt;WBNB&gt;/);
  assert.match(details,/href="https:\/\/pancakeswap.finance\//);
  assert.doesNotMatch(details,/javascript:|<WBNB>/);
});

test('large pool lists render one range at a time on demand',async()=>{
  const ids=Array.from({length:105},(_,i)=>'id'+i);
  const pools=Object.fromEntries(ids.map((id,i)=>[id,{token0:id,volume_24h_usdt:105-i}]));
  const result=await poolsPage([['A','USD']],poolSnapshot({A:{status:'ok',pool_ids:ids}},pools));
  const table=result.nodes.get('pairTable');
  const list={childElementCount:0,insertAdjacentHTML(where,html){this.options=html;}};
  const details={dataset:{base:'A'},open:true,matches:selector=>selector==='details.pool-details',querySelector:()=>list};
  table.dispatchEvent({type:'toggle',target:details});
  assert.match(list.options,/101–105/);
  assert.equal(list.innerHTML.match(/<li>/g).length,100);
  assert.doesNotMatch(list.innerHTML,/id100/);
  list.childElementCount=100;
  const target={matches:selector=>selector==='.pool-page',closest:()=>details,value:'100'};
  table.dispatchEvent({type:'change',target});
  assert.equal(list.innerHTML.match(/<li>/g).length,5);
  assert.match(list.innerHTML,/id100.*id104/);
});

test('DEX pools combine volume and sort across providers while keeping same-ID pools distinct',async()=>{
  assert.match(html,/<th data-col="pools">DEX pools<\/th>/);
  const fixed={chain:'Ethereum',token0:'UNI',token1:'WETH',pool_type:'V3',volume_24h_usdt:110,
    url:'https://pancakeswap.finance/liquidity/pool/ethereum/0xabc'};
  const dynamic={...fixed,volume_24h_usdt:190,pool_type:'V4',dynamic_fee:true,
    url:'https://app.uniswap.org/explore/pools/ethereum/0xabc'};
  const pancake=poolSnapshot({
    UNI:{status:'ok',pool_ids:['1:abc'],checked_networks:['Ethereum']},
    CAKE:{status:'ok',pool_ids:['1:def']},POL:outsideDex,
  },{'1:abc':fixed,'1:def':{...fixed,volume_24h_usdt:400}});
  const uniswap=poolSnapshot({
    UNI:{status:'ok',pool_ids:['1:abc','1:abc'],checked_networks:['Ethereum']},
    CAKE:{status:'ok',pool_ids:[]},POL:{status:'ok',pool_ids:['137:abc']},
  },{'1:abc':dynamic,'137:abc':{...fixed,chain:'Polygon',volume_24h_usdt:100}});
  const aero={...poolSnapshot({
    UNI:{status:'ok',pool_ids:['1:abc','1:abc'],checked_networks:['Ethereum']},
    CAKE:outsideDex,POL:outsideDex,
  },{'1:abc':{...fixed,volume_24h_usdt:240,pool_type:'Slipstream CL100',fee_percent:0.03,tvl_usd:1200,tvl_estimated:true,
    url:'https://app.aero.xyz/pools/1-0xabc'}}),dex:'Aero'};
  const result=await poolsPage([['CAKE','USD'],['UNI','USD'],['POL','USD']],pancake,uniswap,aero);
  const rows=result.nodes.get('pairTable').innerHTML;
  assert.match(rows,/3 pools · ≈ 540.00 USDT/);
  assert.match(rows,/PancakeSwap 1 · Uniswap 1 · Aero 1/);
  assert.doesNotMatch(rows,/Incomplete lookup/);
  assert.match(result.nodes.get('poolCoverage').textContent,/PancakeSwap.*Uniswap.*Aero/);
  const details=openPoolList(result,'UNI');
  assert.match(details,/Uniswap · <a href="https:\/\/app.uniswap.org\/explore\/pools.*V4 · Dynamic fee.*PancakeSwap · <a.*V3/);
  assert.match(details,/Aero · <a href="https:\/\/app\.aero\.xyz\/pools\/1-0xabc".*Slipstream CL100 · 0.03% fee.*Uniswap/);
  assert.match(details,/TVL ≈ \$1\.2K/);
  assert.equal((details.match(/<li>/g)||[]).length,3);
  assert.match(openPoolList(result,'POL'),/Uniswap/);
  result.headers.get('pools').dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result),['UNI/USD','CAKE/USD','POL/USD']);
});

test('missing or stale DEX data preserves confirmed pools and marks incomplete lookups',async()=>{
  const active=poolSnapshot({A:{status:'ok',pool_ids:['x']},B:{status:'ok',pool_ids:[]}},{x:{volume_24h_usdt:700}});
  const outside=poolSnapshot({A:outsideDex,B:outsideDex});
  for(const [pancake,uniswap,aero,working,issue] of [
    [undefined,active,outside,'Uniswap','Snapshot unavailable'],
    [active,{...active,spot_generated_at:'yesterday'},outside,'PancakeSwap','snapshots differ'],
    [active,{...active,dex:'PancakeSwap'},outside,'PancakeSwap','Invalid pool snapshot'],
    [outside,active,undefined,'Uniswap','Aero · Snapshot unavailable'],
    [active,outside,{...active,spot_generated_at:'yesterday'},'PancakeSwap','Aero · Pool and spot snapshots differ'],
    [undefined,outside,active,'Aero','Snapshot unavailable'],
  ]){
    const result=await poolsPage([['A','USD'],['B','USD']],pancake,uniswap,aero);
    const rows=result.nodes.get('pairTable').innerHTML;
    assert.match(rows,/1 pool · ≈ 700.00 USDT/);
    assert.ok(rows.includes(working+' 1'));
    assert.equal((rows.match(/Incomplete lookup/g)||[]).length,2);
    assert.equal(result.evaluate("poolAssets.get('B').total"),null);
    assert.ok(result.nodes.get('poolCoverage').textContent.includes(issue));
  }
});

test('unknown and partial pool coverage stay distinct from a successful empty lookup',async()=>{
  const outside=poolSnapshot({A:outsideDex,B:outsideDex,C:outsideDex,D:outsideDex,E:outsideDex});
  const result=await poolsPage([['A','USD'],['B','USD'],['C','USD'],['D','USD'],['E','USD'],['F','USD']],poolSnapshot({
    A:{status:'ok',pool_ids:[]},B:{status:'error',pool_ids:[]},C:{status:'unresolved',pool_ids:[]},
    D:{status:'partial',pool_ids:['active','broken']},E:{status:'ambiguous',pool_ids:[]},
  },{active:{volume_24h_usdt:12}},'partial'),outside,outside);
  const content=result.nodes.get('pairTable').innerHTML;
  for(const label of ['Lookup failed','Address unresolved','Conflicting addresses','Base outside snapshot',
    'No active pools on checked networks','1 pool · ≈ 12.00 USDT','Incomplete lookup']){
    assert.ok(content.includes(label),label);
  }
  assert.match(result.nodes.get('poolCoverage').textContent,/Coverage incomplete/);
  const header=result.headers.get('pools');
  header.dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result).slice(0,2),['D/USD','A/USD']);
  header.dispatchEvent({type:'click'});
  assert.deepEqual(shownPairs(result).slice(0,2),['A/USD','D/USD']);
});

test('missing, mismatched and malformed pool files leave the spot table usable',async()=>{
  for(const [snapshot,message] of [
    [undefined,'Snapshot unavailable'],[{...poolSnapshot({}),spot_generated_at:'other'},'snapshots differ'],
    [{schema_version:2},'Invalid pool snapshot'],
  ]){
    const result=await poolsPage([['ETH','USD']],snapshot);
    assert.equal(result.nodes.get('tableWrap').style.display,'block');
    assert.ok(result.nodes.get('pairTable').innerHTML.includes(message));
    assert.doesNotMatch(result.nodes.get('pairTable').innerHTML,/No active pools/);
  }
});

test('spot search remains usable while the pool snapshot loads',async()=>{
  let finish;
  const pending=new Promise(resolve=>{finish=resolve;});
  const result=await poolsPage([['A','USD'],['B','USD']],pending);
  assert.equal(result.nodes.get('tableWrap').style.display,'block');
  assert.match(result.nodes.get('pairTable').innerHTML,/Loading pools/);
  result.nodes.get('search').value='A/USD';
  result.nodes.get('search').dispatchEvent({type:'input'});
  finish(poolSnapshot({A:{status:'ok',pool_ids:['p']}},{p:{volume_24h_usdt:200}}));
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(shownPairs(result),['A/USD']);
  assert.match(result.nodes.get('pairTable').innerHTML,/1 pool · ≈ 200.00 USDT/);
});

test('positive unpriced turnover appears in quote units and the summary identifies incomplete USDT totals',async()=>{
  const pool={chain:'Solana',pool_type:'V3',token0:'X',token1:'Y',volume_24h_quote:0.00003945,
    volume_quote_symbol:'Y',volume_24h_usdt:null,url:'https://pancakeswap.finance/'};
  const result=await poolsPage([['X','USD'],['Y','USD']],poolSnapshot({
    X:{status:'ok',pool_ids:['p','priced']},Y:{status:'ok',pool_ids:['p']},
  },{p:pool,priced:{...pool,volume_24h_usdt:100}}));
  const rows=result.nodes.get('pairTable').innerHTML;
  assert.match(rows,/2 pools · ≈ 100.00 USDT \+ 1 unpriced/);
  assert.match(rows,/1 pool · 24h USDT volume unavailable/);
  assert.match(openPoolList(result,'Y'),/24h 0.000039[45] Y/);
});

test('exchange tooltip uses the base and venue, keeps trade links, and distinguishes unknown from disabled',async()=>{
  const data={pairs:[spot('A','USD',[venue('bybit'),venue('mexc')]),spot('A','USDT',[venue('bybit')])],
    transfer_networks:{bybit:{as_of:spotDate,assets:{A:{
      '<Net>':{deposit:true,withdraw:false},Side:{deposit:null,withdraw:true},
    },USD:{WrongChain:{deposit:true,withdraw:true}}}}}};
  const result=await page(data);
  const html=result.evaluate("networkTipHTML('bybit','A')");
  assert.match(html,/&lt;Net&gt;.*aria-label="Enabled">✓.*aria-label="Disabled">✕/);
  assert.match(html,/Side.*aria-label="Unreported">\?.*aria-label="Enabled">✓/);
  assert.doesNotMatch(html,/<Net>|WrongChain/);
  assert.match(result.evaluate("networkTipHTML('mexc','A')"),/Network data unavailable/);
  for(const index of [0,1]){
    assert.match(result.evaluate('buildDistHTML(allRows['+index+'])'),/<a[^>]+data-exchange="bybit" data-base="A"[^>]+href=/);
  }
});

test('transfer icons follow the tooltip data on every venue and mark unconfirmed status',async()=>{
  const off={deposit:false,withdraw:false},on={deposit:true,withdraw:true},unreported={deposit:null,withdraw:null};
  const assets=routes=>({as_of:spotDate,assets:{A:routes}});
  const result=await page({pairs:[spot('A','USDT',[venue('binance')])],transfer_networks:{
    binance:assets({Net:off}),gate:assets({Net:on,Side:on}),okx:assets({Net:on,Side:{deposit:true,withdraw:false}}),
    coinw:assets({Net:{deposit:false,withdraw:null}}),coinbase:assets({Net:unreported}),
    bitfinex:assets({Net:on,Side:unreported}),htx:{as_of:spotDate,assets:{}},
  }});
  const icons=exchange=>[...result.evaluate(`buildRestrictionBadges('${exchange}','A')`)
    .matchAll(/class="transfer-badge ([^"]+)" role="img" aria-label="([^"]+)"[^>]*>(.)</g)].map(m=>m.slice(1));
  assert.deepEqual(icons('binance'),[
    ['deposit','Deposit for A on Binance is unavailable','D'],
    ['withdraw','Withdrawal for A on Binance is unavailable','W']]);
  assert.deepEqual(icons('gate'),[]);
  assert.deepEqual(icons('okx'),[['withdraw partial','Withdrawal for A on OKX is closed on 1 of 2 networks','W']]);
  assert.deepEqual(icons('coinw'),[
    ['deposit','Deposit for A on CoinW is unavailable','D'],
    ['unknown','Withdrawal status for A on CoinW is not confirmed','?']]);
  for(const exchange of ['coinbase','bitfinex','htx','kraken']){
    assert.deepEqual(icons(exchange).map(([cls,,label])=>[cls,label]),[['unknown','?']]);
  }
  assert.match(result.evaluate('buildDistHTML(allRows[0])'),/Binance<\/a><span class="transfer-badge deposit"/);
});

test('exchange tooltip shows withdrawal fees in the base asset and marks missing fees',async()=>{
  const data={pairs:[spot('FIGHT','USDT',[venue('mexc'),venue('okx')])],
    transfer_networks:{
      mexc:{as_of:spotDate,assets:{FIGHT:{
        'BNB Smart Chain(BEP20)':{deposit:true,withdraw:true,withdraw_fee:'100'},
        Big:{deposit:true,withdraw:true,withdraw_fee:'1891252955.08'},
        Rate:{deposit:true,withdraw:true,withdraw_fee:'1.6',withdraw_fee_rate:'0.002'},
        Bounded:{deposit:true,withdraw:false,withdraw_fee_rate:'0.035',withdraw_fee_min:'10',withdraw_fee_max:'150'},
        Range:{deposit:true,withdraw:true,withdraw_fee_min:'1',withdraw_fee_max:'5'},
        Missing:{deposit:true,withdraw:true},
        Quoted:{deposit:true,withdraw:true,withdraw_fee:'0.0004',withdraw_fee_estimate:true},
      }}},
      okx:{as_of:spotDate,assets:{FIGHT:{ERC20:{deposit:true,withdraw:true}}}},
    }};
  const result=await page(data);
  const html=result.evaluate("networkTipHTML('mexc','FIGHT')");
  assert.match(html,/<th scope="col">Withdrawal fee<\/th>/);
  assert.match(html,/BNB Smart Chain\(BEP20\)<\/td>.*?<td class="fee">100 FIGHT<\/td>/);
  assert.match(html,/<td class="fee">1,891,252,955.08 FIGHT<\/td>/);
  assert.match(html,/title="% of the withdrawn amount">1.6 FIGHT \+ 0.2%<\/td>/);
  assert.match(html,/>3.5% \(min 10, max 150 FIGHT\)<\/td>/);
  assert.match(html,/>1–5 FIGHT<\/td>/);
  assert.match(html,/title="Quoted at withdrawal time">≈ 0.0004 FIGHT<\/td>/);
  assert.match(html,/Missing<\/td>(<td>.*?<\/td>){2}<td class="fee"><span class="unreported"/);
  const okx=result.evaluate("networkTipHTML('okx','FIGHT')");
  assert.doesNotMatch(okx,/<th scope="col">Withdrawal fee/);
  assert.match(okx,/<p>Withdrawal fees unavailable<\/p>/);
});

test('withdrawal estimates use the base spot rate for every coin amount, including limits',async()=>{
  const data={pairs:[spot('ABC','BTC',[venue('mexc')])],usdt_rates:{ABC:2.5,BTC:40000},
    transfer_networks:{mexc:{assets:{ABC:{
      Fixed:{withdraw_fee:'1000.0000'},
      Tiny:{withdraw_fee:'0.000000012345',withdraw_fee_estimate:true},
      Mixed:{withdraw_fee:'1.6',withdraw_fee_rate:'0.002'},
      Bounded:{withdraw_fee_rate:'0.035',withdraw_fee_min:'10',withdraw_fee_max:'150'},
      Range:{withdraw_fee_min:'1',withdraw_fee_max:'5'},
      Rate:{withdraw_fee_rate:'0.01'},
    }}}}};
  const result=await page(data);
  const tip=result.evaluate("networkTipHTML('mexc','ABC')");
  for(const text of [
    '1,000.0000 ABC (≈ 2,500 USDT)',
    '≈ 0.000000012345 ABC (≈ 0.00000003086 USDT)',
    '1.6 ABC (≈ 4 USDT) + 0.2%',
    '3.5% (min 10 ABC (≈ 25 USDT), max 150 ABC (≈ 375 USDT))',
    '1 ABC (≈ 2.5 USDT)–5 ABC (≈ 12.5 USDT)',
    '1%',
  ])assert.ok(tip.includes('>'+text+'</td>'),text);
});

test('missing spot rates can use a same-venue cross price and leave unknown amounts unpriced',async()=>{
  const data={pairs:[],usdt_rates:{BTC:40000,X:0},transfer_networks:{mexc:{assets:{
    X:{Main:{withdraw_fee:'0.25'},Free:{withdraw_fee:'0'}},
    Y:{Main:{withdraw_fee:'1'}},
  }}}};
  const result=await page(data,{'spot_universe_mexc.json':{exchange:'mexc',pairs:[
    {base_asset:'X',quote_asset:'BTC',volume_24h:{last_price:'0.00015'}},
    {base_asset:'Y',quote_asset:'BTC',volume_24h:{last_price:'bad'}},
  ]}});
  const tip=()=>result.evaluate("networkTipHTML('mexc','X')");
  assert.ok(tip().includes('>0.25 X</td>'));
  assert.ok(tip().includes('>0 X (≈ 0 USDT)</td>'));
  await result.evaluate("loadVenueFeeRates('mexc')");
  assert.ok(tip().includes('>0.25 X (≈ 1.5 USDT)</td>'));
  assert.ok(result.evaluate("networkTipHTML('mexc','Y')").includes('>1 Y</td>'));
});

test('futures sum active perpetual and dated turnover by venue and exact pair, separately from spot',async()=>{
  const data={exchanges:['binance','bybit','okx'],pairs:[spot('BTC','USDT',[venue('bybit',99)])]};
  const btc=(symbol,usdt_volume,quote='USDT',active=true)=>({
    ...contract('BTC',quote,{is_active:active}),symbol,volume_24h:{usdt_volume},
  });
  const result=await page(data,{
    'fut_universe_binance.json':futures('binance',[
      btc('BTCUSDT',1000),btc('BTCUSDT_270326',500),btc('BTCUSD_PERP',800,'USD'),btc('OLD',300,'USDT',false),
    ]),
    'fut_universe_bybit.json':futures('bybit',[btc('BTCUSDT',0)]),
    'fut_universe_okx.json':futures('okx',[{...btc('BTC-USDT-SWAP',42),
      volume_24h:{usdt_volume:42,quote_volume_method:'base_volume_times_last_price'}}]),
  });
  const text=openMarkets(result,0,'futures').replace(/<[^>]*>/g,'');
  assert.equal(text,'Total ≈ 1.5K USDT Binance 1.5K USDT OKX ≈ 42.00 USDT Bybit 0 USDT');
  assert.equal(result.evaluate('allRows[0]._futuresTotal'),1542);
  assert.equal(result.evaluate('allRows[0].total_usdt_volume'),0);
  assert.equal(result.evaluate('allRows[0]._futuresExchanges.length'),3);
});

test('missing or malformed futures volumes leave availability intact and mark partial sums',async()=>{
  const data={exchanges:['mexc','okx'],pairs:[spot('ETH','USD',[venue('okx')])]};
  const eth=contract('ETH','USD');
  const result=await page(data,{
    'fut_universe_mexc.json':futures('mexc',[{...eth,volume_24h:null}]),
    'fut_universe_okx.json':futures('okx',[10,null,-1,Infinity,'bad'].map(usdt_volume=>({
      ...eth,volume_24h:{usdt_volume},
    }))),
  });
  const rendered=result.evaluate('futuresExchangesHTML(allRows[0])');
  assert.match(rendered,/1 of 5 active contracts/);
  assert.equal(rendered.replace(/<[^>]*>/g,''),'Total 10.00 USDT (partial) OKX 10.00 USDT (partial) MEXC —');
  assert.equal(result.evaluate('futuresIncomplete'),false);
  selectExchange(result,'excludeFutures','mexc');
  assert.deepEqual(shownPairs(result),[]);
});

test('incomplete coverage marks the total partial and keeps known zeroes above missing volumes',async()=>{
  const data={exchanges:['binance','bybit','mexc','okx'],pairs:[spot('ETH','USD',[venue('okx')])]};
  const eth=contract('ETH','USD');
  const zero={...eth,volume_24h:{usdt_volume:0}};
  const result=await page(data,{
    'fut_universe_binance.json':futures('binance',[eth]),
    'fut_universe_okx.json':futures('okx',[zero]),
    'fut_universe_mexc.json':futures('mexc',[zero]),
  });
  const text=result.evaluate('futuresExchangesHTML(allRows[0])').replace(/<[^>]*>/g,'');
  assert.equal(text,'Total 0 USDT (partial) MEXC 0 USDT OKX 0 USDT Binance — + ?');
});
