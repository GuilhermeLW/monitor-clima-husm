import json
import math
import os
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")

# Coordenadas Santa Maria / HUSM-UFSM (Camobi)
LAT = -29.6839
LON = -53.8069
IBGE_SM = "4316907"

# Limiares unificados (PCMCE HUSM Quadro 11)
LIMIAR_CHUVA_MOB = 30.0       # Mobilização horária
LIMIAR_CHUVA_ALE = 60.0       # Alerta horária
LIMIAR_CHUVA_24H_MOB = 100.0  # Mobilização 24h
LIMIAR_CHUVA_24H_ALE = 250.0  # Alerta 24h
LIMIAR_CAPE_GRANIZO = 1500.0  # Com chuva/trovoada/vento >= 40 km/h
LIMIAR_CAPE_INSTAVEL = 2500.0 # Atmosfera muito instável (Mobilização)
LIMIAR_VENTO_KMH = 60.0       # Mobilização (Alerta > 80, Emergência >= 100)
LIMIAR_TEMP_ATENCAO = 34.0    # Temp ou sensação >= 34°C
LIMIAR_TEMP_SEVERO = 37.0     # Temp >= 37°C
LIMIAR_SENS_SEVERO = 38.0     # Sensação >= 38°C

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
SIMULAR = os.environ.get("SIMULAR_ALERTA", "false").strip().lower() == "true"


def fetch_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "MonitorClimaHUSM/2.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status == 204:
            return None
        raw = resp.read().decode("utf-8").strip()
        return json.loads(raw) if raw else None


def calc_rh(temp_c, dewp_c):
    if temp_c is None or dewp_c is None:
        return None
    rh = 100.0 * math.exp((17.625 * dewp_c) / (243.04 + dewp_c)) / math.exp((17.625 * temp_c) / (243.04 + temp_c))
    return round(max(1.0, min(100.0, rh)), 1)


def calc_apparent(temp_c, rh_pct, wind_kmh):
    if temp_c is None or rh_pct is None:
        return temp_c
    e = (rh_pct / 100.0) * 6.105 * math.exp((17.27 * temp_c) / (237.7 + temp_c))
    v_ms = (wind_kmh or 0.0) / 3.6
    return round(temp_c + 0.33 * e - 0.70 * v_ms - 4.00, 1)


def describe_sbsm_wx(wx):
    u = (wx or "").upper()
    if "GR" in u or "GS" in u:
        return "Granizo reportado na Base Aérea (SBSM)"
    if "+TS" in u or ("TS" in u and "+RA" in u):
        return "Tempestade forte com chuva (SBSM)"
    if "TS" in u:
        return "Tempestade / trovoadas (SBSM)"
    if "+RA" in u or "+SHRA" in u:
        return "Chuva forte na Base Aérea (SBSM)"
    if "-RA" in u or "DZ" in u:
        return "Chuva fraca / garoa (SBSM)"
    if "RA" in u or "SH" in u:
        return "Chuva moderada na Base Aérea (SBSM)"
    return None


