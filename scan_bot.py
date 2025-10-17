
# -*- coding: utf-8 -*-
"""
CHIMBITA-RAILWAY-FIXED-INTEGRATED-V2
- Railway-friendly: no pandas; only ccxt, requests, numpy
- One-shot scan for cron: runs once and exits
- Binance API fallback rotation (to avoid 451 blocks)
- Telegram start/error/summary messages
- Timeframes: 1h / 2h / 4h / 1d
"""

import os
import time
import json
import math
import traceback
import requests
import numpy as np
from datetime import datetime, timezone

# --- Telegram config (integrated) ---
TELEGRAM_TOKEN = "8331474411:AAG5wW_4m7KuBUdQ8nNi8L1gntx0NN2RUwU"
CHAT_ID = "1982879600"
TG_URL = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"

def tg_send_text(text: str, disable_preview=True):
    try:
        requests.post(f"{TG_URL}/sendMessage",
                      json={"chat_id": CHAT_ID, "text": text, "disable_web_page_preview": disable_preview, "parse_mode": "HTML"},
                      timeout=20)
    except Exception:
        pass

def tg_send_doc(filename: str, content: bytes, caption: str):
    try:
        files = {"document": (filename, content, "application/json")}
        data = {"chat_id": CHAT_ID, "caption": caption}
        requests.post(f"{TG_URL}/sendDocument", files=files, data=data, timeout=30)
    except Exception:
        pass

# --- ccxt import late (to avoid import cost if blocked) ---
import ccxt

# Fallback endpoint rotation for Binance global
BINANCE_HOSTS = [
    "https://api4.binance.com",
    "https://api1.binance.com",
    "https://api2.binance.com",
    "https://api3.binance.com",
    "https://api.binance.com",
]

TIMEFRAMES = ["1h", "2h", "4h", "1d"]
LIMIT = 500  # candles

def utc_now():
    return datetime.now(timezone.utc)

def fmt(ts):
    return ts.strftime("%Y-%m-%d %H:%M:%S UTC")

def ema(arr, period):
    arr = np.asarray(arr, dtype=float)
    if len(arr) < period:
        return np.array([])
    alpha = 2.0 / (period + 1.0)
    out = np.zeros_like(arr, dtype=float)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1 - alpha) * out[i-1]
    return out

def rsi(closes, period=14):
    closes = np.asarray(closes, dtype=float)
    if len(closes) <= period:
        return np.array([])
    deltas = np.diff(closes)
    up = np.where(deltas > 0, deltas, 0.0)
    down = np.where(deltas < 0, -deltas, 0.0)
    roll_up = ema(up, period)
    roll_down = ema(down, period)
    rs = np.divide(roll_up, roll_down, out=np.zeros_like(roll_up), where=roll_down!=0)
    rsi_series = 100.0 - (100.0 / (1.0 + rs))
    # align length
    pad = len(closes) - len(rsi_series)
    return np.concatenate([np.full(pad, np.nan), rsi_series])

def macd(closes, fast=12, slow=26, signal=9):
    closes = np.asarray(closes, dtype=float)
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    L = min(len(ema_fast), len(ema_slow))
    if L == 0:
        return np.array([]), np.array([]), np.array([])
    dif = ema_fast[-L:] - ema_slow[-L:]
    dea = ema(dif, signal)
    L2 = min(len(dif), len(dea))
    dif, dea = dif[-L2:], dea[-L2:]
    hist = dif - dea
    return dif, dea, hist

def bbands(closes, period=20, mult=2.0):
    closes = np.asarray(closes, dtype=float)
    if len(closes) < period:
        return np.array([]), np.array([]), np.array([])
    ma = np.convolve(closes, np.ones(period)/period, mode="valid")
    # std for rolling window
    std = np.array([np.std(closes[i-period:i]) for i in range(period, len(closes)+0)])
    upper = ma + mult * std
    lower = ma - mult * std
    return lower, ma, upper

def volume_spike(volumes, factor=2.0):
    vols = np.asarray(volumes, dtype=float)
    if len(vols) < 30:
        return False
    base = np.median(vols[-30:-2]) if len(vols) > 32 else np.median(vols[:-2])
    return vols[-2] > factor * base or vols[-1] > factor * base

def bullish_divergence(closes, lows, indicator):
    # Simple check last 5 bars: price makes lower low, indicator makes higher low
    if len(closes) < 5 or len(indicator) < 5:
        return False
    price_low_now = np.min(lows[-3:])
    price_low_prev = np.min(lows[-6:-3]) if len(lows) >= 6 else np.min(lows[:-3])
    ind_low_now = np.nanmin(indicator[-3:])
    ind_low_prev = np.nanmin(indicator[-6:-3]) if len(indicator) >= 6 else np.nanmin(indicator[:-3])
    return (price_low_now < price_low_prev) and (ind_low_now > ind_low_prev)

