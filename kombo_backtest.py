#!/usr/bin/env python3
"""
Kombinasyon tarama + HH/LL backtest (günlük periyot)

Filtreler (hepsi AYNI GÜN True olmalı):
  Hacim 1M-50M | RSI14 45-65 | RSI7 <= 70 | PSAR fiyatın altında
  CMF20 -0.2..0.3 | HMA9 fiyatın altında | Kapanış > Açılış
  StochRSI K > D | Ichimoku Base (26) < Fiyat | Klasik Pivot < Fiyat

Çıktı:
  - Sinyal sonrası 1/3/5/10 gün getirisi (ertesi gün açılış girişi)
  - Sinyalden sonra H gün içinde son onaylı swing-high'ın (HH) kırılma oranı
  - Son swing-low'un (LL) kırılma oranı
  - Hepsi "tüm günler" baz çizgisiyle kıyaslanır (kombinasyonun gerçek katkısı)

Kullanım:
  pip install yfinance pandas numpy
  python kombo_backtest.py THYAO ASELS EREGL --years 5
  python kombo_backtest.py --csv veri.csv      # sütunlar: date,open,high,low,close,volume
"""
import argparse
import sys

import numpy as np
import pandas as pd

# ------------------------------------------------------------------ ayarlar
CFG = dict(
    vol_min=1_000_000, vol_max=50_000_000,
    rsi14_lo=45, rsi14_hi=65, rsi7_max=70,
    cmf_lo=-0.2, cmf_hi=0.3,
    swing_n=5,            # swing noktası için sol/sağ bar sayısı
    horizons=(1, 3, 5, 10),
    hh_window=10,         # HH/LL kırılımına bakılan gün sayısı
)


# --------------------------------------------------------------- göstergeler
def rsi(close, n):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def wma(s, n):
    w = np.arange(1, n + 1)
    return s.rolling(n).apply(lambda x: np.dot(x, w) / w.sum(), raw=True)


