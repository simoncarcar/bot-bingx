import os
import sys
import json
import time
import ccxt
import pandas as pd
import numpy as np
import requests
from datetime import datetime, timedelta, timezone

if os.path.exists(".env"):
    with open(".env", encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ[k] = v

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
HISTORIAL_FILE = "historial_alertas.json"


def enviar_telegram(mensaje):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Faltan configurar TELEGRAM_TOKEN o TELEGRAM_CHAT_ID")
        return
    url = "https://api.telegram.org" + chr(47) + "bot" + str(TELEGRAM_TOKEN) + "/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": mensaje,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code == 200:
            print("Mensaje enviado a Telegram correctamente.")
        else:
            print(f"Error Telegram ({r.status_code}): {r.text}")
    except Exception as e:
        print(f"Error enviando a Telegram: {e}")

def cargar_historial():
    if os.path.exists(HISTORIAL_FILE):
        try:
            with open(HISTORIAL_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def guardar_historial(historial):
    with open(HISTORIAL_FILE, "w", encoding="utf-8") as f:
        json.dump(historial, f, indent=2)


def ya_alertado(historial, clave, minutos_espera):
    ahora = datetime.now(timezone.utc)
    if clave in historial:
        ultima = datetime.fromisoformat(historial[clave])
        if ahora - ultima < timedelta(minutes=minutos_espera):
            return True
    return False


def obtener_velas_seguro(exchange, symbol, timeframe, limit=230, intentos=3):
    for intento in range(intentos):
        try:
            return exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        except Exception as e:
            if intento < intentos - 1:
                time.sleep(2.0)
            else:
                raise e


def calcular_indicadores(df):
    df["ema10"] = df["close"].ewm(span=10, adjust=False).mean()
    df["ema30"] = df["close"].ewm(span=30, adjust=False).mean()
    df["ema55"] = df["close"].ewm(span=55, adjust=False).mean()
    df["ema200"] = df["close"].ewm(span=200, adjust=False).mean()

    length = 20
    mult_bb = 2.0
    mult_kc = 1.5

    basis = df["close"].rolling(window=length).mean()
    dev = mult_bb * df["close"].rolling(window=length).std(ddof=0)
    upper_bb = basis + dev
    lower_bb = basis - dev

    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - df["close"].shift(1)).abs()
    tr3 = (df["low"] - df["close"].shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    rangema = tr.rolling(window=length).mean()
    ma_kc = df["close"].rolling(window=length).mean()
    upper_kc = ma_kc + rangema * mult_kc
    lower_kc = ma_kc - rangema * mult_kc

    df["sqz_on"] = (lower_bb > lower_kc) & (upper_bb < upper_kc)
    df["sqz_off"] = (lower_bb < lower_kc) & (upper_bb > upper_kc)

    highest_h = df["high"].rolling(window=length).max()
    lowest_l = df["low"].rolling(window=length).min()
    avg_hl = (highest_h + lowest_l) / 2
    avg_hl_sma = (avg_hl + basis) / 2
    delta = df["close"] - avg_hl_sma

    def linreg(series):
        y = series.values
        x = np.arange(len(y))
        if np.isnan(y).any():
            return np.nan
        m, b = np.polyfit(x, y, 1)
        return m * (len(y) - 1) + b

    df["sqz_val"] = delta.rolling(window=length).apply(linreg, raw=False)

    delta_rsi = df["close"].diff()
    gain = (delta_rsi.where(delta_rsi > 0, 0)).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta_rsi.where(delta_rsi < 0, 0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss
    df["rsi"] = 100 - (100 / (1 + rs))

    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    up_move = df["high"] - df["high"].shift(1)
    down_move = df["low"].shift(1) - df["low"]
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    plus_di = 100 * (pd.Series(plus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / df["atr"])
    minus_di = 100 * (pd.Series(minus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / df["atr"])
    dx = (abs(plus_di - minus_di) / (plus_di + minus_di)) * 100
    df["adx"] = dx.ewm(alpha=1 / 14, adjust=False).mean()

    df["vol_sma"] = df["volume"].rolling(window=20).mean()
    df["rvol"] = df["volume"] / df["vol_sma"]

    return df


def obtener_top50(exchange, es_futuros):
    tickers = exchange.fetch_tickers()
    pares = []
    for symbol, data in tickers.items():
        vol = data.get("quoteVolume")
        if not vol:
            continue
        if es_futuros and symbol.endswith("/USDT:USDT"):
            pares.append((symbol, float(vol)))
        elif not es_futuros and symbol.endswith("/USDT") and ":" not in symbol:
            pares.append((symbol, float(vol)))

    pares.sort(key=lambda item: item.__getitem__(1), reverse=True)
    return [p.__getitem__(0) for p in pares[:100]]


def escanear(modo):
    es_futuros = modo == "futuros"
    timeframe = "5m" if es_futuros else "4h"
    cooldown_min = 35 if es_futuros else 240

    exchange = ccxt.bingx({
        "enableRateLimit": True,
        "options": {"defaultType": "swap" if es_futuros else "spot"},
    })

    print(f"Iniciando escaneo {modo.upper()} ({timeframe}) en BingX Top 100...")
    top50 = obtener_top50(exchange, es_futuros)
    historial = cargar_historial()
    alertas_enviadas = 0

    for symbol in top50:
        try:
            ohlcv = obtener_velas_seguro(exchange, symbol, timeframe=timeframe, limit=230)
            if not ohlcv or len(ohlcv) < 210:
                continue

            df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df = calcular_indicadores(df)

            v = df.iloc[-2]
            prev = df.iloc[-3]

            precio = v["close"]
            par_limpio = symbol.replace(":USDT", "")

            # Filtros relajados para ver señales en vivo:
            # 1) Tendencia alineada con tus EMAs 10 > 30 > 55 y arriba de EMA 200
            emas_bull = precio > v["ema200"] and v["ema10"] > v["ema30"] > v["ema55"]
            # 2) Squeeze Momentum en verde subiendo (impulso alcista activo)
            sqz_bull = v["sqz_val"] > 0 and v["sqz_val"] > prev["sqz_val"]
            # 3) RSI con margen amplio (sin estar en extremo extremo)
            rsi_bull = 40 <= v["rsi"] <= 78

            if emas_bull and sqz_bull and rsi_bull:
                clave = f"{modo}_{par_limpio}_LONG"
                if not ya_alertado(historial, clave, cooldown_min):
                    sl = precio - (v["atr"] * 1.5)
                    tp = precio + (v["atr"] * 3.0)
                    titulo = "🟢 POSIBLE LONG (FUTUROS 5m)" if es_futuros else "🟢 POSIBLE COMPRA (SPOT 4H)"
                    msg = (
                        f"<b>{titulo}</b>\n"
                        f"🪙 <b>Par:</b> {par_limpio}\n"
                        f"💵 <b>Precio:</b> {precio:.6g}\n"
                        f"📊 <b>Squeeze:</b> Impulso Alcista | <b>ADX:</b> {v['adx']:.1f}\n"
                        f"📈 <b>RSI:</b> {v['rsi']:.1f} | <b>Volumen:</b> {v['rvol']:.1f}x\n"
                        f"🛑 <b>SL ref (1.5 ATR):</b> {sl:.6g}\n"
                        f"🎯 <b>TP ref (3.0 ATR):</b> {tp:.6g}"
                    )
                    enviar_telegram(msg)
                    historial[clave] = datetime.now(timezone.utc).isoformat()
                    alertas_enviadas += 1
                    print(f"Alerta enviada: {par_limpio} LONG")

            if es_futuros:
                emas_bear = precio < v["ema200"] and v["ema10"] < v["ema30"] < v["ema55"]
                sqz_bear = v["sqz_val"] < 0 and v["sqz_val"] < prev["sqz_val"]
                rsi_bear = 22 <= v["rsi"] <= 60

                if emas_bear and sqz_bear and rsi_bear:
                    clave = f"{modo}_{par_limpio}_SHORT"
                    if not ya_alertado(historial, clave, cooldown_min):
                        sl = precio + (v["atr"] * 1.5)
                        tp = precio - (v["atr"] * 3.0)
                        msg = (
                            f"🔴 <b>POSIBLE SHORT (FUTUROS 5m)</b>\n"
                            f"🪙 <b>Par:</b> {par_limpio}\n"
                            f"💵 <b>Precio:</b> {precio:.6g}\n"
                            f"📊 <b>Squeeze:</b> Impulso Bajista | <b>ADX:</b> {v['adx']:.1f}\n"
                            f"📉 <b>RSI:</b> {v['rsi']:.1f} | <b>Volumen:</b> {v['rvol']:.1f}x\n"
                            f"🛑 <b>SL ref (1.5 ATR):</b> {sl:.6g}\n"
                            f"🎯 <b>TP ref (3.0 ATR):</b> {tp:.6g}"
                        )
                        enviar_telegram(msg)
                        historial[clave] = datetime.now(timezone.utc).isoformat()
                        alertas_enviadas += 1
                        print(f"Alerta enviada: {par_limpio} SHORT")

            time.sleep(0.4)
        except Exception as e:
            print(f"Error analizando {symbol}: {e}")

    guardar_historial(historial)
    print(f"Escaneo finalizado. Alertas enviadas: {alertas_enviadas}")
    if alertas_enviadas == 0:
        enviar_telegram(f"ℹ️ <b>Escaneo {modo.upper()} ({timeframe}):</b> 0 monedas disponibles de entrada.")


if __name__ == "__main__":
    modo_arg = sys.argv.__getitem__(1).lower() if len(sys.argv) > 1 else "futuros"
    escanear(modo_arg)
