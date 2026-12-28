import json
import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import ccxt
import numpy as np
import pandas as pd
import requests

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

HISTORIAL_FILE = "historial_alertas.json"
STATS_FILE = "estadisticas_diarias.json"
TZ_ARG = ZoneInfo("America/Argentina/Cordoba")

VOLUMEN_MIN_USDT = 500_000
TOP_VOLUMEN = 200
TOP_ALCISTAS = 15

MIS_MONEDAS = {
    "BTC",
    "ETH",
    "NEO",
    "ADA",
    "DOT",
    "XRP",
    "SOL",
    "LTC",
    "EDEN",
    "OPENEDEN",
}

TOKENS_EXCLUIR = {
    "GRIFFAIN",
    "WOTAMALAILE",
    "FIGHTID",
    "FOGO",
}

COMMODITIES_ICONOS = {
    "XAU": "🥇 ORO - ",
    "PAXG": "🥇 ORO - ",
    "GOLD": "🥇 ORO - ",
    "XAG": "🥈 PLATA - ",
    "SILVER": "🥈 PLATA - ",
    "WTI": "🛢️ PETRÓLEO - ",
    "USOIL": "🛢️ PETRÓLEO - ",
    "UKOIL": "🛢️ PETRÓLEO - ",
    "BRENT": "🛢️ PETRÓLEO - ",
    "OIL": "🛢️ PETRÓLEO - ",
    "CL": "🛢️ PETRÓLEO - ",
}


def cargar_json(ruta, default):
    if not os.path.exists(ruta):
        return default
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _fecha_reciente(valor_iso, ahora, limite):
    try:
        dt = datetime.fromisoformat(valor_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (ahora - dt) < limite
    except Exception:
        return False


def guardar_json(ruta, data):
    if ruta == HISTORIAL_FILE and isinstance(data, dict):
        ahora = datetime.now(timezone.utc)
        limite = timedelta(hours=48)
        data = {
            clave: valor_iso
            for clave, valor_iso in data.items()
            if _fecha_reciente(valor_iso, ahora, limite)
        }
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def ya_alertado(historial, clave, cooldown_min):
    ultimo_iso = historial.get(clave)
    if not ultimo_iso:
        return False
    try:
        ultimo_dt = datetime.fromisoformat(ultimo_iso)
        if ultimo_dt.tzinfo is None:
            ultimo_dt = ultimo_dt.replace(tzinfo=timezone.utc)
        ahora = datetime.now(timezone.utc)
        return (ahora - ultimo_dt) < timedelta(minutes=cooldown_min)
    except Exception:
        return False


def podar_historial(historial, horas=48):
    ahora = datetime.now(timezone.utc)
    limite = timedelta(hours=horas)
    limpio = {}
    for clave, valor_iso in historial.items():
        try:
            dt = datetime.fromisoformat(valor_iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if (ahora - dt) < limite:
                limpio[clave] = valor_iso
        except Exception:
            continue
    return limpio

def etiqueta_commodity(par_limpio):
    base = par_limpio.split("/")[0].upper()
    return COMMODITIES_ICONOS.get(base, "")


def enviar_telegram(mensaje):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Faltan TELEGRAM_TOKEN o TELEGRAM_CHAT_ID en variables de entorno.")
        return
    url = "https://api.telegram.org" + chr(47) + "bot" + str(TELEGRAM_TOKEN) + "/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": mensaje,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=15)
        if resp.status_code == 200:
            print("Mensaje enviado a Telegram correctamente.")
        else:
            print(f"Error HTTP Telegram ({resp.status_code}): {resp.text}")
    except Exception as e:
        print(f"Error enviando a Telegram: {e}")


def crear_exchange(nombre_real, es_futuros=True):
    headers_navegador = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    }
    if nombre_real == "bingx":
        return ccxt.bingx({
            "enableRateLimit": True,
            "headers": headers_navegador,
            "options": {"defaultType": "swap" if es_futuros else "spot"},
        })
    return None
    
