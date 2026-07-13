/**
 * TradingView deep links.
 *
 * NSE option contracts ARE charted on TradingView, using the ticker form:
 *     NSE:{SYMBOL}{YYMMDD}{C|P}{STRIKE}
 * e.g. NSE:INFY260728C1055  ->  "INFY 28 Jul 2026 Call 1055"
 * Note it is C/P, not CE/PE.
 *
 * Everything needed is already in the broker's trading_symbol:
 *     "INFY 840 CE 25 AUG 26"  ->  NSE:INFY260825C840
 * so no backend field is required.
 *
 * If trading_symbol is missing or unparseable we fall back to the underlying's
 * chart, so the button is never dead.
 */

const MONTHS: Record<string, string> = {
  JAN: "01", FEB: "02", MAR: "03", APR: "04", MAY: "05", JUN: "06",
  JUL: "07", AUG: "08", SEP: "09", OCT: "10", NOV: "11", DEC: "12",
};

// "INFY 840 CE 25 AUG 26" -> [, INFY, 840, CE, 25, AUG, 26]
const CONTRACT_RE = /^(\S+)\s+([\d.]+)\s+(CE|PE)\s+(\d{1,2})\s+([A-Za-z]{3})\s+(\d{2})$/;

function chartUrl(ticker: string): string {
  return `https://www.tradingview.com/chart/?symbol=${encodeURIComponent(ticker)}`;
}

/**
 * NSE -> TradingView symbol. Verified against live TV pages:
 *   BAJAJ-AUTO -> BAJAJ_AUTO   (hyphen becomes underscore)
 *   M&M        -> M&M          (ampersand is KEPT; only TV's url slug shows M_M)
 * The "&" is safe because we pass the ticker through encodeURIComponent.
 */
function tvSymbol(symbol: string): string {
  return symbol.trim().toUpperCase().replace(/-/g, "_");
}

function underlyingTicker(symbol: string): string {
  return `NSE:${tvSymbol(symbol)}`;
}

/**
 * Build a TradingView chart URL for a position's option contract.
 * Falls back to the underlying stock chart when the contract can't be resolved.
 */
export function tradingViewUrl(instrument: Record<string, unknown> | undefined): string | null {
  const inst = instrument ?? {};
  const tradingSymbol = String(inst.trading_symbol ?? "").trim();

  const m = CONTRACT_RE.exec(tradingSymbol);
  if (m) {
    const [, sym, strike, kind, dd, mon, yy] = m;
    const mm = MONTHS[mon.toUpperCase()];
    if (mm) {
      // 840.0 -> "840"; half-strikes (282.5) are preserved as-is.
      const strikeStr = String(Number(strike));
      const cp = kind.toUpperCase() === "CE" ? "C" : "P";
      const ticker = `NSE:${tvSymbol(sym)}${yy}${mm}${dd.padStart(2, "0")}${cp}${strikeStr}`;
      return chartUrl(ticker);
    }
  }

  const symbol = String(inst.symbol ?? "").trim();
  if (!symbol) return null;
  return chartUrl(underlyingTicker(symbol));
}

/** True when we resolved the exact option contract (not just the underlying). */
export function isContractLink(instrument: Record<string, unknown> | undefined): boolean {
  return CONTRACT_RE.test(String(instrument?.trading_symbol ?? "").trim());
}
