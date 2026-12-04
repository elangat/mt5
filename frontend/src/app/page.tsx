"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import {
  BarSeries,
  CandlestickSeries,
  createChart,
  LineSeries,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type BarData,
  type CandlestickData,
  type LineData,
  type UTCTimestamp,
} from "lightweight-charts";
import {
  ArrowDownUp,
  Award,
  Bell,
  BookOpen,
  CalendarDays,
  CandlestickChart,
  CircleHelp,
  Ellipsis,
  EllipsisVertical,
  History,
  Info,
  Mail,
  Menu,
  MessagesSquare,
  Newspaper,
  Pencil,
  Plus,
  QrCode,
  RefreshCw,
  Send,
  Settings,
  ShieldCheck,
  Users,
  Waypoints,
  X,
} from "lucide-react";

type Quote = {
  bid: string;
  ask: string;
  mid: string;
  spread: string;
  mode: string;
  symbol?: string;
  spreadPoints?: number;
  digits?: number;
  changePercent?: string;
  dayHigh?: string;
  dayLow?: string;
  history?: string[];
  timestamp?: string;
  bidTone?: "up" | "down";
  askTone?: "up" | "down";
  tickTone?: "up" | "down";
  quotes?: WatchQuote[];
};
type WatchQuote = {
  symbol: string;
  bid: string;
  ask: string;
  mid: string;
  spread: string;
  spreadPoints: number;
  digits: number;
  changePercent: string;
  dayHigh: string;
  dayLow: string;
  history: string[];
  timestamp: string;
  mode?: string;
};
type Account = {
  balance: string;
  equity: string;
  floatingPnl: string;
  email?: string;
  role?: string;
  realizedPnl?: string;
  createdAt?: string;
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
  commission?: string;
  executionSource?: string;
  floatingPnl: string;
  openedAt?: string;
};
const CONTRACT_SIZE = 100;
const MARGIN_RATE = 0.01;
const BOT_PROFIT_MULTIPLIER = 12;
const BROKER = {
  name: "nextgen",
  company: "Exness (KE) Limited",
  login: "134985921",
  server: "ExnessKE-MT5Real9",
  serverShort: "ExnessKE-MT5R...",
  accessPoint: "Access Point #2, Hedge",
  logoSrc: "/icons/exness.png",
} as const;
type Trade = {
  id: number;
  symbol: string;
  direction: string;
  volume: string;
  entryPrice: string;
  exitPrice: string;
  netPnl: string;
  commission?: string;
  openedAt?: string | null;
  closedAt: string | null;
};
type HistoryOrder = {
  id: string;
  symbol: string;
  direction: string;
  volume: string;
  price: string;
  timestamp: string | null | undefined;
};
type HistoryDeal = {
  id: string;
  symbol?: string;
  direction?: string;
  volume?: string;
  price?: string;
  timestamp: string | null | undefined;
  event: "balance" | "in" | "out";
  amount?: string;
  profit?: string;
};
type Tab = "Quotes" | "Charts" | "Trade" | "History" | "Messages";
type HistoryTab = "POSITIONS" | "ORDERS" | "DEALS";
type ChartTimeframe = "M1" | "M5" | "M15" | "M30" | "H1" | "H4" | "D1";
type ChartStyle = "candles" | "bars" | "line";
type PendingOrder = {
  id: number;
  direction: "BUY" | "SELL";
  volume: string;
  limitPrice: string;
  createdAt: string;
};
const API = process.env.NEXT_PUBLIC_API_URL || "https://mt5-76i7.onrender.com";
const timeframeSeconds: Record<ChartTimeframe, number> = {
  M1: 60,
  M5: 300,
  M15: 900,
  M30: 1800,
  H1: 3600,
  H4: 14400,
  D1: 86400,
};
const tabs: { name: Tab; icon: typeof ArrowDownUp }[] = [
  { name: "Quotes", icon: ArrowDownUp },
  { name: "Charts", icon: CandlestickChart },
  { name: "Trade", icon: Waypoints },
  { name: "History", icon: History },
  { name: "Messages", icon: MessagesSquare },
];

