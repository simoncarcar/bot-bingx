import os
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
STATS_FILE = "estadisticas_diarias.json"
TZ_ARG = timezone(timedelta(hours=-3))
MIS_MONEDAS = ["BTC", "ETH", "NEO", "ADA", "DOT", "XRP", "SOL", "LINK", "EDEN", "OPENEDEN"]
TOKENS_EXCLUIR = ("GRIFFAIN", "WOTAMALAILE", "FIGHTID", "FOGO")
VOLUMEN_MIN_USDT = 5000000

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

def cargar_json(ruta, defecto):
    if os.path.exists(ruta):
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return defecto
    return defecto

def guardar_json(ruta, datos):
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, indent=2)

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

def es_grafico_electrocardiograma(df):
    ventana = df.iloc[-26:-2]
    if len(ventana) < 20:
        return False

    rango = ventana["high"] - ventana["low"]
    validas = rango > 0
    if validas.sum() < 15:
        return True

    r = rango[validas]
    o = ventana["open"][validas]
    c = ventana["close"][validas]
    h = ventana["high"][validas]
    l = ventana["low"][validas]

    cuerpo_ratio = (c - o).abs() / r
    mecha_sup_ratio = (h - np.maximum(o, c)) / r
    mecha_inf_ratio = (np.minimum(o, c) - l) / r

    doble_absorcion = ((mecha_sup_ratio >= 0.25) & (mecha_inf_ratio >= 0.25)).sum()

    if cuerpo_ratio.mean() < 0.35 or doble_absorcion >= 8:
        return True

    return False

def posicionamiento_ok(exchange, symbol, lado):
    try:
        if exchange.has.get("fetchFundingRate"):
            fr_data = exchange.fetch_funding_rate(symbol)
            fr = fr_data.get("fundingRate")
            if fr is not None:
                fr_val = float(fr)
                if lado == "LONG" and fr_val >= 0.0005:
                    print(f"Descartada {symbol} ({lado}): funding muy cargado ({fr_val * 100:.4f}%)")
                    return False
                if lado == "SHORT" and fr_val <= -0.0005:
                    print(f"Descartada {symbol} ({lado}): funding muy cargado ({fr_val * 100:.4f}%)")
                    return False
    except Exception as e:
        print(f"Funding no disponible en {symbol}: {e}")

    try:
        if exchange.has.get("fetchOpenInterest"):
            oi_data = exchange.fetch_open_interest(symbol)
            oi_val = oi_data.get("openInterestValue")
            if oi_val is not None and float(oi_val) < 500000:
                print(f"Descartada {symbol} ({lado}): open interest bajo ({float(oi_val):.0f} USDT)")
                return False
    except Exception:
        pass

    return True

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

def es_token_excluido(symbol):
    base = symbol.split("/")[0].upper()
    if base in MIS_MONEDAS:
        return False
    return any(tag in base for tag in TOKENS_EXCLUIR)

def crear_exchange(nombre_real, es_futuros=True):
    headers_navegador = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    }
    if nombre_real == "bingx":
        return ccxt.bingx({
            "enableRateLimit": True,
            "headers": headers_navegador,
            "options": {"defaultType": "swap" if es_futuros else "spot"},
        })
    elif nombre_real == "bybit":
        return ccxt.bybit({
            "enableRateLimit": True,
            "headers": headers_navegador,
            "options": {"defaultType": "linear" if es_futuros else "spot"},
        })