def obtener_top_pares(exchange):
    tickers = exchange.fetch_tickers()
    candidatos = []
    alcistas = []
    commodities = []
    favoritas_presentes = []

    for symbol, t in tickers.items():
        if not symbol.endswith("/USDT:USDT"):
            continue
        base = symbol.split("/")[0].upper()
        if base in TOKENS_EXCLUIR:
            continue

        vol_quote = float(t.get("quoteVolume") or 0.0)
        pct = float(t.get("percentage") or 0.0)

        if base in MIS_MONEDAS:
            favoritas_presentes.append(symbol)

        if base in COMMODITIES_ICONOS and vol_quote >= 500_000:
            commodities.append(symbol)

        if vol_quote >= VOLUMEN_MIN_USDT:
            candidatos.append((symbol, vol_quote))
            if 5.0 <= pct <= 35.0:
                alcistas.append((symbol, pct))

    candidatos.sort(key=lambda x: x[1], reverse=True)
    alcistas.sort(key=lambda x: x[1], reverse=True)

    lista_final = []
    vistos = set()

    for sym in [x[0] for x in candidatos[:TOP_VOLUMEN]]:
        if sym not in vistos:
            vistos.add(sym)
            lista_final.append(sym)

    for sym in commodities:
        if sym not in vistos:
            vistos.add(sym)
            lista_final.append(sym)

    for sym in [x[0] for x in alcistas[:TOP_ALCISTAS]]:
        if sym not in vistos:
            vistos.add(sym)
            lista_final.append(sym)

    for sym in favoritas_presentes:
        if sym not in vistos:
            vistos.add(sym)
            lista_final.append(sym)

    return lista_final


def obtener_velas_seguro(exchange, symbol, timeframe="15m", limit=230):
    for intento in range(2):
        try:
            return exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        except Exception:
            if intento == 0:
                time.sleep(0.4)
    return []


def calcular_indicadores(df):
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df["ema10"] = df["close"].ewm(span=10, adjust=False).mean()
    df["ema30"] = df["close"].ewm(span=30, adjust=False).mean()
    df["ema55"] = df["close"].ewm(span=55, adjust=False).mean()
    df["ema200"] = df["close"].ewm(span=200, adjust=False).mean()

    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    df["rsi"] = (100 - (100 / (1 + rs))).fillna(50.0)

    high_low = df["high"] - df["low"]
    high_close = (df["high"] - df["close"].shift(1)).abs()
    low_close = (df["low"] - df["close"].shift(1)).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()

    up_move = df["high"].diff()
    down_move = -df["low"].diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    plus_di = 100 * (pd.Series(plus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / df["atr"].replace(0, np.nan))
    minus_di = 100 * (pd.Series(minus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / df["atr"].replace(0, np.nan))
    dx = ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)) * 100
    df["adx"] = dx.ewm(alpha=1 / 14, adjust=False).mean().fillna(0.0)

    vol_sma = df["volume"].rolling(20).mean().replace(0, np.nan)
    df["rvol"] = (df["volume"] / vol_sma).fillna(0.0)

    bb_basis = df["close"].rolling(20).mean()
    bb_dev = 2.0 * df["close"].rolling(20).std(ddof=0)
    bb_upper = bb_basis + bb_dev
    bb_lower = bb_basis - bb_dev

    kc_basis = df["close"].rolling(20).mean()
    kc_range = tr.rolling(20).mean() * 1.5
    kc_upper = kc_basis + kc_range
    kc_lower = kc_basis - kc_range

    df["sqz_on"] = (bb_lower > kc_lower) & (bb_upper < kc_upper)

    highest_h = df["high"].rolling(20).max()
    lowest_l = df["low"].rolling(20).min()
    avg_hl = (highest_h + lowest_l) / 2.0
    osc_src = df["close"] - ((avg_hl + bb_basis) / 2.0)

    x = np.arange(20, dtype=float)
    x_mean = x.mean()
    x_var = ((x - x_mean) ** 2).sum()

    def linreg_last(arr):
        y = np.asarray(arr, dtype=float)
        if np.isnan(y).any():
            return np.nan
        slope = ((x - x_mean) * (y - y.mean())).sum() / x_var
        intercept = y.mean() - slope * x_mean
        return intercept + slope * 19.0

    df["sqz_val"] = osc_src.rolling(20).apply(linreg_last, raw=True).fillna(0.0)
    return df


