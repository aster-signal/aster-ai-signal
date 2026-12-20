"""AI Signal Bot - Gold / Forex / Crypto  (H1 + H4 confluence, ATR SL/TP, Telegram)

Usage:
  python bot.py            scan all symbols, send NEW signals to Telegram
  python bot.py backtest   backtest all symbols, send summary to Telegram
  python bot.py test       send a test message
  python bot.py chatid     print your Telegram chat id

Env vars:
  TELEGRAM_TOKEN      (required) from @BotFather
  TELEGRAM_CHAT_ID    (required) run `python bot.py chatid` once to get it
  ANTHROPIC_API_KEY   (optional) enables Claude's second opinion on each signal
"""
import json
import os
import sys

import numpy as np
import pandas as pd
import requests

# ----------------------------- SETTINGS -----------------------------
SYMBOLS = {
    "XAUUSD (Gold)": "GC=F",
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDJPY": "JPY=X",
    "BTCUSD": "BTC-USD",
    "ETHUSD": "ETH-USD",
}
MIN_SCORE = 4       # out of 6 -> higher = fewer but stronger signals
SL_ATR = 1.5        # stop loss = 1.5 x ATR
RR = 2.0            # take profit = 2 x risk
MAX_HOLD = 48       # backtest: close trade after 48 H1 bars
SPREAD_R = 0.05     # backtest: cost per trade in R (spread/slippage)
RISK_PCT = 1.0      # suggested risk per trade (%)

TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
ANTHROPIC_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()


# ----------------------------- TELEGRAM -----------------------------
def send(text):
    print(text)
    if not TOKEN or not CHAT_ID:
        print("[!] TELEGRAM_TOKEN / TELEGRAM_CHAT_ID not set - printed only")
        return
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": text},
            timeout=20,
        )
        if not r.ok:
            print("Telegram error:", r.text)
    except Exception as e:
        print("Telegram error:", e)


def show_chat_id():
    if not TOKEN:
        print("Set TELEGRAM_TOKEN first")
        return
    r = requests.get(f"https://api.telegram.org/bot{TOKEN}/getUpdates", timeout=20).json()
    ids = {u["message"]["chat"]["id"] for u in r.get("result", []) if "message" in u}
    print("Chat ids:", ids or "none - send any message to your bot first, then retry")


# ----------------------------- DATA -----------------------------
def fetch(ticker, period="180d"):
    import yfinance as yf

    df = yf.download(ticker, period=period, interval="1h", auto_adjust=True, progress=False)
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    df.index = pd.to_datetime(df.index, utc=True)
    # drop the still-forming candle: only closed candles are used
    now = pd.Timestamp.now(tz="UTC")
    df = df[df.index + pd.Timedelta(hours=1) <= now]
    return df