def fetch_sbsm_metar():
    now_br = datetime.now(TZ)
    base_payload = {
        "updated_at_iso": now_br.isoformat(),
        "updated_at_br": now_br.strftime("%d/%m %H:%M"),
        "station": "SBSM",
        "station_name": "Base Aérea de Santa Maria (Camobi)",
        "available": False,
    }
    try:
        url = "https://aviationweather.gov/api/data/metar?ids=SBSM&format=json"
        arr = fetch_json(url)
        if not arr or not isinstance(arr, list):
            return base_payload
        m = arr[0]
        temp_c = float(m["temp"]) if m.get("temp") is not None else None
        dewp_c = float(m["dewp"]) if m.get("dewp") is not None else None
        wspd_kt = float(m["wspd"]) if m.get("wspd") is not None else 0.0
        wgst_kt = float(m["wgst"]) if m.get("wgst") is not None else wspd_kt
        wind_kmh = round(wspd_kt * 1.852, 1)
        gust_kmh = round(max(wgst_kt, wspd_kt) * 1.852, 1)
        rh_pct = calc_rh(temp_c, dewp_c)
        apparent_c = calc_apparent(temp_c, rh_pct, wind_kmh)

        wx = (m.get("wxString") or "").strip()
        u = wx.upper()
        has_hail = ("GR" in u) or ("GS" in u)
        has_thunder = "TS" in u
        heavy_rain = ("+RA" in u) or ("+TSRA" in u) or ("+SHRA" in u)
        has_rain = ("RA" in u) or ("DZ" in u) or ("SH" in u)

        est_rain = 0.0
        if m.get("precip") is not None:
            try:
                est_rain = round(float(m["precip"]) * 25.4, 1)
            except (ValueError, TypeError):
                est_rain = 0.0
        if est_rain == 0.0:
            if heavy_rain:
                est_rain = 35.0
            elif has_hail or has_thunder or (has_rain and "-RA" not in u and "DZ" not in u):
                est_rain = 15.0
            elif has_rain:
                est_rain = 3.0

        obs_iso = m.get("reportTime") or now_br.isoformat()
        obs_br = now_br.strftime("%d/%m %H:%M")
        try:
            dt_obs = datetime.fromisoformat(obs_iso.replace("Z", "+00:00")).astimezone(TZ)
            obs_br = dt_obs.strftime("%d/%m %H:%M")
        except Exception:
            pass

        base_payload.update({
            "available": temp_c is not None,
            "raw_metar": m.get("rawOb", ""),
            "obs_time_iso": obs_iso,
            "updated_at_br": obs_br,
            "temp_c": temp_c,
            "dewp_c": dewp_c,
            "humidity_pct": rh_pct,
            "apparent_c": apparent_c,
            "wind_kmh": wind_kmh,
            "gust_kmh": gust_kmh,
            "wx_string": wx,
            "has_thunder": has_thunder,
            "has_hail": has_hail,
            "has_rain": has_rain,
            "heavy_rain": heavy_rain,
            "estimated_rain_mmh": est_rain,
            "condition_pt": describe_sbsm_wx(wx),
        })
        return base_payload
    except Exception as exc:
        print(f"[AVISO] Falha ao consultar METAR SBSM: {exc}")
        return base_payload


def fetch_open_meteo():
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
        "&current=temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,wind_gusts_10m"
        "&hourly=temperature_2m,apparent_temperature,precipitation_probability,precipitation,weather_code,wind_speed_10m,wind_gusts_10m,cape"
        "&timezone=America%2FSao_Paulo&forecast_days=4"
    )
    return fetch_json(url)


def fetch_inmet_sm():
    try:
        data = fetch_json("https://radarmeteorologico.com.br/api/v1/alertas?uf=RS")
        alerts = data if isinstance(data, list) else (data.get("alertas") or data.get("data") or [])
        matched = []
        for a in alerts:
            blob = json.dumps(a, ensure_ascii=False).lower()
            if IBGE_SM in blob or "santa maria" in blob:
                matched.append(a)
        return matched
    except Exception as exc:
        print(f"[AVISO] Falha ao consultar INMET: {exc}")
        return []


def evaluate_point(rain, wmo, cape, gust, temp, apparent, is_real_sbsm_hail=False):
    tagged = []
    is_thunder = wmo in (95, 96, 97, 99)
    has_storm_energy = (rain >= 10.0) or (cape >= LIMIAR_CAPE_GRANIZO) or (gust >= LIMIAR_VENTO_KMH)

    # 1. Chuva / Temporal (A4)
    if rain >= LIMIAR_CHUVA_ALE:
        tagged.append((2, f"Chuva extrema ({rain:.1f} mm/h)"))
    elif rain >= LIMIAR_CHUVA_MOB:
        tagged.append((1, f"Chuva forte ({rain:.1f} mm/h)"))
    elif wmo in (95, 97):
        if has_storm_energy:
            tagged.append((2, f"Tempestade com raios ({rain:.1f} mm/h, WMO {wmo})"))
        else:
            tagged.append((1, f"Pancada com trovoadas ({rain:.1f} mm/h, WMO {wmo})"))

    # 2. Granizo / Instabilidade CAPE (A7 / L1)
    if is_real_sbsm_hail:
        tagged.append((3, "Granizo confirmado na Base Aérea (SBSM)"))
    elif wmo == 99:
        if has_storm_energy:
            tagged.append((3, f"Tempestade severa com granizo forte (WMO 99, CAPE {int(cape)})"))
        else:
            tagged.append((2, f"Previsão de granizo forte (WMO 99, {rain:.1f} mm/h)"))
    elif wmo == 96:
        if has_storm_energy:
            tagged.append((2, f"Tempestade com granizo leve (WMO 96, CAPE {int(cape)})"))
        else:
            tagged.append((1, f"Possibilidade isolada de granizo fraco (WMO 96, {rain:.1f} mm/h)"))
    elif cape >= LIMIAR_CAPE_GRANIZO and (rain > 0.5 or is_thunder or gust >= 40.0):
        tagged.append((2, f"Risco alto de granizo (CAPE {int(cape)} J/kg)"))
    elif cape >= LIMIAR_CAPE_INSTAVEL:
        tagged.append((1, f"Atmosfera muito instável (CAPE {int(cape)} J/kg)"))

    # 3. Vento / Rajadas (A7)
    if gust >= 100.0:
        tagged.append((3, f"Vendaval extremo ({int(gust)} km/h)"))
    elif gust > 80.0:
        tagged.append((2, f"Rajadas severas ({int(gust)} km/h)"))
    elif gust >= LIMIAR_VENTO_KMH:
        tagged.append((1, f"Rajadas fortes ({int(gust)} km/h)"))

    # 4. Calor Extremo (A3)
    if temp >= LIMIAR_TEMP_SEVERO or apparent >= LIMIAR_SENS_SEVERO:
        tagged.append((2, f"Calor severo ({temp:.1f}°C / sensação {apparent:.1f}°C)"))
    elif temp >= LIMIAR_TEMP_ATENCAO or apparent >= LIMIAR_TEMP_ATENCAO:
        tagged.append((1, f"Calor extremo ({temp:.1f}°C / sensação {apparent:.1f}°C)"))

    # 5. Tempestade composta extrema
    if rain >= LIMIAR_CHUVA_ALE and gust > 80.0:
        tagged.append((3, f"Tempestade severa combinada ({rain:.0f} mm/h + {int(gust)} km/h)"))

    if not tagged:
        return 0, []

    tagged.sort(key=lambda x: x[0], reverse=True)
    return tagged[0][0], [text for _, text in tagged]