def hma(close, n=9):
    return wma(2 * wma(close, n // 2) - wma(close, n), int(round(np.sqrt(n))))


def cmf(df, n=20):
    rng = (df.high - df.low).replace(0, np.nan)
    mfm = ((df.close - df.low) - (df.high - df.close)) / rng
    mfv = (mfm * df.volume).fillna(0)
    return mfv.rolling(n).sum() / df.volume.rolling(n).sum()


def stoch_rsi(close, rsi_n=14, stoch_n=14, k=3, d=3):
    r = rsi(close, rsi_n)
    lo, hi = r.rolling(stoch_n).min(), r.rolling(stoch_n).max()
    raw = 100 * (r - lo) / (hi - lo).replace(0, np.nan)
    kk = raw.rolling(k).mean()
    return kk, kk.rolling(d).mean()


def psar(df, af0=0.02, af_step=0.02, af_max=0.2):
    high, low = df.high.values, df.low.values
    n = len(df)
    out = np.full(n, np.nan)
    if n < 3:
        return pd.Series(out, index=df.index)
    bull = high[1] > high[0]
    sar = low[0] if bull else high[0]
    ep = high[1] if bull else low[1]
    af = af0
    out[1] = sar
    for i in range(2, n):
        sar = sar + af * (ep - sar)
        if bull:
            sar = min(sar, low[i - 1], low[i - 2])
            if low[i] < sar:                       # trend dönüşü
                bull, sar, ep, af = False, ep, low[i], af0
            elif high[i] > ep:
                ep, af = high[i], min(af + af_step, af_max)
        else:
            sar = max(sar, high[i - 1], high[i - 2])
            if high[i] > sar:
                bull, sar, ep, af = True, ep, high[i], af0
            elif low[i] < ep:
                ep, af = low[i], min(af + af_step, af_max)
        out[i] = sar
    return pd.Series(out, index=df.index)


def ichimoku_base(df, n=26):
    return (df.high.rolling(n).max() + df.low.rolling(n).min()) / 2


def classic_pivot(df):
    # Bugünün pivotu, DÜNÜN H/L/C değerinden hesaplanır (ileriye bakma yok)
    return ((df.high + df.low + df.close) / 3).shift(1)


# ---------------------------------------------------------- HH / LL yapısı
def add_swings(df, n):
    """Swing high/low; n bar sonra ONAYLANIR (lookahead yok)."""
    w = 2 * n + 1
    sh = df.high.where(df.high == df.high.rolling(w, center=True).max())
    sl = df.low.where(df.low == df.low.rolling(w, center=True).min())
    sh_c, sl_c = sh.shift(n), sl.shift(n)          # onaylanma gecikmesi
    df["last_sh"] = sh_c.ffill()
    df["last_sl"] = sl_c.ffill()
    df["prev_sh"] = sh_c.dropna().shift(1).reindex(df.index).ffill()
    df["prev_sl"] = sl_c.dropna().shift(1).reindex(df.index).ffill()
    df["struct_hh_hl"] = (df.last_sh > df.prev_sh) & (df.last_sl > df.prev_sl)
    return df


# ------------------------------------------------------------------ sinyal
def build(df, cfg=CFG):
    df = df.copy()
    df["rsi14"], df["rsi7"] = rsi(df.close, 14), rsi(df.close, 7)
    df["sar"], df["cmf"], df["hma9"] = psar(df), cmf(df), hma(df.close, 9)
    df["stk"], df["std_"] = stoch_rsi(df.close)
    df["base"], df["pvt"] = ichimoku_base(df), classic_pivot(df)

    c = df.close
    conds = {
        "hacim": df.volume.between(cfg["vol_min"], cfg["vol_max"]),
        "rsi14": df.rsi14.between(cfg["rsi14_lo"], cfg["rsi14_hi"]),
        "rsi7": df.rsi7 <= cfg["rsi7_max"],
        "psar": df.sar < c,
        "cmf": df.cmf.between(cfg["cmf_lo"], cfg["cmf_hi"]),
        "hma": df.hma9 < c,
        "c>o": c > df.open,
        "stoch": df.stk > df["std_"],
        "ichi": df.base < c,
        "pivot": df["pvt"] < c,
    }
    for k, v in conds.items():
        df["c_" + k] = v.fillna(False)
    df["signal"] = pd.concat(conds, axis=1).fillna(False).all(axis=1)
    return add_swings(df, cfg["swing_n"])


def outcomes(df, cfg=CFG):
    """Her bar için: ertesi gün açılıştan giriş varsayımıyla sonuçlar."""
    entry = df.open.shift(-1)
    for h in cfg["horizons"]:
        df[f"ret_{h}d"] = df.close.shift(-h) / entry - 1
    H = cfg["hh_window"]
    fwd_max = df.high[::-1].rolling(H, min_periods=H).max()[::-1].shift(-1)
    fwd_min = df.low[::-1].rolling(H, min_periods=H).min()[::-1].shift(-1)
    valid = fwd_max.notna()
    df["hh_break"] = np.where(valid, fwd_max > df.last_sh, np.nan)   # HH kırıldı mı
    df["ll_break"] = np.where(valid, fwd_min < df.last_sl, np.nan)   # LL kırıldı mı
    df["mfe"] = fwd_max / entry - 1                                  # azami lehte hareket
    df["mae"] = fwd_min / entry - 1                                  # azami aleyhte hareket
    return df


def summarize(df, cfg=CFG, label=""):
    rows = {}
    for name, m in (("SİNYAL", df.signal), ("TÜM GÜNLER", pd.Series(True, index=df.index))):
        d = df[m]
        r = {"adet": int(m.sum())}
        for h in cfg["horizons"]:
            x = d[f"ret_{h}d"].dropna()
            r[f"{h}g ort%"] = round(100 * x.mean(), 2) if len(x) else np.nan
            r[f"{h}g isabet%"] = round(100 * (x > 0).mean(), 1) if len(x) else np.nan
        r[f"HH kırılım%({cfg['hh_window']}g)"] = round(100 * d.hh_break.mean(), 1)
        r[f"LL kırılım%({cfg['hh_window']}g)"] = round(100 * d.ll_break.mean(), 1)
        r["ort MFE%"] = round(100 * d.mfe.mean(), 2)
        r["ort MAE%"] = round(100 * d.mae.mean(), 2)
        rows[name] = r
    out = pd.DataFrame(rows).T
    print(f"\n=== {label} ===")
    print(out.T.to_string())
    return out


# ------------------------------------------------------------------- veri
def load_yf(ticker, years):
    import yfinance as yf
    sym = ticker if "." in ticker or "-" in ticker else ticker + ".IS"
    raw = yf.download(sym, period=f"{years}y", interval="1d",
                      auto_adjust=False, progress=False)
    if raw.empty:
        raise ValueError(f"{sym} için veri yok")
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    raw.columns = [c.lower() for c in raw.columns]
    return raw[["open", "high", "low", "close", "volume"]].dropna()


def load_csv(path):
    d = pd.read_csv(path, parse_dates=["date"], index_col="date")
    d.columns = [c.lower() for c in d.columns]
    return d[["open", "high", "low", "close", "volume"]].dropna()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tickers", nargs="*")
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--csv")
    a = ap.parse_args()

    frames = {}
    if a.csv:
        frames[a.csv] = load_csv(a.csv)
    for t in a.tickers:
        try:
            frames[t] = load_yf(t, a.years)
        except Exception as e:
            print(f"[!] {t}: {e}", file=sys.stderr)
    if not frames:
        ap.error("hisse kodu veya --csv ver")

    all_df, today = [], []
    for name, raw in frames.items():
        df = outcomes(build(raw))
        summarize(df, label=name)
        df["ticker"] = name
        all_df.append(df)
        if df.signal.iloc[-1]:
            today.append(name)

    if len(all_df) > 1:
        summarize(pd.concat(all_df), label="TOPLAM")
    pd.concat(all_df).query("signal").to_csv("sinyaller.csv")
    print("\nSinyal günleri -> sinyaller.csv")
    print("Bugün sinyal veren:", ", ".join(today) if today else "yok")


if __name__ == "__main__":
    main()