def es_grafico_electrocardiograma(df):
    recientes = df.iloc[-25:-1]
    if len(recientes) < 20:
        return False

    rango = (recientes["high"] - recientes["low"]).replace(0, np.nan)
    cuerpo = (recientes["close"] - recientes["open"]).abs()
    cuerpo_ratio = (cuerpo / rango).fillna(0.0)

    mecha_sup = recientes["high"] - recientes[["open", "close"]].max(axis=1)
    mecha_inf = recientes[["open", "close"]].min(axis=1) - recientes["low"]
    doble_absorcion = (((mecha_sup / rango) >= 0.25) & ((mecha_inf / rango) >= 0.25)).sum()

    return (cuerpo_ratio.mean() < 0.35) or (doble_absorcion >= 8)


def posicionamiento_ok(exchange, symbol, lado):
    try:
        fr_info = exchange.fetch_funding_rate(symbol)
        funding = fr_info.get("fundingRate")
        if funding is not None:
            funding = float(funding)
            if lado == "LONG" and funding >= 0.0005:
                print(f"Descartada {symbol} (LONG): funding alto ({funding * 100:.4f}%)")
                return False
            if lado == "SHORT" and funding <= -0.0005:
                print(f"Descartada {symbol} (SHORT): funding negativo ({funding * 100:.4f}%)")
                return False
    except Exception:
        pass

    try:
        oi_info = exchange.fetch_open_interest(symbol)
        oi_val = oi_info.get("openInterestValue")
        if oi_val is not None and float(oi_val) < 500_000:
            print(f"Descartada {symbol} ({lado}): open interest bajo ({float(oi_val):.0f} USDT)")
            return False
    except Exception:
        pass

    return True
def registrar_operacion(stats, exchange_name, symbol, par_limpio, tipo, lado, timeframe, entrada, tp, sl):
    ahora_arg = datetime.now(TZ_ARG)
    fecha_hoy = ahora_arg.strftime("%Y-%m-%d")
    if stats.get("fecha_activa") != fecha_hoy:
        stats["fecha_activa"] = fecha_hoy
        stats["operaciones"] = []

    riesgo_pct = abs(entrada - sl) / entrada * 100 if entrada else 0.0
    stats.setdefault("operaciones", []).append({
        "exchange": exchange_name,
        "symbol": symbol,
        "par": par_limpio,
        "tipo": tipo,
        "lado": lado,
        "timeframe": timeframe,
        "entrada": float(entrada),
        "tp": float(tp),
        "sl": float(sl),
        "riesgo_pct": float(riesgo_pct),
        "ts_entrada": int(time.time() * 1000),
        "estado": "EN_CURSO",
        "max_favor_pct": 0.0,
    })


def evaluar_operaciones_del_dia(stats):
    ops = stats.get("operaciones", [])
    if not ops:
        return

    exchanges_cache = {}
    tickers_cache = {}

    for op in ops:
        if op.get("estado") != "EN_CURSO" or op.get("exchange") != "bingx":
            continue

        exch_name = op["exchange"]
        if exch_name not in exchanges_cache:
            try:
                ex = crear_exchange(exch_name, True)
                if ex:
                    exchanges_cache[exch_name] = ex
                    tickers_cache[exch_name] = ex.fetch_tickers()
            except Exception as e:
                print(f"Error cargando tickers para stats en {exch_name}: {e}")
                continue

        ex = exchanges_cache.get(exch_name)
        if not ex:
            continue

        try:
            symbol = op["symbol"]
            tf = op.get("timeframe", "15m")
            entrada = float(op["entrada"])
            tp = float(op["tp"])
            sl = float(op["sl"])
            lado = op["lado"]
            ts_entrada = int(op.get("ts_entrada", 0))
            umbral_bien = max(1.0, float(op.get("riesgo_pct", 1.5)))

            ohlcv = obtener_velas_seguro(ex, symbol, timeframe=tf, limit=96)
            velas_validas = [c for c in ohlcv if int(c[0]) >= ts_entrada - 60_000]

            max_favor = float(op.get("max_favor_pct", 0.0))
            for c in velas_validas:
                high_c = float(c[2])
                low_c = float(c[3])

                if lado == "LONG":
                    avance = ((high_c - entrada) / entrada) * 100
                    if avance > max_favor:
                        max_favor = avance
                    if high_c >= tp:
                        op["estado"] = "TP"
                        break
                    if low_c <= sl:
                        op["estado"] = "ARRANCO_BIEN" if max_favor >= umbral_bien else "SL"
                        break
                else:
                    avance = ((entrada - low_c) / entrada) * 100
                    if avance > max_favor:
                        max_favor = avance
                    if low_c <= tp:
                        op["estado"] = "TP"
                        break
                    if high_c >= sl:
                        op["estado"] = "ARRANCO_BIEN" if max_favor >= umbral_bien else "SL"
                        break

            if op["estado"] == "EN_CURSO":
                ticker = tickers_cache.get(exch_name, {}).get(symbol, {})
                ultimo = float(ticker.get("last") or entrada)
                avance_actual = (
                    ((ultimo - entrada) / entrada) * 100
                    if lado == "LONG"
                    else ((entrada - ultimo) / entrada) * 100
                )
                if avance_actual > max_favor:
                    max_favor = avance_actual
                op["en_positivo"] = avance_actual > 0

            op["max_favor_pct"] = round(max_favor, 2)
        except Exception as e:
            print(f"Error evaluando operación {op.get('par')}: {e}")


