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
MIS_MONEDAS = ["BTC", "ETH", "NEO", "ADA", "DOT", "XRP", "SOL", "LINK", "EDEN", "OPENEDEN"]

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
    for intento in range(3):
        try:
            r = requests.post(url, json=payload, timeout=25)
            if r.status_code == 200:
                print("Mensaje enviado a Telegram correctamente.")
                return
            else:
                print(f"Error Telegram ({r.status_code}): {r.text}")
        except Exception as e:
            print(f"Intento {intento + 1}/3 fallido enviando a Telegram: {e}")
        time.sleep(2)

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

def detectar_liquidaciones_50x_100x(df):
    ventana = df.iloc[-38:-2]
    if len(ventana) < 20:
        return False
    soporte_previo = ventana["low"].min()
    resistencia_previa = ventana["high"].max()
    ultimas = df.iloc[-5:-1]
    min_reciente = ultimas["low"].min()
    max_reciente = ultimas["high"].max()
    cierre_actual = df.iloc[-2]["close"]

    caida_pct = ((soporte_previo - min_reciente) / soporte_previo) * 100
    if 0.8 <= caida_pct <= 2.6 and cierre_actual > soporte_previo:
        return True

    ruptura_pct = ((max_reciente - resistencia_previa) / resistencia_previa) * 100
    if 0.8 <= ruptura_pct <= 2.6 and cierre_actual > resistencia_previa:
        return True

    return False
def obtener_contexto_4h(exchange, symbol):
    try:
        ohlcv_4h = obtener_velas_seguro(exchange, symbol, timeframe="4h", limit=215)
        if not ohlcv_4h or len(ohlcv_4h) < 205:
            return "Sin datos"
        df4 = pd.DataFrame(ohlcv_4h, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df4 = calcular_indicadores(df4)
        v4 = df4.iloc[-2]
        p4 = df4.iloc[-3]

        if v4["close"] > v4["ema200"]:
            return "Alcista"
        elif v4["sqz_val"] > p4["sqz_val"]:
            return "En recuperación"
        else:
            return "Bajista"
    except Exception:
        return "No disponible"

def etiqueta_commodity(symbol):
    s = symbol.upper()
    if any(k in s for k in ("GOLD", "XAU", "PAXG", "XAUT")):
        return "🥇 ORO - "
    if any(k in s for k in ("SILVER", "XAG")):
        return "🥈 PLATA - "
    if any(k in s for k in ("OIL", "WTI", "BRENT")):
        return "🛢️ PETRÓLEO - "
    return ""

def es_commodity_permitido(symbol):
    s = symbol.upper()
    return any(k in s for k in ("GOLD", "SILVER", "OIL", "WTI", "BRENT", "XAU", "XAG", "PAXG", "XAUT"))

def crear_exchange(nombre_real, es_futuros):
    headers_navegador = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    }
    if nombre_real == "bingx":
        return ccxt.bingx({
            "enableRateLimit": True,
            "headers": headers_navegador,
            "options": {"defaultType": "swap" if es_futuros else "spot"},
        })
    elif nombre_real == "okx":
        return ccxt.okx({
            "enableRateLimit": True,
            "headers": headers_navegador,
            "options": {"defaultType": "swap" if es_futuros else "spot"},
        })

def obtener_top_pares(exchange, nombre_real, es_futuros):
    tickers = exchange.fetch_tickers()
    pares_vol = []
    pares_gainers = []
    commodities_encontrados = []
    prefijos_excluir = ("NCSK", "NCFX", "NCID")
    monedas_estables = ("USDC/USDT", "FDUSD/USDT", "TUSD/USDT", "USDP/USDT", "BUSD/USDT", "DAI/USDT", "EUR/USDT")

    for symbol, data in tickers.items():
        if symbol.startswith(prefijos_excluir) or symbol.startswith(monedas_estables):
            continue

        es_valido = (es_futuros and symbol.endswith("/USDT:USDT")) or (not es_futuros and symbol.endswith("/USDT") and ":" not in symbol)
        if not es_valido:
            continue

        vol = float(data.get("quoteVolume") or 0)

        if es_commodity_permitido(symbol):
            if vol > 500 or symbol.startswith("NCCO"):
                commodities_encontrados.append(symbol)
            continue
        elif symbol.startswith("NCCO"):
            continue

        if vol <= 0:
            continue

        pares_vol.append((symbol, vol))

        pct = data.get("percentage")
        if pct is None and data.get("open") and data.get("last") and float(data["open"]) > 0:
            pct = ((float(data["last"]) - float(data["open"])) / float(data["open"])) * 100
        if pct is not None and float(pct) > 5.0:
            pares_gainers.append((symbol, float(pct)))

    pares_vol.sort(key=lambda item: item.__getitem__(1), reverse=True)
    lista_final = [p.__getitem__(0) for p in pares_vol[:150]]

    for sym_c in commodities_encontrados:
        if sym_c not in lista_final:
            lista_final.append(sym_c)

    pares_gainers.sort(key=lambda item: item.__getitem__(1), reverse=True)
    for sym_g, _ in pares_gainers[:25]:
        if sym_g not in lista_final:
            lista_final.append(sym_g)

    for moneda in MIS_MONEDAS:
        simbolo_obj = f"{moneda}/USDT:USDT" if es_futuros else f"{moneda}/USDT"
        if simbolo_obj in tickers and simbolo_obj not in lista_final:
            lista_final.append(simbolo_obj)

    return lista_final
