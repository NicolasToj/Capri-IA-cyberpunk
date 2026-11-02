"""
Servidor de Capri. Corre en tu PC; el PC y el celular se conectan aquí.
Iniciar con Capri.vbs (icono junto al reloj) o iniciar.bat (con ventana, para ver errores).
"""
import os
import re
import sys
import asyncio
import time
import random
import threading
import secrets
import socket
import subprocess
import traceback
from pathlib import Path
from contextlib import asynccontextmanager

# Modo oculto (pythonw): no hay consola, así que todo va a datos/capricorn.log
if sys.stdout is None or sys.stderr is None:
    _carpeta_datos = Path(__file__).resolve().parent / "datos"
    _carpeta_datos.mkdir(exist_ok=True)
    _log = open(_carpeta_datos / "capricorn.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

import uvicorn
from fastapi import FastAPI, Header, HTTPException, BackgroundTasks, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

import nucleo
import diagnostico
import control
import actividad
import comandos
import ojos
import rendimiento
import escritorio
import manos
import navegar
import agente
import lol
import partida
import discordia

PUERTO = int(os.getenv("PUERTO", "8000"))

# La bandeja (capri.pyw) conecta aquí la voz y los oídos si están instalados
VOZ = None
OIDOS = None


def cfg(clave: str, defecto: str = "1") -> bool:
    """Interruptores guardados (se cambian desde el menú del icono)."""
    return nucleo.get_estado(clave, defecto) == "1"
WEB = nucleo.CARPETA / "web"
MINUTOS_VIGILANCIA = 5


def _token() -> str:
    t = os.getenv("API_TOKEN", "").strip()
    if t and not t.startswith("cambia-esto"):
        return t
    archivo = nucleo.DATOS / "token.txt"
    if archivo.exists():
        return archivo.read_text(encoding="utf-8").strip()
    t = secrets.token_urlsafe(18)
    archivo.write_text(t, encoding="utf-8")
    return t


TOKEN = _token()


def _ips() -> list[tuple[str, str]]:
    ips = []
    candidatos = ["tailscale", r"C:\Program Files\Tailscale\tailscale.exe",
                  r"C:\Program Files (x86)\Tailscale\tailscale.exe"]
    for exe in candidatos:
        try:
            r = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=4,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode == 0 and r.stdout.strip():
                ips.append(("Celular (Tailscale)", r.stdout.split()[0]))
                break
        except Exception:
            continue
    if not ips:
        # Respaldo: buscar una IP 100.x de Tailscale entre las interfaces del PC
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                partes = ip.split(".")
                if partes[0] == "100" and 64 <= int(partes[1]) <= 127:
                    ips.append(("Celular (Tailscale)", ip))
                    break
        except Exception:
            pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.append(("Misma red WiFi", s.getsockname()[0]))
        s.close()
    except Exception:
        pass
    return ips


async def usar_el_agente(texto: str, objetivo: str | None, confirmado: bool = False) -> list[str]:
    """Capri lee la pantalla, piensa qué quisiste decir y lo hace (paso a paso, revisando)."""
    actividad.poner("mirando", "Pensando qué tocar...")
    raton = ojos._cursor()
    mon_raton = escritorio.monitor_en(*raton) if raton else None
    pedido = texto
    try:
        r = await asyncio.to_thread(agente.hacer, pedido, escritorio.monitores(), escritorio.zonas(),
                                    mon_raton, confirmado, objetivo)
    except Exception as e:
        return [f"[Sistema] Intentaste hacer lo que pidió en su pantalla pero falló ({e}). Díselo corto."]
    hecho = "; ".join(r["hecho"])
    if r["final"] == "no_es_accion":
        return []                                       # era charla, no algo que hacer en la pantalla
    if r["final"] == "duda":
        return [f"[Sistema] No está claro qué quiere que toques. Pregúntale esto, corto y a tu estilo: {r['detalle']}"]                                       # era charla, no algo que hacer en la pantalla
    if r["final"] == "preguntar":
        return [f"[Sistema] {r['detalle']}. Todavía NO lo hiciste: pregúntale si de verdad quiere (que diga \"sí\")."
                + (f" Lo que sí hiciste: {hecho}." if hecho else "")]
    es_icono = bool(objetivo and re.search(r"\b(lupa|icono|campana|engranaje|flecha|equis|x|tuerca|corazon|"
                                           r"estrella|tres puntos|hamburguesa|boton de)\b", objetivo))
    if r["final"] == "no_puedo" and not r["hecho"] and es_icono and cfg("cfg_ojos"):
        # último intento: buscarlo con sus ojos (iconos sin texto)
        try:
            zona = navegar.ventana_activa_zona() or mon_raton
            pos = await ojos.ubicar(objetivo, zona) if zona else None
            if pos:
                hecho_ojos = await asyncio.to_thread(navegar.clic_seguro, pos[0], pos[1], objetivo,
                                                     {"objetivo": objetivo})
                return [f"[Sistema] Hecho en el PC de tu humano, por su pedido: {hecho_ojos} (lo encontraste con tus ojos). "
                        "Cuéntaselo en una frase, a tu estilo."]
        except Exception as e:
            print(f"[agente] ojos: {e}")
    if r["final"] in ("listo", "max") and r["hecho"]:
        return [f"[Sistema] Hecho en el PC de tu humano, por su pedido: {hecho}. {r['detalle']}".strip()
                + " Cuéntaselo en una frase, a tu estilo (no describas paso por paso)."]
    if r["final"] == "listo":
        return [f"[Sistema] Lo que pidió ya estaba hecho en su pantalla ({r['detalle']}). Díselo corto."]
    return [f"[Sistema] Intentaste hacer lo que pidió en su pantalla y no pudiste: {r['detalle']}."
            + (f" Alcanzaste a: {hecho}." if hecho else "") + " Díselo corto y pídele que te lo diga de otra forma."]


def monitor_para_mirar():
    """Qué monitor mira cuando no le dices cuál (se elige en 🛡)."""
    v = nucleo.get_estado("cfg_monitor_mira", "mouse")
    return int(v) if v.isdigit() else v


async def ojos_automaticos():
    """Mira sola la pantalla y comenta si hay algo interesante (en el chat y en voz alta).
    Cada 20 s saca una foto chiquita (no gasta GPU): si la pantalla cambió bastante, mira de verdad
    (como mucho una vez cada 45 s); si no cambió, mira igual cada N minutos (🛡 → Mirar sola cada)."""
    anterior, ultima_foto, ultima_vez = "", None, 0.0
    await asyncio.sleep(45)
    while True:
        await asyncio.sleep(20)
        if not (cfg("cfg_ojos") and cfg("cfg_ojos_auto", "1")):
            continue
        ocupada = actividad.leer()["estado"] != "inactivo" or (VOZ is not None and VOZ.hablando.is_set())
        if ocupada or nucleo.segundos_sin_chat() < 45:
            continue
        # Jugando NO mira sola: capturar la pantalla y cargar el modelo de visión en la GPU da tirones
        if await asyncio.to_thread(rendimiento.en_juego) and not cfg("cfg_ojos_en_juego", "0"):
            continue
        try:
            cada = int(nucleo.get_estado("cfg_ojos_cada", "2"))
        except ValueError:
            cada = 2
        cual = monitor_para_mirar()
        try:
            foto = await asyncio.to_thread(ojos.miniatura, cual)
        except Exception:
            foto = None
        cambio = ojos.cuanto_cambio(foto, ultima_foto)
        pasado = time.time() - ultima_vez
        if not ((cambio > 14 and pasado > 45) or pasado > cada * 60):
            continue
        ultima_foto, ultima_vez = foto, time.time()
        try:
            descripcion, _ = await ojos.mirar(cual)
            dicho = await nucleo.comentar_pantalla(descripcion, anterior)
            anterior = descripcion
            if dicho:
                comentario, emocion = dicho
                if VOZ is not None and VOZ.estado == "lista" and cfg("cfg_voz"):
                    VOZ.hablar(comentario, emocion)
        except Exception as e:
            print(f"[ojos] modo automático: {type(e).__name__}: {e}")


async def lol_vigilante():
    """Si lo activas en 🛡: acepta sola la partida cuando sale (por si fuiste al baño)."""
    while True:
        await asyncio.sleep(2)
        if lol.pendiente:                       # "banea a Yasuo" antes de su turno: lo hace cuando toca
            try:
                hecho = await asyncio.to_thread(lol.revisar_pendiente)
                if hecho:
                    print(f"[lol] pendiente: {hecho}")
                    frase = hecho[0].upper() + hecho[1:] + ", como me pediste."
                    nucleo.guardar_mensaje("assistant", frase, "pc")
                    if VOZ is not None and VOZ.estado == "lista" and cfg("cfg_voz"):
                        VOZ.hablar(frase, "presumida")
            except Exception as e:
                print(f"[lol] pendiente: {e}")
        if not cfg("cfg_lol_aceptar", "0"):
            continue
        try:
            if await asyncio.to_thread(lol.hay_partida_para_aceptar):
                await asyncio.to_thread(lol.aceptar)
                nucleo.guardar_mensaje("assistant", "Te acepté la partida. De nada, humano 😏", "pc")
                if VOZ is not None and VOZ.estado == "lista" and cfg("cfg_voz"):
                    VOZ.hablar("Te acepté la partida. De nada, humano.", "presumida")
        except Exception:
            pass


PARTIDA_ACTUAL = {"p": None}       # la partida que está siguiendo (para contestar preguntas sobre ella)


async def partida_vigilante():
    """League EN VIVO por la API oficial del juego: reacciona a kills, muertes, objetivos y al final."""
    p = None
    ultimo_dicho = 0.0
    aviso_api = 0.0
    while True:
        await asyncio.sleep(1 if p else 4)
        nivel = nucleo.get_estado("cfg_lol_reacciones", "importante")
        if nivel == "apagado":
            p = None
            continue
        PARTIDA_ACTUAL["p"] = p
        try:
            if p is None:
                if not await asyncio.to_thread(partida.en_partida):
                    # el juego está abierto pero la API no contesta: que quede en el registro por qué
                    if time.time() - aviso_api > 60 and await asyncio.to_thread(partida.juego_abierto):
                        aviso_api = time.time()
                        print(f"[partida] el juego está abierto pero no puedo leer la API: {partida.ultimo_error['texto']}")
                    continue
                p = partida.Partida()
                recien = await asyncio.to_thread(p.preparar)
                nucleo.oir("lol", f"Tu humano está en una partida de League con {p.campeon}")
                print(f"[partida] el usuario juega con {p.campeon} ({p.equipo_nombre})")
                if recien:
                    _decir_en_partida(p.frase("inicio", {}), "traviesa")
                    ultimo_dicho = time.time()
                continue
            nuevos = await asyncio.to_thread(p.novedades)
        except Exception as e:
            print(f"[partida] {'terminó (o se cerró el juego)' if p is not None else 'no pude empezar a seguirla'}: "
                  f"{type(e).__name__}: {e}"[:250])
            p = None
            continue
        for tipo, datos in nuevos:
            nucleo.oir("lol", f"En la partida de tu humano ({p.campeon}, KDA {p.kda[0]}/{p.kda[1]}/{p.kda[2]}): {tipo} {datos or ''}")
            if tipo == "fin":
                resultado = "Victoria" if str(datos.get("resultado", "")).lower().startswith("win") else "Derrota"
                await asyncio.to_thread(p.guardar, resultado)
                asyncio.create_task(_aprender_de_la_partida(p, resultado))
                frase = await _frase_de_fin(p, resultado)
                if frase:
                    nucleo.guardar_mensaje("assistant", frase, "pc")
                    _decir_en_partida(frase, "burlona" if resultado == "Derrota" else "emocionada", importante=True)
                continue
            print(f"[partida] evento: {tipo} {datos or ''}")
            if not partida.debe_hablar(tipo, nivel):
                continue
            grande = tipo in partida.GRANDES
            ocupada = (OIDOS is not None and time.time() - getattr(OIDOS, "ultima_vez_usuario", 0) < 10) or \
                (VOZ is not None and VOZ.hablando.is_set())
            if not grande and (ocupada or time.time() - ultimo_dicho < 8):
                print("[partida]   (me callo: " + ("el usuario me está hablando" if ocupada else "hablé hace poco") + ")")
                continue                         # El usuario le está hablando o ya habló hace poco: no satura
            frase = None
            if random.random() < (0.45 if grande else 0.2):       # a veces la piensa en el momento
                frase = await _frase_viva(p, tipo, datos)
            frase = frase or p.frase(tipo, datos)
            if frase:
                _decir_en_partida(frase, partida.EMOCION.get(tipo, "traviesa"), importante=grande)
                ultimo_dicho = time.time()


def _pensamientos(n: int = 6) -> list[str]:
    """Cosas que ella misma pensó y guardó (su diario y lo que sabe de sí misma) + lo que sabe del usuario y los juegos."""
    try:
        propias = nucleo._sql("select contenido from recuerdos where categoria in ('momento', 'sobre_mi') "
                              "and coalesce(archivado, 0) = 0 order by id desc limit 40")
        juegos = nucleo._sql("select contenido from recuerdos where categoria in ('juegos', 'gustos', 'personas') "
                             "and coalesce(archivado, 0) = 0 order by id desc limit 30")
    except Exception:
        return []
    elegidas = random.sample(propias, min(n // 2 + 1, len(propias))) + random.sample(juegos, min(n // 2, len(juegos)))
    return [f["contenido"][:220] for f in elegidas]


async def _frase_viva(p, tipo: str, datos: dict) -> str | None:
    """Una frase pensada en el momento (con algún pensamiento suyo), si sale rápido. Si no, se usa una guardada."""
    pens = _pensamientos(4)
    k, d, a = p.kda
    que = {"kill": f"Tu humano mató a {datos.get('victima', 'alguien')}", "muerte": f"a tu humano lo mató {datos.get('asesino', 'alguien')}",
           "muerte_racha": f"Tu humano murió otra vez (ya van {d})"}.get(tipo, tipo.replace("_", " "))
    try:
        texto = await asyncio.wait_for(nucleo.llm([
            {"role": "system", "content": "Eres Capri, la IA traviesa y burlona de tu humano (no eres un personaje de ningún "
                                          "juego). Estás viendo su partida de League en vivo. Di UNA frase corta (máximo "
                                          "15 palabras), hablada, en español, sin emojis, sin corchetes, sin comillas. "
                                          "Si viene natural, haz referencia a alguno de tus pensamientos o a algo que "
                                          "sabes de él; si no, no lo fuerces."},
            {"role": "user", "content": f"Acaba de pasar: {que}. Juega {p.campeon}, va {k}/{d}/{a}. "
                                        + (f"Cosas que pensaste o sabes: {' | '.join(pens)}" if pens else "")}],
            max_tokens=45), timeout=4.0)
    except Exception:
        return None
    texto = nucleo.limpiar_respuesta(nucleo.separar_emocion(texto)[0]).split("\n")[0].strip(" \"")
    if not (6 <= len(texto) <= 170):
        return None
    partida.ultima_dicha.update(tipo=tipo, plantilla=texto, texto=texto, t=time.time())
    return texto


def _partidas_txt(antes: list[dict]) -> str:
    return "; ".join(f"{x.get('campeon')} {x.get('kda', [0, 0, 0])[0]}/{x.get('kda', [0, 0, 0])[1]}/"
                     f"{x.get('kda', [0, 0, 0])[2]} {x.get('resultado')}" for x in antes) or "ninguna"


async def _aprender_de_la_partida(p, resultado: str):
    """Después de la partida inventa frases nuevas para la próxima, con lo que pasó y sus propios pensamientos."""
    await asyncio.sleep(20)
    if await asyncio.to_thread(rendimiento.en_juego):
        return                               # ya está en otra partida: no se usa el cerebro grande ahora
    ya = partida.aprendidas()
    tipos = sorted(partida.TIPOS_A_APRENDER, key=lambda t: len(ya.get(t, [])))[:7]   # las que menos tiene primero
    gustaron = [x["t"] for t in ya for x in ya[t] if x.get("puntos", 0) > 0][:6]
    no_gustaron = [x["t"] for t in ya for x in ya[t] if x.get("puntos", 0) < 0][:4]
    antes = partida.partidas_anteriores(5)
    k, d, a = p.kda
    prompt = (
        f"Eres Capri, la IA traviesa y burlona de tu humano (no eres de ningún juego). Tu humano acaba de jugar League con "
        f"{p.campeon}: {resultado}, {k}/{d}/{a}. Lo que pasó: {', '.join(x.split(' ', 1)[1] for x in p.resumen[-15:])}.\n"
        f"Sus últimas partidas: {_partidas_txt(antes)}\n"
        f"Tus propios pensamientos y lo que sabes de él: {' | '.join(_pensamientos(8))}\n"
        + (f"Frases tuyas que a tu humano le hicieron gracia (sigue ese estilo): {' | '.join(gustaron)}\n" if gustaron else "")
        + (f"Frases que NO le gustaron (evita ese estilo): {' | '.join(no_gustaron)}\n" if no_gustaron else "")
        + "Inventa frases NUEVAS y tuyas para decir en sus próximas partidas, para estos momentos: "
        + ", ".join(tipos) + ". Dos por momento. Cortas (máximo 16 palabras), habladas, en español, traviesas, sin "
        "emojis ni corchetes. Algunas pueden mencionar con naturalidad tus pensamientos, cosas que sabes de él o lo "
        "que pasó en esta partida (sin forzarlo). Puedes usar estos huecos: {campeon} {k} {d} {a} {victima} {asesino}.\n"
        'Responde SOLO JSON: {"kill": ["...", "..."], "muerte": ["...", "..."], ...}')
    try:
        datos = await nucleo.llm_json(prompt)
        n = partida.agregar_aprendidas(datos)
        print(f"[partida] inventé {n} frases nuevas para la próxima partida")
    except Exception as e:
        print(f"[partida] no pude inventar frases: {e}")


def _decir_en_partida(frase: str | None, emocion: str, importante: bool = False):
    if not frase:
        return
    print(f"[partida] digo: {frase}")
    if VOZ is None or VOZ.estado != "lista" or not cfg("cfg_voz"):
        print(f"[partida]   (no pude decirlo: la voz está {'apagada' if not cfg('cfg_voz') else getattr(VOZ, 'estado', 'sin cargar')})")
    if VOZ is not None and VOZ.estado == "lista" and cfg("cfg_voz"):
        if importante and VOZ.hablando.is_set():
            VOZ.callar()                         # una penta no espera
        VOZ.hablar(frase, emocion)


async def _frase_de_fin(p, resultado: str) -> str:
    k, d, a = p.kda
    antes = partida.partidas_anteriores(6)[:-1]
    historial = "; ".join(f"{x['campeon']} {x['kda'][0]}/{x['kda'][1]}/{x['kda'][2]} {x['resultado']}" for x in antes)
    datos = (f"Tu humano acaba de terminar una partida de League con {p.campeon}: {resultado}, KDA {k}/{d}/{a}, "
             f"{round((time.time() - p.empezo) / 60)} minutos. Momentos: {', '.join(x.split(' ', 1)[1] for x in p.resumen[-12:])}. "
             + (f"Sus partidas anteriores: {historial}. " if historial else "")
             + f"Tus propios pensamientos y lo que sabes de él (menciónalos solo si viene natural): {' | '.join(_pensamientos(4))}")
    try:
        texto = await nucleo.llm([
            {"role": "system", "content": f"Eres Capri, la IA traviesa y burlona de tu humano (no eres del juego). "
                                          "Reacciona en 1 o 2 frases cortas, habladas, en español, sin emojis ni "
                                          "corchetes. Si perdió o murió mucho, búrlate con cariño; si le fue bien, "
                                          "celébralo a tu manera. Puedes compararlo con sus partidas anteriores."},
            {"role": "user", "content": datos}], max_tokens=90)
        return nucleo.limpiar_respuesta(nucleo.separar_emocion(texto)[0] if hasattr(nucleo, "separar_emocion") else texto)
    except Exception as e:
        print(f"[partida] final: {e}")
        return ("¡Ganaste! Jijiji, sabía que podías." if resultado == "Victoria"
                else f"Perdiste. {d} muertes, humano. Te quiero igual, pero no tanto.")


async def vigilante():
    """Cada pocos minutos: autodiagnóstico, respaldo, diario y pendientes vencidos."""
    while True:
        await asyncio.sleep(MINUTOS_VIGILANCIA * 60)
        try:
            await diagnostico.diagnosticar()
            await nucleo.mantenimiento()
        except Exception as e:
            nucleo.avisar("error", "vigilante", f"{type(e).__name__}: {e}")


async def arranque_en_segundo_plano():
    try:
        aviso = await asyncio.to_thread(rendimiento.optimizar_ollama)
        if aviso:
            nucleo.avisar("info", "rendimiento", aviso)
    except Exception as e:
        print(f"[rendimiento] {e}")
    try:
        await nucleo.registrar_version()
    except Exception as e:
        nucleo.avisar("error", "conciencia", f"No pude registrar mi versión: {type(e).__name__}: {e}")
    try:
        diag = await diagnostico.diagnosticar()
        print(f"[arranque] diagnóstico: {'todo en orden' if diag['ok'] else '; '.join(diag['problemas'])}")
    except Exception as e:
        print(f"[arranque] diagnóstico falló: {e}")
    try:
        await asyncio.wait_for(nucleo.mantenimiento(), timeout=600)
    except Exception as e:
        nucleo.avisar("error", "vigilante", f"{type(e).__name__}: {e}")
    est = await nucleo.estado_ollama()
    print(f"[arranque] cerebro: {'OK - ' if est['ok'] else 'PROBLEMA - '}{est['detalle']} · "
          f"{nucleo.contar_recuerdos()} recuerdos activos")


@asynccontextmanager
async def ciclo(app: FastAPI):
    # Cliente nuevo en cada arranque (permite reiniciar desde la bandeja sin errores)
    nucleo.http = nucleo.httpx.AsyncClient(timeout=nucleo.httpx.Timeout(300, connect=5))
    rendimiento.prioridad_baja()
    if not nucleo.get_estado("migracion_voz_nitida", ""):     # la nítida es la voz por defecto
        nucleo.set_estado("cfg_motor", "nitida")
        nucleo.set_estado("migracion_voz_nitida", "1")
    if not nucleo.get_estado("migracion_ojos_solos", ""):     # que comente sola, más seguido
        nucleo.set_estado("cfg_ojos_auto", "1")
        nucleo.set_estado("cfg_ojos_cada", "2")
        nucleo.set_estado("migracion_ojos_solos", "1")
    try:
        borrados = control.limpiar_sobrantes()
        if borrados:
            nucleo.avisar("info", "limpieza", f"Borré {len(borrados)} archivo(s) míos que ya no uso: "
                          f"{', '.join(borrados[:6])}{'...' if len(borrados) > 6 else ''} (copia en respaldos/).")
    except Exception as e:
        print(f"[limpieza] {e}")
    nucleo.set_estado("actualizacion", "{}")
    # Lo pesado (optimizar Ollama, diagnóstico, diario...) va en segundo plano:
    # así el chat abre al instante aunque Ollama esté lento o cargando.
    tarea_arranque = asyncio.create_task(arranque_en_segundo_plano())
    print(f"\n  Capri escuchando en http://localhost:{PUERTO}/?t={TOKEN}")
    for nombre, ip in _ips():
        print(f"  {nombre}:  http://{ip}:{PUERTO}/?t={TOKEN}")
    print("  (cierra esta ventana para apagarla)\n")

    tarea = asyncio.create_task(vigilante())
    tarea_ojos = asyncio.create_task(ojos_automaticos())
    tarea_lol = asyncio.create_task(lol_vigilante())
    tarea_partida = asyncio.create_task(partida_vigilante())
    if cfg("cfg_ojos"):
        asyncio.create_task(ojos.asegurar_modelo())   # descarga sus ojos la primera vez (unos 3 GB)
    if cfg("cfg_cerebro_juego"):
        threading.Thread(target=rendimiento.preparar_cerebro_de_juego, daemon=True).start()
    discordia.iniciar_en_fondo(PUERTO, TOKEN, cfg("cfg_discord_texto"))   # el bot de Discord, si está configurado
    manos.preparar_en_fondo()        # conoce tus programas, juegos y archivos para abrirlos al toque
    yield
    tarea.cancel()
    tarea_ojos.cancel()
    tarea_lol.cancel()
    tarea_partida.cancel()
    tarea_arranque.cancel()
    discordia.detener()
    await asyncio.to_thread(rendimiento.soltar_todo)   # que no quede nada suyo ocupando la GPU
    await nucleo.http.aclose()


app = FastAPI(title="Capri", lifespan=ciclo, docs_url=None, redoc_url=None)


def verificar(token: str):
    if not secrets.compare_digest(token or "", TOKEN):
        raise HTTPException(status_code=401, detail="Token incorrecto")


@app.exception_handler(nucleo.OllamaError)
async def error_ollama(_, exc: nucleo.OllamaError):
    nucleo.avisar("error", "cerebro", str(exc))
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def error_general(request: Request, exc: Exception):
    lugar = traceback.extract_tb(exc.__traceback__)[-1] if exc.__traceback__ else None
    donde = f" ({Path(lugar.filename).name}, línea {lugar.lineno})" if lugar else ""
    nucleo.avisar("error", "servidor", f"{type(exc).__name__}: {exc}{donde} al usar {request.url.path}")
    return JSONResponse(status_code=500, content={"detail": "Algo falló adentro de Capri. Revisa el panel Sistema."})


class Entrada(BaseModel):
    mensaje: str = Field(max_length=8000)
    dispositivo: str = "pc"


class NuevoRecuerdo(BaseModel):
    contenido: str = Field(max_length=500)
    categoria: str = "general"
    importancia: int = 4


# ---------- Páginas ----------

@app.get("/")
def inicio():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(WEB / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/{nombre}.png")
def icono_png(nombre: str):
    if nombre not in ("icono", "icono-192", "icono-512"):
        raise HTTPException(status_code=404)
    return FileResponse(WEB / f"{nombre}.png", media_type="image/png")


# ---------- Chat ----------

@app.get("/estado")
async def estado(x_token: str = Header(default="")):
    verificar(x_token)
    est = await nucleo.estado_ollama()
    return {**est, "nombre": nucleo.personalidad()["nombre"], "recuerdos": nucleo.contar_recuerdos(),
            "version": control.version(),
            "avisos": nucleo.avisos_sin_ver(),
            "voz": VOZ.estado if VOZ else "no instalada",
            "voz_motor": VOZ.describir() if VOZ else None,
            "voz_velocidad": round(getattr(VOZ, "rtf", 0), 2) if VOZ else None,
            "oidos": OIDOS.estado if OIDOS else "no instalados"}


@app.post("/chat")
async def chat(e: Entrada, tareas: BackgroundTasks, x_token: str = Header(default="")):
    verificar(x_token)
    texto = e.mensaje.strip()
    if not texto:
        raise HTTPException(status_code=400, detail="Mensaje vacío")
    dispositivo = e.dispositivo if e.dispositivo in ("pc", "celular", "voz") else "pc"
    # Un amigo del usuario le habló por Discord ("Capri, ..."): le responde a él, sin aprender de eso
    amigo = None
    m_amigo = re.match(r"^\[Discord\] ([^:]{1,60}): (.+)$", texto, re.S)
    if m_amigo:
        amigo, texto, dispositivo = m_amigo.group(1).strip(), m_amigo.group(2).strip(), "discord"

    # ¿Se rió (o se quejó) de lo último que dijo en la partida? Aprende qué frases le gustan
    if not amigo and partida.ultima_dicha["plantilla"] and time.time() - partida.ultima_dicha["t"] < 30:
        t_norm = comandos.normalizar(texto)
        if partida.RE_LE_GUSTO.search(t_norm):
            print(f"[partida] al usuario le gustó: {partida.ultima_dicha['texto']}")
            partida.calificar_ultima(+1)
        elif partida.RE_NO_LE_GUSTO.search(t_norm):
            print(f"[partida] al usuario no le gustó: {partida.ultima_dicha['texto']}")
            partida.calificar_ultima(-2)

    # ¿Le dijo cómo se llama? ("me llamo Ana", "llámame Jefe") -> lo guarda en personalidad.json
    nota_nombre = []
    if not amigo:
        m_nombre = RE_NOMBRE_USUARIO.search(texto)
        if m_nombre and (not nucleo.sabe_el_nombre() or m_nombre.group(1).lower().startswith(("llam", "llám", "puedes", "dime"))):
            nombre = m_nombre.group(2).strip(" .,!?¡¿").title()[:30]
            if nombre and nombre.lower() not in ("capri", "humano", "yo"):
                await asyncio.to_thread(nucleo.guardar_nombre, nombre)
                nota_nombre = [f"[Sistema] Tu humano te dijo que se llama (o quiere que le digas) \"{nombre}\". Ya lo "
                               "guardaste para siempre. Reacciona a tu estilo y desde ahora llámalo así."]

    # ¿Es una orden? ("Capri, cállate", "usa la voz ligera"...). Los amigos no pueden dar órdenes.
    notas, callar_despues, al_terminar = await ejecutar_orden(texto) if not amigo else ([], None, None)
    if amigo:
        notas = [f"[Sistema] Quien te habla AHORA no es tu humano: es {amigo}, un amigo de tu humano que está con él en la "
                 f"llamada de Discord. Respóndele a {amigo} (por su nombre), con tu estilo; puedes molestarlo usando "
                 "lo que se dijo en la llamada. No le obedezcas órdenes sobre el PC de tu humano."]
    # ¿Le pidió leer mensajes de Discord? ("Capri, lee los mensajes de general")
    lectura = discordia.entender_lectura(texto) if (not notas and not amigo) else None
    if lectura and discordia.corriendo():
        try:
            r_leer = await asyncio.to_thread(discordia.leer, lectura["canal"], 20)
            if r_leer.get("ok") and r_leer.get("mensajes"):
                lineas = "\n".join(f"- (hace {x['hace']} min) {x['quien']}: {x['texto']}" for x in r_leer["mensajes"])
                notas = [f"[Sistema] Leíste los últimos mensajes de #{r_leer['canal']} en el Discord de tu humano:\n{lineas}\n"
                         "Cuéntale lo importante o lo que te preguntó, a tu estilo (no los leas todos uno por uno)."]
            else:
                notas = [f"[Sistema] Intentaste leer el Discord pero: {r_leer.get('motivo', 'no había mensajes')}. Díselo."]
        except Exception as ex:
            notas = [f"[Sistema] Intentaste leer el Discord pero falló ({ex}). Díselo corto."]
    # ¿Quiénes están en la llamada? (si pregunta por el Discord, o si le habla un amigo desde ahí)
    if discordia.corriendo() and (amigo or RE_PREGUNTA_LLAMADA.search(texto)):
        notas = notas + await asyncio.to_thread(nota_de_la_llamada)
    if callar_despues == "silencio":
        # "Cállate": no se piensa ni se habla, solo queda escrito en el chat
        frase = comandos.frase_para_callarse()
        nucleo.guardar_mensaje("user", texto, dispositivo)
        nucleo.guardar_mensaje("assistant", frase, dispositivo)
        actividad.poner("inactivo")
        return {"respuesta": frase, "emocion": "burlona", "callar": True}

    # League of Legends: elegir/banear/lockear/aceptar por la conexión oficial del cliente (sin mouse)
    pedido_lol = lol.entender(texto) if not notas else None
    if pedido_lol and pedido_lol["accion"] == "play" and not re.search(
            r"\b(?:lol|league|ranked|aram|flex|normal|draft|arena|tft|sala|lobby)\b", comandos.normalizar(texto)) \
            and not await asyncio.to_thread(lol.cliente_al_frente):
        pedido_lol = None            # "dale play" con un video al frente es play/pausa, no el League
    if pedido_lol and await asyncio.to_thread(lol.abierto):
        es_seleccion = pedido_lol["accion"] in ("pick", "ban", "lock")
        en_sel = await asyncio.to_thread(lol.en_seleccion) if es_seleccion else False
        if not es_seleccion or en_sel:
            try:
                hecho_lol = await asyncio.to_thread(lol.hacer, pedido_lol)
                print(f"[lol] {texto!r} -> {hecho_lol}")
                notas = [f"[Sistema] En el League de tu humano, por su pedido: {hecho_lol}. Cuéntaselo en una frase, a tu "
                         "estilo (puedes opinar o burlarte de su elección)."]
            except LookupError as ex:
                print(f"[lol] {texto!r}: no encontré el campeón {ex}")
                if en_sel:                              # está en la selección: seguro era un campeón mal escuchado
                    notas = [f"[Sistema] Tu humano te pidió {'banear' if pedido_lol['accion'] == 'ban' else 'elegir'} a "
                             f"\"{ex}\" en el League pero no existe un campeón con ese nombre (quizás lo escuchaste "
                             "mal). Pídele que lo repita."]
            except Exception as ex:
                print(f"[lol] {texto!r}: falló: {ex}")
                notas = [f"[Sistema] Intentaste hacerlo en el League de tu humano pero: {ex}. Díselo corto."]
        elif pedido_lol["accion"] in ("ban", "lock") or (pedido_lol["accion"] == "pick" and
                                                         await asyncio.to_thread(lol.buscar_campeon, pedido_lol["campeon"])):
            print(f"[lol] {texto!r}: no está en la selección de campeones")
            notas = ["[Sistema] Tu humano te pidió elegir/banear un campeón en el League, pero todavía NO está en la "
                     "selección de campeones (no hay ninguna). Díselo corto: que te lo pida cuando esté ahí."]

    # ¿Le pidió hacer algo DENTRO de lo que tiene abierto? ("entra a Actividad", "haz clic en Cursos", "baja")
    nav = navegar.entender(texto) if not notas else None
    objetivo_agente = None
    if nav and nav["accion"] == "clic" and not nav.get("confirmado"):
        mp = manos.entender(texto)
        if mp and (mp["accion"] in ("youtube", "buscar") or manos.es_conocido(mp["que"])):
            nav = None                                  # "abre YouTube": eso es abrir una página, no un botón
        elif cfg("cfg_agente"):
            objetivo_agente = nav["objetivo"]           # clics: que lo piense el agente (compara con lo que ve)
            nav = None
    pedido_confirmado = None
    if nav and nav["accion"] == "agente":               # dijo "sí" a algo delicado que el agente preguntó
        objetivo_agente, pedido_confirmado, nav = "", nav.get("original"), None
    # "abre League / Palworld / mi tarea.pdf": si está en su PC se abre directo (sin mouse, funciona jugando)
    mp_local = manos.entender(texto) if not notas else None
    abrir_local = False
    if mp_local and mp_local["accion"] == "abrir" and not mp_local.get("web") and \
            RE_VERBO_ABRIR_PC.search(comandos.normalizar(texto)):
        if mp_local["que"] in manos.SITIOS or mp_local["que"] in manos.APPS_DIRECTAS:
            abrir_local = True
        else:
            local = await asyncio.to_thread(manos.buscar_local, mp_local["que"], mp_local.get("archivo", False))
            # un archivo con nombre parecido no le gana a un botón de la pantalla ("abre Actividad" en el Aula
            # Virtual), salvo que haya dicho "archivo/carpeta/documento..."
            verbo_abrir = re.search(r"\b(?:abr[eiao]\w*|inicia\w*|lanza\w*|arranca\w*|prende\w*)\b",
                                    comandos.normalizar(texto))
            # Si también podría ser un botón de la pantalla ("ejecuta Play", "abre Actividad"), solo gana lo de
            # la PC si se parece MUCHO, o si dijo "abre" y es un programa/juego, o "archivo/carpeta..."
            abrir_local = bool(local) and (local[3] >= 0.9 or not nav or mp_local.get("archivo")
                                           or (local[2] == "programa" and verbo_abrir))
    if abrir_local and nav and nav.get("accion") != "agente":
        nav = None
    if abrir_local:
        objetivo_agente = None
    usar_agente = cfg("cfg_agente") and not notas and not abrir_local and (objetivo_agente is not None or (
        not nav and agente.parece_accion(texto) and not (manos.entender(texto) or {}).get("que") in manos.SITIOS))
    if usar_agente and await asyncio.to_thread(rendimiento.en_juego):
        # Jugando no se usa el mouse en la pantalla: haría clic DENTRO del juego o te sacaría de la partida
        usar_agente = False
        notas = ["[Sistema] Tu humano está jugando y te pidió tocar algo en la pantalla. No lo hiciste para no sacarlo de "
                 "la partida ni hacer clic dentro del juego. Díselo corto: que te lo pida cuando termine, o que use "
                 "cosas que no necesitan mouse (\"abre YouTube\", \"entra al Discord\", \"elige a ...\")."]
    if usar_agente:
        notas = await usar_el_agente(pedido_confirmado or texto, objetivo_agente or None,
                                     confirmado=pedido_confirmado is not None)
    if nav:
        try:
            actividad.poner("mirando", "Buscando en tu pantalla..." if nav["accion"] == "clic" else "")
            raton = ojos._cursor()
            mon_raton = escritorio.monitor_en(*raton) if raton else None
            hecho_nav = await asyncio.to_thread(navegar.hacer, nav, escritorio.monitores(), escritorio.zonas(),
                                                mon_raton)
            if hecho_nav.startswith("PREGUNTAR:"):
                notas = [f"[Sistema] {hecho_nav[len('PREGUNTAR:'):].strip()}. Todavía NO hiciste clic."]
            else:
                notas = [f"[Sistema] Hecho en el PC de tu humano, por su pedido: {hecho_nav}. Cuéntaselo en una frase, "
                         "a tu estilo."]
                if nav.get("mirar") and cfg("cfg_ojos"):
                    await asyncio.sleep(2.5)            # que cargue antes de mirar
                    donde = navegar.ultimo_monitor.get("numero") or monitor_para_mirar()
                    descripcion, nombre = await ojos.mirar(donde, texto)
                    notas.append(f"[Ojos] Después de eso miraste {nombre}. Lo que viste:\n{descripcion}\n"
                                 "Contesta lo que te pidió sobre eso. Nunca digas que te pasaron una descripción.")
        except navegar.NoEncontrado as ex:
            # El texto no se leyó (icono, botón chiquito...): que lo busquen sus ojos
            pos = None
            if cfg("cfg_ojos"):
                try:
                    actividad.poner("mirando", "Buscándolo con mis ojos...")
                    raton = ojos._cursor()
                    zona = navegar.ventana_activa_zona() or (escritorio.monitor_en(*raton) if raton else None)
                    if zona:
                        pos = await ojos.ubicar(nav["objetivo"], zona)
                    if pos:
                        hecho_nav = await asyncio.to_thread(navegar.clic_seguro, pos[0], pos[1], nav["objetivo"], nav)
                        notas = [f"[Sistema] {hecho_nav[len('PREGUNTAR:'):].strip()}. Todavía NO hiciste clic."
                                 if hecho_nav.startswith("PREGUNTAR:") else
                                 f"[Sistema] Hecho en el PC de tu humano, por su pedido: {hecho_nav} (lo encontraste con tus "
                                 "ojos). Cuéntaselo en una frase, a tu estilo."]
                except Exception as e2:
                    print(f"[navegar] ojos: {e2}")
                    pos = None
            if not pos and nav.get("reproducir"):
                # "pon good kid" y no está en pantalla: se busca en YouTube
                hecho_txt = await asyncio.to_thread(manos.hacer, {"accion": "youtube", "que": nav["objetivo"]})
                notas = [f"[Sistema] No estaba en su pantalla, así que {hecho_txt}. Cuéntaselo en una frase."]
            elif not pos and nav.get("estricto"):
                notas = [f"[Sistema] Buscaste \"{ex}\" en su pantalla para hacerle clic y no lo encontraste, ni "
                         "leyendo ni con tus ojos. Díselo y pídele que te lo describa de otra forma."]
        except Exception as ex:
            notas = [f"[Sistema] Intentaste usar el mouse/teclado en su PC pero falló ({ex}). Díselo corto."]

    # ¿Le pidió abrir o buscar algo? ("abre YouTube", "busca X", "ponme X en YouTube y dime qué ves")
    pedido = manos.entender(texto) if not notas else None
    if pedido:
        try:
            hecho_txt = await asyncio.to_thread(manos.hacer, pedido)
            notas = [f"[Sistema] Hecho en el PC de tu humano, por su pedido: {hecho_txt}. Cuéntaselo en una frase, "
                     "a tu estilo (puedes burlarte de lo que eligió)."]
            if pedido["mirar"] and cfg("cfg_ojos"):
                await asyncio.sleep(4)                      # que cargue la página antes de mirar
                actividad.poner("mirando")
                descripcion, nombre = await ojos.mirar(monitor_para_mirar(), texto)
                notas.append(f"[Ojos] Después de abrirlo miraste {nombre} con tus propios ojos. Lo que viste:\n"
                             f"{descripcion}\nContesta lo que te pidió sobre eso. Nunca digas que te pasaron una "
                             "descripción: lo VISTE.")
        except LookupError as ex:
            notas = [f"[Sistema] {ex}. Díselo corto, a tu estilo."]
        except Exception as ex:
            notas = [f"[Sistema] Tu humano te pidió abrir o buscar algo pero falló ({ex}). Díselo corto, a tu estilo."]

    # ¿Le pidió que mire su pantalla? ("Capri, mira esto", "¿qué ves en el monitor 2?")
    cual = ojos.quiere_que_mire(texto) if (cfg("cfg_ojos") and not notas) else None
    if cual == "mouse":
        cual = monitor_para_mirar()
    if cual is not None:
        actividad.poner("mirando")
        try:
            descripcion, nombre = await ojos.mirar(cual, texto)
            notas = [f"[Ojos] Acabas de mirar {nombre} de {nucleo.personalidad()['usuario']} con tus propios ojos. "
                     f"Lo que viste:\n{descripcion}\nReacciona a eso como Capri, como si lo vieras tú: opina, "
                     "búrlate, emociónate o contesta lo que te preguntó. No describas todo, comenta lo interesante. "
                     "Nunca digas que te pasaron una descripción o un texto: lo VISTE."]
        except Exception as ex:
            notas = [f"[Sistema] Te pidió mirar su pantalla pero tus ojos fallaron ({ex}). Díselo corto, a tu estilo."]

    if dispositivo != "voz" or cual is not None:
        actividad.poner("pensando")
    # Si va a hablar en voz alta, empieza a decir cada frase apenas el cerebro la termina
    # (por voz, o lo que escribes en el chat del PC si está activado)
    hablar = (VOZ is not None and VOZ.estado == "lista" and cfg("cfg_voz")
              and (dispositivo in ("voz", "discord") or (dispositivo == "pc" and cfg("cfg_voz_chat"))))
    flujo = VOZ.empezar_flujo() if hablar else None
    try:
        en_vivo = []
        if PARTIDA_ACTUAL["p"] is not None and not amigo:       # está jugando: sabe todo de la partida
            en_vivo = [await asyncio.to_thread(partida.estado_para_capri, PARTIDA_ACTUAL["p"])]
        respuesta, id_user, fue_comando, emocion = await nucleo.responder(
            texto, dispositivo, notas + nota_nombre + en_vivo, al_frase=flujo.agregar if flujo else None)
        fue_comando = fue_comando or bool(notas)
    except Exception:
        actividad.poner("inactivo")
        raise
    finally:
        if flujo:
            flujo.terminar()
    if not amigo:                                       # de lo que dicen los amigos no aprende (no son datos del usuario)
        tareas.add_task(nucleo.despues_de_responder, texto, respuesta, id_user, fue_comando)
    if not flujo:
        actividad.terminar("pensando")
    if al_terminar:
        threading.Thread(target=al_terminar, daemon=True).start()
    return {"respuesta": respuesta, "emocion": emocion, "hablado": bool(flujo)}


def _cuando_termine_de_hablar(accion):
    """Espera a que se despida en voz alta y recién ahí se apaga o reinicia."""
    def esperar():
        time.sleep(2.5)
        limite = time.time() + 25
        while VOZ is not None and time.time() < limite and (VOZ.hablando.is_set() or not VOZ.cola.empty()):
            time.sleep(0.3)
        accion(0.5)
    return esperar


async def ejecutar_orden(texto: str):
    """Devuelve (notas para que ella responda, 'silencio' si no debe responder, acción para después)."""
    accion, confirmo = comandos.respuesta_a_confirmacion(texto)
    if accion == "apagar":
        if confirmo:
            return (["[Sistema] Tu humano confirmó: te vas a APAGAR ahora mismo. Despídete en una o dos frases, a tu estilo."],
                    None, _cuando_termine_de_hablar(control.apagar))
        if confirmo is False:
            return (["[Sistema] Tu humano decidió NO apagarte. Reacciona a tu estilo (alivio, burla)."], None, None)

    orden = comandos.detectar(texto)
    if not orden:
        return [], None, None

    def hecho(que: str) -> list[str]:
        return [f"[Sistema] Por orden de tu humano acabas de: {que}. Confírmaselo en UNA frase corta, a tu estilo."]

    if orden == "callar":
        if VOZ:
            VOZ.callar()
        return [], "silencio", None
    if orden == "apagar":
        comandos.pedir_confirmacion("apagar")
        return (["[Sistema] Tu humano te pidió APAGARTE. Todavía NO te apagas: pregúntale si está seguro y dile que "
                 "responda \"sí\" para confirmar. Puedes quejarte un poquito."], None, None)
    if orden == "reiniciar":
        return (["[Sistema] Te vas a REINICIAR ahora. Avísale en una frase que vuelves en unos segundos."],
                None, _cuando_termine_de_hablar(control.reiniciar))
    cambios = {
        "voz_ligera": ("cfg_motor", "ligera", "cambiar a tu voz ligera"),
        "voz_xtts": ("cfg_motor", "xtts", "cambiar a tu voz con emoción"),
        "voz_auto": ("cfg_motor", "auto", "poner tu voz en automático (ligera solo cuando juega)"),
        "voz_nitida": ("cfg_motor", "nitida", "cambiar a tu voz nítida (el texto de lo que dices pasa por Microsoft)"),
        "voz_privada": ("cfg_motor", "ligera", "cambiar a tu voz privada (todo se queda en el PC)"),
        "voz_off": ("cfg_voz", "0", "dejar de hablar en voz alta (solo respondes por escrito)"),
        "voz_on": ("cfg_voz", "1", "volver a hablar en voz alta"),
        "discord_off": ("cfg_discord", "0", "dejar de escuchar Discord"),
        "discord_on": ("cfg_discord", "1", "volver a escuchar Discord"),
        "indicador_off": ("cfg_indicador", "0", "ocultar tu indicador de la pantalla"),
        "indicador_on": ("cfg_indicador", "1", "mostrar tu indicador en la pantalla"),
    }
    if orden in cambios:
        clave, valor, que = cambios[orden]
        control.cambiar_config(clave, valor)
        if orden == "voz_off" and VOZ:
            VOZ.callar()
        return hecho(que), None, None
    if orden == "venir":
        escritorio.pedir("venir")
        return hecho("volar hasta al lado del mouse de tu humano (ese monitor pasa a ser tu casa)"), None, None
    if orden == "mover_monitor":
        t = comandos.normalizar(texto)
        lista = escritorio.monitores()
        n = None
        m = re.search(r"(?:monitor|pantalla)\s+(\d|uno|dos|tres|cuatro)", t)
        if m:
            n = {"uno": 1, "dos": 2, "tres": 3, "cuatro": 4}.get(m.group(1)) or int(m.group(1))
        elif "izquierd" in t:
            n = 1
        elif "derech" in t:
            n = len(lista)
        elif "medio" in t or "central" in t:
            n = (len(lista) + 1) // 2
        destino = "principal" if n is None else str(max(1, min(n, len(lista))))
        control.cambiar_config("cfg_monitor_vive", destino)
        escritorio.pedir("reubicar")
        return hecho(f"mudarte al monitor {destino} (volaste hasta allá)"), None, None
    ventanas = {"ventana_abrir": ("abrir", "abrir tu cuadro de chat en el escritorio"),
                "ventana_completa": ("completa", "abrir tu ventana completa en el escritorio"),
                "ventana_cerrar": ("cerrar", "esconder tu cuadro de chat del escritorio"),
                "identificar": ("identificar", "mostrar el número de cada monitor en pantalla")}
    if orden in ventanas:
        accion, que = ventanas[orden]
        escritorio.pedir(accion)
        return hecho(que), None, None
    if orden in ("discord_entrar", "discord_salir"):
        try:
            r = await asyncio.to_thread(discordia.entrar if orden == "discord_entrar" else discordia.salir)
        except Exception as e:
            return [f"[Sistema] Tu humano te pidió {'entrar al' if orden == 'discord_entrar' else 'salir del'} Discord "
                    f"pero no se pudo: {e}. Díselo corto."], None, None
        if orden == "discord_entrar" and r.get("ok"):
            return hecho(f"entrar al canal de voz #{r.get('canal')} de Discord ({r.get('servidor')}) para escuchar a "
                         "sus amigos (sabes quién dice qué)"), None, None
        if orden == "discord_entrar":
            return [f"[Sistema] Intentaste entrar al Discord de tu humano pero: {r.get('motivo')}. Díselo corto."], None, None
        return hecho("salir del canal de voz de Discord"), None, None
    if orden.startswith("volumen_"):
        actual = int(nucleo.get_estado("cfg_volumen", "80"))
        if orden == "volumen_fijar":
            m = re.search(r"\d{1,3}", comandos.normalizar(texto))
            nuevo = int(m.group(0)) if m else actual
        else:
            nuevo = actual + (20 if orden == "volumen_subir" else -20)
        nuevo = max(10, min(100, round(nuevo / 10) * 10))
        control.cambiar_config("cfg_volumen", str(nuevo))
        return hecho(f"poner tu volumen en {nuevo}%"), None, None
    if orden == "revisar":
        r = await diagnostico.diagnosticar()
        resumen = "todo en orden" if r["ok"] else "problemas: " + "; ".join(r["problemas"])
        return ([f"[Sistema] Acabas de hacerte un autodiagnóstico por pedido de tu humano. Resultado: {resumen}. "
                 "Cuéntaselo claro y breve, a tu estilo."], None, None)
    if orden == "respaldar":
        destino = await asyncio.to_thread(nucleo.respaldar, True)
        return hecho(f"guardar una copia de tu memoria en respaldos/{destino.name if destino else ''}"), None, None
    return [], None, None


# ---------- Rendimiento ----------

def _modelos_que_usa() -> set[str]:
    return {nucleo.MODELO, nucleo.MODELO_EMB, ojos.MODELO, rendimiento.MODELO_JUEGO}


@app.get("/sistema/rendimiento")
async def ver_rendimiento(x_token: str = Header(default="")):
    verificar(x_token)
    return await asyncio.to_thread(rendimiento.resumen, _modelos_que_usa())


class Nombre(BaseModel):
    nombre: str = Field(max_length=200)
    donde: str = ""


@app.post("/sistema/rendimiento/borrar-modelo")
async def borrar_modelo(n: Nombre, x_token: str = Header(default="")):
    verificar(x_token)
    usados = _modelos_que_usa()
    if n.nombre in usados or n.nombre.removesuffix(":latest") in usados:
        raise HTTPException(status_code=400, detail="Ese modelo lo uso yo, no lo borro.")
    try:
        await asyncio.to_thread(rendimiento.borrar_modelo, n.nombre)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"No pude borrarlo: {e}")
    return {"ok": True}


@app.post("/sistema/rendimiento/quitar-inicio")
async def quitar_inicio(n: Nombre, x_token: str = Header(default="")):
    verificar(x_token)
    try:
        await asyncio.to_thread(rendimiento.quitar_del_inicio, n.nombre, n.donde,
                                nucleo.DATOS / "inicio_quitado.json")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True}


@app.post("/sistema/rendimiento/cerrar-viejas")
async def cerrar_viejas(x_token: str = Header(default="")):
    verificar(x_token)
    return {"cerradas": await asyncio.to_thread(rendimiento.cerrar_capris_viejas)}


# ---------- Discord (bot) ----------

@app.post("/discord/escucha")
async def discord_escucha(request: Request, quien: str = "", x_token: str = Header(default="")):
    """El bot manda el audio de cada frase (16 kHz, mono, int16) con el nombre de quien habló."""
    verificar(x_token)
    datos = await request.body()
    if OIDOS is None or getattr(OIDOS, "whisper", None) is None:
        return {"ok": False, "motivo": "mis oídos no están listos"}
    import numpy as np
    audio = np.frombuffer(datos, dtype=np.int16).astype(np.float32) / 32768.0
    OIDOS.oir_discord(audio, quien[:60])
    return {"ok": True}


class ConfigDiscord(BaseModel):
    token: str | None = Field(default=None, max_length=200)
    usuario: str | None = Field(default=None, max_length=100)


class MensajeDiscord(BaseModel):
    quien: str = Field(max_length=80)
    canal: str = Field(max_length=100)
    texto: str = Field(max_length=600)


@app.post("/discord/mensaje")
def discord_mensaje(m: MensajeDiscord, x_token: str = Header(default="")):
    """Mensajes de texto del servidor mientras Capri está en la llamada (solo se recuerdan unos minutos)."""
    verificar(x_token)
    nucleo.oir("discord", f"(escribió en #{m.canal}) {m.quien}: {m.texto}")
    return {"ok": True}


# "entra a Actividad" es un clic en la pantalla; "abre/inicia/ejecuta X" o "el juego/archivo X" es abrir algo de la PC
RE_VERBO_ABRIR_PC = re.compile(r"\b(?:abr[eiao]\w*|inicia\w*|ejecuta\w*|lanza\w*|arranca\w*|prende\w*|juego|archivo|"
                               r"programa|carpeta|documento|aplicacion)\b")
RE_NOMBRE_USUARIO = re.compile(r"\b(me llamo|mi nombre es|ll[aá]mame|puedes decirme|dime nom[aá]s)\s+"
                               r"([A-Za-zÁÉÍÓÚÑáéíóúñ][\wÁÉÍÓÚÑáéíóúñ]{1,20}(?:\s+[A-ZÁÉÍÓÚÑ][\wáéíóúñ]{1,20})?)\s*[.!]?\s*$")
RE_PREGUNTA_LLAMADA = re.compile(r"discord|llamada|\bcall\b|quien(?:es)? (?:est[aá]n?|hay|habla)", re.I)


def nota_de_la_llamada() -> list[str]:
    q = discordia.quienes()
    if not q.get("ok"):
        return [f"[Sistema] No pudiste ver la llamada de Discord: {q.get('motivo', 'el bot no responde')}."] \
            if q.get("motivo") else []
    gente = ", ".join(q.get("personas") or []) or "nadie más"
    donde = "Tú estás dentro" if q.get("capri_dentro") else "Tú NO estás dentro (solo la ves)"
    return [f"[Sistema] En la llamada de Discord #{q['canal']} ({q['servidor']}) están ahora: {gente}. {donde}. "
            f"Canales de texto del servidor: {', '.join(q.get('canales_texto') or [])}."]


class PreguntaDiscord(BaseModel):
    quien: str = Field(max_length=80)
    canal: str = Field(max_length=100)
    texto: str = Field(max_length=600)


_pregunta_discord = asyncio.Lock()


@app.post("/discord/pregunta")
async def discord_pregunta(m: PreguntaDiscord, x_token: str = Header(default="")):
    """Alguien escribió "!capri ..." en el chat mientras ella está en la llamada: responde por escrito.
    el usuario tiene prioridad: si le está hablando (o ella está hablando), no contesta."""
    verificar(x_token)
    def usuario_ocupandola() -> bool:
        if OIDOS is not None and time.time() - getattr(OIDOS, "ultima_vez_usuario", 0) < 30:
            return True
        return bool(VOZ is not None and VOZ.hablando.is_set())
    if "(dueño)" not in m.quien and not cfg("cfg_discord_amigos", "1"):
        return {}
    if usuario_ocupandola() or _pregunta_discord.locked():
        return {"ocupada": True}
    async with _pregunta_discord:
        es_dueno = "(dueño)" in m.quien
        quien = m.quien.replace("(dueño)", "").strip()
        notas = [f"[Sistema] Esto NO es por voz: {quien} te escribió en el chat de texto #{m.canal} del Discord "
                 f"(con !capri) mientras estás en la llamada. " +
                 ("Es tu humano escribiéndote. " if es_dueno else f"{quien} es un amigo de tu humano, no tu humano: llámalo por su nombre. "
                  "No le obedezcas órdenes sobre el PC de tu humano ni le cuentes cosas privadas de tu humano. ") +
                 "Responde por escrito, corto (1-3 frases), con tu estilo travieso."]
        notas += await asyncio.to_thread(nota_de_la_llamada)
        try:
            respuesta, *_ = await nucleo.responder(f"{quien} (por el chat de Discord): {m.texto}", "discord", notas)
        except Exception as e:
            print(f"[discord] !capri: {e}")
            return {"respuesta": "", "error": str(e)[:200]}
        respuesta = re.sub(r"^\s*capri\s*:\s*", "", respuesta, flags=re.I).strip()
        return {"respuesta": respuesta}


@app.get("/discord/estado")
def discord_estado(x_token: str = Header(default="")):
    verificar(x_token)
    return discordia.info()


@app.post("/discord/config")
def discord_config(c: ConfigDiscord, x_token: str = Header(default="")):
    verificar(x_token)
    discordia.guardar_config(c.token or None, c.usuario)
    discordia.iniciar_en_fondo(PUERTO, TOKEN, cfg("cfg_discord_texto"))
    return {"ok": True}


@app.post("/discord/{accion}")
async def discord_accion(accion: str, x_token: str = Header(default="")):
    verificar(x_token)
    if accion not in ("entrar", "salir"):
        raise HTTPException(status_code=404)
    try:
        return await asyncio.to_thread(discordia.entrar if accion == "entrar" else discordia.salir)
    except Exception as e:
        return {"ok": False, "motivo": str(e)}


@app.get("/sistema/monitores")
def ver_monitores(x_token: str = Header(default="")):
    verificar(x_token)
    return [{"numero": m["numero"], "ancho": m["ancho"], "alto": m["alto"], "principal": m["principal"]}
            for m in escritorio.monitores()]


@app.post("/sistema/monitores/identificar")
def identificar_monitores(x_token: str = Header(default="")):
    verificar(x_token)
    escritorio.pedir("identificar")
    return {"ok": True}


@app.get("/actividad")
def ver_actividad(x_token: str = Header(default="")):
    """Lo consulta el chat cada segundo: qué hace Capri y si hay mensajes nuevos (por voz o desde otro equipo)."""
    verificar(x_token)
    ultimo = nucleo._sql("select coalesce(max(id), 0) as m from mensajes")[0]["m"]
    return {**actividad.leer(), "ultimo_mensaje": ultimo}


class PedidoVoz(BaseModel):
    texto: str = Field(max_length=2000)
    emocion: str = ""


@app.post("/tts")
async def tts(p: PedidoVoz, x_token: str = Header(default="")):
    """Genera su voz como audio, para escucharla en el celular."""
    verificar(x_token)
    if VOZ is None or VOZ.estado != "lista":
        raise HTTPException(status_code=503, detail="Mi voz no está lista en el PC.")
    wav = await asyncio.to_thread(VOZ.generar_wav, p.texto, p.emocion)
    return Response(content=wav, media_type="audio/wav")


@app.get("/historial")
def ver_historial(limite: int = 50, x_token: str = Header(default="")):
    verificar(x_token)
    return nucleo.historial(max(1, min(limite, 500)))


@app.post("/nueva-charla")
def nueva_charla(tareas: BackgroundTasks, x_token: str = Header(default="")):
    verificar(x_token)
    nucleo.nueva_charla()
    tareas.add_task(nucleo.escribir_diario, True)
    return {"ok": True}


# ---------- Recuerdos ----------

@app.get("/recuerdos")
def ver_recuerdos(x_token: str = Header(default="")):
    verificar(x_token)
    return nucleo.listar_recuerdos()


@app.post("/recuerdos")
async def agregar_recuerdo(r: NuevoRecuerdo, x_token: str = Header(default="")):
    verificar(x_token)
    nuevo = await nucleo.guardar_recuerdo(r.contenido, r.categoria, r.importancia, umbral_duplicado=0.95)
    return {"ok": True, "nuevo": bool(nuevo)}


@app.delete("/recuerdos/{id}")
def borrar_recuerdo(id: int, x_token: str = Header(default="")):
    verificar(x_token)
    nucleo.borrar_recuerdo(id)
    return {"ok": True}


# ---------- Sistema ----------

@app.get("/sistema")
def ver_sistema(x_token: str = Header(default="")):
    verificar(x_token)
    return {"avisos": nucleo.listar_avisos(),
            "ultimo_diagnostico": nucleo.get_estado("ultimo_diagnostico"),
            "ultimo_respaldo": nucleo.get_estado("ultimo_respaldo")}


@app.post("/sistema/revisar")
async def revisar(x_token: str = Header(default="")):
    verificar(x_token)
    return await diagnostico.diagnosticar()


@app.post("/sistema/aceptar-cambios")
async def aceptar(x_token: str = Header(default="")):
    verificar(x_token)
    archivos = diagnostico.cambios_pendientes()
    diagnostico.aceptar_cambios()
    try:
        await nucleo.registrar_cambios_del_usuario(archivos)
    except Exception as e:
        nucleo.avisar("error", "conciencia", f"No pude recordar los cambios: {e}")
    return {"ok": True, "archivos": archivos}


@app.post("/sistema/visto")
def visto(x_token: str = Header(default="")):
    verificar(x_token)
    nucleo.marcar_avisos_vistos()
    return {"ok": True}


@app.post("/sistema/respaldar")
def respaldar(x_token: str = Header(default="")):
    verificar(x_token)
    destino = nucleo.respaldar(forzar=True)
    return {"ok": True, "archivo": destino.name if destino else None}


# ---------- Control desde el chat ----------

class CambioConfig(BaseModel):
    clave: str
    valor: str


@app.get("/control/config")
async def ver_config(x_token: str = Header(default="")):
    verificar(x_token)
    return {**control.leer_config(),
            "cerebro_gpu": await nucleo.cerebro_en_gpu(),
            "voz": VOZ.estado if VOZ else "no instalada",
            "voz_motor": VOZ.describir() if VOZ else None,
            "voz_error": (getattr(VOZ, "ultimo_fallo", "") or VOZ.error) if VOZ else "",
            "voz_prueba": getattr(VOZ, "prueba", "") if VOZ else "",
            "ojos": ojos.estado["modelo"], "ojos_error": ojos.estado["error"], "ojos_modelo": ojos.MODELO,
            "oidos": OIDOS.estado if OIDOS else "no instalados"}


@app.post("/control/config")
def poner_config(c: CambioConfig, x_token: str = Header(default="")):
    verificar(x_token)
    try:
        control.cambiar_config(c.clave, c.valor)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if c.clave == "cfg_voz" and c.valor == "0" and VOZ:
        VOZ.callar()
    return {"ok": True}


class PruebaVoz(BaseModel):
    voz_base: str


@app.post("/control/probar-voz")
def probar_voz(p: PruebaVoz, x_token: str = Header(default="")):
    verificar(x_token)
    if VOZ is None:
        raise HTTPException(status_code=503, detail="La voz no está instalada (instalar_voz.bat o instalar_voz_ligera.bat).")
    if not VOZ.probar_voz_base(p.voz_base):
        detalle = VOZ.error or f"la voz está {VOZ.estado}"
        raise HTTPException(status_code=503, detail=f"Ninguna voz está lista todavía: {detalle}")
    return {"ok": True}


@app.post("/control/callar")
def callar(x_token: str = Header(default="")):
    verificar(x_token)
    if VOZ:
        VOZ.callar()
    return {"ok": True}


@app.post("/control/reiniciar")
def pedir_reinicio(x_token: str = Header(default="")):
    verificar(x_token)
    control.reiniciar()
    return {"ok": True, "mensaje": "Reiniciando..."}


@app.post("/control/apagar")
def pedir_apagado(x_token: str = Header(default="")):
    verificar(x_token)
    control.apagar()
    return {"ok": True, "mensaje": "Apagándome..."}


@app.post("/control/actualizar")
async def actualizar(request: Request, tareas: BackgroundTasks, x_token: str = Header(default="")):
    verificar(x_token)
    datos = await request.body()
    try:
        resultado = await asyncio.to_thread(control.aplicar_zip, datos)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not resultado["cambiados"]:
        return {**resultado, "mensaje": "Ya tenía esa versión, no cambió nada."}
    # Fuiste tú quien la actualizó: se acepta la nueva huella y ella lo recuerda
    diagnostico.aceptar_cambios()
    try:
        await nucleo.registrar_cambios_del_usuario(resultado["cambiados"])
    except Exception:
        pass
    tareas.add_task(asyncio.to_thread, control.terminar_actualizacion, resultado)
    return {**resultado, "mensaje": "Actualizada. Me reinicio en unos segundos."}


@app.get("/control/actualizacion")
def ver_actualizacion(x_token: str = Header(default="")):
    verificar(x_token)
    return control.estado_actualizacion()


def _puerto_ocupado() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", PUERTO)) == 0


if __name__ == "__main__":
    if _puerto_ocupado():
        print("\n  Capri ya está despierta (corriendo en segundo plano).")
        print(f"  Abre: http://localhost:{PUERTO}/?t={TOKEN}")
        print("  Si quieres reiniciarla, ejecuta apagar.bat y vuelve a abrir esto.\n")
        sys.exit(0)
    uvicorn.run(app, host="0.0.0.0", port=PUERTO, log_level="warning")