def verificar_y_enviar_reporte_diario(stats):
    ahora_arg = datetime.now(TZ_ARG)
    fecha_hoy = ahora_arg.strftime("%Y-%m-%d")
    if ahora_arg.hour != 23 or ahora_arg.minute < 30:
        return
    if stats.get("ultimo_reporte") == fecha_hoy:
        return

    ops = [op for op in stats.get("operaciones", []) if op.get("exchange") == "bingx"]
    total = len(ops)
    if total == 0:
        stats["ultimo_reporte"] = fecha_hoy
        return

    c_15m = sum(1 for o in ops if o.get("timeframe") == "15m")
    c_1h = sum(1 for o in ops if o.get("timeframe") == "1h")
    c_long = sum(1 for o in ops if o.get("tipo") == "LONG")
    c_short = sum(1 for o in ops if o.get("tipo") == "SHORT")
    c_pump = sum(1 for o in ops if o.get("tipo") == "VELA EXPLOSIVA")

    tp_cnt = sum(1 for o in ops if o.get("estado") == "TP")
    bien_cnt = sum(1 for o in ops if o.get("estado") == "ARRANCO_BIEN")
    sl_cnt = sum(1 for o in ops if o.get("estado") == "SL")
    curso_ops = [o for o in ops if o.get("estado") == "EN_CURSO"]
    curso_cnt = len(curso_ops)
    curso_pos = sum(1 for o in curso_ops if o.get("en_positivo"))

    efectividad = ((tp_cnt + bien_cnt + curso_pos) / total) * 100 if total else 0.0
    mejor = max(ops, key=lambda o: float(o.get("max_favor_pct", 0.0)))

    msg = (
        f"📊 <b>RESUMEN ESTADÍSTICO DIARIO ({fecha_hoy})</b>\n"
        f"🕒 Cierre de jornada (00:00 hs)\n\n"
        f"📌 <b>Total de señales emitidas:</b> {total}\n"
        f"• Futuros 15M: {c_15m} | Futuros 1H: {c_1h}\n"
        f"• Long: {c_long} | Short: {c_short} | Vela Explosiva: {c_pump}\n\n"
        f"🎯 <b>Comportamiento real de las señales:</b>\n"
        f"✅ TP completo alcanzado: <b>{tp_cnt}</b>\n"
        f"🟢 Arrancó bien (+1R / ≥1% a favor): <b>{bien_cnt}</b>\n"
        f"❌ SL directo (sin avance): <b>{sl_cnt}</b>\n"
        f"⏳ En curso recientes: <b>{curso_cnt}</b> ({curso_pos} en positivo)\n\n"
        f"📈 <b>Efectividad direccional real:</b> {efectividad:.1f}%\n"
        f"🏆 <b>Mejor avance:</b> {mejor['par']} ({mejor['lado']} {mejor['timeframe'].upper()}) +{float(mejor.get('max_favor_pct', 0.0)):.2f}%"
    )

    enviar_telegram(msg)
    stats["ultimo_reporte"] = fecha_hoy
    stats["operaciones"] = []
    