def escanear_exchange(nombre_real, modo, timeframe):
    es_futuros = modo == "futuros"
    cooldown_map = {"15m": 60, "1h": 120}
    cooldown_min = cooldown_map.get(timeframe, 60)

    print(f"Escaneando {nombre_real.upper()} - {modo.upper()} ({timeframe})...")
    try:
        exchange = crear_exchange(nombre_real, es_futuros)
        top_pares = obtener_top_pares(exchange, nombre_real, es_futuros)
    except Exception as e:
        print(f"Sin acceso a {nombre_real} ({modo} {timeframe}): {e}")
        return []

    historial = cargar_historial()
    alertas_bloque = []

    for symbol in top_pares:
        try:
            ohlcv = obtener_velas_seguro(exchange, symbol, timeframe=timeframe, limit=230)
            if not ohlcv or len(ohlcv) < 210:
                continue

            df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df = calcular_indicadores(df)

            v = df.iloc[-2]
            prev = df.iloc[-3]
            prev2 = df.iloc[-4]

            precio = v["close"]
            par_limpio = symbol.replace(":USDT", "")
            prefijo_comm = etiqueta_commodity(par_limpio)

            adx_ok = v["adx"] > 18
            vol_ok = v["rvol"] >= 1.0

            vela_actual = df.iloc[-1]
            cuerpo_pct = ((vela_actual["close"] - vela_actual["open"]) / vela_actual["open"]) * 100
            rango_vela = vela_actual["high"] - vela_actual["low"]
            cierre_arriba = ((vela_actual["close"] - vela_actual["low"]) / rango_vela) >= 0.65 if rango_vela > 0 else False
            umbral_pump = 2.5 if timeframe == "15m" else 4.0

            if timeframe in ("15m", "1h") and cuerpo_pct >= umbral_pump and cierre_arriba and vela_actual["rvol"] >= 1.3:
                clave = f"{modo}_{timeframe}_{par_limpio}_PUMP"
                if not ya_alertado(historial, clave, 90):
                    precio_vivo = vela_actual["close"]
                    sl_pump = vela_actual["open"]
                    tp_pump = precio_vivo + (precio_vivo - sl_pump) * 1.5
                    msg = (
                        f"🚀 <b>ACTIVACIÓN DEL INDICADOR VELA EXPLOSIVA ({modo.upper()} {timeframe.upper()})</b>\n"
                        f"⚠️ <b>OPERACIÓN DE ALTO RIESGO</b>\n"
                        f"Par: <b>{prefijo_comm}{par_limpio}</b>\n"
                        f"Precio de entrada aproximada: <b>{precio_vivo:.6g}</b>\n"
                        f"Precio de venta aproximada: <b>{tp_pump:.6g}</b>\n"
                        f"Precio de salida aproximada: <b>{sl_pump:.6g}</b>"
                    )
                    alertas_bloque.append(msg)
                    historial[clave] = datetime.now(timezone.utc).isoformat()

            emas_bull = precio > v["ema200"] and v["ema10"] > v["ema30"] > v["ema55"]
            sqz_bull = v["sqz_val"] > 0 and v["sqz_val"] > prev["sqz_val"] and (prev["sqz_on"] or prev["sqz_val"] <= 0 or prev2["sqz_val"] <= 0)
            rsi_bull = 45 <= v["rsi"] <= 72

            if es_futuros:
                if emas_bull and sqz_bull and adx_ok and vol_ok and rsi_bull:
                    clave = f"futuros_{timeframe}_{par_limpio}_LONG"
                    if not ya_alertado(historial, clave, cooldown_min):
                        sl = precio - (v["atr"] * 1.5)
                        tp = precio + (v["atr"] * 3.0)
                        msg = (
                            f"🟢 <b>ACTIVACIÓN DEL INDICADOR FUTUROS LONG ({timeframe.upper()})</b>\n"
                            f"Par: <b>{prefijo_comm}{par_limpio}</b>\n"
                            f"Precio de entrada aproximada: <b>{precio:.6g}</b>\n"
                            f"Precio de venta aproximada: <b>{tp:.6g}</b>\n"
                            f"Precio de salida aproximada: <b>{sl:.6g}</b>"
                        )
                        alertas_bloque.append(msg)
                        historial[clave] = datetime.now(timezone.utc).isoformat()

            elif timeframe == "1h":
                liq_ok = detectar_liquidaciones_50x_100x(df)
                condicion_spot_1h = (emas_bull and sqz_bull and adx_ok and vol_ok and rsi_bull) or (
                    liq_ok and precio > v["ema30"] and v["sqz_val"] > prev["sqz_val"] and vol_ok and rsi_bull
                )

                if condicion_spot_1h:
                    clave = f"spot_1h_{par_limpio}_LONG"
                    if not ya_alertado(historial, clave, cooldown_min):
                        sl = precio - (v["atr"] * 1.5)
                        tp = precio + (v["atr"] * 3.0)
                        info_4h = obtener_contexto_4h(exchange, symbol)
                        msg = (
                            f"🟢 <b>ACTIVACIÓN DEL INDICADOR SPOT 1H</b>\n"
                            f"Par: <b>{prefijo_comm}{par_limpio}</b>\n"
                            f"Gráfico 4H: {info_4h}\n"
                            f"Precio de entrada aproximada: <b>{precio:.6g}</b>\n"
                            f"Precio de venta aproximada: <b>{tp:.6g}</b>\n"
                            f"Precio de salida aproximada: <b>{sl:.6g}</b>"
                        )
                        alertas_bloque.append(msg)
                        historial[clave] = datetime.now(timezone.utc).isoformat()
                else:
                    rebote_ema = precio > v["ema10"] and precio < v["ema200"]
                    rebote_sqz = v["sqz_val"] > prev["sqz_val"] and prev["sqz_val"] > prev2["sqz_val"] and prev2["sqz_val"] < 0
                    rebote_rsi = 30 <= v["rsi"] <= 55
                    rebote_vol = v["rvol"] >= 1.2

                    if rebote_ema and rebote_sqz and rebote_rsi and rebote_vol:
                        clave = f"spot_1h_{par_limpio}_REBOTE"
                        if not ya_alertado(historial, clave, cooldown_min):
                            sl = precio - (v["atr"] * 1.2)
                            tp = precio + (v["atr"] * 2.0)
                            info_4h = obtener_contexto_4h(exchange, symbol)
                            msg = (
                                f"🟡 <b>ACTIVACIÓN DEL INDICADOR REBOTE 1H</b>\n"
                                f"⚠️ <b>OPERACIÓN DE ALTO RIESGO</b>\n"
                                f"Par: <b>{prefijo_comm}{par_limpio}</b>\n"
                                f"Gráfico 4H: {info_4h}\n"
                                f"Precio de entrada aproximada: <b>{precio:.6g}</b>\n"
                                f"Precio de venta aproximada: <b>{tp:.6g}</b>\n"
                                f"Precio de salida aproximada: <b>{sl:.6g}</b>"
                            )
                            alertas_bloque.append(msg)
                            historial[clave] = datetime.now(timezone.utc).isoformat()

            if es_futuros:
                emas_bear = precio < v["ema200"] and v["ema10"] < v["ema30"] < v["ema55"]
                sqz_bear = v["sqz_val"] < 0 and v["sqz_val"] < prev["sqz_val"] and (prev["sqz_on"] or prev["sqz_val"] >= 0 or prev2["sqz_val"] >= 0)
                rsi_bear = 28 <= v["rsi"] <= 55

                if emas_bear and sqz_bear and adx_ok and vol_ok and rsi_bear:
                    clave = f"futuros_{timeframe}_{par_limpio}_SHORT"
                    if not ya_alertado(historial, clave, cooldown_min):
                        sl = precio + (v["atr"] * 1.5)
                        tp = precio - (v["atr"] * 3.0)
                        msg = (
                            f"🔴 <b>ACTIVACIÓN DEL INDICADOR FUTUROS SHORT ({timeframe.upper()})</b>\n"
                            f"Par: <b>{prefijo_comm}{par_limpio}</b>\n"
                            f"Precio de entrada aproximada: <b>{precio:.6g}</b>\n"
                            f"Precio de venta aproximada: <b>{tp:.6g}</b>\n"
                            f"Precio de salida aproximada: <b>{sl:.6g}</b>"
                        )
                        alertas_bloque.append(msg)
                        historial[clave] = datetime.now(timezone.utc).isoformat()

            time.sleep(0.30)
        except Exception as e:
            print(f"[{nombre_real}] Error analizando {symbol}: {e}")

    guardar_historial(historial)
    print(f"[{nombre_real}] Escaneo {modo} ({timeframe}) finalizado. Alertas: {len(alertas_bloque)}")
    return alertas_bloque

if __name__ == "__main__":
    for exch in ("bingx", "okx"):
        alertas_exch = []
        alertas_exch.extend(escanear_exchange(exch, "futuros", "15m"))
        alertas_exch.extend(escanear_exchange(exch, "futuros", "1h"))
        alertas_exch.extend(escanear_exchange(exch, "spot", "1h"))

        if alertas_exch:
            mensaje_actual = ""
            for bloque in alertas_exch:
                separador = "\n──────────────\n" if mensaje_actual else ""
                if len(mensaje_actual) + len(separador) + len(bloque) <= 3900:
                    mensaje_actual += separador + bloque
                else:
                    enviar_telegram(mensaje_actual)
                    mensaje_actual = bloque

            if mensaje_actual:
                enviar_telegram(mensaje_actual)
        else:
            print(f"[{exch.upper()}] Escaneo finalizado sin alertas nuevas.")