def obtener_top_pares(exchange):
    tickers = exchange.fetch_tickers()
    pares_vol = []
    pares_gainers = []
    commodities_encontrados = []
    prefijos_excluir = ("NCSK", "NCFX", "NCID")
    monedas_estables = ("USDC/USDT", "FDUSD/USDT", "TUSD/USDT", "USDP/USDT", "BUSD/USDT", "DAI/USDT", "EUR/USDT")

    for symbol, data in tickers.items():
        if symbol.startswith(prefijos_excluir) or symbol.startswith(monedas_estables):
            continue
        if not symbol.endswith("/USDT:USDT"):
            continue
        if es_token_excluido(symbol):
            continue

        vol = float(data.get("quoteVolume") or 0)

        if es_commodity_permitido(symbol):
            if vol > 500 or symbol.startswith("NCCO"):
                commodities_encontrados.append(symbol)
            continue
        elif symbol.startswith("NCCO"):
            continue

        if vol < VOLUMEN_MIN_USDT:
            continue

        pares_vol.append((symbol, vol))

        pct = data.get("percentage")
        if pct is None and data.get("open") and data.get("last") and float(data["open"]) > 0:
            pct = ((float(data["last"]) - float(data["open"])) / float(data["open"])) * 100
        if pct is not None and 5.0 < float(pct) <= 35.0:
            pares_gainers.append((symbol, float(pct)))

    pares_vol.sort(key=lambda item: item.__getitem__(1), reverse=True)
    lista_final = [p.__getitem__(0) for p in pares_vol[:120]]

    for sym_c in commodities_encontrados:
        if sym_c not in lista_final:
            lista_final.append(sym_c)

    pares_gainers.sort(key=lambda item: item.__getitem__(1), reverse=True)
    for sym_g, _ in pares_gainers[:15]:
        if sym_g not in lista_final:
            lista_final.append(sym_g)

    for moneda in MIS_MONEDAS:
        simbolo_obj = f"{moneda}/USDT:USDT"
        if simbolo_obj in tickers and simbolo_obj not in lista_final:
            lista_final.append(simbolo_obj)

    return lista_final
def registrar_operacion(stats, exch, symbol, par_limpio, tipo, lado, timeframe, entrada, tp, sl):
    hoy_str = datetime.now(TZ_ARG).strftime("%Y-%m-%d")
    if stats.get("fecha_activa") != hoy_str and "operaciones" not in stats:
        stats["fecha_activa"] = hoy_str
        stats["operaciones"] = []

    riesgo_pct = (abs(float(entrada) - float(sl)) / float(entrada)) * 100 if float(entrada) > 0 else 1.0
    stats.setdefault("operaciones", []).append({
        "fecha": hoy_str,
        "ts_entrada": int(time.time() * 1000) - 60000,
        "exchange": exch,
        "symbol": symbol,
        "par": par_limpio,
        "tipo": tipo,
        "lado": lado,
        "timeframe": timeframe.upper(),
        "entrada": float(entrada),
        "tp": float(tp),
        "sl": float(sl),
        "riesgo_pct": riesgo_pct,
        "estado": "EN_CURSO",
        "max_pct": 0.0,
        "actual_pct": 0.0,
    })

def evaluar_operaciones_del_dia(stats):
    ops = stats.get("operaciones", [])
    if not ops:
        return

    exchanges_cache = {}
    tickers_cache = {}

    for exch_name in set(op["exchange"] for op in ops):
        try:
            ex = crear_exchange(exch_name, True)
            exchanges_cache[exch_name] = ex
            tickers_cache[exch_name] = ex.fetch_tickers()
        except Exception as e:
            print(f"Error cargando tickers para stats en {exch_name}: {e}")

    for op in ops:
        if op["estado"] != "EN_CURSO":
            continue
        exch_name = op["exchange"]
        sym = op["symbol"]
        entrada = op["entrada"]
        tp = op["tp"]
        sl = op["sl"]
        ts_ent = op.get("ts_entrada", 0)
        umbral_bien = max(1.0, op.get("riesgo_pct", 1.0))
        es_short = op.get("lado") == "SHORT"

        try:
            tk = tickers_cache.get(exch_name, {}).get(sym)
            precio_actual = float(tk["last"]) if tk and tk.get("last") else entrada
            high_ref = precio_actual
            low_ref = precio_actual

            ex = exchanges_cache.get(exch_name)
            if ex:
                velas = obtener_velas_seguro(ex, sym, timeframe="15m", limit=6)
                velas_validas = [v for v in (velas or []) if v[0] + 900000 >= ts_ent]
                if velas_validas:
                    high_ref = max(max(v[2] for v in velas_validas), precio_actual)
                    low_ref = min(min(v[3] for v in velas_validas), precio_actual)

            if not es_short:
                op["actual_pct"] = ((precio_actual - entrada) / entrada) * 100
                max_gain = ((high_ref - entrada) / entrada) * 100
                if max_gain > op.get("max_pct", 0.0):
                    op["max_pct"] = max_gain

                if high_ref >= tp:
                    op["estado"] = "ACIERTO"
                    op["actual_pct"] = ((tp - entrada) / entrada) * 100
                elif low_ref <= sl:
                    op["estado"] = "ARRANCO_BIEN" if op.get("max_pct", 0.0) >= umbral_bien else "FALLIDA"
                    op["actual_pct"] = ((sl - entrada) / entrada) * 100
            else:
                op["actual_pct"] = ((entrada - precio_actual) / entrada) * 100
                max_gain = ((entrada - low_ref) / entrada) * 100
                if max_gain > op.get("max_pct", 0.0):
                    op["max_pct"] = max_gain

                if low_ref <= tp:
                    op["estado"] = "ACIERTO"
                    op["actual_pct"] = ((entrada - tp) / entrada) * 100
                elif high_ref >= sl:
                    op["estado"] = "ARRANCO_BIEN" if op.get("max_pct", 0.0) >= umbral_bien else "FALLIDA"
                    op["actual_pct"] = ((entrada - sl) / entrada) * 100
        except Exception as e:
            print(f"Error evaluando operación {op['par']}: {e}")