def escanear_futuros(nombre_real, timeframe, stats):
    cooldown_min = 180 if timeframe == "15m" else 240

    print(f"Escaneando {nombre_real.upper()} - FUTUROS ({timeframe})...")
    try:
        exchange = crear_exchange(nombre_real, True)
        if not exchange:
            return []
        top_pares = obtener_top_pares(exchange)
    except Exception as e:
        print(f"Sin acceso a {nombre_real} (futuros {timeframe}): {e}")
        return []

    historial = cargar_json(HISTORIAL_FILE, {})
    alertas_bloque = []

    for symbol in top_pares:
        try:
            ohlcv = obtener_velas_seguro(exchange, symbol, timeframe=timeframe, limit=230)
            if not ohlcv or len(ohlcv) < 210:
                continue

            df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df = calcular_indicadores(df)

            par_limpio = symbol.replace(":USDT", "")
            base = par_limpio.split("/")[0].upper()
            es_fav = base in MIS_MONEDAS
            cooldown_par = (45 if timeframe == "15m" else 55) if es_fav else cooldown_min

            prefijo_comm = etiqueta_commodity(par_limpio)
            if not prefijo_comm and not es_fav and es_grafico_electrocardiograma(df):
                continue

            v = df.iloc[-2]
            prev = df.iloc[-3]
            prev2 = df.iloc[-4]

            precio = v["close"]
            cuerpo_v_pct = abs(v["close"] - v["open"]) / v["open"] * 100
            max_dist_ema10 = 1.5 if timeframe == "15m" else 2.5
            no_extendida = (
                (abs(precio - v["ema10"]) / v["ema10"] * 100) <= max_dist_ema10
                and cuerpo_v_pct <= max_dist_ema10
            )
            adx_ok = v["adx"] > 15 and v["adx"] > prev["adx"]
            rvol_min = 0.65 if es_fav else 0.9
            vol_ok = v["rvol"] >= rvol_min

            vela_actual = df.iloc[-1]
            cuerpo_pct = ((vela_actual["close"] - vela_actual["open"]) / vela_actual["open"]) * 100
            rango_vela = vela_actual["high"] - vela_actual["low"]
            cierre_arriba = (
                ((vela_actual["close"] - vela_actual["low"]) / rango_vela) >= 0.65
                if rango_vela > 0
                else False
            )
            umbral_pump = 2.5 if timeframe == "15m" else 4.0

            if timeframe in ("15m", "1h") and cuerpo_pct >= umbral_pump and cierre_arriba and vela_actual["rvol"] >= 1.3:
                clave = f"futuros_{timeframe}_{par_limpio}_PUMP"
                if not ya_alertado(historial, clave, 90) and posicionamiento_ok(exchange, symbol, "LONG"):
                    precio_vivo = vela_actual["close"]
                    mitad_cuerpo = (precio_vivo - vela_actual["open"]) * 0.5
                    sl_dist_pct = min(max(mitad_cuerpo / precio_vivo, 0.018), 0.030)
                    sl_pump = precio_vivo * (1 - sl_dist_pct)
                    tp_pump = precio_vivo * (1 + 0.020)
                    msg = (
                        f"🚀 <b>ACTIVACIÓN DEL INDICADOR VELA EXPLOSIVA (FUTUROS {timeframe.upper()})</b>\n"
                        f"⚠️ <b>OPERACIÓN DE ALTO RIESGO</b>\n"
                        f"Par: <b>{prefijo_comm}{par_limpio}</b>\n"
                        f"Precio de entrada aproximada: <b>{precio_vivo:.6g}</b>\n"
                        f"TP-GANANCIA precio venta: <b>{tp_pump:.6g}</b>\n"
                        f"SL- Precio Perdida Controlada: <b>{sl_pump:.6g}</b>"
                    )
                    alertas_bloque.append(msg)
                    historial[clave] = datetime.now(timezone.utc).isoformat()
                    registrar_operacion(
                        stats, nombre_real, symbol, par_limpio,
                        "VELA EXPLOSIVA", "LONG", timeframe, precio_vivo, tp_pump, sl_pump
                    )

            emas_bull = (
                precio > v["ema10"] and v["ema10"] > v["ema30"]
                if es_fav
                else precio > v["ema200"] and precio > v["ema10"] and v["ema10"] > v["ema30"]
            )
            sqz_bull = (
                v["sqz_val"] > prev["sqz_val"]
                if es_fav
                else v["sqz_val"] > prev["sqz_val"] and prev["sqz_val"] <= prev2["sqz_val"]
            )
            rsi_bull = 45 <= v["rsi"] <= 72

            if emas_bull and sqz_bull and adx_ok and vol_ok and rsi_bull and no_extendida:
                clave = f"futuros_{timeframe}_{par_limpio}_LONG"
                if not ya_alertado(historial, clave, cooldown_par) and posicionamiento_ok(exchange, symbol, "LONG"):
                    sl_dist_pct = min(max((v["atr"] * 1.5) / precio, 0.018), 0.028)
                    sl = precio * (1 - sl_dist_pct)
                    tp = precio * (1 + 0.020)
                    msg = (
                        f"🟢 <b>ACTIVACIÓN DEL INDICADOR FUTUROS LONG ({timeframe.upper()})</b>\n"
                        f"Par: <b>{prefijo_comm}{par_limpio}</b>\n"
                        f"Precio de entrada aproximada: <b>{precio:.6g}</b>\n"
                        f"TP-GANANCIA precio venta: <b>{tp:.6g}</b>\n"
                        f"SL- Precio Perdida Controlada: <b>{sl:.6g}</b>"
                    )
                    alertas_bloque.append(msg)
                    historial[clave] = datetime.now(timezone.utc).isoformat()
                    registrar_operacion(
                        stats, nombre_real, symbol, par_limpio,
                        "LONG", "LONG", timeframe, precio, tp, sl
                    )

            emas_bear = (
                precio < v["ema10"] and v["ema10"] < v["ema30"]
                if es_fav
                else precio < v["ema200"] and precio < v["ema10"] and v["ema10"] < v["ema30"]
            )
            sqz_bear = (
                v["sqz_val"] < prev["sqz_val"]
                if es_fav
                else v["sqz_val"] < prev["sqz_val"] and prev["sqz_val"] >= prev2["sqz_val"]
            )
            rsi_bear = 28 <= v["rsi"] <= 55

            if emas_bear and sqz_bear and adx_ok and vol_ok and rsi_bear and no_extendida:
                clave = f"futuros_{timeframe}_{par_limpio}_SHORT"
                if not ya_alertado(historial, clave, cooldown_par) and posicionamiento_ok(exchange, symbol, "SHORT"):
                    sl_dist_pct = min(max((v["atr"] * 1.5) / precio, 0.018), 0.028)
                    sl = precio * (1 + sl_dist_pct)
                    tp = precio * (1 - 0.020)
                    msg = (
                        f"🔴 <b>ACTIVACIÓN DEL INDICADOR FUTUROS SHORT ({timeframe.upper()})</b>\n"
                        f"Par: <b>{prefijo_comm}{par_limpio}</b>\n"
                        f"Precio de entrada aproximada: <b>{precio:.6g}</b>\n"
                        f"TP-GANANCIA precio venta: <b>{tp:.6g}</b>\n"
                        f"SL- Precio Perdida Controlada: <b>{sl:.6g}</b>"
                    )
                    alertas_bloque.append(msg)
                    historial[clave] = datetime.now(timezone.utc).isoformat()
                    registrar_operacion(
                        stats, nombre_real, symbol, par_limpio,
                        "SHORT", "SHORT", timeframe, precio, tp, sl
                    )

            time.sleep(0.20)
        except Exception as e:
            print(f"[{nombre_real}] Error analizando {symbol}: {e}")

    guardar_json(HISTORIAL_FILE, historial)
    print(f"[{nombre_real}] Escaneo FUTUROS ({timeframe}) finalizado. Alertas: {len(alertas_bloque)}")
    return alertas_bloque