# ----------------------------- INDICATORS -----------------------------
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(c, n=14):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def atr(df, n=14):
    pc = df.Close.shift(1)
    tr = pd.concat([df.High - df.Low, (df.High - pc).abs(), (df.Low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def features(df):
    d = df.copy()
    c = d.Close
    d["ema50"] = ema(c, 50)
    d["ema200"] = ema(c, 200)
    d["rsi"] = rsi(c)
    macd = ema(c, 12) - ema(c, 26)
    d["mh"] = macd - ema(macd, 9)
    d["atr"] = atr(d)
    d["hh"] = d.High.rolling(20).max().shift(1)
    d["ll"] = d.Low.rolling(20).min().shift(1)
    # H4 trend from CLOSED H4 candles only (shift(1) avoids look-ahead)
    h4 = c.resample("4h").last().dropna()
    h4trend = np.sign(h4 - ema(h4, 50)).shift(1)
    d["h4"] = h4trend.reindex(d.index, method="ffill")
    return d


# ----------------------------- SCORING (confluence) -----------------------------
def scores(d):
    up = ((d.Close > d.ema200) & (d.ema50 > d.ema200)).astype(int)
    dn = ((d.Close < d.ema200) & (d.ema50 < d.ema200)).astype(int)
    L = (
        2 * up
        + (d.h4 > 0).astype(int)
        + ((d.mh > 0) & (d.mh > d.mh.shift(1))).astype(int)
        + d.rsi.between(50, 70).astype(int)
        + (d.Close > d.hh).astype(int)
    )
    S = (
        2 * dn
        + (d.h4 < 0).astype(int)
        + ((d.mh < 0) & (d.mh < d.mh.shift(1))).astype(int)
        + d.rsi.between(30, 50).astype(int)
        + (d.Close < d.ll).astype(int)
    )
    return L, S


def flags(d):
    """Signal only on the bar where the score FIRST reaches the threshold (no repeats)."""
    L, S = scores(d)
    long_sig = (L >= MIN_SCORE) & (L.shift(1) < MIN_SCORE) & (L > S)
    short_sig = (S >= MIN_SCORE) & (S.shift(1) < MIN_SCORE) & (S > L)
    return L, S, long_sig, short_sig


def levels(side, entry, a):
    risk = SL_ATR * a
    if side == "BUY":
        return entry - risk, entry + risk * RR
    return entry + risk, entry - risk * RR


# ----------------------------- OPTIONAL CLAUDE REVIEW -----------------------------
def ai_review(name, side, row, score):
    if not ANTHROPIC_KEY:
        return ""
    prompt = (
        f"You are a cautious trading analyst. A rules-based bot produced a {side} signal on {name} "
        f"(H1, score {score}/6). Close={row.Close:.4f}, EMA50={row.ema50:.4f}, EMA200={row.ema200:.4f}, "
        f"RSI={row.rsi:.1f}, MACD hist={row.mh:.5f}, ATR={row.atr:.5f}. "
        "In Khmer, in max 2 short sentences, give a sanity check and name one risk to watch "
        "(e.g. major news like CPI/NFP/FOMC). Do not promise profit."
    )
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": ANTHROPIC_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": "claude-sonnet-5-5",
                "max_tokens": 250,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=40,
        )
        return r.json()["content"][0]["text"].strip()
    except Exception as e:
        print("AI review skipped:", e)
        return ""


# ----------------------------- STATE (feeds the website) -----------------------------
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "signals.json")


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            st = json.load(f)
        st.setdefault("signals", [])
        st.setdefault("prices", {})
        return st
    except Exception:
        return {"updated": None, "prices": {}, "signals": []}


def save_state(st):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def resolve(sig, df):
    """Check what happened after a signal: TP, SL (SL first = conservative) or EXPIRED."""
    t0 = pd.Timestamp(sig["time"])
    bars = df[df.index >= t0]
    side = 1 if sig["side"] == "BUY" else -1
    for ts, row in bars.iloc[:MAX_HOLD].iterrows():
        hit_sl = row.Low <= sig["sl"] if side == 1 else row.High >= sig["sl"]
        hit_tp = row.High >= sig["tp"] if side == 1 else row.Low <= sig["tp"]
        if hit_sl:
            sig.update(status="SL", r=-1.0, closed=ts.isoformat())
            return
        if hit_tp:
            sig.update(status="TP", r=RR, closed=ts.isoformat())
            return
    if len(bars) >= MAX_HOLD:
        risk = abs(sig["entry"] - sig["sl"])
        last = bars.iloc[MAX_HOLD - 1]
        r = side * (float(last.Close) - sig["entry"]) / risk
        sig.update(status="EXPIRED", r=round(r, 2), closed=bars.index[MAX_HOLD - 1].isoformat())


# ----------------------------- LIVE SCAN -----------------------------
def scan():
    st = load_state()
    known = {s["id"] for s in st["signals"]}
    data = {}
    for name, tk in SYMBOLS.items():
        try:
            df = fetch(tk)
        except Exception as e:
            print(name, "fetch error:", e)
            continue
        if df is None or len(df) < 250:
            print(name, "- not enough data")
            continue
        data[name] = df
        st["prices"][name] = {"price": round(float(df.Close.iloc[-1]), 5), "time": df.index[-1].isoformat()}

    # 1) update outcomes of open signals
    for s in st["signals"]:
        if s["status"] == "OPEN" and s["symbol"] in data:
            resolve(s, data[s["symbol"]])

    # 2) look for new signals
    found = 0
    for name, df in data.items():
        if pd.Timestamp.now(tz="UTC") - df.index[-1] > pd.Timedelta(hours=3):
            print(name, "- market closed / stale data")
            continue
        d = features(df)
        L, S, ls, ss = flags(d)
        if not (ls.iloc[-1] or ss.iloc[-1]):
            print(name, f"- no new signal (L={L.iloc[-1]}, S={S.iloc[-1]})")
            continue
        side = "BUY" if ls.iloc[-1] else "SELL"
        score = int(L.iloc[-1] if side == "BUY" else S.iloc[-1])
        row = d.iloc[-1]
        sig_time = (d.index[-1] + pd.Timedelta(hours=1)).isoformat()
        sid = f"{name}|{sig_time}"
        if sid in known:
            continue
        entry = float(row.Close)
        sl, tp = levels(side, entry, float(row.atr))
        dec = 5 if entry < 20 else 2
        review = ai_review(name, side, row, score)
        st["signals"].append({
            "id": sid, "symbol": name, "side": side, "time": sig_time,
            "entry": round(entry, dec), "sl": round(sl, dec), "tp": round(tp, dec),
            "score": score, "rsi": round(float(row.rsi), 1), "status": "OPEN", "r": None,
            "note": review,
        })
        icon = "🟢" if side == "BUY" else "🔴"
        msg = (
            f"{icon} {side} {name}  (H1)\n"
            f"Entry: {entry:.{dec}f}\n"
            f"SL: {sl:.{dec}f}\n"
            f"TP: {tp:.{dec}f}   (RR 1:{RR:g})\n"
            f"Score: {score}/6 | RSI {row.rsi:.0f}\n"
            f"Risk: {RISK_PCT:g}% ក្នុងមួយ Trade"
        )
        if review:
            msg += f"\n\n🤖 Claude: {review}"
        msg += "\n\n⚠️ មិនមែនជាដំបូន្មានវិនិយោគ។ សូមប្រើ Demo មុន។"
        send(msg)
        found += 1

    st["updated"] = pd.Timestamp.now(tz="UTC").isoformat()
    st["signals"] = st["signals"][-400:]
    save_state(st)
    print(f"Done. {found} new signal(s).")


# ----------------------------- BACKTEST -----------------------------
def backtest_df(d):
    L, S, ls, ss = flags(d)
    o, h, l, c = d.Open.values, d.High.values, d.Low.values, d.Close.values
    a = d.atr.values
    n = len(d)
    longs, shorts = ls.values, ss.values
    trades, nxt = [], 0
    for i in np.where(longs | shorts)[0]:
        if i < nxt or i + 1 >= n or np.isnan(a[i]):
            continue
        side = 1 if longs[i] else -1
        entry = o[i + 1]
        sl = entry - side * SL_ATR * a[i]
        tp = entry + side * SL_ATR * RR * a[i]
        end = min(i + MAX_HOLD, n - 1)
        r, j = None, i + 1
        for j in range(i + 1, end + 1):
            hit_sl = l[j] <= sl if side == 1 else h[j] >= sl
            hit_tp = h[j] >= tp if side == 1 else l[j] <= tp
            if hit_sl:          # SL checked first = conservative
                r = -1.0
                break
            if hit_tp:
                r = RR
                break
        if r is None:
            r = side * (c[end] - entry) / (SL_ATR * a[i])
        trades.append(r - SPREAD_R)
        nxt = j + 1
    return trades


def stats(trades):
    if not trades:
        return "no trades"
    t = np.array(trades)
    eq = np.cumsum(t)
    dd = float((np.maximum.accumulate(eq) - eq).max())
    gp, gl = t[t > 0].sum(), -t[t < 0].sum()
    pf = gp / gl if gl > 0 else float("inf")
    return (
        f"trades {len(t)} | win {np.mean(t > 0) * 100:.0f}% | "
        f"total {t.sum():+.1f}R | avg {t.mean():+.2f}R | PF {pf:.2f} | maxDD {dd:.1f}R"
    )


def backtest():
    lines = ["📊 BACKTEST (H1, ~2 years, spread included)"]
    allt = []
    for name, tk in SYMBOLS.items():
        try:
            df = fetch(tk, period="730d")
        except Exception as e:
            lines.append(f"{name}: error {e}")
            continue
        if df is None or len(df) < 500:
            lines.append(f"{name}: not enough data")
            continue
        t = backtest_df(features(df))
        allt += t
        lines.append(f"{name}: {stats(t)}")
    lines.append(f"ALL: {stats(allt)}")
    lines.append("\nPast results ≠ future results. Paper-trade 1-3 months first.")
    send("\n".join(lines))


# ----------------------------- MAIN -----------------------------
if __name__ == "__main__":
    mode = (sys.argv[1] if len(sys.argv) > 1 else "scan").strip().lower() or "scan"
    if mode == "backtest":
        backtest()
    elif mode == "test":
        send("✅ Signal Bot connected!")
    elif mode == "chatid":
        show_chat_id()
    else:
        scan()
