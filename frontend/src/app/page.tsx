"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  CandlestickSeries,
  createChart,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type CandlestickData,
  type UTCTimestamp,
} from "lightweight-charts";
import {
  ArrowDown,
  ArrowDownUp,
  ArrowUp,
  CandlestickChart,
  Crosshair,
  Ellipsis,
  History,
  LineChart,
  Menu,
  MessageSquare,
  Orbit,
  PlusSquare,
  TrendingUp,
} from "lucide-react";

type Quote = { bid: string; ask: string; mid: string; spread: string; mode: string };
type Account = {
  balance: string;
  equity: string;
  floatingPnl: string;
  usedMargin?: string;
  freeMargin: string;
  marginLevel?: string | null;
};
type Position = {
  id: number;
  symbol: string;
  direction: string;
  volume: string;
  entryPrice: string;
  currentPrice: string;
  floatingPnl: string;
  openedAt?: string;
};
type Trade = {
  id: number;
  symbol: string;
  direction: string;
  volume: string;
  entryPrice: string;
  exitPrice: string;
  netPnl: string;
  closedAt: string | null;
};
type Tab = "Quotes" | "Charts" | "Trade" | "History" | "Messages";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const tabs: { name: Tab; icon: typeof ArrowDownUp }[] = [
  { name: "Quotes", icon: ArrowDownUp },
  { name: "Charts", icon: CandlestickChart },
  { name: "Trade", icon: TrendingUp },
  { name: "History", icon: History },
  { name: "Messages", icon: MessageSquare },
];

function money(value: string | undefined) {
  return Number(value || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function MarketChart({ quote }: { quote: Quote }) {
  const element = useRef<HTMLDivElement>(null);
  const initialQuote = useRef(quote);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const bidLineRef = useRef<IPriceLine | null>(null);
  const askLineRef = useRef<IPriceLine | null>(null);
  const bucketRef = useRef<number | null>(null);

  useEffect(() => {
    if (!element.current) return;
    const chart = createChart(element.current, {
      width: element.current.clientWidth,
      height: Math.max(300, element.current.clientHeight),
      layout: { background: { color: "#ffffff" }, textColor: "#555555", attributionLogo: false },
      grid: { vertLines: { color: "#e5e5e5", style: 2 }, horzLines: { color: "#e5e5e5", style: 2 } },
      rightPriceScale: { borderColor: "#d5d5d5", minimumWidth: 68 },
      timeScale: { borderColor: "#d5d5d5", timeVisible: true, secondsVisible: false },
      crosshair: { mode: 1 },
    });
    const series = chart.addSeries(CandlestickSeries, {
      upColor: "#34a68b",
      downColor: "#e05b61",
      borderVisible: false,
      wickUpColor: "#34a68b",
      wickDownColor: "#e05b61",
    });
    const bidLine = series.createPriceLine({
      price: Number(initialQuote.current.bid),
      color: "#3e968b",
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
      title: "",
    });
    const askLine = series.createPriceLine({
      price: Number(initialQuote.current.ask),
      color: "#d85a61",
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
      title: "",
    });

    const now = Math.floor(Date.now() / 60_000) * 60;
    let price = Number(initialQuote.current.mid) - 5;
    const data: CandlestickData[] = [];
    for (let index = 59; index >= 0; index--) {
      const open = price;
      const drift = Math.sin(index * 0.63) * 0.48 + Math.cos(index * 0.17) * 0.25;
      const close = open + drift;
      data.push({
        time: (now - index * 60) as UTCTimestamp,
        open,
        high: Math.max(open, close) + 0.15,
        low: Math.min(open, close) - 0.15,
        close,
      });
      price = close;
    }
    const shift = Number(initialQuote.current.mid) - data[data.length - 1].close;
    series.setData(data.map((candle) => ({
      ...candle,
      open: candle.open + shift,
      high: candle.high + shift,
      low: candle.low + shift,
      close: candle.close + shift,
    })));
    chart.timeScale().fitContent();
    chartRef.current = chart;
    seriesRef.current = series;
    bidLineRef.current = bidLine;
    askLineRef.current = askLine;
    bucketRef.current = now;

    const resizeObserver = new ResizeObserver(() => {
      if (element.current) chart.applyOptions({ width: element.current.clientWidth, height: element.current.clientHeight });
    });
    resizeObserver.observe(element.current);
    return () => {
      resizeObserver.disconnect();
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      bidLineRef.current = null;
      askLineRef.current = null;
    };
  }, []);

  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    const currentTime = Math.floor(Date.now() / 60_000) * 60;
    const time = currentTime as UTCTimestamp;
    const price = Number(quote.mid);
    if (!Number.isFinite(price)) return;
    bidLineRef.current?.applyOptions({ price: Number(quote.bid) });
    askLineRef.current?.applyOptions({ price: Number(quote.ask) });
    if (bucketRef.current !== currentTime) {
      bucketRef.current = currentTime;
      series.update({ time, open: price, high: price, low: price, close: price });
      return;
    }
    const last = series.dataByIndex(series.data().length - 1) as CandlestickData | null;
    if (last && last.time === time) {
      series.update({ time, open: last.open, high: Math.max(last.high, price), low: Math.min(last.low, price), close: price });
    }
  }, [quote.mid, quote.ask, quote.bid]);

  return <div ref={element} className="h-[min(56vh,620px)] min-h-[300px] w-full bg-white" />;
}