def escanear_giro_btc(nombre_real, timeframe):
    symbol = "BTC/USDT:USDT"
    try:
        exchange = crear_exchange(nombre_real, True)
        if not exchange:
            return []
        ohlcv = obtener_velas_seguro(exchange, symbol, timeframe=timeframe, limit=230)
        if not ohlcv or len(ohlcv) < 35:
            return []

        df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df = calcular_indicadores(df)
    except Exception as e:
        print(f"[{nombre_real}] Error leyendo BTC ({timeframe}): {e}")
        return []

    historial = cargar_json(HISTORIAL_FILE, {})
    alertas_btc = []

    v_viva = df.iloc[-1]
    v = df.iloc[-2]
    prev = df.iloc[-3]

    umbral_brusco = 0.6 if timeframe == "15m" else 1.0
    var_viva = ((v_viva["close"] - v_viva["open"]) / v_viva["open"]) * 100
    var_cerrada = ((v["close"] - v["open"]) / v["open"]) * 100

    # 1. Giro brusco (vela viva o última cerrada con volumen)
    if abs(var_viva) >= umbral_brusco and v_viva["rvol"] >= 1.3:
        var_brusca = var_viva
        precio_brusco = v_viva["close"]
    elif abs(var_cerrada) >= umbral_brusco and v["rvol"] >= 1.3:
        var_brusca = var_cerrada
        precio_brusco = v["close"]
    else:
        var_brusca = None
        precio_brusco = None

    if var_brusca is not None:
        if var_brusca < 0:
            clave = f"btc_giro_{timeframe}_BRUSCO_BAJA"
            if not ya_alertado(historial, clave, 45):
                msg = (
                    f"🚨 <b>BTC GIRANDO A LA BAJA BRUSCAMENTE ({timeframe.upper()})</b>\n"
                    f"Precio actual: <b>{precio_brusco:.6g}</b> ({var_brusca:+.2f}%)\n"
                    f"🛑 <b>Evaluar cerrar LONGs y velas explosivas abiertas a 5x</b> o pasar el SL a entrada si ya avanzaron."
                )
                alertas_btc.append(msg)
                historial[clave] = datetime.now(timezone.utc).isoformat()
        else:
            clave = f"btc_giro_{timeframe}_BRUSCO_ALZA"
            if not ya_alertado(historial, clave, 45):
                msg = (
                    f"🚨 <b>BTC GIRANDO AL ALZA BRUSCAMENTE ({timeframe.upper()})</b>\n"
                    f"Precio actual: <b>{precio_brusco:.6g}</b> ({var_brusca:+.2f}%)\n"
                    f"🛑 <b>Evaluar cerrar SHORTs abiertos a 5x</b> o pasar el SL a entrada si ya avanzaron."
                )
                alertas_btc.append(msg)
                historial[clave] = datetime.now(timezone.utc).isoformat()

    # 2. Cambio normal (cruce de EMA10 y EMA30 en última vela cerrada)
    cruce_baja = v["ema10"] < v["ema30"] and prev["ema10"] >= prev["ema30"]
    cruce_alza = v["ema10"] > v["ema30"] and prev["ema10"] <= prev["ema30"]

    if cruce_baja:
        clave = f"btc_giro_{timeframe}_NORMAL_BAJA"
        if not ya_alertado(historial, clave, 90):
            msg = (
                f"🧭 <b>BTC CAMBIANDO A LA BAJA ({timeframe.upper()})</b>\n"
                f"Precio actual: <b>{v['close']:.6g}</b> ({var_cerrada:+.2f}%)\n"
                f"⚠️ <b>Precaución:</b> si tenés <b>LONGs o velas explosivas abiertas a 5x</b>, ajustá el SL o protegé ganancias."
            )
            alertas_btc.append(msg)
            historial[clave] = datetime.now(timezone.utc).isoformat()
    elif cruce_alza:
        clave = f"btc_giro_{timeframe}_NORMAL_ALZA"
        if not ya_alertado(historial, clave, 90):
            msg = (
                f"🧭 <b>BTC CAMBIANDO AL ALZA ({timeframe.upper()})</b>\n"
                f"Precio actual: <b>{v['close']:.6g}</b> ({var_cerrada:+.2f}%)\n"
                f"⚠️ <b>Precaución:</b> si tenés <b>SHORTs abiertos a 5x</b>, ajustá el SL o protegé ganancias."
            )
            alertas_btc.append(msg)
            historial[clave] = datetime.now(timezone.utc).isoformat()

    guardar_json(HISTORIAL_FILE, historial)
    return alertas_btc

if __name__ == "__main__":
    stats = cargar_json(
        STATS_FILE,
        {
            "fecha_activa": datetime.now(TZ_ARG).strftime("%Y-%m-%d"),
            "ultimo_reporte": "",
            "operaciones": [],
        },
    )
    evaluar_operaciones_del_dia(stats)

    alertas_exch = []
    alertas_exch.extend(escanear_giro_btc("bingx", "15m"))
    alertas_exch.extend(escanear_giro_btc("bingx", "1h"))
    alertas_exch.extend(escanear_futuros("bingx", "15m", stats))
    alertas_exch.extend(escanear_futuros("bingx", "1h", stats))

    if alertas_exch:
        for bloque in alertas_exch:
            enviar_telegram(bloque)
            time.sleep(0.5)
    else:
        print("[BINGX] Escaneo finalizado sin alertas nuevas.")

    evaluar_operaciones_del_dia(stats)
    verificar_y_enviar_reporte_diario(stats)
    guardar_json(STATS_FILE, stats)