def send_telegram(text):
    if not BOT_TOKEN or not CHAT_ID:
        print("[ERRO] TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID não configurados.")
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = json.dumps({
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        print(f"[OK] Telegram enviado (HTTP {resp.status})")


def main():
    now_br = datetime.now(TZ)

    # 1. Buscar METAR real da Base Aérea (SBSM) e gravar status_sbsm.json para os painéis web
    sbsm = fetch_sbsm_metar()
    with open("status_sbsm.json", "w", encoding="utf-8") as f:
        json.dump(sbsm, f, ensure_ascii=False, indent=2)
    print(f"[OK] status_sbsm.json salvo (available={sbsm.get('available')})")

    if SIMULAR:
        msg = (
            "🧪 <b>TESTE DE ALERTA — Monitor Climático HUSM-UFSM</b>\n"
            f"🕒 {now_br.strftime('%d/%m/%Y %H:%M')} (Santa Maria / Camobi)\n\n"
            f"📡 <b>Estação SBSM:</b> {'Conectada' if sbsm.get('available') else 'Indisponível no momento'}"
            + (f" ({sbsm.get('temp_c')}°C, vento {sbsm.get('wind_kmh')} km/h)\n" if sbsm.get("available") else "\n")
            + "🔗 <a href='https://guilhermelw.github.io/monitor-clima-husm/equipe/'>Abrir Painel da Equipe HUSM</a>"
        )
        send_telegram(msg)
        return

    om = fetch_open_meteo()
    cur = om["current"]
    hr = om["hourly"]

    cur_prefix = now_br.strftime("%Y-%m-%dT%H")
    cur_idx = 0
    for i, t in enumerate(hr["time"]):
        if t.startswith(cur_prefix):
            cur_idx = i
            break

    cur_cape = float(hr["cape"][cur_idx] or 0.0)
    rain24h = sum(float(x or 0.0) for x in hr["precipitation"][cur_idx:cur_idx + 24])

    # Priorizar leitura real da estação SBSM quando disponível
    temp = sbsm["temp_c"] if sbsm.get("available") and sbsm.get("temp_c") is not None else float(cur["temperature_2m"])
    apparent = sbsm["apparent_c"] if sbsm.get("available") and sbsm.get("apparent_c") is not None else float(cur["apparent_temperature"])
    gust = sbsm["gust_kmh"] if sbsm.get("available") and sbsm.get("gust_kmh") is not None else float(cur["wind_gusts_10m"])
    rain = float(cur["precipitation"] or 0.0)
    wmo = int(cur["weather_code"] or 0)
    is_real_sbsm_hail = bool(sbsm.get("available") and sbsm.get("has_hail"))

    if sbsm.get("available"):
        if sbsm.get("has_hail"):
            wmo = 99
            rain = max(rain, float(sbsm.get("estimated_rain_mmh") or 20.0))
        elif sbsm.get("has_thunder"):
            wmo = 95
            rain = max(rain, float(sbsm.get("estimated_rain_mmh") or 15.0))
        elif sbsm.get("heavy_rain"):
            wmo = 65
            rain = max(rain, float(sbsm.get("estimated_rain_mmh") or 35.0))
        elif sbsm.get("has_rain"):
            wmo = 63
            rain = max(rain, float(sbsm.get("estimated_rain_mmh") or 10.0))

    stage_now, reasons_now = evaluate_point(rain, wmo, cur_cape, gust, temp, apparent, is_real_sbsm_hail)
    if rain24h >= LIMIAR_CHUVA_24H_ALE:
        stage_now = max(stage_now, 2)
        reasons_now.insert(0, f"Acumulado 24h crítico ({rain24h:.1f} mm)")
    elif rain24h >= LIMIAR_CHUVA_24H_MOB:
        stage_now = max(stage_now, 1)
        reasons_now.append(f"Acumulado 24h elevado ({rain24h:.1f} mm)")

    inmet_alerts = fetch_inmet_sm()

    # Janelas de risco nas próximas 72h (somente Mobilização/Alerta/Emergência)
    upcoming = []
    for i in range(cur_idx + 1, min(len(hr["time"]), cur_idx + 72)):
        st, rsn = evaluate_point(
            float(hr["precipitation"][i] or 0.0),
            int(hr["weather_code"][i] or 0),
            float(hr["cape"][i] or 0.0),
            float(hr["wind_gusts_10m"][i] or 0.0),
            float(hr["temperature_2m"][i] or 0.0),
            float(hr["apparent_temperature"][i] or 0.0),
        )
        if st > 0 and rsn:
            upcoming.append((hr["time"][i], st, rsn[0]))

    if stage_now == 0 and not inmet_alerts and not upcoming:
        print("[OK] Normalidade em Santa Maria. Nenhum alerta enviado.")
        return

    stage_titles = {
        3: ("🚨", "EMERGÊNCIA CLIMÁTICA — Santa Maria / HUSM"),
        2: ("⚠️", "ESTÁGIO DE ALERTA — Santa Maria / HUSM"),
        1: ("🟡", "ESTÁGIO DE MOBILIZAÇÃO — Santa Maria / HUSM"),
        0: ("📅", "AVISO PREVENTIVO (72h) — Santa Maria / HUSM"),
    }
    icon, titulo = stage_titles[stage_now]
    fonte_txt = f"SBSM Camobi ({sbsm['updated_at_br']}) + Open-Meteo" if sbsm.get("available") else "Open-Meteo"

    lines = [
        f"{icon} <b>{titulo}</b>",
        f"🕒 {now_br.strftime('%d/%m/%Y %H:%M')} • Fonte: {fonte_txt}",
        "",
    ]

    if reasons_now:
        lines.append("<b>Condição atual:</b>")
        for r in reasons_now:
            lines.append(f"• {r}")
        if sbsm.get("available") and sbsm.get("condition_pt"):
            lines.append(f"• Observação real: {sbsm['condition_pt']}")
        lines.append("")

    if inmet_alerts:
        lines.append(f"🏛️ <b>INMET ({len(inmet_alerts)} aviso(s) ativo(s) para Santa Maria):</b>")
        for a in inmet_alerts[:3]:
            desc = a.get("descricao") or a.get("evento") or a.get("title") or "Aviso meteorológico"
            sev = a.get("severidade") or a.get("nivel") or ""
            lines.append(f"• {desc}" + (f" ({sev})" if sev else ""))
        lines.append("")

    if upcoming:
        stage_names = {1: "Mobilização", 2: "Alerta", 3: "Emergência"}
        lines.append("⏳ <b>Próximas janelas de risco (72h):</b>")
        for ts, st, rsn in upcoming[:4]:
            dt_str = ts[8:10] + "/" + ts[5:7] + " " + ts[11:16]
            lines.append(f"• {dt_str} ({stage_names[st]}): {rsn}")
        lines.append("")

    lines.append("🔗 <a href='https://guilhermelw.github.io/monitor-clima-husm/equipe/'>Painel Equipe HUSM</a> | <a href='https://defesacivil.rs.gov.br/como-receber-os'>Defesa Civil SMS 40199</a>")
    send_telegram("\n".join(lines))


if __name__ == "__main__":
    main()
