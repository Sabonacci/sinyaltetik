#!/usr/bin/env python3
"""
BIST günlük tarama + Telegram bildirimi.
kombo_backtest.py ile AYNI klasörde olmalı (filtreleri ondan alır).

Kurulum:
  pip install yfinance pandas numpy
  export TELEGRAM_TOKEN="123456:ABC..."     # @BotFather'dan
  export TELEGRAM_CHAT_ID="123456789"       # kendi chat id'n (örn. @userinfobot)

Kullanım:
  python bist_tarama_bot.py --dry-run                      # Telegram'a atmadan ekrana yaz
  python bist_tarama_bot.py --tickers-file hisseler.txt    # kendi listen (satır başına bir kod)
  python bist_tarama_bot.py                                # varsayılan kısa liste

Zamanlama (sunucu saati UTC ise, BIST kapanışından sonra 18:15 TR = 15:15 UTC):
  15 15 * * 1-5  cd /yol && /usr/bin/python3 bist_tarama_bot.py --tickers-file hisseler.txt
"""
import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import kombo_backtest as kb

# Kısa örnek liste. Kendi tam listeni --tickers-file ile ver (güncel endeks
# bileşenleri değişir, burayı sabit saymayın).
DEFAULT_TICKERS = """THYAO ASELS EREGL KCHOL SISE BIMAS AKBNK GARAN ISCTR YKBNK
TUPRS FROTO TOASO SAHOL PGSUS TCELL ARCLK PETKM KRDMD EKGYO
HALKB VAKBN SASA MGROS ENKAI TAVHL DOHOL ODAS OYAKC""".split()

TZ = ZoneInfo("Europe/Istanbul")


def drop_incomplete_bar(df):
    """Seans içinde çalıştırılırsa bugünün yarım barını at (18:20 öncesi)."""
    now = datetime.now(TZ)
    if df.index[-1].date() == now.date() and (now.hour, now.minute) < (18, 20):
        return df.iloc[:-1]
    return df


def scan(tickers, years=2, pause=0.3):
    hits, errors = [], []
    for t in tickers:
        try:
            raw = drop_incomplete_bar(kb.load_yf(t, years))
            if len(raw) < 80:
                raise ValueError("yetersiz veri")
            df = kb.build(raw)
            last = df.iloc[-1]
            if bool(last.signal):
                hits.append(dict(
                    ticker=t,
                    date=df.index[-1].strftime("%d.%m.%Y"),
                    close=float(last.close),
                    volume=float(last.volume),
                    rsi14=float(last.rsi14),
                    cmf=float(last.cmf),
                    new=not bool(df.signal.iloc[-2]),
                    last_sh=float(last.last_sh) if last.last_sh == last.last_sh else None,
                    last_sl=float(last.last_sl) if last.last_sl == last.last_sl else None,
                    hh_hl=bool(last.struct_hh_hl),
                ))
        except Exception as e:  # tek hisse hatası taramayı durdurmasın
            errors.append(f"{t}: {e}")
        time.sleep(pause)
    return hits, errors


def format_message(hits, errors, n_scanned):
    day = hits[0]["date"] if hits else datetime.now(TZ).strftime("%d.%m.%Y")
    lines = [f"📊 BIST Kombo Tarama — {day}",
             f"{n_scanned} hisse tarandı, {len(hits)} sinyal.", ""]
    for h in sorted(hits, key=lambda x: (not x["new"], x["ticker"])):
        tag = "🆕" if h["new"] else "↻"
        s = f"{tag} {h['ticker']}  {h['close']:.2f} ₺  RSI {h['rsi14']:.0f}  CMF {h['cmf']:.2f}"
        if h["last_sh"]:
            s += f"\n    Son tepe {h['last_sh']:.2f} ({100*(h['last_sh']/h['close']-1):+.1f}%)"
        if h["last_sl"]:
            s += f" | Son dip {h['last_sl']:.2f} ({100*(h['last_sl']/h['close']-1):+.1f}%)"
        if h["hh_hl"]:
            s += "\n    Yapı: yüksek tepe + yüksek dip ✅"
        lines.append(s)
    if not hits:
        lines.append("Bugün kriterlere uyan hisse yok.")
    if errors:
        lines += ["", f"⚠️ {len(errors)} hisse alınamadı: " + ", ".join(e.split(":")[0] for e in errors[:15])]
    lines += ["", "Bu bir yatırım tavsiyesi değildir; filtre çıktısıdır."]
    return "\n".join(lines)


def send_telegram(text, token, chat_id):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    # Telegram sınırı 4096 karakter: satır sınırından parçala
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > 3800:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)
    for c in chunks:
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": c}).encode()
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=20) as r:
            if not json.load(r).get("ok"):
                raise RuntimeError("Telegram gönderimi başarısız")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers-file")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--years", type=int, default=2)
    a = ap.parse_args()

    if a.tickers_file:
        with open(a.tickers_file) as f:
            tickers = [x.strip().upper() for x in f.read().split() if x.strip()]
    else:
        tickers = DEFAULT_TICKERS

    hits, errors = scan(tickers, a.years)
    msg = format_message(hits, errors, len(tickers))
    print(msg)

    if a.dry_run:
        return
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        sys.exit("TELEGRAM_TOKEN ve TELEGRAM_CHAT_ID ortam değişkenleri gerekli.")
    send_telegram(msg, token, chat)


if __name__ == "__main__":
    main()