def verificar_y_enviar_reporte_diario(stats):
    ahora_arg = datetime.now(TZ_ARG)
    hoy_str = ahora_arg.strftime("%Y-%m-%d")

    fecha_activa = stats.get("fecha_activa", hoy_str)
    ultimo_reporte = stats.get("ultimo_reporte", "")

    es_cierre_noche = (ahora_arg.hour == 23 and ahora_arg.minute >= 30 and ultimo_reporte != hoy_str)
    cambio_de_dia = (fecha_activa != hoy_str and ultimo_reporte != fecha_activa)

    if not (es_cierre_noche or cambio_de_dia):
        if fecha_activa != hoy_str:
            stats["fecha_activa"] = hoy_str
            stats["operaciones"] = []
        return

    fecha_reportar = hoy_str if es_cierre_noche else fecha_activa
    ops_dia = [op for op in stats.get("operaciones", []) if op.get("fecha") == fecha_reportar]

    total = len(ops_dia)
    if total == 0:
        msg = (
            f"📊 <b>RESUMEN ESTADÍSTICO DIARIO ({fecha_reportar})</b>\n"
            f"🕒 Cierre de jornada (00:00 hs)\n\n"
            f"No se registraron activaciones nuevas en Futuros / Vela Explosiva durante el día de hoy."
        )
    else:
        aciertos = [o for o in ops_dia if o["estado"] == "ACIERTO"]
        arranco_bien = [
            o for o in ops_dia
            if o["estado"] == "ARRANCO_BIEN"
            or (o["estado"] == "EN_CURSO" and o.get("max_pct", 0.0) >= max(1.0, o.get("riesgo_pct", 1.0)))
        ]
        fallidas = [o for o in ops_dia if o["estado"] == "FALLIDA"]
        en_curso_otras = [o for o in ops_dia if o["estado"] == "EN_CURSO" and o not in arranco_bien]
        en_curso_pos = [o for o in en_curso_otras if o["actual_pct"] > 0]

        salieron_bien = len(aciertos) + len(arranco_bien)
        efectividad_direccional = ((salieron_bien + len(en_curso_pos)) / total) * 100

        ops_15m = [o for o in ops_dia if o["timeframe"] == "15M"]
        ops_1h = [o for o in ops_dia if o["timeframe"] == "1H"]
        ops_long = [o for o in ops_dia if o["tipo"] == "LONG"]
        ops_short = [o for o in ops_dia if o["tipo"] == "SHORT"]
        ops_pump = [o for o in ops_dia if o["tipo"] == "VELA EXPLOSIVA"]

        mejor_op = max(ops_dia, key=lambda x: max(x.get("max_pct", 0.0), x.get("actual_pct", 0.0)))
        mejor_pct = max(mejor_op.get("max_pct", 0.0), mejor_op.get("actual_pct", 0.0))

        msg = (
            f"📊 <b>RESUMEN ESTADÍSTICO DIARIO ({fecha_reportar})</b>\n"
            f"🕒 Cierre de jornada (00:00 hs)\n\n"
            f"📌 <b>Total de señales emitidas:</b> {total}\n"
            f"• Futuros 15M: {len(ops_15m)} | Futuros 1H: {len(ops_1h)}\n"
            f"• Long: {len(ops_long)} | Short: {len(ops_short)} | Vela Explosiva: {len(ops_pump)}\n\n"
            f"🎯 <b>Comportamiento real de las señales:</b>\n"
            f"✅ TP completo alcanzado: <b>{len(aciertos)}</b>\n"
            f"🟢 Arrancó bien (+1R / ≥1% a favor): <b>{len(arranco_bien)}</b>\n"
            f"❌ SL directo (sin avance): <b>{len(fallidas)}</b>\n"
            f"⏳ En curso recientes: <b>{len(en_curso_otras)}</b> ({len(en_curso_pos)} en positivo)\n\n"
            f"📈 <b>Efectividad direccional real:</b> {efectividad_direccional:.1f}%\n"
            f"🏆 <b>Mejor avance:</b> {mejor_op['par']} ({mejor_op['tipo']} {mejor_op['timeframe']}) +{mejor_pct:.2f}%"
        )

    enviar_telegram(msg)
    stats["ultimo_reporte"] = fecha_reportar
    stats["fecha_activa"] = hoy_str if ahora_arg.hour == 0 else (ahora_arg + timedelta(hours=1)).strftime("%Y-%m-%d")
    stats["operaciones"] = []
    
