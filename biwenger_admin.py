#!/usr/bin/env python3
"""
Biwenger Seg.Aux 2026-27 - Script de ADMINISTRADOR v3.6
Preconfigurado para la liga '10 managers, 0 ideas' (ID 1444772).
Incluye X-Version 632, auto-detección de X-User y actualización dinámica del Calendario HTML.
"""

import getpass
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import requests

BASE_API = "https://biwenger.as.com/api/v2"
CDN_API = "https://cf.biwenger.com/api/v2"
OUT = Path("salida")
HTML_FILE = Path("biwenger-seg-aux-2026-27.html")
TIMEOUT = 20


def load_local_env(env_path=None):
    """Carga variables desde un archivo .env local sin sobrescribir las del entorno."""
    path = Path(env_path) if env_path else Path(__file__).resolve().parent / ".env"
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


load_local_env()

LEAGUE_ID = os.environ.get("BIWENGER_LEAGUE", "1444772")
USER_ID = os.environ.get("BIWENGER_USER", "8331187")
VERSION = os.environ.get("BIWENGER_VERSION", "632")


def save(name, data):
    OUT.mkdir(exist_ok=True)
    with open(OUT / name, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def headers(token=None, league=None, user=None):
    h = {
        "Accept": "application/json, text/plain, */*",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://biwenger.as.com/",
    }
    if token:
        h["Authorization"] = f"Bearer {token}"
    if league:
        h["X-League"] = str(league)
    if user:
        h["X-User"] = str(user)
    if VERSION:
        h["X-Version"] = str(VERSION)
    return h


def sanitize(obj):
    bad = ("token", "password", "email", "phone", "mail", "secret")
    if isinstance(obj, dict):
        return {k: sanitize(v) for k, v in obj.items() if not any(b in k.lower() for b in bad)}
    if isinstance(obj, list):
        return [sanitize(x) for x in obj]
    return obj


def login():
    token_env = os.environ.get("BIWENGER_TOKEN", "").strip()
    if token_env:
        print("[OK] Usando BIWENGER_TOKEN de variable de entorno / .env")
        return token_env

    email = os.environ.get("BIWENGER_EMAIL", "").strip()
    password = os.environ.get("BIWENGER_PASSWORD", "")
    if not email:
        if not sys.stdin.isatty():
            sys.exit(
                "[ERROR] No se encontro BIWENGER_TOKEN. Configuralo como variable de entorno "
                "(o en un archivo .env local)."
            )
        email = input("Email de Biwenger: ").strip()
    if not password:
        if not sys.stdin.isatty():
            sys.exit(
                "[ERROR] Falta BIWENGER_PASSWORD para iniciar sesion en modo no interactivo."
            )
        password = getpass.getpass(
            "Contrasena (no se ve mientras escribes, es normal): "
        )
    r = requests.post(
        f"{BASE_API}/auth/login",
        json={"email": email, "password": password},
        headers=headers(),
        timeout=TIMEOUT,
    )
    if r.status_code != 200:
        sys.exit(f"[ERROR] Login fallido (HTTP {r.status_code}). Revisa email/contrasena.")
    token = r.json().get("token")
    if not token:
        sys.exit("[ERROR] El login no devolvio token.")
    print("[OK] Login correcto")
    return token


def resolve_user_id(token, league_id, fallback_user):
    """Detecta automáticamente el X-User correcto para la liga desde /account"""
    try:
        r = requests.get(f"{BASE_API}/account", headers=headers(token), timeout=TIMEOUT)
        if r.status_code == 200:
            data = r.json().get("data", {})
            for lg in data.get("leagues", []):
                if str(lg.get("id")) == str(league_id):
                    uid = (lg.get("user") or {}).get("id")
                    if uid:
                        return str(uid)
    except Exception:
        pass
    return str(fallback_user)


def fetch(base, token, league, user, path, params=None, raw_name=None):
    try:
        r = requests.get(
            f"{base}/{path}",
            params=params or {},
            headers=headers(token, league, user),
            timeout=TIMEOUT,
        )
        print(f"  GET {path} -> HTTP {r.status_code}")
        if r.status_code != 200:
            try:
                print(f"      Detalle API: {r.text[:180]}")
            except Exception:
                pass
            return None
        payload = r.json()
        data = payload.get("data", payload)
        if raw_name:
            save(raw_name, sanitize(data))
        return data
    except Exception as e:
        print(f"  GET {path} -> ERROR: {e}")
        return None


def fetch_laliga_players(score_id=1):
    data = fetch(
        CDN_API, None, None, None,
        "competitions/la-liga/data",
        {"lang": "es", "score": score_id},
        "raw_laliga_players.json",
    )
    if not data:
        return {}, {}
    players = data.get("players", {})
    teams = data.get("teams", {})
    rounds_list = (data.get("season") or {}).get("rounds", [])
    rounds_map = {r.get("id"): r for r in rounds_list if isinstance(r, dict)}

    catalog = {}
    for pid, p in players.items():
        tid = str(p.get("teamID", ""))
        tname = (teams.get(tid) or {}).get("name", "")
        catalog[int(pid)] = {
            "id": int(pid),
            "nombre": p.get("name"),
            "club": tname,
            "posicion": p.get("position"),
            "puntos": p.get("points", 0),
            "precio": p.get("price", 0),
            "incremento": p.get("priceIncrement", 0),
        }
    return catalog, rounds_map


def fetch_teams_details(token, league, user, standings, catalog):
    record_jornada = {"equipo": "—", "puntos": 0, "jornada": "—"}
    mejores_fichajes = []
    detalles_equipos = []
    puntos_por_usuario_y_jornada = {}

    for row in standings:
        uid = row["id"]
        puntos_por_usuario_y_jornada[uid] = {}
        udata = fetch(
            BASE_API, token, league, user,
            f"user/{uid}",
            {"fields": "*,account,players(*,owner),lineups(*),seasons,stats"},
        )
        if not udata:
            continue

        lineups = udata.get("lineups", [])
        jornadas_pts = []
        veces_primero_jornada = 0
        max_rnd_equipo = 0

        items_lineup = list(lineups.values()) if isinstance(lineups, dict) else list(lineups)
        for idx_j, lp in enumerate(items_lineup, start=1):
            if not isinstance(lp, dict):
                continue
            pts = lp.get("points")
            pts_val = pts if pts is not None else 0
            if pts_val > max_rnd_equipo:
                max_rnd_equipo = pts_val

            pos_j = lp.get("position")
            if pos_j == 1:
                veces_primero_jornada += 1

            rnd = lp.get("round")
            rnd_id = None
            if isinstance(rnd, dict):
                rnd_id = rnd.get("id")
                rname = rnd.get("name") or f"Jornada {idx_j}"
                rshort = rnd.get("short") or ""
            elif isinstance(rnd, (int, str)) and str(rnd).isdigit():
                rnd_id = int(rnd)
                rname = f"Jornada {rnd}"
                rshort = f"R{rnd}"
            else:
                rname = f"Jornada {idx_j}"
                rshort = f"R{idx_j}"

            if pts is not None:
                if rnd_id:
                    puntos_por_usuario_y_jornada[uid][rnd_id] = pts
                if rshort:
                    puntos_por_usuario_y_jornada[uid][rshort] = pts
                m_num = re.search(r"(\d+)", str(rname))
                if m_num:
                    puntos_por_usuario_y_jornada[uid][f"R{m_num.group(1)}"] = pts

            jornadas_pts.append({
                "jornada": rname,
                "puntos": pts_val,
                "posicion_jornada": pos_j,
                "ideal": lp.get("ideal", lp.get("count")),
            })
            if pts_val > record_jornada["puntos"]:
                record_jornada = {"equipo": row["equipo"], "puntos": pts_val, "jornada": rname}

        players = udata.get("players", [])
        plantilla = []
        valor_total = 0
        incremento_total = 0

        for pl in players:
            pid = int(pl.get("id", 0))
            info = catalog.get(pid, {})
            owner_info = pl.get("owner") or {}
            precio_actual = info.get("precio", 0)
            inc_actual = info.get("incremento", 0)
            valor_total += precio_actual
            incremento_total += inc_actual

            entry = {
                "id": pid,
                "nombre": info.get("nombre", f"Jugador #{pid}"),
                "club": info.get("club", ""),
                "posicion": info.get("posicion"),
                "puntos_totales": info.get("puntos", 0),
                "precio_actual": precio_actual,
                "incremento_diario": inc_actual,
                "precio_compra": owner_info.get("price", 0),
                "clausula": owner_info.get("clause", 0),
                "propietario": row["equipo"],
            }
            plantilla.append(entry)
            mejores_fichajes.append(entry)

        row["valor_equipo"] = valor_total or udata.get("teamValue", 0)
        row["incremento_diario"] = incremento_total
        row["num_jugadores"] = len(plantilla)
        row["victorias_jornada"] = veces_primero_jornada

        user_icon = udata.get("icon") or udata.get("avatar")
        if user_icon:
            row["icono"] = user_icon

        stats_perfil = udata.get("stats", {}) or {}
        lineup_raw = stats_perfil.get("lineup") or {}
        once_jugadores = []
        for lp_item in lineup_raw.get("players", []) or []:
            if not isinstance(lp_item, dict) or not lp_item.get("id"):
                continue
            lpid = int(lp_item["id"])
            linfo = catalog.get(lpid, {})
            reps = lp_item.get("reports") or []
            lpts = reps[0].get("points", linfo.get("puntos", 0)) if reps and isinstance(reps[0], dict) else linfo.get("puntos", 0)
            once_jugadores.append({
                "id": lpid,
                "nombre": linfo.get("nombre", f"#{lpid}"),
                "club": linfo.get("club", ""),
                "posicion": linfo.get("posicion", 3),
                "puntos": lpts,
            })

        detalles_equipos.append({
            "id": uid,
            "equipo": row["equipo"],
            "icono": row.get("icono"),
            "valor_equipo": row["valor_equipo"],
            "incremento_diario": incremento_total,
            "num_jugadores": len(plantilla),
            "victorias_jornada": veces_primero_jornada,
            "max_rnd": max_rnd_equipo,
            "medallas_temporadas": udata.get("seasons", []),
            "stats_perfil": stats_perfil,
            "once_tipo": {
                "formacion": lineup_raw.get("type", "4-4-2"),
                "jugadores": once_jugadores,
            },
            "jornadas": jornadas_pts,
            "plantilla": sorted(plantilla, key=lambda x: x["puntos_totales"], reverse=True),
        })

    mejores_fichajes.sort(key=lambda x: x["puntos_totales"], reverse=True)
    return detalles_equipos, record_jornada, mejores_fichajes[:15], puntos_por_usuario_y_jornada


def extract_recent_market(board, catalog, limit=30):
    """Extrae los fichajes y movimientos recientes del tablón de Biwenger."""
    movs = []
    for ev in (board or []):
        if not isinstance(ev, dict) or ev.get("type") != "market":
            continue
        ts = ev.get("date")
        fecha_str = ""
        if isinstance(ts, (int, float)) and ts > 0:
            try:
                fecha_str = datetime.fromtimestamp(ts).strftime("%d/%m")
            except Exception:
                fecha_str = ""
        for item in ev.get("content") or []:
            if not isinstance(item, dict):
                continue
            pid = item.get("player")
            if not pid:
                continue
            info = catalog.get(int(pid), {})
            to_obj = item.get("to") if isinstance(item.get("to"), dict) else {}
            from_obj = item.get("from") if isinstance(item.get("from"), dict) else {}
            comprador = to_obj.get("name") or ""
            vendedor = from_obj.get("name") or ""
            if comprador and vendedor:
                tipo = "traspaso"
            elif comprador:
                tipo = "compra"
            else:
                tipo = "venta"
            movs.append({
                "jugador_id": int(pid),
                "jugador": info.get("nombre", f"Jugador #{pid}"),
                "club": info.get("club", ""),
                "posicion": info.get("posicion", 3),
                "puntos": info.get("puntos", 0),
                "precio_actual": info.get("precio", 0),
                "importe": item.get("amount", 0) or 0,
                "comprador": comprador or "Mercado",
                "vendedor": vendedor or "Mercado",
                "tipo": tipo,
                "fecha": fecha_str,
                "ts": ts or 0,
            })
    movs.sort(key=lambda x: (x["ts"], x["importe"]), reverse=True)
    return movs[:limit]


def fetch_tournaments_detail(token, league, user, league_data, user_names_by_id, puntos_map):
    torneos_completos = []
    ultima_jornada_liga_num = 11
    ultima_ronda_torneo_num = 10

    stage_labels = {
        "roundOf16": ("Octavos", "OF"),
        "quarterFinal": ("Cuartos", "CF"),
        "semiFinal": ("Semifinales", "SF"),
        "final": ("Final", "F"),
    }
    leg_labels = {
        "home": "Ida",
        "away": "Vuelta",
        "unique": "Partido Único",
    }

    for t_summary in (league_data or {}).get("tournaments", []):
        if not isinstance(t_summary, dict):
            continue
        tid = t_summary.get("id")
        if not tid:
            continue
        t_detail = fetch(
            BASE_API, token, league, user,
            f"tournaments/{tid}",
            {"fields": "*"},
            f"raw_tournament_{tid}.json",
        )
        if not t_detail or not isinstance(t_detail, dict):
            continue

        t_name = t_detail.get("name", t_summary.get("name")) or ""
        mode = (
            (t_detail.get("config") or {}).get("mode")
            or t_detail.get("type")
            or ("playoff" if not t_detail.get("stages") else "league")
        )
        is_playoff = (mode == "playoff")
        is_apertura = (tid == 137614) or ("apertura" in t_name.lower())

        active_round_info = t_detail.get("activeRound") or {}
        active_idx = active_round_info.get("index")

        teams_map = dict(user_names_by_id)
        for tm in t_detail.get("teams", []):
            if isinstance(tm, dict) and tm.get("id"):
                teams_map[tm["id"]] = tm.get("name", teams_map.get(tm["id"], ""))

        fixture_labels = {}
        stage_counters = {}
        t_ultima_ronda = 0
        t_ultima_liga = 0

        rondas_formateadas = []
        for rnd in t_detail.get("rounds", []):
            if not isinstance(rnd, dict):
                continue
            idx = rnd.get("index", "?")
            rnd_type = rnd.get("type") or ""
            rnd_leg = rnd.get("leg") or ""
            r_obj = rnd.get("round") or {}
            r_id = r_obj.get("id")
            r_short = r_obj.get("short") or r_obj.get("name") or ""

            if is_playoff and rnd_type in stage_labels:
                st_name, st_code = stage_labels[rnd_type]
                leg_name = leg_labels.get(rnd_leg, "")
                fase_txt = f"{st_name} {leg_name}".strip()
                titulo_jornada = f"{fase_txt} ({r_short} Liga)" if r_short else fase_txt
            else:
                st_code = "C"
                titulo_jornada = f"J.{idx} Torneo ({r_short} Liga)" if r_short else f"J.{idx} Torneo"

            es_pasada_o_activa = isinstance(idx, int) and isinstance(active_idx, int) and idx <= active_idx

            partidos = []
            algun_partido_jugado = False
            for fx in rnd.get("fixtures", []):
                if not isinstance(fx, dict):
                    continue
                home = fx.get("home") or {}
                away = fx.get("away") or {}
                h_id = home.get("id")
                a_id = away.get("id")

                # En eliminatorias de 10 equipos sobre cuadro de 16, omitir ranuras vacías (0 vs 0)
                if is_playoff and h_id == 0 and a_id == 0:
                    continue

                fx_id = fx.get("id")
                if is_playoff and fx_id and rnd_leg in ("home", "unique"):
                    stage_counters[st_code] = stage_counters.get(st_code, 0) + 1
                    fixture_labels[fx_id] = f"{st_code}{stage_counters[st_code]}"

                def resolve_side_name(side_obj, sid):
                    if sid and sid in teams_map:
                        return teams_map[sid]
                    if sid == 0:
                        return "Exento"
                    src = side_obj.get("source") or {}
                    if src.get("from") == "fixture" and src.get("id"):
                        return f"Gan. {fixture_labels.get(src['id'], 'Cruce ' + str(src['id']))}"
                    return f"ID {sid}" if sid else "Por definir"

                h_name = resolve_side_name(home, h_id)
                a_name = resolve_side_name(away, a_id)
                is_bye = (h_id == 0 or a_id == 0)

                h_score = home.get("score")
                a_score = away.get("score")

                # Rescatar score desde lineups solo si ambos son equipos reales y la ronda es activa/pasada
                if not is_bye and es_pasada_o_activa:
                    if h_score is None and h_id:
                        u_pts = puntos_map.get(h_id, {})
                        h_score = u_pts.get(r_id, u_pts.get(r_short))
                    if a_score is None and a_id:
                        u_pts = puntos_map.get(a_id, {})
                        a_score = u_pts.get(r_id, u_pts.get(r_short))

                if not is_bye and (
                    (h_score is not None or a_score is not None)
                    or (isinstance(idx, int) and isinstance(active_idx, int) and idx < active_idx and h_id and a_id)
                ):
                    h_score = h_score if h_score is not None else 0
                    a_score = a_score if a_score is not None else 0
                    algun_partido_jugado = True

                fx_entry = {
                    "l": h_name,
                    "gl": h_score if h_score is not None else "vs",
                    "v": a_name,
                    "gv": a_score if a_score is not None else "",
                }
                if is_playoff:
                    fx_entry["id"] = fx_id
                    fx_entry["home_id"] = h_id
                    fx_entry["away_id"] = a_id
                    if (home.get("source") or {}).get("id"):
                        fx_entry["home_source"] = home["source"]["id"]
                    if (away.get("source") or {}).get("id"):
                        fx_entry["away_source"] = away["source"]["id"]
                    if is_bye:
                        fx_entry["bye"] = True
                partidos.append(fx_entry)

            if algun_partido_jugado:
                if isinstance(idx, int):
                    t_ultima_ronda = idx
                m_liga = re.search(r"(\d+)", r_short)
                if m_liga:
                    t_ultima_liga = int(m_liga.group(1))

            rnd_entry = {
                "index": idx,
                "activa": (idx == active_idx),
                "jornada": titulo_jornada,
                "partidos": partidos,
            }
            if is_playoff:
                rnd_entry["tipo"] = rnd_type
                rnd_entry["vuelta"] = rnd_leg
                rnd_entry["jornada_liga"] = r_short
            rondas_formateadas.append(rnd_entry)

        if is_apertura and t_ultima_ronda:
            ultima_ronda_torneo_num = t_ultima_ronda
            if t_ultima_liga:
                ultima_jornada_liga_num = t_ultima_liga

        t_info = {
            "id": tid,
            "nombre": t_name,
            "modo": mode,
            "tipo": t_detail.get("type") or mode,
            "estado": t_detail.get("status"),
            "ronda_activa": t_ultima_ronda or active_idx or 1,
            "ronda_activa_tipo": active_round_info.get("type"),
            "ronda_activa_vuelta": active_round_info.get("leg"),
            "jornada_liga_actual": t_ultima_liga or ultima_jornada_liga_num,
            "rondas": rondas_formateadas,
            "fases": [],
        }

        stages_raw = t_detail.get("stages", {})
        stages_iter = stages_raw.items() if isinstance(stages_raw, dict) else enumerate(stages_raw)

        for stage_key, stage in stages_iter:
            if not isinstance(stage, dict):
                continue
            s_info = {
                "nombre": stage.get("name", str(stage_key)),
                "tipo": stage.get("type", str(stage_key)),
                "grupos": [],
                "rondas": rondas_formateadas,
            }
            groups = stage.get("groups", [])
            if not groups and stage.get("standings"):
                groups = [{"name": stage.get("name", "General"), "standings": stage.get("standings")}]

            for grp in groups:
                if not isinstance(grp, dict):
                    continue
                tabla = []
                for pos, st in enumerate(grp.get("standings", []), start=1):
                    if not isinstance(st, dict):
                        continue
                    u_obj = st.get("user") if isinstance(st.get("user"), dict) else st
                    u_id = u_obj.get("id") if isinstance(u_obj, dict) else st.get("user")
                    if not u_id and isinstance(st.get("team"), dict):
                        u_id = st.get("team", {}).get("id")

                    pg = st.get("won", st.get("wins", 0)) or 0
                    pe = st.get("drawn", st.get("ties", 0)) or 0
                    pp = st.get("lost", st.get("losses", 0)) or 0
                    pj = st.get("played", st.get("playedMatches", 0)) or (pg + pe + pp)

                    gf = st.get("goalsFor", st.get("scored", st.get("Scored", 0))) or 0
                    gc = st.get("goalsAgainst", st.get("against", st.get("Against", 0))) or 0
                    eq_nombre = (
                        teams_map.get(u_id)
                        or (u_obj.get("name", "") if isinstance(u_obj, dict) else st.get("name", ""))
                        or f"ID {u_id}"
                    )

                    tabla.append({
                        "posicion": st.get("position", pos),
                        "user_id": u_id,
                        "equipo": eq_nombre,
                        "pj": pj,
                        "pg": pg,
                        "pe": pe,
                        "pp": pp,
                        "gf": gf,
                        "gc": gc,
                        "dg": gf - gc,
                        "pts": st.get("points", 0),
                    })
                s_info["grupos"].append({"nombre": grp.get("name", "A"), "clasificacion": tabla})
            t_info["fases"].append(s_info)

        if not t_info["fases"] and rondas_formateadas:
            t_info["fases"].append({
                "nombre": "Eliminatorias",
                "tipo": mode,
                "grupos": [],
                "rondas": rondas_formateadas,
            })

        torneos_completos.append(t_info)
    return torneos_completos, ultima_jornada_liga_num, ultima_ronda_torneo_num


def normalize_standings(league_data):
    rows = []
    for i, t in enumerate((league_data or {}).get("standings", []), start=1):
        rows.append({
            "posicion": t.get("position", i),
            "cambio_posicion": t.get("positionInc", 0),
            "equipo": t.get("name"),
            "puntos": t.get("points", 0),
            "valor_equipo": t.get("teamValue", 0),
            "incremento_diario": 0,
            "num_jugadores": t.get("teamSize", 0),
            "id": t.get("id"),
            "icono": t.get("icon"),
        })
    return sorted(rows, key=lambda x: (x["posicion"] is None, x["posicion"], -x["puntos"]))


def detect_round_status(rounds_map, fallback_j_liga):
    """Determina desde Biwenger si hay una jornada en directo o estamos entre jornadas."""
    main_rounds = []
    for r in (rounds_map or {}).values():
        if not isinstance(r, dict) or r.get("part"):
            continue
        short = str(r.get("short") or "").strip()
        name = str(r.get("name") or "").strip()
        m = re.match(r"^J(\d+)$", short, re.IGNORECASE) or re.match(r"^Jornada\s+(\d+)$", name, re.IGNORECASE)
        if not m:
            continue
        j_num = int(m.group(1))
        status = str(r.get("status") or "").strip().lower()
        main_rounds.append((j_num, status))

    if not main_rounds:
        return {
            "en_directo": True,
            "jornada_actual": fallback_j_liga,
            "jornada_anterior": fallback_j_liga - 1 if fallback_j_liga > 1 else None,
            "jornada_siguiente": fallback_j_liga + 1 if fallback_j_liga < 38 else None,
        }

    active = sorted(j for j, st in main_rounds if st and st not in ("finished", "pending"))
    finished = sorted(j for j, st in main_rounds if st == "finished")
    pending = sorted(j for j, st in main_rounds if st == "pending")

    if active:
        j_live = active[-1]
        return {
            "en_directo": True,
            "jornada_actual": j_live,
            "jornada_anterior": j_live - 1 if j_live > 1 else None,
            "jornada_siguiente": j_live + 1 if j_live < 38 else None,
        }

    if finished:
        j_prev = finished[-1]
        next_candidates = [j for j in pending if j > j_prev]
        j_next = next_candidates[0] if next_candidates else (j_prev + 1 if j_prev < 38 else None)
        return {
            "en_directo": False,
            "jornada_actual": j_prev,
            "jornada_anterior": j_prev,
            "jornada_siguiente": j_next,
        }

    return {
        "en_directo": False,
        "jornada_actual": fallback_j_liga,
        "jornada_anterior": None,
        "jornada_siguiente": pending[0] if pending else 1,
    }


def update_calendar_rows_in_html(html, j_liga, en_directo=True, j_anterior=None, j_siguiente=None):
    """Actualiza las clases y etiquetas (Actual o J. anterior / Siguiente J.) en #calendario."""
    def replace_tr(match):
        tr_open = match.group(1)
        tr_content = match.group(2)
        tr_close = match.group(3)

        m_j = re.search(r'<td class="jnum">J(\d+)</td>', tr_content)
        if not m_j:
            return match.group(0)
        j_num = int(m_j.group(1))

        # Quitar cualquier pill previo (Actual, J. anterior, Siguiente J.)
        tr_content = re.sub(r'<span class="now-pill[^"]*">.*?</span>', '', tr_content)

        # Conservar la clase 'inter' si la fila es intersemanal
        has_inter = 'inter' in tr_open
        classes = []
        pill_html = ""

        if en_directo:
            if j_num < j_liga:
                classes.append("past")
            elif j_num == j_liga:
                classes.append("current")
                pill_html = '<span class="now-pill">Actual</span>'
        else:
            prev_j = j_anterior if j_anterior is not None else j_liga
            next_j = j_siguiente if j_siguiente is not None else (prev_j + 1 if prev_j < 38 else None)
            if prev_j and j_num < prev_j:
                classes.append("past")
            elif prev_j and j_num == prev_j:
                classes.extend(["past", "prev-round"])
                pill_html = '<span class="now-pill prev-pill">J. anterior</span>'
            elif next_j and j_num == next_j:
                classes.append("next-round")
                pill_html = '<span class="now-pill next-pill">Siguiente J.</span>'

        if has_inter:
            classes.append("inter")

        new_tr_open = f'<tr class="{" ".join(classes)}">' if classes else "<tr>"

        if pill_html:
            tr_content = re.sub(
                r'(<td class="jdate">.*?)(</td>)',
                rf'\1{pill_html}\2',
                tr_content,
                count=1,
            )

        return f"{new_tr_open}{tr_content}{tr_close}"

    return re.sub(r'(<tr[^>]*>)(.*?<td class="jnum">J\d+</td>.*?)(</tr>)', replace_tr, html)


def update_html_in_place(summary):
    if not HTML_FILE.exists():
        print(f"[INFO] No se encontro {HTML_FILE}; solo se genero salida/datos_liga.json.")
        return

    html = HTML_FILE.read_text(encoding="utf-8")

    # 1. Actualizar JSON embebido
    json_script = (
        f'<script id="biwenger-live-data" type="application/json">\n'
        f'{json.dumps(summary, ensure_ascii=False, indent=2)}\n'
        f'</script>'
    )
    if 'id="biwenger-live-data"' in html:
        html = re.sub(
            r'<script id="biwenger-live-data" type="application/json">.*?</script>',
            lambda _: json_script,
            html,
            flags=re.DOTALL,
        )
    else:
        html = html.replace("</body>", f"{json_script}\n</body>")

    # 2. Actualizar cabecera, subtítulos de Apertura y tabla del Calendario (Sección 04)
    j_liga = summary.get("jornada_liga_actual", 11)
    r_torneo = summary.get("ronda_torneo_actual", 10)
    en_directo = summary.get("jornada_en_directo", True)
    j_anterior = summary.get("jornada_anterior")
    j_siguiente = summary.get("jornada_siguiente")

    html = re.sub(
        r'(<div class="hero-badge" id="live-badge">).*?(</div>)',
        rf'\g<1>En vivo · Jornada {j_liga} (Apertura J{r_torneo})\g<2>',
        html,
    )
    ultima_act = summary.get("ultima_actualizacion", "")
    if ultima_act:
        html = re.sub(
            r'(<span class="hero-updated" id="hero-updated">).*?(</span>)',
            rf'\g<1>&#128337; Act.: {ultima_act}\g<2>',
            html,
        )
    html = re.sub(
        r'● J\d+ Disputada',
        f'● J{r_torneo} Disputada',
        html,
    )
    html = re.sub(
        r'Liga Apertura \(J\d+ a J\d+\)',
        f'Liga Apertura (J1 a J{r_torneo})',
        html,
    )
    html = update_calendar_rows_in_html(
        html,
        j_liga,
        en_directo=en_directo,
        j_anterior=j_anterior,
        j_siguiente=j_siguiente,
    )

    HTML_FILE.write_text(html, encoding="utf-8")
    estado_txt = "en directo" if en_directo else f"entre J{j_anterior} y J{j_siguiente}"
    print(f"[OK] Web actualizada automaticamente en: {HTML_FILE} (Liga J{j_liga} [{estado_txt}] | Torneo Ronda {r_torneo})")


def load_previous_chronicle():
    """Lee la cronica_jornada previa del HTML para no regenerar innecesariamente con Gemini."""
    try:
        if not HTML_FILE.exists():
            return None
        html = HTML_FILE.read_text(encoding="utf-8")
        m = re.search(
            r'<script id="biwenger-live-data" type="application/json">\s*(.*?)\s*</script>',
            html,
            flags=re.DOTALL,
        )
        if not m:
            return None
        old_data = json.loads(m.group(1))
        return old_data.get("cronica_jornada")
    except Exception:
        return None


def generate_gemini_chronicle(facts):
    """Genera copywriting humorístico con Gemini API (gratis) si GEMINI_API_KEY está configurada."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    prompt = (
        "Eres el redactor estrella de la newsletter semanal de 'Biwenger Seg.Aux (10 managers, 0 ideas)', "
        "una liga fantasy de amigos en España (estilo El Día Después / DAZN con humor sano, retranca y copywriting ágil).\n"
        "Escribe la crónica de la jornada usando EXCLUSIVAMENTE los datos reales del JSON adjunto (no inventes puntuaciones ni partidos).\n"
        "Devuelve SOLO un JSON válido con exactamente estas claves:\n"
        '{\n'
        '  "titular": "Titular breve y con gancho (máx 85 caracteres)",\n'
        '  "subtitulo": "Subtítulo periodístico ocurrente (máx 120 caracteres)",\n'
        '  "parrafos": [\n'
        '    "Párrafo 1 (2-3 frases): el Dandy de la jornada y la tónica general.",\n'
        '    "Párrafo 2 (2-3 frases): la sorpresa, el batacazo o el cruce más jugoso en Apertura/Copa.",\n'
        '    "Párrafo 3 (2-3 frases): el Farolillo rojo, el pufo/bombazo de mercado y guiño a la próxima jornada."\n'
        '  ],\n'
        '  "cierre": "Frase final lapidaria y graciosa (máx 95 caracteres)"\n'
        '}\n\n'
        f"DATOS REALES:\n{json.dumps(facts, ensure_ascii=False)}"
    )

    try:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            params={"key": api_key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.9,
                    "responseMimeType": "application/json",
                },
            },
            timeout=25,
        )
        if r.status_code != 200:
            print(f"[INFO] Gemini API HTTP {r.status_code}; usando redactor local.")
            return None
        cand = ((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        raw_txt = "".join(p.get("text", "") for p in cand if isinstance(p, dict)).strip()
        raw_txt = re.sub(r"^```json\s*|\s*```$", "", raw_txt, flags=re.DOTALL).strip()
        parsed = json.loads(raw_txt)
        if (
            isinstance(parsed, dict)
            and parsed.get("titular")
            and isinstance(parsed.get("parrafos"), list)
            and len(parsed["parrafos"]) >= 2
        ):
            print(f"[OK] Crónica generada con Gemini ({model})")
            return parsed
    except Exception as e:
        print(f"[INFO] Gemini no disponible ({e}); usando redactor local.")
    return None


def generate_local_chronicle_copy(facts):
    """Redactor local automático con humor y copywriting variado (sin API keys)."""
    j = facts["jornada"]
    dandy = facts["dandy"]
    farol = facts["farolillo"]
    sorp = facts.get("sorpresa")
    bat = facts.get("batacazo")
    pufo = facts.get("pufo")
    bomb = facts.get("bombazo")
    media = facts["media_jornada"]
    dif = facts["margen_dandy"]
    paliza = facts.get("paliza")
    apretado = facts.get("duelo_apretado")
    next_j = facts.get("siguiente_jornada")

    titulares = [
        f"{dandy['equipo']} arrasa la J{j} con {dandy['puntos']} pts y deja al resto buscando cobertura",
        f"Festival de {dandy['equipo']} ({dandy['puntos']} pts) en una J{j} con curvas y sorpresas",
        f"J{j}: {dandy['equipo']} se pasea en modo apisonadora mientras {farol['equipo']} pide la hora",
    ]
    titular = titulares[j % len(titulares)]

    sub_parts = [f"Media de la liga: {str(media).replace('.', ',')} pts"]
    if sorp:
        sub_parts.append(f"campanada de {sorp['equipo']}")
    sub_parts.append(f"cuchara para {farol['equipo']} ({farol['puntos']} pts)")
    subtitulo = " · ".join(sub_parts)

    rec_txt = " —¡récord absoluto de la temporada!—" if dandy.get("es_record") else ""
    p1 = (
        f"Si alguien tenía dudas de quién mandaba este fin de semana, {dandy['equipo']} las despejó a base de picas: "
        f"{dandy['puntos']} puntos{rec_txt} para coronarse Dandy indiscutible de la Jornada {j}, "
        f"sacándole {dif} puntos al segundo ({facts['segundo']['equipo']}, {facts['segundo']['puntos']} pts) "
        f"con una media liguera de {str(media).replace('.', ',')}."
    )

    p2_bits = []
    if sorp:
        p2_bits.append(
            f"La sorpresa del boleto llevó la firma de {sorp['equipo']} ({sorp['puntos']} pts, {sorp['nota']})."
        )
    if bat and (not sorp or bat["equipo"] != sorp["equipo"]):
        p2_bits.append(
            f"En la cara B, batacazo sonado de {bat['equipo']} (top {bat['fifa_pos']} en FIFA), "
            f"que se despeñó hasta el {bat['pos_jornada']}º puesto semanal con solo {bat['puntos']} pts."
        )
    if paliza:
        p2_bits.append(
            f"En Apertura, la mayor paliza fue el {paliza['gl']}-{paliza['gv']} de {paliza['l']} ante {paliza['v']}"
            + (f", mientras que {apretado['l']} y {apretado['v']} se dejaron las uñas en un {apretado['gl']}-{apretado['gv']}." if apretado and apretado != paliza else ".")
        )
    p2 = " ".join(p2_bits) or "Jornada muy igualada en la zona media, con cada pica cotizando a precio de oro en Apertura."

    p3_bits = [
        f"La cuchara de madera de la J{j} se fue para {farol['equipo']} con {farol['puntos']} puntos: toca terapia de mercado."
    ]
    if pufo and pufo.get("jugador"):
        p3_bits.append(
            f"En la sección de gafes, {pufo['equipo']} sigue mirando de reojo a {pufo['jugador']} ({pufo['puntos']} pts acumulados)."
        )
    if bomb and bomb.get("jugador"):
        imp_m = f"{bomb['importe'] / 1000000:.2f}".replace(".", ",")
        p3_bits.append(
            f"Y en los despachos, todavía resuena el bombazo de {bomb['comprador']} por {bomb['jugador']} ({imp_m} M€)."
        )
    if next_j:
        p3_bits.append(f"Ojo a la J{next_j}: nadie puede dormirse antes del cierre.")
    p3 = " ".join(p3_bits)

    cierres = [
        f"A ajustar alineaciones que la J{next_j or j + 1} no perdona ni una pica negativa.",
        "Esto es 10 managers, 0 ideas: hoy eres Dandy y el lunes buscas chollos en saldo negativo.",
        "Que nadie toque el botón del pánico… salvo que lleve tres jornadas mirando el descenso.",
    ]
    return {
        "titular": titular,
        "subtitulo": subtitulo,
        "parrafos": [p1, p2, p3],
        "cierre": cierres[j % len(cierres)],
    }


def build_round_chronicle(summary):
    """Construye la newsletter/crónica de la última jornada (híbrido Gemini + local)."""
    detalles = summary.get("equipos_detalle") or []
    clasif = summary.get("clasificacion") or []
    if not detalles:
        return None

    j_target = summary.get("jornada_anterior") if not summary.get("jornada_en_directo", True) else summary.get("jornada_liga_actual")
    if not j_target:
        j_target = summary.get("jornada_liga_actual") or 1

    fifa_pos_map = {r["equipo"]: r.get("posicion", 10) for r in clasif}
    ranking = []
    for d in detalles:
        j_entry = None
        for j in d.get("jornadas") or []:
            m = re.search(r"(\d+)", str(j.get("jornada", "")))
            if m and int(m.group(1)) == int(j_target):
                j_entry = j
                break
        if not j_entry and d.get("jornadas"):
            played = [x for x in d["jornadas"] if (x.get("puntos") or 0) > 0]
            j_entry = played[-1] if played else d["jornadas"][-1]
        pts = (j_entry or {}).get("puntos") or 0
        ranking.append({
            "equipo": d["equipo"],
            "puntos": pts,
            "fifa_pos": fifa_pos_map.get(d["equipo"], 10),
        })

    ranking.sort(key=lambda x: (-x["puntos"], x["fifa_pos"]))
    for idx, row in enumerate(ranking, start=1):
        row["pos"] = idx

    if not ranking or ranking[0]["puntos"] <= 0:
        return None

    media = round(sum(r["puntos"] for r in ranking) / len(ranking), 1)
    dandy_r = ranking[0]
    second_r = ranking[1] if len(ranking) > 1 else ranking[0]
    farol_r = ranking[-1]
    margen = dandy_r["puntos"] - second_r["puntos"]

    rec_global = (summary.get("premios_individuales") or {}).get("record_puntuacion_jornada") or {}
    es_record = rec_global.get("equipo") == dandy_r["equipo"] and rec_global.get("puntos") == dandy_r["puntos"]

    # Buscar partidos de Apertura de esa jornada
    ap_matches = []
    for t in summary.get("torneos") or []:
        if t.get("id") == 137614 or "apertura" in (t.get("nombre") or "").lower():
            rondas = t.get("rondas") or ((t.get("fases") or [{}])[0].get("rondas") or [])
            for rnd in rondas:
                if re.search(rf"\b[JR]{j_target}\b", str(rnd.get("jornada", "")), re.I):
                    ap_matches = [
                        p for p in (rnd.get("partidos") or [])
                        if isinstance(p.get("gl"), (int, float)) and isinstance(p.get("gv"), (int, float))
                    ]
                    break
            if not ap_matches:
                played_rnds = [
                    r for r in rondas
                    if any(isinstance(p.get("gl"), (int, float)) for p in (r.get("partidos") or []))
                ]
                if played_rnds:
                    ap_matches = [
                        p for p in (played_rnds[-1].get("partidos") or [])
                        if isinstance(p.get("gl"), (int, float)) and isinstance(p.get("gv"), (int, float))
                    ]
            break

    paliza = max(ap_matches, key=lambda p: abs(p["gl"] - p["gv"]), default=None)
    apretado = min(ap_matches, key=lambda p: abs(p["gl"] - p["gv"]), default=None)

    # Sorpresa: mejor salto respecto a posición FIFA (priorizando quien ganó su partido contra un rival superior)
    sorpresa_r = None
    best_upset_score = -999
    for p in ap_matches:
        if p["gl"] == p["gv"]:
            continue
        winner, loser = (p["l"], p["v"]) if p["gl"] > p["gv"] else (p["v"], p["l"])
        w_pts, l_pts = (p["gl"], p["gv"]) if p["gl"] > p["gv"] else (p["gv"], p["gl"])
        diff_rank = fifa_pos_map.get(winner, 5) - fifa_pos_map.get(loser, 5)
        if diff_rank > best_upset_score and winner != dandy_r["equipo"]:
            best_upset_score = diff_rank
            sorpresa_r = {
                "equipo": winner,
                "puntos": w_pts,
                "nota": f"tumbó {w_pts}-{l_pts} a {loser} (#{fifa_pos_map.get(loser, '?')} FIFA)",
            }
    if not sorpresa_r or best_upset_score <= 0:
        jump = max(
            (r for r in ranking if r["equipo"] != dandy_r["equipo"]),
            key=lambda r: r["fifa_pos"] - r["pos"],
            default=second_r,
        )
        sorpresa_r = {
            "equipo": jump["equipo"],
            "puntos": jump["puntos"],
            "nota": f"{jump['pos']}º de la jornada siendo #{jump['fifa_pos']} en FIFA",
        }

    # Batacazo: mayor caída de un Top 4 FIFA en la jornada
    batacazo_cands = [r for r in ranking if r["fifa_pos"] <= 4 and r["pos"] >= 6]
    batacazo_r = max(batacazo_cands, key=lambda r: r["pos"] - r["fifa_pos"], default=None)
    batacazo = {
        "equipo": batacazo_r["equipo"],
        "puntos": batacazo_r["puntos"],
        "fifa_pos": batacazo_r["fifa_pos"],
        "pos_jornada": batacazo_r["pos"],
    } if batacazo_r else None

    # Mayor pufo de la liga
    pufo = None
    for d in detalles:
        w = (d.get("stats_perfil") or {}).get("worst")
        if isinstance(w, dict) and isinstance(w.get("player"), dict) and isinstance(w.get("points"), (int, float)):
            if pufo is None or w["points"] < pufo["puntos"]:
                pufo = {
                    "equipo": d["equipo"],
                    "jugador": w["player"].get("name", ""),
                    "puntos": w["points"],
                    "nota": f"{w['player'].get('name', '')} ({w.get('used', 0)} alineac.)",
                }

    mercado = summary.get("mercado_reciente") or []
    bombazo = max(mercado, key=lambda x: x.get("importe", 0), default=None)

    facts = {
        "jornada": int(j_target),
        "siguiente_jornada": summary.get("jornada_siguiente"),
        "media_jornada": media,
        "margen_dandy": margen,
        "dandy": {
            "equipo": dandy_r["equipo"],
            "puntos": dandy_r["puntos"],
            "es_record": es_record,
            "nota": f"+{margen} pts al 2º" + (" · Récord de la liga" if es_record else ""),
        },
        "segundo": {"equipo": second_r["equipo"], "puntos": second_r["puntos"]},
        "farolillo": {
            "equipo": farol_r["equipo"],
            "puntos": farol_r["puntos"],
            "nota": f"{round(media - farol_r['puntos'], 1):.1f}".replace(".", ",") + " pts bajo la media",
        },
        "sorpresa": sorpresa_r,
        "batacazo": batacazo,
        "pufo": pufo,
        "bombazo": {
            "jugador": bombazo.get("jugador"),
            "comprador": bombazo.get("comprador"),
            "importe": bombazo.get("importe", 0),
        } if bombazo else None,
        "paliza": paliza,
        "duelo_apretado": apretado,
        "ranking_jornada": ranking,
    }

    # Reutilizar crónica Gemini en caché si ya se generó para esta misma jornada con los mismos puntos
    prev = load_previous_chronicle()
    copy_data = None
    fuente = "local"
    if (
        isinstance(prev, dict)
        and prev.get("jornada") == int(j_target)
        and prev.get("fuente") == "gemini"
        and prev.get("ranking_jornada") == ranking
    ):
        copy_data = {
            "titular": prev.get("titular", ""),
            "subtitulo": prev.get("subtitulo", ""),
            "parrafos": prev.get("parrafos", []),
            "cierre": prev.get("cierre", ""),
        }
        fuente = "gemini"
    else:
        gem = generate_gemini_chronicle(facts)
        if gem:
            copy_data = gem
            fuente = "gemini"
        else:
            copy_data = generate_local_chronicle_copy(facts)
            fuente = "local"

    wa_lines = [
        f"📰 *LA CRÓNICA DE LA JORNADA {j_target} · SEG.AUX*",
        f"*{copy_data['titular']}*",
        f"_{copy_data.get('subtitulo', '')}_",
        "",
        *copy_data.get("parrafos", []),
        "",
        f"🎩 *El Dandy:* {dandy_r['equipo']} ({dandy_r['puntos']} pts)",
        f"⚡ *La Sorpresa:* {sorpresa_r['equipo']} ({sorpresa_r['puntos']} pts)",
        f"🥄 *El Farolillo:* {farol_r['equipo']} ({farol_r['puntos']} pts)",
        "",
        f"💬 _{copy_data.get('cierre', '')}_",
        "🔗 https://marc-post.github.io/biwenger-seg-aux/#cronica",
    ]

    return {
        "jornada": int(j_target),
        "fuente": fuente,
        "titular": copy_data["titular"],
        "subtitulo": copy_data.get("subtitulo", ""),
        "parrafos": copy_data.get("parrafos", []),
        "cierre": copy_data.get("cierre", ""),
        "media_jornada": media,
        "dandy": facts["dandy"],
        "farolillo": facts["farolillo"],
        "sorpresa": sorpresa_r,
        "pufo": pufo,
        "ranking_jornada": ranking,
        "texto_whatsapp": "\n".join(wa_lines),
    }


def main():
    token = login()
    league = LEAGUE_ID
    user = resolve_user_id(token, league, USER_ID)

    print(f"\nDescargando datos de la liga {league} (usuario {user}, version {VERSION})...")
    league_data = fetch(
        BASE_API, token, league, user,
        "league",
        {"fields": "*,standings,tournaments,group,settings(description)"},
        "raw_league.json",
    )
    board = fetch(
        BASE_API, token, league, user,
        f"league/{league}/board",
        {"type": "round,market,bonus", "limit": 50},
        "raw_board.json",
    )

    standings = normalize_standings(league_data)
    user_names_by_id = {r["id"]: r["equipo"] for r in standings}

    print("\nDescargando catalogo de LaLiga y perfiles completos de los 10 equipos...")
    catalog, rounds_map = fetch_laliga_players(score_id=1)
    equipos_detalle, record_jornada, top_fichajes, puntos_map = fetch_teams_details(
        token, league, user, standings, catalog
    )

    print("\nDescargando torneos activos (Liga Apertura) y cruzando puntuaciones...")
    torneos, j_liga, r_torneo = fetch_tournaments_detail(
        token, league, user, league_data, user_names_by_id, puntos_map
    )

    round_state = detect_round_status(rounds_map, j_liga)
    j_liga = round_state["jornada_actual"] or j_liga
    mercado_reciente = extract_recent_market(board, catalog, limit=30)

    summary = {
        "ultima_actualizacion": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "jornada_liga_actual": j_liga,
        "jornada_en_directo": round_state["en_directo"],
        "jornada_anterior": round_state["jornada_anterior"],
        "jornada_siguiente": round_state["jornada_siguiente"],
        "ronda_torneo_actual": r_torneo,
        "bote_total_euros": 200,
        "clasificacion": standings,
        "torneos": torneos,
        "premios_individuales": {
            "record_puntuacion_jornada": record_jornada,
            "top_10_mejores_fichajes": top_fichajes,
        },
        "mercado_reciente": mercado_reciente,
        "equipos_detalle": equipos_detalle,
    }
    cronica = build_round_chronicle(summary)
    if cronica:
        summary["cronica_jornada"] = cronica
    save("datos_liga.json", summary)

    print(f"\n=== RANKING FIFA (PICAS AS) - LIGA J{j_liga} / TORNEO J{r_torneo} ===")
    for r in standings:
        val_fmt = f"{r['valor_equipo']:,}".replace(",", ".")
        inc_fmt = f"{r['incremento_diario']:+,}".replace(",", ".")
        print(
            f"  {r['posicion']:>2}  {r['equipo']:<20} {r['puntos']:>3} pts | "
            f"{val_fmt:>10} EUR ({inc_fmt} EUR) | {r['num_jugadores']} jug."
        )

    if record_jornada["puntos"] > 0:
        print(
            f"\n★ Récord en 1 Jornada: {record_jornada['equipo']} "
            f"con {record_jornada['puntos']} pts ({record_jornada['jornada']})"
        )

    update_html_in_place(summary)
    print("\n[OK] Todo listo. Abre biwenger-seg-aux-2026-27.html en tu navegador.")


if __name__ == "__main__":
    main()