export default function Home() {
  const [token, setToken] = useState("");
  const [tab, setTab] = useState<Tab>("Trade");
  const [quote, setQuote] = useState<Quote>({
    bid: "3573.30",
    ask: "3573.66",
    mid: "3573.48",
    spread: "0.36",
    mode: "DEMONSTRATION DATA",
  });
  const [account, setAccount] = useState<Account>({
    balance: "10000.00",
    equity: "10000.00",
    floatingPnl: "0.00",
    usedMargin: "0.00",
    freeMargin: "10000.00",
    marginLevel: null,
  });
  const [positions, setPositions] = useState<Position[]>([]);
  const [history, setHistory] = useState<Trade[]>([]);
  const [volume, setVolume] = useState("0.10");
  const [showOrder, setShowOrder] = useState(false);
  const [error, setError] = useState("");
  const [quoteDirection, setQuoteDirection] = useState<"up" | "down" | "flat">("flat");
  const previousMid = useRef(Number(quote.mid));
  const refreshFailureLogged = useRef(false);

  const authenticatedFetch = useCallback((path: string, options: RequestInit = {}) => fetch(`${API}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      ...(options.headers || {}),
    },
  }), [token]);

  const refresh = useCallback(async () => {
    try {
      const quoteResponse = await fetch(`${API}/api/market/quote`);
      if (!quoteResponse.ok) throw new Error(`Quote request failed (${quoteResponse.status}).`);
      const nextQuote: Quote = await quoteResponse.json();
      const nextMid = Number(nextQuote.mid);
      setQuoteDirection(nextMid > previousMid.current ? "up" : nextMid < previousMid.current ? "down" : "flat");
      previousMid.current = nextMid;
      setQuote(nextQuote);
      if (!token) {
        refreshFailureLogged.current = false;
        return;
      }
      const [accountResponse, positionResponse, historyResponse] = await Promise.all([
        authenticatedFetch("/api/account"),
        authenticatedFetch("/api/positions"),
        authenticatedFetch("/api/history"),
      ]);
      const responses = [accountResponse, positionResponse, historyResponse];
      if (responses.some((response) => !response.ok)) {
        throw new Error(`Dashboard data request failed (${responses.map((response) => response.status).join(", ")}).`);
      }
      setAccount(await accountResponse.json());
      setPositions(await positionResponse.json());
      setHistory(await historyResponse.json());
      refreshFailureLogged.current = false;
    } catch (reason) {
      if (!refreshFailureLogged.current) {
        console.warn("Dashboard refresh failed; keeping the last received data.", reason);
        refreshFailureLogged.current = true;
      }
    }
  }, [authenticatedFetch, token]);

  useEffect(() => {
    let cancelled = false;
    async function ensureSession() {
      let saved = localStorage.getItem("aurum_token");
      if (!saved) {
        const response = await fetch(`${API}/api/auth/register`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: `demo${Date.now()}@aurum.local`,
            password: "Demo123!",
            name: "Demo Trader",
          }),
        });
        if (response.ok) saved = (await response.json()).access_token;
      }
      if (!cancelled && saved) {
        localStorage.setItem("aurum_token", saved);
        setToken(saved);
      }
    }
    ensureSession().catch((reason) => {
      console.warn("Could not initialize the demo account.", reason);
    });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const poll = () => { void refresh(); };
    const initialPoll = window.setTimeout(poll, 0);
    const timer = window.setInterval(poll, 1000);
    return () => {
      window.clearTimeout(initialPoll);
      window.clearInterval(timer);
    };
  }, [refresh]);

  async function trade(direction: "BUY" | "SELL") {
    if (!token) {
      setError("The demo account is not ready. Please try again shortly.");
      return;
    }
    setError("");
    try {
      const response = await authenticatedFetch("/api/trading/orders", {
        method: "POST",
        body: JSON.stringify({ direction, volume }),
      });
      if (!response.ok) throw new Error("Order was rejected.");
      await refresh();
    } catch {
      setError("Unable to place the paper order. Please try again.");
    }
  }

  async function closePosition(id: number) {
    setError("");
    try {
      const response = await authenticatedFetch(`/api/positions/${id}/close`, { method: "POST" });
      if (!response.ok) throw new Error("Position close was rejected.");
      await refresh();
    } catch {
      setError("Unable to close the position. Please try again.");
    }
  }

  const title = tab === "Trade" ? "Trade" : tab;
  const floating = positions.reduce((sum, position) => sum + Number(position.floatingPnl), 0);

  return (
    <main className="min-h-screen bg-white pb-[76px] text-[#111111]">
      <header className="flex h-[68px] items-center justify-between px-4 sm:px-6">
        <div className="flex min-w-0 items-center gap-4">
          <button aria-label="Open menu" className="text-[#333333]"><Menu size={25} /></button>
          <div className="leading-tight">
            <p className="text-[17px]">{title}</p>
            {tab === "Trade" && <p className="text-[15px] text-[#6394d9]">{money(String(floating))} USD</p>}
          </div>
        </div>
        <div className="flex items-center gap-5 text-[#454545]">
          {tab === "Charts" ? (
            <>
              <button aria-label="Crosshair" className="text-[#454545]"><Crosshair size={24} /></button>
              <button aria-label="Indicators" className="text-[#454545]"><LineChart size={23} /></button>
              <button aria-label="Chart options" className="text-[#454545]"><Orbit size={23} /></button>
            </>
          ) : (
            <>
              <button aria-label="Sort" className="text-[#454545]"><ArrowDownUp size={23} /></button>
              <button aria-label="New order" onClick={() => { setTab("Trade"); setShowOrder(true); }} className="text-[#454545]"><PlusSquare size={25} /></button>
            </>
          )}
        </div>
      </header>

      {tab === "Trade" && (
        <div>
          <section className="px-4 pb-4 pt-3 sm:px-6">
            {[
              ["Balance:", account.balance],
              ["Equity:", account.equity],
              ["Margin:", account.usedMargin],
              ["Free margin:", account.freeMargin],
              ["Margin Level (%):", account.marginLevel],
            ].map(([label, value]) => value !== undefined && (
              <div key={label} className="flex h-10 items-center text-[15px] font-semibold">
                <span className="shrink-0">{label}</span>
                <span className="mx-3 min-w-2 flex-1 overflow-hidden whitespace-nowrap tracking-[5px] text-[#dedede]">······························</span>
                <span className="shrink-0 tabular-nums">{value === null ? "—" : money(value)}</span>
              </div>
            ))}
          </section>

          <section>
            <div className="flex h-12 items-center justify-between bg-[#e6e6e8] px-4 text-[15px] font-semibold text-[#77797d]">
              <span>Positions</span>
              <Ellipsis size={23} />
            </div>
            {positions.map((position) => (
              <article key={position.id} className="flex min-h-[77px] items-center justify-between border-b border-[#d9d9d9] px-4 py-2">
                <div className="min-w-0">
                  <p className="text-[16px] font-bold leading-6">
                    {position.symbol}, <span className={position.direction === "BUY" ? "text-[#6498e4]" : "text-[#d7747b]"}>{position.direction.toLowerCase()} {position.volume}</span>
                  </p>
                  <p className="text-[15px] font-semibold leading-5 text-[#777777]">
                    {Number(position.entryPrice).toLocaleString("en-US", { minimumFractionDigits: 2 })} ↗ {Number(position.currentPrice).toLocaleString("en-US", { minimumFractionDigits: 2 })}
                  </p>
                </div>
                <div className="ml-3 flex shrink-0 flex-col items-end gap-1">
                  <strong className={`text-[18px] tabular-nums ${Number(position.floatingPnl) >= 0 ? "text-[#6498e4]" : "text-[#d7747b]"}`}>{money(position.floatingPnl)}</strong>
                  <button onClick={() => void closePosition(position.id)} className="text-[11px] text-slate-500">Close</button>
                </div>
              </article>
            ))}
          </section>
        </div>
      )}

      {tab === "Charts" && (
        <section>
          <div className="grid h-[63px] grid-cols-[1fr_0.82fr_1fr] border-y border-[#d9d9d9] text-white">
            <button onClick={() => void trade("SELL")} className="flex flex-col justify-center bg-[#3482e6] px-2 text-left leading-tight">
              <span className="text-[11px]">SELL</span><strong className="text-[20px] tabular-nums">{Number(quote.bid).toFixed(2)}</strong>
            </button>
            <div className="flex items-center justify-center gap-3 bg-white text-[#222]">
              <button aria-label="Decrease volume" onClick={() => setVolume((Math.max(0.01, Number(volume) - 0.01)).toFixed(2))} className="text-[22px] leading-none">⌄</button>
              <input aria-label="Trade volume" value={volume} onChange={(event) => setVolume(event.target.value)} className="w-12 bg-transparent text-center text-[17px] outline-none" />
              <button aria-label="Increase volume" onClick={() => setVolume((Number(volume) + 0.01).toFixed(2))} className="text-[22px] leading-none">⌃</button>
            </div>
            <button onClick={() => void trade("BUY")} className="flex flex-col justify-center bg-[#3482e6] px-2 text-right leading-tight">
              <span className="text-[11px]">BUY</span><strong className="text-[20px] tabular-nums">{Number(quote.ask).toFixed(2)}</strong>
            </button>
          </div>
          <div className="flex h-12 items-center justify-between border-b border-[#d8d8d8] px-3 text-[#444]">
            <div className="flex items-center gap-5">
              <button aria-label="Chart crosshair"><Crosshair size={21} /></button>
              <button aria-label="Indicators"><LineChart size={22} /></button>
              <select aria-label="Chart timeframe" className="bg-white px-1 text-[17px] font-medium">
                <option>M1</option><option>M5</option><option>M15</option><option>M30</option><option>H1</option><option>H4</option><option>D1</option>
              </select>
            </div>
            <div className="flex items-center gap-4 text-[#3883dc]">
              <button aria-label="Chart display mode"><Orbit size={22} /></button>
              <button aria-label="Chart options"><Ellipsis size={24} /></button>
            </div>
          </div>
          <div className="relative">
            <div className="pointer-events-none absolute left-2 top-3 z-10 text-[14px] leading-5">
              <p><strong className="text-[#1873ca]">XAUUSD</strong><span className="text-[#888]"> ▾ M1</span></p>
              <p className="text-[#222]">Gold vs US Dollar</p>
              <p className="mt-1 text-[10px] text-[#8a8a8a]">{quote.mode}</p>
            </div>
            <MarketChart quote={quote} />
          </div>
          <div className="flex justify-between border-t border-[#dedede] px-3 py-2 text-[13px] text-[#555]">
            <span>Bid <b className="text-[#3e8b81]">{Number(quote.bid).toFixed(2)}</b></span>
            <span>Ask <b className="text-[#d45b62]">{Number(quote.ask).toFixed(2)}</b></span>
            <span>Spread <b className="text-[#333]">{Number(quote.spread).toFixed(2)}</b></span>
          </div>
        </section>
      )}

      {tab === "Quotes" && (
        <section>
          <div className="flex h-12 items-center justify-between bg-[#ededed] px-4 text-[15px] font-semibold text-[#777]"><span>Symbols</span><Ellipsis size={22} /></div>
          <article className="flex min-h-[74px] items-center justify-between border-b border-[#dedede] px-4 py-3">
            <div className="flex items-center gap-3">
              {quoteDirection === "up" ? <ArrowUp className="text-[#258a74]" size={20} /> : quoteDirection === "down" ? <ArrowDown className="text-[#d8555f]" size={20} /> : <span className="inline-block w-5" />}
              <div><p className="font-bold">XAUUSD</p><p className="text-sm text-[#999]">Gold vs US Dollar · {quote.mode}</p></div>
            </div>
            <div className="text-right"><p className={`font-mono text-[17px] ${quoteDirection === "up" ? "text-[#258a74]" : quoteDirection === "down" ? "text-[#d8555f]" : "text-[#222]"}`}>{Number(quote.bid).toFixed(2)}</p><p className="text-sm text-[#777]">Ask {Number(quote.ask).toFixed(2)}</p></div>
          </article>
        </section>
      )}

      {tab === "History" && (
        <section>
          <div className="flex h-12 items-center bg-[#ededed] px-4 text-[15px] font-semibold text-[#777]">History</div>
          {history.map((trade) => (
            <article key={trade.id} className="flex items-center justify-between border-b border-[#dedede] px-4 py-3">
              <div><p className="font-bold">{trade.symbol}, <span className={trade.direction === "BUY" ? "text-[#6498e4]" : "text-[#d7747b]"}>{trade.direction.toLowerCase()} {trade.volume}</span></p><p className="text-sm text-[#999]">{trade.entryPrice} → {trade.exitPrice}</p></div>
              <strong className={Number(trade.netPnl) >= 0 ? "text-[#6498e4]" : "text-[#d7747b]"}>{money(trade.netPnl)}</strong>
            </article>
          ))}
          {history.length === 0 && <p className="px-4 py-6 text-sm text-[#888]">No closed trades yet.</p>}
        </section>
      )}

      {tab === "Messages" && (
        <section className="px-4 py-6 text-sm text-[#999]">No messages.</section>
      )}

      {error && <div role="alert" className="mx-4 mt-4 rounded border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</div>}

      {showOrder && (
        <div className="fixed inset-0 z-20 flex items-end justify-center bg-black/50 sm:items-center" onClick={() => setShowOrder(false)}>
          <section className="w-full max-w-md rounded-t-2xl border border-[#ddd] bg-white p-5 text-[#111] sm:rounded-xl" onClick={(event) => event.stopPropagation()}>
            <div className="mb-5 flex items-center justify-between">
              <div><h2 className="font-semibold">New paper order</h2><p className="mt-1 text-xs text-[#999]">XAUUSD · simulated only</p></div>
              <button onClick={() => setShowOrder(false)} className="text-sm text-[#777]">Cancel</button>
            </div>
            <label htmlFor="volume" className="mb-2 block text-sm text-[#666]">Volume (lots)</label>
            <input id="volume" type="number" min="0.01" max="100" step="0.01" value={volume} onChange={(event) => setVolume(event.target.value)} className="mb-4 h-11 w-full rounded border border-[#ccc] bg-white px-3 text-[#111]" />
            <div className="mb-4 flex justify-between text-xs text-[#666]"><span>Bid {Number(quote.bid).toFixed(2)}</span><span>Ask {Number(quote.ask).toFixed(2)}</span></div>
            <div className="grid grid-cols-2 gap-3">
              <button onClick={() => { void trade("BUY"); setShowOrder(false); }} className="h-12 rounded bg-[#3482e6] font-semibold text-white">BUY</button>
              <button onClick={() => { void trade("SELL"); setShowOrder(false); }} className="h-12 rounded bg-[#e05b61] font-semibold text-white">SELL</button>
            </div>
            <p className="mt-3 text-center text-xs text-[#777]">DEMO ACCOUNT — no real funds or orders</p>
          </section>
        </div>
      )}

      <nav className="fixed bottom-0 left-0 right-0 z-10 grid h-[76px] grid-cols-5 border-t border-[#dedede] bg-white pb-1">
        {tabs.map(({ name, icon: Icon }) => (
          <button key={name} onClick={() => setTab(name)} className={`flex flex-col items-center justify-center gap-1 text-[13px] font-semibold ${tab === name ? "text-[#397fc8]" : "text-[#363636]"}`}>
            <span className={`relative grid h-9 min-w-[66px] place-items-center rounded-full ${tab === name ? "bg-[#eef6ff]" : ""}`}>
              <Icon size={22} strokeWidth={2.2} />
              {name === "Messages" && <span className="absolute right-0 top-[-1px] grid h-[18px] min-w-[18px] place-items-center rounded-full bg-[#db5662] px-1 text-[10px] text-white">2</span>}
            </span>
            {name}
          </button>
        ))}
      </nav>
    </main>
  );
}