def escanear_futuros(nombre_real, timeframe, stats, excluir_pares=None):
    cooldown_map = {"15m": 180, "1h": 240}
    cooldown_min = cooldown_map.get(timeframe, 180)

    print(f"Escaneando {nombre_real.upper()} - FUTUROS ({timeframe})...")
    try:
        exchange = crear_exchange(nombre_real, True)
        top_pares = obtener_top_pares(exchange)
        if excluir_pares:
            top_pares = [s for s in top_pares if s not in excluir_pares]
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
            base_par = par_limpio.split("/")[0].upper()
            es_favorita = base_par in MIS_MONEDAS
            prefijo_comm = etiqueta_commodity(par_limpio)
            if not prefijo_comm and not es_favorita and es_grafico_electrocardiograma(df):
                continue

            v = df.iloc[-2]
            prev = df.iloc[-3]
            prev2 = df.iloc[-4]

            precio = v["close"]
            adx_ok = v["adx"] > (15 if es_favorita else 18)
            vol_ok = v["rvol"] >= (0.8 if es_favorita else 1.0)

            vela_actual = df.iloc[-1]
            cuerpo_pct = ((vela_actual["close"] - vela_actual["open"]) / vela_actual["open"]) * 100
            rango_vela = vela_actual["high"] - vela_actual["low"]
            cierre_arriba = ((vela_actual["close"] - vela_actual["low"]) / rango_vela) >= 0.65 if rango_vela > 0 else False
            umbral_pump = 2.5 if timeframe == "15m" else 4.0

            if timeframe in ("15m", "1h") and cuerpo_pct >= umbral_pump and cierre_arriba and vela_actual["rvol"] >= 1.3:
                clave = f"futuros_{timeframe}_{par_limpio}_PUMP"
                if not ya_alertado(historial, clave, 90) and posicionamiento_ok(exchange, symbol, "LONG"):
                    precio_vivo = vela_actual["close"]
                    sl_pump = vela_actual["open"]
                    tp_pump = precio_vivo + (precio_vivo - sl_pump) * 1.5
                    msg = (
                        f"🚀 <b>ACTIVACIÓN DEL INDICADOR VELA EXPLOSIVA (FUTUROS {timeframe.upper()})</b>\n"
                        f"⚠️ <b>OPERACIÓN DE ALTO RIESGO</b>\n"
                        f"Par: <b>{prefijo_comm}{par_limpio}</b>\n"
                        f"Precio de entrada aproximada: <b>{precio_vivo:.6g}</b>\n"
                        f"Precio de venta aproximada: <b>{tp_pump:.6g}</b>\n"
                        f"Precio de salida aproximada: <b>{sl_pump:.6g}</b>"
                    )
                    alertas_bloque.append(msg)
                    historial[clave] = datetime.now(timezone.utc).isoformat()
                    registrar_operacion(stats, nombre_real, symbol, par_limpio, "VELA EXPLOSIVA", "LONG", timeframe, precio_vivo, tp_pump, sl_pump)

            emas_bull = (
                precio > v["ema200"] and v["ema10"] > v["ema30"]
                if es_favorita
                else precio > v["ema200"] and v["ema10"] > v["ema30"] > v["ema55"]
            )
            sqz_bull = v["sqz_val"] > 0 and v["sqz_val"] > prev["sqz_val"] and (prev["sqz_on"] or prev["sqz_val"] <= 0 or prev2["sqz_val"] <= 0)
            rsi_bull = 45 <= v["rsi"] <= 72

            if emas_bull and sqz_bull and adx_ok and vol_ok and rsi_bull:
                clave = f"futuros_{timeframe}_{par_limpio}_LONG"
                if not ya_alertado(historial, clave, cooldown_min) and posicionamiento_ok(exchange, symbol, "LONG"):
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
                    registrar_operacion(stats, nombre_real, symbol, par_limpio, "LONG", "LONG", timeframe, precio, tp, sl)

            emas_bear = (
                precio < v["ema200"] and v["ema10"] < v["ema30"]
                if es_favorita
                else precio < v["ema200"] and v["ema10"] < v["ema30"] < v["ema55"]
            )
            sqz_bear = v["sqz_val"] < 0 and v["sqz_val"] < prev["sqz_val"] and (prev["sqz_on"] or prev["sqz_val"] >= 0 or prev2["sqz_val"] >= 0)
            rsi_bear = 28 <= v["rsi"] <= 55

            if emas_bear and sqz_bear and adx_ok and vol_ok and rsi_bear:
                clave = f"futuros_{timeframe}_{par_limpio}_SHORT"
                if not ya_alertado(historial, clave, cooldown_min) and posicionamiento_ok(exchange, symbol, "SHORT"):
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
                    registrar_operacion(stats, nombre_real, symbol, par_limpio, "SHORT", "SHORT", timeframe, precio, tp, sl)

            time.sleep(0.20)
        except Exception as e:
            print(f"[{nombre_real}] Error analizando {symbol}: {e}")

    guardar_json(HISTORIAL_FILE, historial)
    print(f"[{nombre_real}] Escaneo FUTUROS ({timeframe}) finalizado. Alertas: {len(alertas_bloque)}")
    return alertas_bloque