def crossover(a, b):
    return len(a) >= 2 and len(b) >= 2 and a[-2] <= b[-2] and a[-1] > b[-1]

def ema_ribbon_flip(closes):
    # short vs long EMA cross
    e8 = ema(closes, 8)
    e21 = ema(closes, 21)
    if len(e8) < 2 or len(e21) < 2:
        return False
    return crossover(e8, e21)

def bb_squeeze(closes, period=20, mult=2.0, threshold=0.03):
    lower, mid, upper = bbands(closes, period, mult)
    if len(upper) == 0:
        return False
    width = (upper[-1]-lower[-1]) / mid[-1] if mid[-1] != 0 else 1.0
    return width < threshold

def golden_cross(closes):
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)
    return crossover(e50, e200)

def scan_symbol(exchange, symbol, tf):
    ohlcv = exchange.fetch_ohlcv(symbol, timeframe=tf, limit=LIMIT)
    if len(ohlcv) < 210:
        return None
    closes = [c[4] for c in ohlcv]
    lows = [c[3] for c in ohlcv]
    volumes = [c[5] if len(c) > 5 else 0 for c in ohlcv]

    criteria = []
    if golden_cross(closes): criteria.append("Golden Cross (EMA50>EMA200)")
    rsi_v = rsi(closes, 14)
    dif, dea, hist = macd(closes)
    if bullish_divergence(closes, lows, rsi_v): criteria.append("Bullish RSI Divergence")
    if len(hist) > 0 and bullish_divergence(closes, lows, hist): criteria.append("Bullish MACD Divergence")
    if bb_squeeze(closes): criteria.append("Bollinger Squeeze")
    if ema_ribbon_flip(closes): criteria.append("EMA Ribbon Flip (8/21)")
    if volume_spike(volumes): criteria.append("Volume Spike")

    if len(criteria) >= 3:
        grade = {3: "low", 4: "medium", 5: "high"}.get(len(criteria), "high")
        return {
            "tf": tf,
            "criteria": criteria,
            "grade": grade,
            "close": closes[-1]
        }
    return None

def build_exchange_with_host(host):
    ex = ccxt.binanceusdm({
        "enableRateLimit": True,
        "timeout": 20000,
    })
    # override endpoints
    ex.urls["api"] = host
    ex.urls["fapi"] = host  # futures
    return ex

def get_perp_symbols(ex):
    markets = ex.load_markets()
    syms = []
    for s, m in markets.items():
        if m.get("linear", False) and s.endswith(":USDT"):
            syms.append(s)
        elif s.endswith("/USDT") and (m.get("swap") or "PERP" in s.upper()):
            syms.append(s)
    # uniq
    return sorted(list(set(syms)))

def run_scan_once():
    start = utc_now()
    tg_send_text("🔵 Bot CHIMBITA-RAILWAY-FIXED-INTEGRATED started on Railway")
    last_error_blob = None

    for host in BINANCE_HOSTS:
        try:
            ex = build_exchange_with_host(host)
            # probe exchangeInfo quickly
            ex.publicGetExchangeInfo()
            # ok host works
            symbols = [m for m in get_perp_symbols(ex) if "USDT" in m]
            symbols = [s for s in symbols if s.upper().endswith("USDT")] or symbols
            symbols = symbols[:400]  # safety cap
            hits = []

            for s in symbols:
                for tf in TIMEFRAMES:
                    try:
                        r = scan_symbol(ex, s, tf)
                        if r:
                            hits.append((s, r))
                    except Exception:
                        continue

            if hits:
                lines = [f"✅ {len(hits)} signals"]
                for s, r in hits[:20]:
                    lines.append(f"• {s} {r['tf']} — {r['grade'].upper()} — {', '.join(r['criteria'])}")
                tg_send_text("\n".join(lines))
            else:
                tg_send_text("ℹ️ Scan finished — no signals found.")

            end = utc_now()
            tg_send_text(f"⏱️ Duration: {(end-start).seconds}s | Host: {host}")
            return 0

        except Exception as e:
            # Collect diagnostics and try next host
            try:
                # Try to hit exchangeInfo raw to capture 451 payload
                resp = requests.get(f"{host}/fapi/v1/exchangeInfo", timeout=12)
                blob = resp.text.encode("utf-8")
                last_error_blob = blob
            except Exception:
                pass
            continue

    # If all hosts failed, report once (with last error blob if any)
    tg_send_text("🚨 All Binance endpoints blocked/unavailable in current region. Will retry on next cron run.")
    if last_error_blob:
        tg_send_doc("exchangeInfo_error.json", last_error_blob, "Last error payload")
    return 2

if __name__ == "__main__":
    try:
        code = run_scan_once()
        raise SystemExit(code)
    except Exception as e:
        tb = traceback.format_exc()
        tg_send_text(f"❌ Fatal error:\n<pre>{tb}</pre>")
        raise