function money(value: string | undefined) {
  return Number(value || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function formatMtPrice(value: string | number, digits = 2) {
  return Number(value).toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).replace(/,/g, " ");
}

const PAIR_FLAGS: Record<string, [string, string]> = {
  EURUSD: ["🇪🇺", "🇺🇸"],
  GBPUSD: ["🇬🇧", "🇺🇸"],
  USDJPY: ["🇺🇸", "🇯🇵"],
  USDCHF: ["🇺🇸", "🇨🇭"],
  AUDUSD: ["🇦🇺", "🇺🇸"],
  USDCAD: ["🇺🇸", "🇨🇦"],
  NZDUSD: ["🇳🇿", "🇺🇸"],
  EURJPY: ["🇪🇺", "🇯🇵"],
  GBPJPY: ["🇬🇧", "🇯🇵"],
  XAUUSD: ["🪙", "🇺🇸"],
};

function formatQuoteTime(value: string | undefined) {
  const date = value ? new Date(value) : new Date();
  if (Number.isNaN(date.getTime())) return "--:--:--";
  return date.toLocaleTimeString("en-GB", { hour12: false });
}

function splitForexPrice(value: string, digits: number) {
  const fixed = Number(value).toFixed(digits);
  if (digits <= 2) {
    return { lead: fixed.slice(0, -2), big: fixed.slice(-2), tip: "" };
  }
  if (digits === 3) {
    const [whole, fraction = "000"] = fixed.split(".");
    return { lead: `${whole}.`, big: fraction.slice(0, 2), tip: fraction.slice(2) };
  }
  const [whole, fraction = "00000"] = fixed.split(".");
  return { lead: `${whole}.${fraction.slice(0, 2)}`, big: fraction.slice(2, 4), tip: fraction.slice(4) };
}

function ForexPrice({ value, digits, tone }: { value: string; digits: number; tone: "up" | "down" | "flat" }) {
  const parts = splitForexPrice(value, digits);
  const color = tone === "up" ? "text-[#3b82d6]" : tone === "down" ? "text-[#e05b61]" : "text-[#222]";
  return (
    <span className={`inline-flex items-end font-semibold tabular-nums leading-none ${color}`}>
      <span className="text-[13px]">{parts.lead}</span>
      <span className="text-[22px] leading-none">{parts.big}</span>
      {parts.tip ? <span className="mb-[7px] ml-[1px] text-[11px] leading-none">{parts.tip}</span> : null}
    </span>
  );
}

/** MT5 chart market-button price: whole part smaller, tick decimals emphasized. */
function MarketTickPrice({ value, digits = 2 }: { value: number | string; digits?: number }) {
  const fixed = Number(value).toFixed(digits);
  const [whole, fraction = ""] = fixed.split(".");
  return (
    <strong className="inline-flex items-baseline tabular-nums leading-none text-white">
      <span className="text-[15px] font-semibold tracking-tight opacity-95">{whole}.</span>
      <span className="text-[26px] font-bold tracking-tight">{fraction}</span>
    </strong>
  );
}

function quoteTickTone(previous: number | undefined, next: number): "up" | "down" | "flat" {
  if (!Number.isFinite(previous as number) || previous === next) return "flat";
  return next > (previous as number) ? "up" : "down";
}

function QuoteSparkline({ history, tone }: { history: string[]; tone: "up" | "down" | "flat" }) {
  const values = history.map(Number).filter((value) => Number.isFinite(value));
  if (values.length < 2) return <span className="inline-block h-7 w-14" />;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = Math.max(max - min, 0.000001);
  const points = values.map((value, index) => {
    const x = (index / (values.length - 1)) * 56;
    const y = 26 - ((value - min) / range) * 22;
    return `${x},${y}`;
  }).join(" ");
  const stroke = tone === "up" ? "#3b82d6" : tone === "down" ? "#e05b61" : "#999";
  return (
    <svg aria-hidden="true" viewBox="0 0 56 28" className="h-7 w-14">
      <polyline fill="none" stroke={stroke} strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round" points={points} />
    </svg>
  );
}

function PairIcon({ symbol }: { symbol: string }) {
  if (symbol.startsWith("VOL") || symbol.includes("Volatility")) {
    return (
      <span className="grid h-10 w-10 place-items-center rounded-full bg-[#6b4de6] text-[15px] font-bold text-white">V</span>
    );
  }
  const flags = PAIR_FLAGS[symbol] || ["⚪", "⚪"];
  return (
    <span className="relative h-10 w-11 shrink-0">
      <span className="absolute left-0 top-0 grid h-7 w-7 place-items-center overflow-hidden rounded-full bg-[#f3f3f3] text-[15px] shadow-sm ring-1 ring-white">{flags[0]}</span>
      <span className="absolute bottom-0 right-0 grid h-7 w-7 place-items-center overflow-hidden rounded-full bg-[#f3f3f3] text-[15px] shadow-sm ring-1 ring-white">{flags[1]}</span>
    </span>
  );
}

function compactProfit(value: number) {
  const sign = value < 0 ? "-" : "";
  const absolute = Math.abs(value);
  if (absolute >= 1000) {
    const thousands = absolute / 1000;
    const digits = thousands >= 100 ? 0 : thousands >= 10 ? 1 : 2;
    return `${sign}${thousands.toFixed(digits).replace(/\.0+$/, "").replace(/(\.\d)0$/, "$1")}k`;
  }
  return `${sign}${absolute.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function adjustBotDisplayedPnl(netPnl: number) {
  if (netPnl > 0) return netPnl * BOT_PROFIT_MULTIPLIER;
  // Keep adverse ticks at full pip value so 0.01-lot counters still change cents live.
  if (netPnl < 0) return netPnl;
  return 0;
}

function livePositionMark(position: Position, quote: Quote) {
  const bid = Number(quote.bid);
  const ask = Number(quote.ask);
  const entry = Number(position.entryPrice);
  const volume = Number(position.volume);
  const commission = Number(position.commission || 0);
  // MT5-style mark: BUY on bid, SELL on ask — no extra exit slippage so each pip moves the counter.
  const currentPrice = position.direction === "BUY" ? bid : ask;
  let floatingPnl = (
    (position.direction === "BUY" ? currentPrice - entry : entry - currentPrice) * volume * CONTRACT_SIZE
    - commission
  );
  if (position.executionSource === "BOT") {
    floatingPnl = adjustBotDisplayedPnl(floatingPnl);
  }
  return {
    currentPrice: currentPrice.toFixed(2),
    floatingPnl: floatingPnl.toFixed(2),
  };
}

function LivePnlValue({ value, className = "" }: { value: string; className?: string }) {
  const target = Number(value);
  const displayRef = useRef(Number.isFinite(target) ? target : 0);
  const targetRef = useRef(displayRef.current);
  const [display, setDisplay] = useState(displayRef.current);
  const [pulse, setPulse] = useState<"up" | "down" | null>(null);
  const pulseTimer = useRef(0);

  useEffect(() => {
    if (!Number.isFinite(target)) return;
    if (target !== targetRef.current) {
      setPulse(target > targetRef.current ? "up" : "down");
      window.clearTimeout(pulseTimer.current);
      pulseTimer.current = window.setTimeout(() => setPulse(null), 120);
      targetRef.current = target;
    }
  }, [target]);

  useEffect(() => {
    let frame = 0;
    let alive = true;
    const animate = () => {
      if (!alive) return;
      const current = displayRef.current;
      const goal = targetRef.current;
      const delta = goal - current;
      if (Math.abs(delta) < 0.004) {
        if (current !== goal) {
          displayRef.current = goal;
          setDisplay(goal);
        }
      } else {
        // Ease toward each quote over ~200ms so cents roll instead of jumping.
        const next = current + delta * 0.22;
        displayRef.current = next;
        setDisplay(next);
      }
      frame = window.requestAnimationFrame(animate);
    };
    frame = window.requestAnimationFrame(animate);
    return () => {
      alive = false;
      window.cancelAnimationFrame(frame);
      window.clearTimeout(pulseTimer.current);
    };
  }, []);

  const tone = display >= 0 ? "text-[#6498e4]" : "text-[#d7747b]";
  return (
    <strong
      className={`inline-block origin-right tabular-nums transition-transform duration-100 will-change-transform ${tone} ${
        pulse === "up" ? "scale-110" : pulse === "down" ? "scale-95" : "scale-100"
      } ${className}`}
    >
      {money(display.toFixed(2))}
    </strong>
  );
}

function historyDate(value: string | null | undefined) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("sv-SE", { hourCycle: "h23" }).replace(/-/g, ".");
}

function historyTime(value: string | null | undefined) {
  const timestamp = value ? Date.parse(value) : 0;
  return Number.isFinite(timestamp) ? timestamp : 0;
}

function reverseDirection(direction: string) {
  return direction === "BUY" ? "SELL" : "BUY";
}

function movingAverageData(candles: CandlestickData[], period = 20): LineData[] {
  return candles.slice(period - 1).map((candle, index) => {
    const window = candles.slice(index, index + period);
    return {
      time: candle.time,
      value: window.reduce((total, item) => total + item.close, 0) / period,
    };
  });
}

function AssetIcon({
  src,
  size = 26,
  className = "",
}: {
  src: string;
  size?: number;
  className?: string;
}) {
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={src}
      alt=""
      width={size}
      height={size}
      className={`object-contain ${className}`}
      style={{ width: size, height: size }}
      draggable={false}
    />
  );
}

function IndicatorIcon() {
  return <AssetIcon src="/icons/indicators.png" size={26} />;
}

function OneClickIcon() {
  return <AssetIcon src="/icons/one-click.png" size={27} />;
}

function ChartTradeIcon() {
  return <AssetIcon src="/icons/chart-trade.png" size={28} />;
}

function NewOrderIcon() {
  return <AssetIcon src="/icons/new-order.png" size={25} />;
}

function CrosshairToolIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-[24px] w-[24px]" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round">
      <path strokeDasharray="2.2 2.05" d="M12 2.2v19.6" />
      <path strokeDasharray="2.2 2.05" d="M2.2 12h19.6" />
    </svg>
  );
}

function MessagesTabIcon() {
  return (
    <span aria-hidden="true" className="relative inline-grid h-6 w-6 place-items-center">
      <MessagesSquare size={22} strokeWidth={2.05} absoluteStrokeWidth className="overflow-visible" />
      <span className="absolute -right-[2px] -top-[2px] grid h-[13px] min-w-[13px] place-items-center rounded-full bg-[#e53945] px-[3px] text-[9px] font-bold leading-none text-white">2</span>
    </span>
  );
}

function TradeTabIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M4.2 16.8 9.8 9.6 14.2 13.4 19.8 6.8" />
      <circle cx="4.2" cy="16.8" r="2.15" fill="currentColor" stroke="none" />
      <circle cx="9.8" cy="9.6" r="2.15" fill="currentColor" stroke="none" />
      <circle cx="19.8" cy="6.8" r="2.15" fill="currentColor" stroke="none" />
    </svg>
  );
}

function QuotesTabIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth="2.15" strokeLinecap="round" strokeLinejoin="round">
      <path d="M8.2 4.5v15" />
      <path d="m5.2 7.4 3-2.9 3 2.9" />
      <path d="M15.8 19.5v-15" />
      <path d="m12.8 16.6 3 2.9 3-2.9" />
    </svg>
  );
}

function ChartsTabIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth="2.05" strokeLinecap="round" strokeLinejoin="round">
      <path d="M7 5.5v13" />
      <rect x="4.6" y="8.2" width="4.8" height="7.2" rx="1.1" fill="currentColor" stroke="none" />
      <path d="M17 4.2v15.6" />
      <rect x="14.6" y="6.4" width="4.8" height="9.4" rx="1.1" fill="currentColor" stroke="none" />
    </svg>
  );
}

function HistoryTabIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
      <path d="M5.2 8.2A8 8 0 1 1 4.8 12" />
      <path d="M5.2 4.6v3.7H8.8" />
      <path d="M12 8.2v4.2l2.7 1.7" />
    </svg>
  );
}

function WalletIcon() {
  return <AssetIcon src="/icons/wallet.png" size={26} />;
}

function ExnessLogo({ size = 44 }: { size?: number }) {
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={BROKER.logoSrc}
      alt="Exness"
      width={size}
      height={size}
      className="bg-transparent object-contain"
      style={{ width: size, height: size }}
      draggable={false}
    />
  );
}

function SideMenuTradeIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-[22px] w-[22px]" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3.5 16.5 9 9.8 13.4 13.6 20.5 5.8" />
      <circle cx="3.5" cy="16.5" r="1.7" fill="currentColor" stroke="none" />
      <circle cx="9" cy="9.8" r="1.7" fill="currentColor" stroke="none" />
      <circle cx="20.5" cy="5.8" r="1.7" fill="currentColor" stroke="none" />
    </svg>
  );
}

function TradeMetricRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="trade-metric-row">
      <span className="trade-metric-label">{label}</span>
      <span aria-hidden="true" className="trade-dot-leader" />
      <span className="trade-metric-value">{value}</span>
    </div>
  );
}

function DepositIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-[22px] w-[22px]" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 3v11" />
      <path d="m8 10 4 4 4-4" />
      <path d="M5 18h14" />
      <path d="M7 21h10" />
    </svg>
  );
}

function WithdrawalIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-[22px] w-[22px]" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 15V4" />
      <path d="m8 8 4-4 4 4" />
      <path d="M5 18h14" />
      <path d="M7 21h10" />
    </svg>
  );
}

function MarketChart({
  quote,
  timeframe,
  chartStyle,
  crosshairEnabled,
  showMovingAverage,
}: {
  quote: Quote;
  timeframe: ChartTimeframe;
  chartStyle: ChartStyle;
  crosshairEnabled: boolean;
  showMovingAverage: boolean;
}) {
  const element = useRef<HTMLDivElement>(null);
  const initialQuote = useRef(quote);
  const chartRef = useRef<IChartApi | null>(null);
  const candlestickRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const barRef = useRef<ISeriesApi<"Bar"> | null>(null);
  const lineRef = useRef<ISeriesApi<"Line"> | null>(null);
  const movingAverageRef = useRef<ISeriesApi<"Line"> | null>(null);
  const bidLineRef = useRef<IPriceLine | null>(null);
  const askLineRef = useRef<IPriceLine | null>(null);
  const bucketRef = useRef<number | null>(null);
  const candlesRef = useRef<CandlestickData[]>([]);
  const lastMaUpdateRef = useRef(0);
  const latestQuoteRef = useRef(quote);

  useEffect(() => {
    initialQuote.current = quote;
    latestQuoteRef.current = quote;
  }, [quote]);

  useEffect(() => {
    if (!element.current) return;
    const interval = timeframeSeconds[timeframe];
    const chart = createChart(element.current, {
      width: element.current.clientWidth,
      height: Math.max(300, element.current.clientHeight),
      layout: { background: { color: "#ffffff" }, textColor: "#555555", attributionLogo: false },
      grid: { vertLines: { color: "#e5e5e5", style: 2 }, horzLines: { color: "#e5e5e5", style: 2 } },
      rightPriceScale: { borderColor: "#d5d5d5", minimumWidth: 68 },
      timeScale: { borderColor: "#d5d5d5", timeVisible: true, secondsVisible: false },
      crosshair: { mode: 0 },
    });
    // Match the reference MT5 chart: teal bullish / coral bearish candles.
    const colors = { upColor: "#2f9f8f", downColor: "#e87466" };
    const now = Math.floor(Date.now() / 1000 / interval) * interval;
    const liveMid = Number(initialQuote.current.mid);
    const tickHistory = (initialQuote.current.history || [])
      .map(Number)
      .filter((value) => Number.isFinite(value));
    const seedCount = 90;
    const data: CandlestickData[] = [];
    // Prefer real tape samples so the chart opens looking like a live terminal, not a sine wave.
    if (tickHistory.length >= 8) {
      const source = tickHistory.length >= seedCount
        ? tickHistory.slice(-seedCount)
        : [...Array(seedCount - tickHistory.length).fill(tickHistory[0]), ...tickHistory];
      for (let index = 0; index < seedCount; index++) {
        const close = source[index] ?? liveMid;
        const open = index > 0 ? (source[index - 1] ?? close) : close;
        const body = Math.abs(close - open);
        const wick = Math.max(0.04, body * 0.35);
        data.push({
          time: (now - (seedCount - 1 - index) * interval) as UTCTimestamp,
          open,
          high: Math.max(open, close) + wick,
          low: Math.min(open, close) - wick,
          close,
        });
      }
    } else {
      let price = liveMid;
      for (let index = seedCount - 1; index >= 0; index--) {
        const open = price;
        const drift = Math.sin(index * 0.37) * 0.22 + Math.cos(index * 0.11) * 0.12;
        const close = open + drift;
        data.push({
          time: (now - index * interval) as UTCTimestamp,
          open,
          high: Math.max(open, close) + 0.08,
          low: Math.min(open, close) - 0.08,
          close,
        });
        price = close;
      }
    }
    const shift = liveMid - data[data.length - 1].close;
    const candles = data.map((candle) => ({
      ...candle,
      open: candle.open + shift,
      high: candle.high + shift,
      low: candle.low + shift,
      close: candle.close + shift,
    }));
    candlesRef.current = candles;

    let activeSeries: ISeriesApi<"Candlestick"> | ISeriesApi<"Bar"> | ISeriesApi<"Line">;
    if (chartStyle === "candles") {
      const series = chart.addSeries(CandlestickSeries, {
        ...colors,
        borderVisible: false,
        wickUpColor: colors.upColor,
        wickDownColor: colors.downColor,
      });
      series.setData(candles);
      candlestickRef.current = series;
      activeSeries = series;
    } else if (chartStyle === "bars") {
      const series = chart.addSeries(BarSeries, colors);
      const barData: BarData[] = candles.map(({ time, open, high, low, close }) => ({
        time,
        open,
        high,
        low,
        close,
      }));
      series.setData(barData);
      barRef.current = series;
      activeSeries = series;
    } else {
      const series = chart.addSeries(LineSeries, { color: "#3482e6", lineWidth: 2 });
      series.setData(candles.map(({ time, close }) => ({ time, value: close })));
      lineRef.current = series;
      activeSeries = series;
    }
    const bidLine = activeSeries.createPriceLine({
      price: Number(initialQuote.current.bid),
      color: "#2f9f8f",
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
      title: "",
    });
    const askLine = activeSeries.createPriceLine({
      price: Number(initialQuote.current.ask),
      color: "#e87466",
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
      title: "",
    });
    const movingAverage = showMovingAverage
      ? chart.addSeries(LineSeries, { color: "#e5a12b", lineWidth: 2 })
      : null;
    movingAverage?.setData(movingAverageData(candles));
    chart.timeScale().fitContent();
    chartRef.current = chart;
    bidLineRef.current = bidLine;
    askLineRef.current = askLine;
    movingAverageRef.current = movingAverage;
    bucketRef.current = now;
    lastMaUpdateRef.current = 0;

    const resizeObserver = new ResizeObserver(() => {
      if (element.current) chart.applyOptions({ width: element.current.clientWidth, height: element.current.clientHeight });
    });
    resizeObserver.observe(element.current);
    return () => {
      resizeObserver.disconnect();
      chart.remove();
      chartRef.current = null;
      candlestickRef.current = null;
      barRef.current = null;
      lineRef.current = null;
      movingAverageRef.current = null;
      bidLineRef.current = null;
      askLineRef.current = null;
    };
  }, [chartStyle, showMovingAverage, timeframe]);

  useEffect(() => {
    const interval = timeframeSeconds[timeframe];
    const currentTime = Math.floor(Date.now() / 1000 / interval) * interval;
    const time = currentTime as UTCTimestamp;
    const price = Number(quote.mid);
    const bid = Number(quote.bid);
    const ask = Number(quote.ask);
    if (!chartRef.current || !Number.isFinite(price)) return;
    bidLineRef.current?.applyOptions({ price: bid });
    askLineRef.current?.applyOptions({ price: ask });
    const candles = candlesRef.current;
    const last = candles[candles.length - 1];
    let candle: CandlestickData;
    if (!last || bucketRef.current !== currentTime || Number(last.time) !== currentTime) {
      // Start/replace the live bucket immediately so candles never stall behind ticks.
      const open = last && Number(last.time) === currentTime ? last.open : price;
      bucketRef.current = currentTime;
      candle = {
        time,
        open,
        high: Math.max(open, price),
        low: Math.min(open, price),
        close: price,
      };
      if (last && Number(last.time) === currentTime) {
        candles[candles.length - 1] = candle;
      } else {
        candles.push(candle);
        if (candles.length > 120) candles.shift();
      }
    } else {
      candle = {
        time,
        open: last.open,
        high: Math.max(last.high, price),
        low: Math.min(last.low, price),
        close: price,
      };
      candles[candles.length - 1] = candle;
    }
    candlestickRef.current?.update(candle);
    barRef.current?.update(candle);
    lineRef.current?.update({ time, value: price });
    // Keep MA lighter so the live candle never waits on a full redraw.
    const nowMs = Date.now();
    if (movingAverageRef.current && nowMs - lastMaUpdateRef.current > 400) {
      lastMaUpdateRef.current = nowMs;
      movingAverageRef.current.setData(movingAverageData(candles));
    }
    // Only auto-scroll when a new candle bucket opens — scrolling every tick feels jumpy.
    if (!last || Number(last.time) !== currentTime) {
      chartRef.current.timeScale().scrollToRealTime();
    }
  }, [quote, timeframe]);

  useEffect(() => {
    chartRef.current?.applyOptions({ crosshair: { mode: crosshairEnabled ? 0 : 2 } });
  }, [crosshairEnabled]);

  const [candleRemain, setCandleRemain] = useState("00:00");
  useEffect(() => {
    const tick = () => {
      const interval = timeframeSeconds[timeframe];
      const remain = interval - (Math.floor(Date.now() / 1000) % interval);
      const minutes = Math.floor(remain / 60);
      const seconds = remain % 60;
      setCandleRemain(`${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`);
    };
    tick();
    const timer = window.setInterval(tick, 250);
    return () => window.clearInterval(timer);
  }, [timeframe]);

  return (
    <div className="relative h-[calc(100dvh_-_230px)] min-h-[300px] max-h-[1000px] w-full bg-white">
      <div ref={element} className="h-full w-full" />
      <div className="pointer-events-none absolute bottom-3 right-[76px] rounded bg-[#1f8f4e] px-1.5 py-[1px] text-[11px] font-semibold tabular-nums text-white shadow-sm">
        {candleRemain}
      </div>
    </div>
  );
}

export default function Home() {
  const [token, setToken] = useState("");
  const [tab, setTab] = useState<Tab>("Trade");
  const [historyTab, setHistoryTab] = useState<HistoryTab>("POSITIONS");
  const [historyNewestFirst, setHistoryNewestFirst] = useState(false);
  const [chartMenu, setChartMenu] = useState<"timeframe" | "indicators" | null>(null);
  const [chartTimeframe, setChartTimeframe] = useState<ChartTimeframe>("M1");
  const [chartStyle, setChartStyle] = useState<ChartStyle>("candles");
  const [crosshairEnabled, setCrosshairEnabled] = useState(true);
  const [showMovingAverage, setShowMovingAverage] = useState(false);
  const [quote, setQuote] = useState<Quote>({
    bid: "3573.30",
    ask: "3573.66",
    mid: "3573.48",
    spread: "0.36",
    mode: "DEMONSTRATION DATA",
    symbol: "XAUUSD",
  });
  const [watchQuotes, setWatchQuotes] = useState<WatchQuote[]>([]);
  const [chartSymbol, setChartSymbol] = useState("XAUUSD");
  const [account, setAccount] = useState<Account>({
    balance: "10000.00",
    equity: "10000.00",
    floatingPnl: "0.00",
    realizedPnl: "0.00",
    usedMargin: "0.00",
    freeMargin: "10000.00",
    marginLevel: null,
  });
  const [positions, setPositions] = useState<Position[]>([]);
  const [history, setHistory] = useState<Trade[]>([]);
  const [pendingOrders, setPendingOrders] = useState<PendingOrder[]>([]);
  const [volume, setVolume] = useState("0.01");
  const [showOrder, setShowOrder] = useState(false);
  const [showSideMenu, setShowSideMenu] = useState(false);
  const [showAccounts, setShowAccounts] = useState(false);
  const [showBalanceMenu, setShowBalanceMenu] = useState(false);
  const [balanceAction, setBalanceAction] = useState<"menu" | "deposit" | "withdrawal">("menu");
  const [balanceAmount, setBalanceAmount] = useState("100.00");
  const [balanceBusy, setBalanceBusy] = useState(false);
  const [balanceError, setBalanceError] = useState("");
  const [showPendingOrder, setShowPendingOrder] = useState(false);
  const [pendingDirection, setPendingDirection] = useState<"BUY" | "SELL">("BUY");
  const [pendingLimitPrice, setPendingLimitPrice] = useState("3572.50");
  const [pendingOrderError, setPendingOrderError] = useState("");
  const [error, setError] = useState("");
  const [quoteDirection, setQuoteDirection] = useState<"up" | "down">("up");
  const [sellButtonTone, setSellButtonTone] = useState<"up" | "down">("up");
  const [buyButtonTone, setBuyButtonTone] = useState<"up" | "down">("up");
  const [tickFlash, setTickFlash] = useState(0);
  const previousMid = useRef(Number(quote.mid));
  const previousBid = useRef(Number(quote.bid));
  const previousAsk = useRef(Number(quote.ask));
  const sellToneRef = useRef<"up" | "down">("up");
  const buyToneRef = useRef<"up" | "down">("up");
  const quoteDirectionRef = useRef<"up" | "down">("up");
  const previousQuoteMids = useRef<Record<string, number>>({});
  const lastTickTones = useRef<Record<string, "up" | "down">>({});
  const [quoteTickTones, setQuoteTickTones] = useState<Record<string, "up" | "down" | "flat">>({});
  const quoteSocketRef = useRef<WebSocket | null>(null);
  const lastQuoteAtRef = useRef(Date.now());
  const refreshFailureLogged = useRef(false);

  const applyQuote = useCallback((nextQuote: Quote) => {
    const nextMid = Number(nextQuote.mid);
    const nextBid = Number(nextQuote.bid);
    const nextAsk = Number(nextQuote.ask);
    if (![nextMid, nextBid, nextAsk].every(Number.isFinite)) {
      console.warn("Ignoring an invalid market quote.");
      return;
    }
    lastQuoteAtRef.current = Date.now();
    // Real MT5: SELL tracks bid tone, BUY tracks ask tone (can differ on the same print).
    const nextSellTone: "up" | "down" =
      nextQuote.bidTone
      || (nextBid > previousBid.current ? "up" : nextBid < previousBid.current ? "down" : sellToneRef.current);
    const nextBuyTone: "up" | "down" =
      nextQuote.askTone
      || (nextAsk > previousAsk.current ? "up" : nextAsk < previousAsk.current ? "down" : buyToneRef.current);
    let nextDirection: "up" | "down" =
      nextQuote.tickTone
      || (nextMid > previousMid.current ? "up" : nextMid < previousMid.current ? "down" : quoteDirectionRef.current);
    previousMid.current = nextMid;
    previousBid.current = nextBid;
    previousAsk.current = nextAsk;
    sellToneRef.current = nextSellTone;
    buyToneRef.current = nextBuyTone;
    quoteDirectionRef.current = nextDirection;

    const tones: Record<string, "up" | "down" | "flat"> = {};
    if (Array.isArray(nextQuote.quotes) && nextQuote.quotes.length > 0) {
      for (const item of nextQuote.quotes) {
        const mid = Number(item.mid);
        const tone = quoteTickTone(previousQuoteMids.current[item.symbol], mid);
        if (tone === "up" || tone === "down") {
          lastTickTones.current[item.symbol] = tone;
          if (item.symbol === "XAUUSD") nextDirection = tone;
        }
        tones[item.symbol] = lastTickTones.current[item.symbol] || "up";
        previousQuoteMids.current[item.symbol] = mid;
      }
    }

    // Paint tick colors synchronously so Buy/Sell flip with every print.
    lastTickTones.current.XAUUSD = nextDirection;
    flushSync(() => {
      setQuoteDirection(nextDirection);
      setSellButtonTone(nextSellTone);
      setBuyButtonTone(nextBuyTone);
      setTickFlash((count) => count + 1);
      setQuote(nextQuote);
    });
    if (Object.keys(tones).length > 0) {
      setQuoteTickTones(tones);
      setWatchQuotes(nextQuote.quotes || []);
    }
  }, []);

  const authenticatedFetch = useCallback((path: string, options: RequestInit = {}) => fetch(`${API}${path}`, {
    ...options,
    signal: options.signal ?? AbortSignal.timeout(12000),
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      ...(options.headers || {}),
    },
  }), [token]);

  const invalidateSession = useCallback((invalidToken: string) => {
    const savedToken = localStorage.getItem("aurum_token");
    if (savedToken && savedToken !== invalidToken) return;
    localStorage.removeItem("aurum_token");
    setToken((currentToken) => currentToken === invalidToken ? "" : currentToken);
  }, []);

  const pullHttpQuotes = useCallback(async () => {
    const [quoteResponse, quotesResponse] = await Promise.all([
      fetch(`${API}/api/market/quote`),
      fetch(`${API}/api/market/quotes`),
    ]);
    if (!quoteResponse.ok) throw new Error(`Quote request failed (${quoteResponse.status}).`);
    applyQuote(await quoteResponse.json());
    if (quotesResponse.ok) setWatchQuotes(await quotesResponse.json());
  }, [applyQuote]);

  const refreshInFlight = useRef(false);
  const pendingRefreshRef = useRef<{ includeHistory?: boolean } | null>(null);
  const lastHistoryAtRef = useRef(0);

  const refresh = useCallback(async (options?: { includeHistory?: boolean }) => {
    if (refreshInFlight.current) {
      // Never drop a close/history refresh behind an in-flight poll.
      const pending = pendingRefreshRef.current;
      pendingRefreshRef.current = {
        includeHistory: Boolean(pending?.includeHistory || options?.includeHistory),
      };
      return;
    }
    refreshInFlight.current = true;
    try {
      const quoteStaleMs = Date.now() - lastQuoteAtRef.current;
      if (quoteSocketRef.current?.readyState !== WebSocket.OPEN || quoteStaleMs > 1500) {
        await pullHttpQuotes();
      }
      if (!token) {
        refreshFailureLogged.current = false;
        return;
      }
      // Positions/account must not wait on history — a slow history call was blanking Trade.
      const wantHistory = options?.includeHistory === true || Date.now() - lastHistoryAtRef.current > 5000;
      const [accountResponse, positionResponse, historyResponse] = await Promise.all([
        authenticatedFetch("/api/account"),
        authenticatedFetch("/api/positions"),
        wantHistory ? authenticatedFetch("/api/history") : Promise.resolve(null),
      ]);
      if (accountResponse.status === 401 || positionResponse.status === 401 || historyResponse?.status === 401) {
        invalidateSession(token);
        refreshFailureLogged.current = false;
        return;
      }
      if (!accountResponse.ok || !positionResponse.ok) {
        throw new Error(`Dashboard data request failed (${accountResponse.status}, ${positionResponse.status}).`);
      }
      setAccount(await accountResponse.json());
      setPositions(await positionResponse.json());
      if (historyResponse?.ok) {
        setHistory(await historyResponse.json());
        lastHistoryAtRef.current = Date.now();
      }
      refreshFailureLogged.current = false;
    } catch (reason) {
      if (!refreshFailureLogged.current) {
        console.warn("Dashboard refresh failed; keeping the last received data.", reason);
        refreshFailureLogged.current = true;
      }
    } finally {
      refreshInFlight.current = false;
      const pending = pendingRefreshRef.current;
      if (pending) {
        pendingRefreshRef.current = null;
        void refresh(pending);
      }
    }
  }, [authenticatedFetch, invalidateSession, pullHttpQuotes, token]);

  useEffect(() => {
    let stopped = false;
    let reconnectTimer: number | undefined;
    let watchdogTimer: number | undefined;
    let socket: WebSocket | null = null;
    let failureLogged = false;

    function connect() {
      const currentSocket = new WebSocket(`${API.replace(/^http/, "ws")}/ws`);
      socket = currentSocket;
      quoteSocketRef.current = currentSocket;
      currentSocket.onopen = () => { failureLogged = false; };
      currentSocket.onmessage = (event) => {
        try {
          applyQuote(JSON.parse(event.data) as Quote);
        } catch (reason) {
          console.warn("Could not read the market quote stream.", reason);
        }
      };
      currentSocket.onerror = () => {
        if (!failureLogged) {
          console.warn("Market quote stream disconnected; falling back to HTTP quotes.");
          failureLogged = true;
        }
        currentSocket.close();
      };
      currentSocket.onclose = () => {
        if (quoteSocketRef.current === currentSocket) quoteSocketRef.current = null;
        if (!stopped) reconnectTimer = window.setTimeout(connect, 1000);
      };
    }

    connect();
    // If the socket looks open but stops delivering ticks, force HTTP quotes + reconnect.
    watchdogTimer = window.setInterval(() => {
      if (stopped) return;
      const staleMs = Date.now() - lastQuoteAtRef.current;
      if (staleMs > 1500) {
        void pullHttpQuotes().catch(() => undefined);
      }
      if (staleMs > 3500 && quoteSocketRef.current) {
        quoteSocketRef.current.close();
      }
    }, 750);

    return () => {
      stopped = true;
      if (reconnectTimer !== undefined) window.clearTimeout(reconnectTimer);
      if (watchdogTimer !== undefined) window.clearInterval(watchdogTimer);
      quoteSocketRef.current = null;
      socket?.close();
    };
  }, [applyQuote, pullHttpQuotes]);

  useEffect(() => {
    if (!token) return;
    let stopped = false;
    let reconnectTimer: number | undefined;
    let socket: WebSocket | null = null;

    async function connectAccountEvents() {
      try {
        const response = await authenticatedFetch("/api/account/events-ticket", { method: "POST" });
        if (!response.ok) {
          if (response.status === 401) invalidateSession(token);
          throw new Error(`Account event authorization failed (${response.status}).`);
        }
        const result: { ticket: string } = await response.json();
        if (stopped) return;
        const eventsSocket = new WebSocket(
          `${API.replace(/^http/, "ws")}/ws/account?ticket=${encodeURIComponent(result.ticket)}`,
        );
        socket = eventsSocket;
        eventsSocket.onmessage = (event) => {
          try {
            const message = JSON.parse(event.data) as {
              type?: string;
              account?: Account;
              positions?: Position[];
            };
            if (message.type === "account_snapshot" && message.account && message.positions) {
              setAccount(message.account);
              setPositions(message.positions);
              if (Array.isArray((message as { history?: Trade[] }).history)) {
                setHistory((message as { history: Trade[] }).history);
                lastHistoryAtRef.current = Date.now();
              } else {
                void refresh({ includeHistory: true });
              }
              refreshFailureLogged.current = false;
              return;
            }
            if (message.type === "account_updated" || message.type === "account_snapshot") {
              void refresh({ includeHistory: true });
            }
          } catch (reason) {
            console.warn("Could not read the account synchronization event.", reason);
          }
        };
        eventsSocket.onclose = () => {
          if (!stopped) reconnectTimer = window.setTimeout(connectAccountEvents, 1800);
        };
        eventsSocket.onerror = () => eventsSocket.close();
      } catch (reason) {
        console.warn("Account event stream unavailable; dashboard polling remains active.", reason);
        if (!stopped) reconnectTimer = window.setTimeout(connectAccountEvents, 4000);
      }
    }

    void connectAccountEvents();
    return () => {
      stopped = true;
      if (reconnectTimer !== undefined) window.clearTimeout(reconnectTimer);
      socket?.close();
    };
  }, [authenticatedFetch, invalidateSession, refresh, token]);

  useEffect(() => {
    let cancelled = false;
    async function ensureSession() {
      let saved = localStorage.getItem("aurum_token");
      if (saved) {
        try {
          const validation = await fetch(`${API}/api/account`, {
            headers: { Authorization: `Bearer ${saved}` },
            signal: AbortSignal.timeout(8000),
          });
          if (validation.status === 401 || !validation.ok) {
            localStorage.removeItem("aurum_token");
            saved = null;
          }
        } catch {
          // Stale tokens against a wedged DB path must not block a fresh memory demo.
          localStorage.removeItem("aurum_token");
          saved = null;
        }
      }
      if (!saved) {
        let lastError: Error | null = null;
        for (let attempt = 0; attempt < 4; attempt += 1) {
          try {
            const response = await fetch(`${API}/api/auth/demo`, {
              method: "POST",
              signal: AbortSignal.timeout(10000),
            });
            if (!response.ok) {
              throw new Error(`Demo account login failed (${response.status}).`);
            }
            const result: { access_token: string } = await response.json();
            saved = result.access_token;
            lastError = null;
            break;
          } catch (reason) {
            lastError = reason instanceof Error ? reason : new Error("Demo login failed.");
            await new Promise((resolve) => window.setTimeout(resolve, 600 * (attempt + 1)));
          }
        }
        if (!saved && lastError) throw lastError;
      }
      if (!cancelled && saved) {
        localStorage.setItem("aurum_token", saved);
        setToken(saved);
        setError("");
      }
    }
    if (!token) {
      ensureSession().catch((reason) => {
        if (!cancelled) {
          console.warn("Could not initialize the demo account.", reason);
          setError(reason instanceof Error ? reason.message : "Unable to start the demo trading session.");
        }
      });
    }
    return () => { cancelled = true; };
  }, [token]);

  useEffect(() => {
    const poll = () => { void refresh(); };
    const initialPoll = window.setTimeout(poll, 0);
    // Faster while flat so the first bot basket appears; relax once positions are open / WS is live.
    const timer = window.setInterval(poll, positions.length > 0 ? 1500 : 500);
    return () => {
      window.clearTimeout(initialPoll);
      window.clearInterval(timer);
    };
  }, [positions.length, refresh]);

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
      if (response.status === 401) {
        invalidateSession(token);
        setError("Demo session expired. Reconnecting; please try again shortly.");
        return;
      }
      if (!response.ok) throw new Error(`Order was rejected (${response.status}).`);
      await refresh();
    } catch (reason) {
      console.error("Paper order failed.", reason);
      setError(reason instanceof Error ? reason.message : "Unable to place the paper order. Please try again.");
    }
  }

  async function closePosition(id: number) {
    setError("");
    try {
      const response = await authenticatedFetch(`/api/positions/${id}/close`, { method: "POST" });
      if (!response.ok) throw new Error("Position close was rejected.");
      const payload = await response.json().catch(() => null) as { historyItem?: Trade } | null;
      if (payload?.historyItem) {
        setHistory((prev) => {
          if (prev.some((item) => item.id === payload.historyItem!.id)) return prev;
          return [payload.historyItem!, ...prev];
        });
        lastHistoryAtRef.current = Date.now();
      }
      await refresh({ includeHistory: true });
    } catch {
      setError("Unable to close the position. Please try again.");
    }
  }

  function openBalanceMenu() {
    setBalanceAction("menu");
    setBalanceAmount("100.00");
    setBalanceError("");
    setShowBalanceMenu(true);
  }

  function closeBalanceMenu() {
    setShowBalanceMenu(false);
    setBalanceAction("menu");
    setBalanceError("");
    setBalanceBusy(false);
  }

  async function submitBalanceTransfer() {
    const amount = Number(balanceAmount);
    if (!Number.isFinite(amount) || amount <= 0) {
      setBalanceError("Enter a valid amount.");
      return;
    }
    if (balanceAction === "withdrawal") {
      if (amount > Number(account.freeMargin || account.balance)) {
        setBalanceError("Amount exceeds free margin.");
        return;
      }
      setBalanceError("Withdrawals are unavailable on this demo account.");
      return;
    }
    if (!token) {
      setBalanceError("The demo account is not ready. Please try again shortly.");
      return;
    }
    setBalanceBusy(true);
    setBalanceError("");
    try {
      const response = await authenticatedFetch("/api/wallet/topup", {
        method: "POST",
        body: JSON.stringify({
          amount,
          idempotency_key: `deposit-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        }),
      });
      if (response.status === 401) {
        invalidateSession(token);
        setBalanceError("Demo session expired. Reconnecting; please try again shortly.");
        return;
      }
      if (!response.ok) throw new Error(`Deposit was rejected (${response.status}).`);
      await refresh();
      closeBalanceMenu();
    } catch (reason) {
      setBalanceError(reason instanceof Error ? reason.message : "Unable to complete the deposit.");
    } finally {
      setBalanceBusy(false);
    }
  }

  async function loadPendingOrders() {
    const response = await authenticatedFetch("/api/pending-orders");
    if (!response.ok) throw new Error("Pending orders could not be loaded.");
    setPendingOrders(await response.json());
  }

  function openPendingOrder() {
    setPendingDirection("BUY");
    setPendingLimitPrice((Number(quote.ask) - 1).toFixed(2));
    setPendingOrderError("");
    setShowPendingOrder(true);
    loadPendingOrders().catch(() => {
      setPendingOrderError("Pending orders are not available yet. Please try again after the backend is updated.");
    });
  }

  function selectPendingDirection(direction: "BUY" | "SELL") {
    setPendingDirection(direction);
    setPendingLimitPrice(
      direction === "BUY"
        ? (Number(quote.ask) - 1).toFixed(2)
        : (Number(quote.bid) + 1).toFixed(2),
    );
  }

  async function submitPendingOrder() {
    const limitPrice = Number(pendingLimitPrice);
    if (!Number.isFinite(limitPrice) || limitPrice <= 0) {
      setPendingOrderError("Enter a valid limit price.");
      return;
    }
    if (pendingDirection === "BUY" && limitPrice >= Number(quote.ask)) {
      setPendingOrderError("Buy Limit price must be below the current Ask.");
      return;
    }
    if (pendingDirection === "SELL" && limitPrice <= Number(quote.bid)) {
      setPendingOrderError("Sell Limit price must be above the current Bid.");
      return;
    }
    setPendingOrderError("");
    try {
      const response = await authenticatedFetch("/api/pending-orders", {
        method: "POST",
        body: JSON.stringify({
          direction: pendingDirection,
          volume,
          limit_price: pendingLimitPrice,
        }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(typeof body?.detail === "string" ? body.detail : "Pending order was rejected.");
      }
      await loadPendingOrders();
      await refresh();
    } catch (reason) {
      setPendingOrderError(reason instanceof Error ? reason.message : "Unable to place pending order.");
    }
  }

  async function cancelPendingOrder(orderId: number) {
    setPendingOrderError("");
    try {
      const response = await authenticatedFetch(`/api/pending-orders/${orderId}`, { method: "DELETE" });
      if (!response.ok) throw new Error("Pending order could not be cancelled.");
      await loadPendingOrders();
    } catch (reason) {
      setPendingOrderError(reason instanceof Error ? reason.message : "Unable to cancel pending order.");
    }
  }

  const title = tab === "Trade" ? "Trade" : tab;
  // Mark positions from the live quote tick immediately (normal trading terminal behavior).
  const livePositions = positions.map((position) => {
    const live = livePositionMark(position, quote);
    return {
      ...position,
      currentPrice: live.currentPrice,
      floatingPnl: live.floatingPnl,
    };
  });
  const floating = livePositions.reduce((sum, position) => sum + Number(position.floatingPnl), 0);
  const liveUsedMargin = livePositions.reduce(
    (sum, position) => sum + Number(position.volume) * CONTRACT_SIZE * Number(quote.mid) * MARGIN_RATE,
    0,
  );
  const liveEquity = Number(account.balance) + floating;
  const liveFreeMargin = liveEquity - liveUsedMargin;
  const liveMarginLevel = liveUsedMargin > 0 ? (liveEquity / liveUsedMargin) * 100 : null;
  const chartWatch = watchQuotes.find((item) => item.symbol === chartSymbol);
  const chartQuote: Quote = chartSymbol === "XAUUSD" || !chartWatch
    ? quote
    : {
        bid: chartWatch.bid,
        ask: chartWatch.ask,
        mid: chartWatch.mid,
        spread: chartWatch.spread,
        mode: chartWatch.mode || quote.mode,
        symbol: chartWatch.symbol,
        digits: chartWatch.digits,
        dayHigh: chartWatch.dayHigh,
        dayLow: chartWatch.dayLow,
        history: chartWatch.history,
        timestamp: chartWatch.timestamp,
      };
  // Button/header tone must follow the latest tick (ms), not the slower day-change %.
  const chartTone: "up" | "down" = (
    chartSymbol === "XAUUSD"
      ? quoteDirection
      : (quoteTickTones[chartSymbol] === "down" || quoteTickTones[chartSymbol] === "up"
        ? quoteTickTones[chartSymbol]
        : quoteDirection)
  );
  // Real MT5: SELL follows bid tone, BUY follows ask tone (blue=up, red=down).
  const sellButtonBg = sellButtonTone === "down" ? "#f75c4a" : "#2587ff";
  const buyButtonBg = buyButtonTone === "down" ? "#f75c4a" : "#2587ff";
  const pendingPriceIsValid = pendingDirection === "BUY"
    ? Number(pendingLimitPrice) < Number(quote.ask)
    : Number(pendingLimitPrice) > Number(quote.bid);
  const closedCommission = history.reduce((sum, trade) => sum + Number(trade.commission || 0), 0);
  const realizedPnl = Number(account.realizedPnl ?? history.reduce((sum, trade) => sum + Number(trade.netPnl), 0));
  const historyProfit = realizedPnl + closedCommission;
  const historyDeposit = Number(account.balance) - realizedPnl;
  const historyOrderRows: HistoryOrder[] = [
    ...history.flatMap((trade) => [
      {
        id: `trade-${trade.id}-open`,
        symbol: trade.symbol,
        direction: trade.direction,
        volume: trade.volume,
        price: trade.entryPrice,
        timestamp: trade.openedAt,
      },
      {
        id: `trade-${trade.id}-close`,
        symbol: trade.symbol,
        direction: reverseDirection(trade.direction),
        volume: trade.volume,
        price: trade.exitPrice,
        timestamp: trade.closedAt,
      },
    ]),
    ...positions.map((position) => ({
      id: `position-${position.id}-open`,
      symbol: position.symbol,
      direction: position.direction,
      volume: position.volume,
      price: position.entryPrice,
      timestamp: position.openedAt,
    })),
  ].sort((a, b) => historyTime(a.timestamp) - historyTime(b.timestamp));
  const historyDealRows: HistoryDeal[] = [
    {
      id: "initial-balance",
      timestamp: account.createdAt,
      event: "balance" as const,
      amount: String(historyDeposit),
    },
    ...history.flatMap((trade) => [
      {
        id: `trade-${trade.id}-in`,
        symbol: trade.symbol,
        direction: trade.direction,
        volume: trade.volume,
        price: trade.entryPrice,
        timestamp: trade.openedAt,
        event: "in" as const,
      },
      {
        id: `trade-${trade.id}-out`,
        symbol: trade.symbol,
        direction: reverseDirection(trade.direction),
        volume: trade.volume,
        price: trade.exitPrice,
        timestamp: trade.closedAt,
        event: "out" as const,
        profit: trade.netPnl,
      },
    ]),
    ...positions.map((position) => ({
      id: `position-${position.id}-in`,
      symbol: position.symbol,
      direction: position.direction,
      volume: position.volume,
      price: position.entryPrice,
      timestamp: position.openedAt,
      event: "in" as const,
    })),
  ].sort((a, b) => historyTime(a.timestamp) - historyTime(b.timestamp));
  if (historyNewestFirst) {
    historyOrderRows.reverse();
    historyDealRows.reverse();
  }
  const historyPositions = historyNewestFirst ? [...history] : [...history].reverse();

  return (
    <main className="relative min-h-screen bg-white pb-[64px] text-[#111111]">
      <header className={`relative flex items-center px-4 sm:px-6 ${tab === "Charts" ? "h-[68px]" : tab === "Trade" ? "h-[60px] justify-between" : "h-[68px] justify-between"}`}>
        <div className={`flex min-w-0 items-center ${tab === "Charts" ? "" : tab === "Trade" ? "gap-3" : "gap-4"}`}>
          <button
            aria-label="Open menu"
            aria-expanded={showSideMenu}
            onClick={() => setShowSideMenu(true)}
            className="shrink-0 text-[#333333]"
          >
            <Menu size={25} strokeWidth={2.25} />
          </button>
          {tab !== "Charts" && <div className={`min-w-0 ${tab === "Trade" ? "leading-[1.15]" : "leading-tight"}`}>
            <p className={`${tab === "Trade" ? "text-[18px] font-bold tracking-[-0.01em] text-[#111]" : "text-[17px]"}`}>{title}</p>
            {tab === "Trade" && !showBalanceMenu && livePositions.length > 0 && (
              <p className="text-[14px] font-medium tabular-nums text-[#6394d9]">
                <LivePnlValue value={floating.toFixed(2)} className="text-[14px] font-medium" /> USD
              </p>
            )}
            {tab === "History" && <p className="text-[15px] text-[#777777]">All symbols</p>}
          </div>}
        </div>
        {tab === "Charts" ? (
          <nav aria-label="Chart tools" className="ml-2 flex min-w-0 flex-1 items-center justify-evenly text-[#222222]">
            <button
              aria-label={crosshairEnabled ? "Hide crosshair" : "Show crosshair"}
              aria-pressed={crosshairEnabled}
              onClick={() => setCrosshairEnabled((enabled) => !enabled)}
              className={`grid h-11 w-10 place-items-center rounded-md ${crosshairEnabled ? "text-[#4388d5]" : "text-[#222222]"}`}
            >
              <CrosshairToolIcon />
            </button>
            <button
              aria-label="Indicators menu"
              aria-expanded={chartMenu === "indicators"}
              onClick={() => setChartMenu((menu) => menu === "indicators" ? null : "indicators")}
              className="grid h-11 w-10 place-items-center rounded-md"
            >
              <IndicatorIcon />
            </button>
            <button
              aria-label="Timeframe menu"
              aria-expanded={chartMenu === "timeframe"}
              onClick={() => setChartMenu((menu) => menu === "timeframe" ? null : "timeframe")}
              className="grid h-11 min-w-10 place-items-center rounded-md px-1 text-[16px] font-bold tracking-tight text-[#222222]"
            >
              {chartTimeframe}
            </button>
            <button
              aria-label="Pending limit order"
              title="Pending limit order"
              onClick={openPendingOrder}
              className="grid h-11 w-10 place-items-center rounded-md"
            >
              <OneClickIcon />
            </button>
            <button
              aria-label="New order"
              title="New order"
              onClick={() => { setShowOrder(true); }}
              className="grid h-11 w-10 place-items-center rounded-md"
            >
              <ChartTradeIcon />
            </button>
          </nav>
        ) : (
          <div className={`flex items-center text-[#454545] ${tab === "Trade" ? "gap-[18px]" : "gap-5"}`}>
            {account.role === "admin" && <a href="/admin/" aria-label="Admin panel" title="Admin panel"><ShieldCheck size={23} /></a>}
            {tab === "History" ? (
            <>
              <button aria-label="Refresh history" onClick={() => void refresh()} className="text-[#454545]">
                <span className="relative grid h-7 w-7 place-items-center">
                  <RefreshCw size={25} />
                  <span className="absolute bg-white px-px text-[11px] font-bold leading-none">$</span>
                </span>
              </button>
              <button aria-label="Sort history" onClick={() => setHistoryNewestFirst((newestFirst) => !newestFirst)} className="text-[#454545]"><ArrowDownUp size={24} /></button>
              <button aria-label="History date filter" className="text-[#454545]"><CalendarDays size={24} /></button>
            </>
          ) : tab === "Quotes" ? (
            <>
              <button aria-label="Add symbol" className="grid h-8 w-8 place-items-center text-[#454545]"><Plus size={25} strokeWidth={2.1} /></button>
              <button aria-label="Edit quotes" className="grid h-8 w-8 place-items-center text-[#454545]"><Pencil size={22} strokeWidth={2.1} /></button>
            </>
          ) : (
            <>
              {tab === "Trade" && (
                <button
                  aria-label="Wallet"
                  aria-expanded={showBalanceMenu}
                  onClick={openBalanceMenu}
                  className="grid h-8 w-8 place-items-center transition-opacity active:opacity-60"
                >
                  <WalletIcon />
                </button>
              )}
              <button aria-label="Sort" className="grid h-8 w-8 place-items-center text-[#454545]"><ArrowDownUp size={23} strokeWidth={2.1} /></button>
              <button
                aria-label="New order"
                onClick={() => { setTab("Trade"); setShowOrder(true); }}
                className="grid h-8 w-8 place-items-center"
              >
                <NewOrderIcon />
              </button>
            </>
          )}
          </div>
        )}
        {tab === "Charts" && chartMenu && (
          <div className="absolute right-3 top-[58px] z-30 min-w-48 rounded-lg border border-[#d6d6d6] bg-white py-1 shadow-lg">
            {chartMenu === "timeframe" && (Object.keys(timeframeSeconds) as ChartTimeframe[]).map((timeframe) => (
              <button
                key={timeframe}
                onClick={() => { setChartTimeframe(timeframe); setChartMenu(null); }}
                className={`flex h-10 w-full items-center justify-between px-4 text-left text-sm ${chartTimeframe === timeframe ? "font-semibold text-[#347fc2]" : "text-[#333]"}`}
              >
                {timeframe}
                {chartTimeframe === timeframe && <span aria-hidden="true">✓</span>}
              </button>
            ))}
            {chartMenu === "indicators" && (
              <>
                <button
                  onClick={() => setShowMovingAverage((visible) => !visible)}
                  className="flex h-11 w-full items-center justify-between gap-5 px-4 text-left text-sm text-[#333]"
                >
                  <span>Moving Average (20)</span>
                  <span aria-hidden="true">{showMovingAverage ? "✓" : ""}</span>
                </button>
                <div className="my-1 border-t border-[#ececec]" />
                {([
                  ["candles", "Candlesticks"],
                  ["bars", "Bars"],
                  ["line", "Line"],
                ] as const).map(([style, label]) => (
                  <button
                    key={style}
                    onClick={() => { setChartStyle(style); setChartMenu(null); }}
                    className={`flex h-10 w-full items-center justify-between px-4 text-left text-sm ${chartStyle === style ? "font-semibold text-[#347fc2]" : "text-[#333]"}`}
                  >
                    {label}
                    {chartStyle === style && <span aria-hidden="true">✓</span>}
                  </button>
                ))}
              </>
            )}
          </div>
        )}
      </header>

      {tab === "Trade" && (
        <div className={`${livePositions.length === 0 ? "min-h-[calc(100dvh_-_124px)] bg-[#e8e8e8]" : "bg-white"} ${showBalanceMenu ? "pointer-events-none select-none" : ""}`}>
          <section className={`px-4 pt-1 sm:px-5 ${livePositions.length > 0 ? "border-b border-[#d8d8d8] bg-white pb-2" : "pb-3"}`}>
            {(livePositions.length > 0
              ? [
                  ["Balance:", money(account.balance)],
                  ["Equity:", money(String(liveEquity))],
                  ["Margin:", money(String(liveUsedMargin))],
                  ["Free margin:", money(String(liveFreeMargin))],
                  ["Margin Level (%):", liveMarginLevel == null ? "—" : money(String(liveMarginLevel))],
                ]
              : [
                  ["Balance:", money(account.balance)],
                  ["Equity:", money(String(liveEquity))],
                  ["Free margin:", money(String(liveFreeMargin))],
                ]
            ).map(([label, value]) => (
              <TradeMetricRow key={label} label={label} value={value} />
            ))}
          </section>

          {livePositions.length > 0 && (
            <section className="bg-white">
              <div className="flex h-12 items-center justify-between bg-[#e6e6e8] px-4 text-[15px] font-semibold text-[#77797d]">
                <span>Positions</span>
                <Ellipsis size={23} />
              </div>
              {livePositions.map((position) => (
                <article
                  key={position.id}
                  role="button"
                  tabIndex={0}
                  aria-label={`Close ${position.symbol} ${position.direction.toLowerCase()} ${position.volume}`}
                  onClick={() => void closePosition(position.id)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      void closePosition(position.id);
                    }
                  }}
                  className="flex min-h-[77px] items-center justify-between border-b border-[#d9d9d9] px-4 py-2 active:bg-[#f5f5f5] animate-[fadeSlide_180ms_ease-out]"
                >
                  <div className="min-w-0">
                    <p className="text-[16px] font-bold leading-6">
                      {position.symbol}, <span className={position.direction === "BUY" ? "text-[#6498e4]" : "text-[#d7747b]"}>{position.direction.toLowerCase()} {position.volume}</span>
                    </p>
                    <p className="text-[15px] font-semibold leading-5 text-[#777777] tabular-nums">
                      {formatMtPrice(position.entryPrice)} <span className="text-[#9a9a9a]">↗</span> {formatMtPrice(position.currentPrice)}
                    </p>
                  </div>
                  <LivePnlValue value={position.floatingPnl} className="ml-3 shrink-0 text-[18px]" />
                </article>
              ))}
            </section>
          )}
        </div>
      )}

      {tab === "Charts" && (
        <section>
          <div data-tick={tickFlash} className="grid h-[63px] grid-cols-[1fr_0.82fr_1fr] border-y border-[#d9d9d9] text-white">
            <button
              aria-label={`Instant Sell at ${Number(chartQuote.bid).toFixed(chartWatch?.digits ?? 2)}`}
              onClick={() => { if (chartSymbol === "XAUUSD") void trade("SELL"); }}
              className="market-tick-btn flex flex-col justify-center gap-0.5 px-2 py-1 text-left text-white"
              style={{ backgroundColor: sellButtonBg }}
            >
              <span className="text-[11px] font-medium leading-none">SELL</span>
              <MarketTickPrice value={chartQuote.bid} digits={chartWatch?.digits ?? 2} />
            </button>
            <div className="flex items-center justify-center gap-3 bg-white text-[#222]">
              <button aria-label="Decrease volume" onClick={() => setVolume((Math.max(0.01, Number(volume) - 0.01)).toFixed(2))} className="text-[22px] leading-none">⌄</button>
              <input aria-label="Trade volume" value={volume} onChange={(event) => setVolume(event.target.value)} className="w-12 bg-transparent text-center text-[17px] outline-none" />
              <button aria-label="Increase volume" onClick={() => setVolume((Number(volume) + 0.01).toFixed(2))} className="text-[22px] leading-none">⌃</button>
            </div>
            <button
              aria-label={`Instant Buy at ${Number(chartQuote.ask).toFixed(chartWatch?.digits ?? 2)}`}
              onClick={() => { if (chartSymbol === "XAUUSD") void trade("BUY"); }}
              className="market-tick-btn flex flex-col items-end justify-center gap-0.5 px-2 py-1 text-right text-white"
              style={{ backgroundColor: buyButtonBg }}
            >
              <span className="text-[11px] font-medium leading-none">BUY</span>
              <MarketTickPrice value={chartQuote.ask} digits={chartWatch?.digits ?? 2} />
            </button>
          </div>
          <div className="relative">
            <div className="pointer-events-none absolute left-2 top-3 z-10 text-[14px] leading-5">
              <p className="flex items-center gap-1">
                <strong className="text-[#1873ca]">{chartSymbol}</strong>
                <span aria-hidden="true" className={`inline-block translate-y-px border-x-[3px] border-t-[5px] border-x-transparent ${chartTone === "up" ? "border-t-[#3b82d6]" : "border-t-[#d85a61]"}`} />
                <span className="ml-1 text-[#333]">{chartTimeframe}</span>
              </p>
              <p className="text-[#222]">{chartSymbol === "XAUUSD" ? "Gold vs US Dollar" : "Major forex · realtime"}</p>
            </div>
            <MarketChart
              key={chartSymbol}
              quote={chartQuote}
              timeframe={chartTimeframe}
              chartStyle={chartStyle}
              crosshairEnabled={crosshairEnabled}
              showMovingAverage={showMovingAverage}
            />
          </div>
        </section>
      )}

      {tab === "Quotes" && (
        <section className="bg-white">
          {(watchQuotes.length > 0 ? watchQuotes : [{
            symbol: "XAUUSD",
            bid: quote.bid,
            ask: quote.ask,
            mid: quote.mid,
            spread: quote.spread,
            spreadPoints: Math.round(Number(quote.spread) / 0.01),
            digits: 2,
            changePercent: "0.00",
            dayHigh: quote.ask,
            dayLow: quote.bid,
            history: [quote.mid],
            timestamp: new Date().toISOString(),
          }]).map((item) => {
            const dayTone: "up" | "down" | "flat" = Number(item.changePercent) > 0 ? "up" : Number(item.changePercent) < 0 ? "down" : "flat";
            const tickTone = quoteTickTones[item.symbol] || dayTone;
            const change = Number(item.changePercent);
            return (
              <button
                key={item.symbol}
                onClick={() => { setChartSymbol(item.symbol); setTab("Charts"); }}
                className="flex w-full items-center gap-3 border-b border-[#ececec] px-3 py-2.5 text-left active:bg-[#f7f7f7]"
              >
                <PairIcon symbol={item.symbol} />
                <div className="min-w-0 flex-1">
                  <p className={`text-[12px] font-semibold leading-none ${dayTone === "up" ? "text-[#3b82d6]" : dayTone === "down" ? "text-[#e05b61]" : "text-[#888]"}`}>
                    {change > 0 ? "+" : ""}{change.toFixed(2)}%
                  </p>
                  <p className="mt-1 text-[17px] font-bold leading-none text-[#111]">{item.symbol}</p>
                  <p className="mt-1 flex items-center gap-1.5 text-[12px] text-[#8a8a8a]">
                    <span>{formatQuoteTime(item.timestamp)}</span>
                    <span aria-hidden="true" className="text-[11px]">⟷</span>
                    <span>{item.spreadPoints}</span>
                  </p>
                </div>
                <QuoteSparkline history={item.history} tone={dayTone} />
                <div className="shrink-0 text-right">
                  <div className="flex items-end justify-end gap-3">
                    <ForexPrice value={item.bid} digits={item.digits} tone={tickTone} />
                    <ForexPrice value={item.ask} digits={item.digits} tone={tickTone} />
                  </div>
                  <div className="mt-1 flex justify-end gap-4 text-[11px] text-[#8f8f8f]">
                    <span>L: {Number(item.dayLow).toFixed(Math.min(item.digits, 5))}</span>
                    <span>H: {Number(item.dayHigh).toFixed(Math.min(item.digits, 5))}</span>
                  </div>
                </div>
              </button>
            );
          })}
        </section>
      )}

      {tab === "History" && (
        <section className="pb-4">
          <div role="tablist" aria-label="History type" className="grid h-[58px] grid-cols-3 border-b border-[#e5e5e5]">
            {(["POSITIONS", "ORDERS", "DEALS"] as const).map((name) => (
              <button
                key={name}
                role="tab"
                aria-selected={historyTab === name}
                onClick={() => setHistoryTab(name)}
                className={`border-b-[3px] pt-1 text-[15px] font-medium ${historyTab === name ? "border-[#3984d8] text-[#111111]" : "border-transparent text-[#777777]"}`}
              >
                {name}
              </button>
            ))}
          </div>

          {historyTab === "ORDERS" ? (
            <>
              <div className="border-b border-[#e3e3e3] px-4 py-3">
                {[
                  ["Filled:", historyOrderRows.length.toLocaleString("en-US")],
                  ["Canceled:", "0"],
                  ["Total:", historyOrderRows.length.toLocaleString("en-US")],
                ].map(([label, value]) => (
                  <div key={label} className="flex h-11 items-center text-[16px] font-semibold">
                    <span className="shrink-0">{label}</span>
                    <span className="mx-3 min-w-2 flex-1 border-b border-dotted border-[#d1d1d1]" />
                    <span className="shrink-0 tabular-nums">{value}</span>
                  </div>
                ))}
              </div>
              {historyOrderRows.map((order) => (
                <article key={order.id} className="flex min-h-[76px] items-center justify-between border-b border-[#dedede] px-4 py-2">
                  <div className="min-w-0">
                    <p className="text-[16px] font-bold">
                      {order.symbol}, <span className={order.direction === "BUY" ? "text-[#347fc2]" : "text-[#b64c49]"}>{order.direction.toLowerCase()}</span>
                    </p>
                    <p className="text-[14px] font-semibold text-[#858585]">{order.volume} / {order.volume} at {Number(order.price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</p>
                  </div>
                  <div className="ml-3 shrink-0 text-right">
                    <p className="text-[14px] text-[#888888]">{historyDate(order.timestamp)}</p>
                    <p className="text-[14px] font-semibold text-[#888888]">FILLED</p>
                  </div>
                </article>
              ))}
              {historyOrderRows.length === 0 && <p className="px-4 py-6 text-sm text-[#888888]">No orders yet.</p>}
            </>
          ) : (
            <>
              <div className="border-b border-[#e3e3e3] px-4 py-3">
                {[
                  ["Profit:", money(String(historyProfit)), "text-[#2674bf]"],
                  ["Deposit", money(String(historyDeposit)), "text-[#111111]"],
                  ["Swap:", "0.00", "text-[#111111]"],
                  ["Commission:", money(String(closedCommission)), "text-[#111111]"],
                  ["Balance:", money(account.balance), "text-[#111111]"],
                ].map(([label, value, color]) => (
                  <div key={label} className="flex h-11 items-center text-[16px] font-semibold">
                    <span className="shrink-0">{label}</span>
                    <span className="mx-3 min-w-2 flex-1 border-b border-dotted border-[#d1d1d1]" />
                    <span className={`shrink-0 tabular-nums ${color}`}>{value}</span>
                  </div>
                ))}
              </div>

              {historyTab === "POSITIONS" ? (
                <>
                  <article className="flex min-h-[60px] items-center justify-between border-b border-[#dedede] px-4 py-2">
                    <div className="min-w-0">
                      <p className="text-[16px] font-bold">Balance</p>
                    </div>
                    <div className="ml-3 shrink-0 text-right">
                      <p className="text-[14px] text-[#888888]">{historyDate(account.createdAt)}</p>
                      <p className="text-[15px] font-semibold text-[#347fc2]">{money(String(historyDeposit))}</p>
                    </div>
                  </article>
                  {historyPositions.map((trade) => (
                    <article key={trade.id} className="flex min-h-[76px] items-center justify-between border-b border-[#dedede] px-4 py-2">
                      <div className="min-w-0">
                        <p className="text-[16px] font-bold">
                          {trade.symbol}, <span className={trade.direction === "BUY" ? "text-[#347fc2]" : "text-[#b64c49]"}>{trade.direction.toLowerCase()} {trade.volume}</span>
                        </p>
                        <p className="text-[14px] font-semibold text-[#858585]">{Number(trade.entryPrice).toLocaleString("en-US", { minimumFractionDigits: 2 })} ↗ {Number(trade.exitPrice).toLocaleString("en-US", { minimumFractionDigits: 2 })}</p>
                      </div>
                      <div className="ml-3 shrink-0 text-right">
                        <p className="text-[14px] text-[#888888]">{historyDate(trade.closedAt)}</p>
                        <p className={`text-[15px] font-semibold ${Number(trade.netPnl) >= 0 ? "text-[#347fc2]" : "text-[#a84340]"}`}>{money(trade.netPnl)}</p>
                      </div>
                    </article>
                  ))}
                  {history.length === 0 && <p className="px-4 py-5 text-sm text-[#888888]">No closed positions yet.</p>}
                </>
              ) : (
                <>
                  {historyDealRows.map((deal) => deal.event === "balance" ? (
                    <article key={deal.id} className="flex min-h-[60px] items-center justify-between border-b border-[#dedede] px-4 py-2">
                      <div className="min-w-0">
                        <p className="text-[16px] font-bold">Balance</p>
                      </div>
                      <div className="ml-3 shrink-0 text-right">
                        <p className="text-[14px] text-[#888888]">{historyDate(deal.timestamp)}</p>
                        <p className="text-[15px] font-semibold text-[#347fc2]">{money(deal.amount)}</p>
                      </div>
                    </article>
                  ) : (
                    <article key={deal.id} className="flex min-h-[76px] items-center justify-between border-b border-[#dedede] px-4 py-2">
                      <div className="min-w-0">
                        <p className="text-[16px] font-bold">
                          {deal.symbol}, <span className={deal.direction === "BUY" ? "text-[#347fc2]" : "text-[#b64c49]"}>{deal.direction?.toLowerCase()}, {deal.event}</span>
                        </p>
                        <p className="text-[14px] font-semibold text-[#858585]">{Number(deal.volume).toLocaleString("en-US", { minimumFractionDigits: 2 })} at {Number(deal.price).toLocaleString("en-US", { minimumFractionDigits: 2 })}</p>
                      </div>
                      <div className="ml-3 shrink-0 text-right">
                        <p className="text-[14px] text-[#888888]">{historyDate(deal.timestamp)}</p>
                        {deal.profit !== undefined && <p className={`text-[15px] font-semibold ${Number(deal.profit) >= 0 ? "text-[#347fc2]" : "text-[#a84340]"}`}>{money(deal.profit)}</p>}
                      </div>
                    </article>
                  ))}
                  {historyDealRows.length === 1 && <p className="px-4 py-5 text-sm text-[#888888]">No deals yet.</p>}
                </>
              )}
            </>
          )}
        </section>
      )}

      {tab === "Messages" && (
        <section className="px-4 py-6 text-sm text-[#999]">No messages.</section>
      )}

      {error && <div role="alert" className="mx-4 mt-4 rounded border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</div>}

      {showPendingOrder && (
        <div className="fixed inset-0 z-30 flex items-end justify-center bg-black/50 sm:items-center" onClick={() => setShowPendingOrder(false)}>
          <section className="max-h-[88vh] w-full max-w-md overflow-y-auto rounded-t-2xl border border-[#ddd] bg-white p-5 text-[#111] sm:rounded-xl" onClick={(event) => event.stopPropagation()}>
            <div className="mb-5 flex items-center justify-between">
              <div>
                <h2 className="font-semibold">Pending limit order</h2>
                <p className="mt-1 text-xs text-[#888]">XAUUSD · paper trading</p>
              </div>
              <button onClick={() => setShowPendingOrder(false)} className="text-sm text-[#777]">Done</button>
            </div>

            <div className="mb-4 grid grid-cols-2 gap-2">
              {(["BUY", "SELL"] as const).map((direction) => (
                <button
                  key={direction}
                  aria-pressed={pendingDirection === direction}
                  onClick={() => selectPendingDirection(direction)}
                  className={`h-11 rounded font-semibold ${pendingDirection === direction ? direction === "BUY" ? "bg-[#3482e6] text-white" : "bg-[#e05b61] text-white" : "border border-[#ddd] text-[#555]"}`}
                >
                  {direction} LIMIT
                </button>
              ))}
            </div>

            <label htmlFor="pending-volume" className="mb-2 block text-sm text-[#666]">Volume (lots)</label>
            <input
              id="pending-volume"
              type="number"
              min="0.01"
              max="100"
              step="0.01"
              value={volume}
              onChange={(event) => setVolume(event.target.value)}
              className="mb-4 h-11 w-full rounded border border-[#ccc] bg-white px-3 text-[#111]"
            />
            <label htmlFor="pending-price" className="mb-2 block text-sm text-[#666]">Limit price</label>
            <input
              id="pending-price"
              type="number"
              min="0.01"
              step="0.01"
              value={pendingLimitPrice}
              onChange={(event) => setPendingLimitPrice(event.target.value)}
              className="mb-2 h-11 w-full rounded border border-[#ccc] bg-white px-3 text-[#111]"
            />
            <p className="mb-4 text-xs text-[#777]">
              {pendingDirection === "BUY"
                ? `Triggers when Ask reaches ${Number(pendingLimitPrice).toFixed(2)} or lower.`
                : `Triggers when Bid reaches ${Number(pendingLimitPrice).toFixed(2)} or higher.`}
            </p>
            {pendingOrderError && <p role="alert" className="mb-3 rounded bg-red-50 p-2 text-sm text-red-700">{pendingOrderError}</p>}
            <button
              onClick={() => void submitPendingOrder()}
              className={`mb-5 h-12 w-full rounded font-semibold text-white ${pendingPriceIsValid ? pendingDirection === "BUY" ? "bg-[#3482e6]" : "bg-[#e05b61]" : "bg-[#999]"}`}
            >
              Place {pendingDirection === "BUY" ? "Buy" : "Sell"} Limit
            </button>

            <div className="border-t border-[#e5e5e5] pt-3">
              <h3 className="mb-2 text-sm font-semibold">Open pending orders</h3>
              {pendingOrders.length === 0 ? (
                <p className="py-2 text-sm text-[#888]">No pending orders.</p>
              ) : pendingOrders.map((order) => (
                <article key={order.id} className="flex items-center justify-between border-b border-[#eee] py-3">
                  <div>
                    <p className={`text-sm font-semibold ${order.direction === "BUY" ? "text-[#347fc2]" : "text-[#b64c49]"}`}>
                      {order.direction} LIMIT {order.volume} XAUUSD
                    </p>
                    <p className="text-xs text-[#888]">@ {Number(order.limitPrice).toFixed(2)}</p>
                  </div>
                  <button onClick={() => void cancelPendingOrder(order.id)} className="px-2 py-1 text-sm text-[#777]">Cancel</button>
                </article>
              ))}
            </div>
          </section>
        </div>
      )}

      {showBalanceMenu && (
        <div
          className="fixed inset-0 z-30 flex items-end justify-center bg-[#00000073] transition-opacity duration-300"
          onClick={closeBalanceMenu}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-label="Balance"
            className="w-full max-w-md rounded-t-[16px] bg-white text-[#111] shadow-[0_-4px_24px_rgba(0,0,0,0.14)]"
            style={{ animation: "slideUp 220ms ease-out" }}
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex flex-col items-center pt-[10px]">
              <span aria-hidden="true" className="h-[4px] w-[36px] rounded-full bg-[#d5d5d5]" />
            </div>
            <div className="flex h-[52px] items-center justify-between border-b border-[#e6e6e6] px-5">
              <h2 className="text-[19px] font-bold tracking-tight text-[#111]">
                {balanceAction === "menu" ? "Balance" : balanceAction === "deposit" ? "Deposit" : "Withdrawal"}
              </h2>
              <button
                aria-label="Close balance menu"
                onClick={closeBalanceMenu}
                className="grid h-9 w-9 place-items-center text-[#555] transition-colors active:bg-[#f2f2f2]"
              >
                <X size={22} strokeWidth={2} />
              </button>
            </div>

            {balanceAction === "menu" ? (
              <ul className="pb-[max(10px,env(safe-area-inset-bottom))]">
                <li>
                  <button
                    onClick={() => { setBalanceAction("deposit"); setBalanceError(""); setBalanceAmount("100.00"); }}
                    className="flex h-[56px] w-full items-center gap-[14px] px-5 text-left text-[17px] font-normal text-[#111] transition-colors active:bg-[#f5f5f5]"
                  >
                    <span className="grid h-6 w-6 place-items-center text-[#333]"><DepositIcon /></span>
                    Deposit
                  </button>
                </li>
                <li>
                  <button
                    onClick={() => { setBalanceAction("withdrawal"); setBalanceError(""); setBalanceAmount("100.00"); }}
                    className="flex h-[56px] w-full items-center gap-[14px] px-5 text-left text-[17px] font-normal text-[#111] transition-colors active:bg-[#f5f5f5]"
                  >
                    <span className="grid h-6 w-6 place-items-center text-[#333]"><WithdrawalIcon /></span>
                    Withdrawal
                  </button>
                </li>
              </ul>
            ) : (
              <div className="px-5 pb-[max(20px,env(safe-area-inset-bottom))] pt-4">
                <p className="mb-3 text-sm text-[#777]">
                  {balanceAction === "deposit" ? "Add funds to this demo balance." : "Request a withdrawal from free margin."}
                </p>
                <label htmlFor="balance-amount" className="mb-2 block text-sm text-[#666]">Amount</label>
                <input
                  id="balance-amount"
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={balanceAmount}
                  onChange={(event) => setBalanceAmount(event.target.value)}
                  className="mb-3 h-12 w-full rounded-xl border border-[#d7d7d7] bg-white px-3 text-[17px] tabular-nums outline-none transition focus:border-[#397fc8]"
                />
                {balanceError && <p role="alert" className="mb-3 text-sm text-[#c04545]">{balanceError}</p>}
                <div className="grid grid-cols-2 gap-3">
                  <button
                    onClick={() => { setBalanceAction("menu"); setBalanceError(""); }}
                    className="h-12 rounded-xl border border-[#ddd] text-[15px] font-semibold text-[#444] transition active:bg-[#f5f5f5]"
                  >
                    Back
                  </button>
                  <button
                    disabled={balanceBusy}
                    onClick={() => void submitBalanceTransfer()}
                    className="h-12 rounded-xl bg-[#397fc8] text-[15px] font-semibold text-white transition active:opacity-90 disabled:opacity-60"
                  >
                    {balanceBusy ? "Working…" : balanceAction === "deposit" ? "Deposit" : "Withdraw"}
                  </button>
                </div>
              </div>
            )}
          </section>
        </div>
      )}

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

      <nav className="fixed bottom-0 left-0 right-0 z-10 grid h-[64px] grid-cols-5 border-t border-[#dedede] bg-white pb-[env(safe-area-inset-bottom)] pt-1.5">
        {tabs.map(({ name }) => {
          const active = tab === name;
          const icon = name === "Quotes"
            ? <QuotesTabIcon />
            : name === "Charts"
              ? <ChartsTabIcon />
              : name === "Trade"
                ? <TradeTabIcon />
                : name === "History"
                  ? <HistoryTabIcon />
                  : <MessagesTabIcon />;
          return (
            <button
              key={name}
              onClick={() => {
                setTab(name);
                if (name === "History") void refresh({ includeHistory: true });
              }}
              className={`flex flex-col items-center justify-start gap-[3px] ${active ? "text-[#1976d2]" : "text-[#4a4442]"}`}
            >
              <span className={`relative grid h-6 w-6 place-items-center ${name === "Trade" && active ? "rounded-full bg-[#e8f1fb]" : ""}`}>
                {icon}
              </span>
              {name === "Trade" && livePositions.length > 0 ? (
                <span className={`rounded-full px-2 py-[2px] text-[11px] font-semibold tabular-nums leading-none ${
                  floating > 0
                    ? "bg-[#e8f1fb] text-[#1976d2]"
                    : floating < 0
                      ? "bg-[#f8e9ea] text-[#d7747b]"
                      : "bg-[#ececee] text-[#3a3a3a]"
                }`}>
                  {compactProfit(floating)}
                </span>
              ) : (
                <span className={`text-[11px] font-semibold leading-none ${active ? "text-[#1976d2]" : "text-[#4a4442]"}`}>{name}</span>
              )}
            </button>
          );
        })}
      </nav>

      {showSideMenu && (
        <div className="fixed inset-0 z-40 flex">
          <aside className="flex h-full w-[86%] max-w-[360px] flex-col bg-white shadow-2xl">
            <div className="border-b border-[#ececec] px-4 pb-3 pt-[calc(12px+env(safe-area-inset-top))]">
              <div className="flex items-start gap-3">
                <ExnessLogo size={46} />
                <div className="min-w-0 flex-1 pt-0.5">
                  <p className="truncate text-[18px] font-bold leading-tight text-[#111]">{BROKER.name}</p>
                  <p className="mt-0.5 truncate text-[13px] leading-tight text-[#8a8a8a]">
                    {BROKER.login} - {BROKER.serverShort}
                  </p>
                  <p className="mt-1 text-[15px] font-semibold tabular-nums text-[#111]">
                    {money(String(liveEquity))} USD
                  </p>
                  <button
                    onClick={() => {
                      setShowSideMenu(false);
                      setShowAccounts(true);
                    }}
                    className="mt-1 text-[14px] font-medium text-[#2f7fd6]"
                  >
                    Manage accounts
                  </button>
                </div>
              </div>
            </div>

            <nav className="flex-1 overflow-y-auto px-1 py-1">
              {([
                { key: "Trade", label: "Trade", icon: <SideMenuTradeIcon />, action: () => setTab("Trade") },
                { key: "News", label: "News", icon: <Newspaper size={22} strokeWidth={1.85} />, action: () => setTab("Messages") },
                { key: "Mailbox", label: "Mailbox", icon: <Mail size={22} strokeWidth={1.85} />, badge: "8", action: () => setTab("Messages") },
                { key: "Journal", label: "Journal", icon: <BookOpen size={22} strokeWidth={1.85} />, action: () => setTab("History") },
                { key: "Settings", label: "Settings", icon: <Settings size={22} strokeWidth={1.85} />, action: () => openBalanceMenu() },
                { key: "Calendar", label: "Economic calendar", icon: <CalendarDays size={22} strokeWidth={1.85} />, ads: true, action: () => setTab("Quotes") },
                { key: "Community", label: "Traders Community", icon: <Users size={22} strokeWidth={1.85} />, action: () => setTab("Messages") },
                { key: "MQL5", label: "MQL5 Algo Trading", icon: <Send size={22} strokeWidth={1.85} />, action: () => setTab("Charts") },
                { key: "Guide", label: "User guide", icon: <CircleHelp size={22} strokeWidth={1.85} />, action: () => setTab("Messages") },
                { key: "About", label: "About", icon: <Info size={22} strokeWidth={1.85} />, action: () => setShowAccounts(true) },
              ] as const).map((item) => (
                <button
                  key={item.key}
                  onClick={() => {
                    setShowSideMenu(false);
                    item.action();
                  }}
                  className="flex h-[52px] w-full items-center gap-4 px-4 text-left text-[17px] font-semibold text-[#222] active:bg-[#f3f3f3]"
                >
                  <span className="grid h-7 w-7 place-items-center text-[#222]">{item.icon}</span>
                  <span className="flex min-w-0 flex-1 items-center gap-2">
                    <span className="truncate">{item.label}</span>
                    {"ads" in item && item.ads ? (
                      <span className="rounded-full bg-[#3b82d6] px-2 py-[1px] text-[11px] font-bold leading-none text-white">Ads</span>
                    ) : null}
                  </span>
                  {"badge" in item && item.badge ? (
                    <span className="grid h-[22px] min-w-[22px] place-items-center rounded-full bg-[#e53945] px-1.5 text-[12px] font-bold text-white">
                      {item.badge}
                    </span>
                  ) : null}
                </button>
              ))}
            </nav>
          </aside>
          <button
            aria-label="Close menu"
            className="h-full flex-1 bg-[#00000066]"
            onClick={() => setShowSideMenu(false)}
          />
        </div>
      )}

      {showAccounts && (
        <div className="fixed inset-0 z-50 flex flex-col bg-[#ececee]">
          <header className="flex h-[60px] items-center justify-between bg-white px-4 pt-[env(safe-area-inset-top)] shadow-sm">
            <div className="flex items-center gap-3">
              <button
                aria-label="Open menu"
                onClick={() => {
                  setShowAccounts(false);
                  setShowSideMenu(true);
                }}
                className="text-[#333]"
              >
                <Menu size={25} strokeWidth={2.25} />
              </button>
              <h1 className="text-[20px] font-bold text-[#111]">Accounts</h1>
            </div>
            <div className="flex items-center gap-4 text-[#454545]">
              <button aria-label="Certificates" className="grid h-8 w-8 place-items-center"><Award size={22} strokeWidth={1.9} /></button>
              <button aria-label="Add account" className="grid h-8 w-8 place-items-center"><Plus size={24} strokeWidth={2.1} /></button>
              <button aria-label="More account options" className="grid h-8 w-8 place-items-center"><EllipsisVertical size={22} strokeWidth={2} /></button>
            </div>
          </header>

          <div className="flex-1 overflow-y-auto px-3 pb-6 pt-3">
            <article className="relative rounded-2xl bg-white px-4 pb-4 pt-3 shadow-sm">
              <span className="absolute right-3 top-3 rounded bg-[#ececec] px-2 py-[2px] text-[12px] font-semibold text-[#6f6f6f]">
                Read Only
              </span>
              <div className="flex items-start gap-3 pr-16">
                <ExnessLogo size={48} />
                <div className="min-w-0">
                  <p className="text-[20px] font-bold leading-tight text-[#111]">{BROKER.name}</p>
                  <p className="mt-0.5 text-[15px] font-medium text-[#2f7fd6]">{BROKER.company}</p>
                </div>
              </div>

              <div className="mt-4 flex items-center gap-2 text-[16px] font-semibold text-[#222]">
                <span>{BROKER.login}</span>
                <span className="text-[#bbb]">|</span>
                <span>{BROKER.server}</span>
                <Info size={15} strokeWidth={2.2} className="text-[#8a8a8a]" />
              </div>
              <p className="mt-1 text-[14px] text-[#8a8a8a]">{BROKER.accessPoint}</p>

              <p className="mt-5 text-[28px] font-bold tabular-nums leading-none text-[#111]">
                {money(String(liveEquity))} USD
              </p>
              <p className="mt-2 text-[13px] text-[#8a8a8a]">
                Balance {money(account.balance)} · Equity updates live
              </p>

              <div className="mt-5 flex items-center justify-between text-[#555]">
                <button aria-label="Account QR code" className="grid h-9 w-9 place-items-center"><QrCode size={22} strokeWidth={1.9} /></button>
                <button aria-label="Account notifications" className="grid h-9 w-9 place-items-center"><Bell size={22} strokeWidth={1.9} /></button>
              </div>
            </article>

            <button
              onClick={() => setShowAccounts(false)}
              className="mt-4 h-12 w-full rounded-xl bg-white text-[16px] font-semibold text-[#2f7fd6] shadow-sm"
            >
              Back to Trade
            </button>
          </div>
        </div>
      )}
    </main>
  );
}