if __name__ == "__main__":
    stats = cargar_json(STATS_FILE, {"fecha_activa": datetime.now(TZ_ARG).strftime("%Y-%m-%d"), "ultimo_reporte": "", "operaciones": []})
    evaluar_operaciones_del_dia(stats)

    pares_bingx = set()
    try:
        ex_bingx_ref = crear_exchange("bingx", True)
        tickers_bingx = ex_bingx_ref.fetch_tickers()
        pares_bingx = {s for s in tickers_bingx.keys() if s.endswith("/USDT:USDT")}
    except Exception as e:
        print(f"No se pudo obtener catálogo de referencia de bingx: {e}")

    for exch in ("bingx", "bybit"):
        excluir = pares_bingx if exch == "bybit" else None
        alertas_exch = []
        alertas_exch.extend(escanear_futuros(exch, "15m", stats, excluir_pares=excluir))
        alertas_exch.extend(escanear_futuros(exch, "1h", stats, excluir_pares=excluir))

        if alertas_exch:
            for bloque in alertas_exch:
                enviar_telegram(bloque)
                time.sleep(0.5)
        else:
            print(f"[{exch.upper()}] Escaneo finalizado sin alertas nuevas.")

    evaluar_operaciones_del_dia(stats)
    verificar_y_enviar_reporte_diario(stats)
    guardar_json(STATS_FILE, stats)
