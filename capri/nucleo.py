"""
Núcleo de Capri: cerebro (Ollama) + memoria (SQLite).
Todo vive en tu PC, en la carpeta datos/. Nada sale a internet.
"""
import os
import re
import json
import random
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo

import httpx
import numpy as np

import ojos
import rendimiento
from dotenv import load_dotenv

CARPETA = Path(__file__).resolve().parent
load_dotenv(CARPETA / ".env")

OLLAMA = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
MODELO = os.getenv("MODELO_CHAT", "qwen2.5:7b")
MODELO_EMB = os.getenv("MODELO_EMBED", "nomic-embed-text")
USUARIO = os.getenv("USUARIO_NOMBRE", "humano")
ZONA = ZoneInfo(os.getenv("ZONA_HORARIA")) if os.getenv("ZONA_HORARIA") else datetime.now().astimezone().tzinfo
CONTEXTO = int(os.getenv("MENSAJES_CONTEXTO", "16"))
NUM_CTX = int(os.getenv("CONTEXTO_TOKENS", "6144"))   # menos = cabe mejor en la GPU junto a la voz
MINUTOS_FIN_CHARLA = int(os.getenv("MINUTOS_FIN_CHARLA", "30"))

DATOS = CARPETA / "datos"
DATOS.mkdir(exist_ok=True)
DB_PATH = DATOS / "capricorn.db"
PERSONALIDAD = CARPETA / "personalidad.json"

http = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=5))


# ============================================================
#  Base de datos local
# ============================================================

_lock = threading.Lock()
_con = sqlite3.connect(DB_PATH, check_same_thread=False)
_con.row_factory = sqlite3.Row
_con.execute("PRAGMA journal_mode=WAL")
_con.executescript("""
create table if not exists mensajes (
  id          integer primary key autoincrement,
  rol         text not null check (rol in ('user', 'assistant')),
  contenido   text not null,
  dispositivo text not null default 'pc',
  creado      text not null
);

create table if not exists recuerdos (
  id             integer primary key autoincrement,
  contenido      text not null,
  categoria      text not null default 'general',
  importancia    integer not null default 3,
  embedding      blob not null,
  origen_mensaje integer,
  creado         text not null,
  ultimo_uso     text
);

create table if not exists estado (
  clave text primary key,
  valor text
);

create table if not exists avisos (
  id      integer primary key autoincrement,
  nivel   text not null,            -- info | alerta | error
  origen  text not null,
  texto   text not null,
  creado  text not null,
  visto   integer not null default 0,
  contado integer not null default 0  -- ya se lo dijo Capri en el chat
);
""")

# Migraciones de versiones anteriores
_cols = {f["name"] for f in _con.execute("pragma table_info(recuerdos)").fetchall()}
for _col, _def in (("vence", "text"), ("archivado", "integer not null default 0"),
                   ("preguntado", "integer not null default 0"), ("actualizado", "text")):
    if _col not in _cols:
        _con.execute(f"alter table recuerdos add column {_col} {_def}")
_con.commit()


def _sql(query: str, params: tuple = (), commit: bool = False) -> list[dict]:
    with _lock:
        cur = _con.execute(query, params)
        filas = [dict(f) for f in cur.fetchall()]
        if commit:
            _con.commit()
        return filas


def _insert(query: str, params: tuple) -> int:
    with _lock:
        cur = _con.execute(query, params)
        _con.commit()
        return cur.lastrowid


def _ahora() -> str:
    return datetime.now(ZONA).isoformat(timespec="seconds")


def _hoy() -> date:
    return datetime.now(ZONA).date()


def get_estado(clave: str, defecto: str = "") -> str:
    fila = _sql("select valor from estado where clave = ?", (clave,))
    return fila[0]["valor"] if fila and fila[0]["valor"] is not None else defecto


def set_estado(clave: str, valor) -> None:
    _sql("insert into estado (clave, valor) values (?, ?) "
         "on conflict(clave) do update set valor = excluded.valor", (clave, str(valor)), commit=True)


# Compatibilidad: la versión anterior guardaba el corte en un archivo
_corte_viejo = DATOS / "corte.txt"
if _corte_viejo.exists():
    set_estado("corte", _corte_viejo.read_text().strip() or "0")
    _corte_viejo.unlink()


# ============================================================
#  Avisos (los usa también diagnostico.py)
# ============================================================

def avisar(nivel: str, origen: str, texto: str) -> None:
    """Registra un aviso. No repite el mismo texto si ya está pendiente o se avisó hace poco."""
    hace = (datetime.now(ZONA) - timedelta(hours=12)).isoformat(timespec="seconds")
    repetido = _sql("select id from avisos where texto = ? and (visto = 0 or creado > ?)", (texto, hace))
    if repetido:
        return
    _insert("insert into avisos (nivel, origen, texto, creado) values (?, ?, ?, ?)",
            (nivel, origen, texto[:500], _ahora()))
    print(f"[{nivel}] {origen}: {texto}")


def listar_avisos(limite: int = 50) -> list[dict]:
    return _sql("select * from avisos order by id desc limit ?", (limite,))


def avisos_sin_ver() -> int:
    return _sql("select count(*) as n from avisos where visto = 0 and nivel != 'info'")[0]["n"]


def marcar_avisos_vistos(origen: str | None = None):
    if origen:
        _sql("update avisos set visto = 1, contado = 1 where origen = ?", (origen,), commit=True)
    else:
        _sql("update avisos set visto = 1 where visto = 0", commit=True)


def _avisos_para_capri() -> list[dict]:
    return _sql("select id, nivel, texto from avisos where contado = 0 and nivel in ('alerta', 'error') "
                "order by id desc limit 3")


# ============================================================
#  Cerebro (Ollama)
# ============================================================

class OllamaError(Exception):
    pass


async def _post(ruta: str, cuerpo: dict) -> dict:
    try:
        r = await http.post(f"{OLLAMA}{ruta}", json=cuerpo)
    except httpx.ConnectError:
        raise OllamaError("Ollama no está corriendo. Ábrelo desde el menú inicio.")
    if r.status_code == 404:
        raise OllamaError(f"Falta el modelo '{cuerpo.get('model')}'. Ejecuta: ollama pull {cuerpo.get('model')}")
    if r.status_code >= 400:
        raise OllamaError(f"Ollama respondió con error {r.status_code}: {r.text[:200]}")
    return r.json()


async def embed(texto: str, tipo: str = "documento") -> np.ndarray:
    # nomic-embed-text funciona mejor con estos prefijos
    prefijo = "search_query: " if tipo == "consulta" else "search_document: "
    datos = await _post("/api/embed", {"model": MODELO_EMB, "input": prefijo + texto})
    v = np.asarray(datos["embeddings"][0], dtype=np.float32)
    norma = np.linalg.norm(v)
    return v / norma if norma else v


def _cuerpo_llm(mensajes: list[dict], json_mode: bool = False, max_tokens: int | None = None,
                stream: bool = False) -> dict:
    if json_mode:
        opciones = {"temperature": 0.1, "num_ctx": NUM_CTX}
    else:
        # Más alta = más impredecible y expresiva
        opciones = {"temperature": 0.9, "top_p": 0.95, "repeat_penalty": 1.15, "repeat_last_n": 256,
                    "num_ctx": NUM_CTX}
    if max_tokens:
        opciones["num_predict"] = max_tokens
    modelo = _elegir_cerebro()
    cuerpo = {"model": modelo, "messages": mensajes, "stream": stream, "options": opciones,
              "keep_alive": os.getenv("OLLAMA_KEEP_ALIVE", "20m")}
    if json_mode:
        cuerpo["format"] = "json"
    return cuerpo


_cerebro_actual = {"nombre": MODELO}


def _elegir_cerebro() -> str:
    """Si estás jugando usa el cerebro chico y suelta el grande de la GPU (para que el juego no se trabe)."""
    modelo = rendimiento.cerebro_para_ahora(MODELO, get_estado("cfg_cerebro_juego", "1") == "1")
    anterior = _cerebro_actual["nombre"]
    if modelo != anterior:
        _cerebro_actual["nombre"] = modelo
        print(f"[cerebro] cambio a {modelo}")
        threading.Thread(target=rendimiento.soltar_modelo, args=(anterior,), daemon=True).start()
    return modelo


RE_FIN_FRASE = re.compile(r"[.!?…]+[\"»)\]]*\s+|\n+")


async def llm_en_vivo(mensajes: list[dict], al_frase, max_tokens: int | None = None) -> str:
    """Como llm(), pero va entregando cada frase apenas está lista: al_frase(frase, emocion)."""
    cuerpo = _cuerpo_llm(mensajes, max_tokens=max_tokens, stream=True)
    texto, enviado, emocion = "", 0, None
    disponibles = emociones()

    def soltar(final: bool):
        nonlocal enviado, emocion
        if emocion is None:
            m = RE_ETIQUETA.match(texto)
            if m:
                emocion = _emocion_de_etiqueta(m.group(1), disponibles)
                enviado = m.end()
            elif final or len(texto.lstrip()) > 25 or (texto.lstrip() and not texto.lstrip().startswith("[")):
                emocion = ""
            else:
                return
        while True:
            resto = texto[enviado:]
            # primer final de frase que deje al menos 12 letras (así "¡¿Qué?!" no sale sola)
            m = next((m for m in RE_FIN_FRASE.finditer(resto) if len(resto[:m.end()].strip()) >= 12), None)
            if m:
                frase, enviado = resto[:m.end()], enviado + m.end()
            elif final and resto.strip():
                frase, enviado = resto, len(texto)
            else:
                return
            frase = limpiar_respuesta(RE_ETIQUETA_SUELTA.sub("", frase))
            if re.search(r"[a-zA-ZáéíóúñÁÉÍÓÚÑ0-9]", frase):
                try:
                    al_frase(frase, emocion or _emocion_por_texto(frase))
                except Exception as e:
                    print(f"[cerebro] al_frase: {e}")

    try:
        async with http.stream("POST", f"{OLLAMA}/api/chat", json=cuerpo) as r:
            if r.status_code == 404:
                raise OllamaError(f"Falta el modelo '{cuerpo['model']}'. Ejecuta: ollama pull {cuerpo['model']}")
            if r.status_code >= 400:
                raise OllamaError(f"Ollama respondió con error {r.status_code}: {(await r.aread())[:200]!r}")
            async for linea in r.aiter_lines():
                if not linea.strip():
                    continue
                d = json.loads(linea)
                texto += d.get("message", {}).get("content", "")
                soltar(False)
                if d.get("done"):
                    break
    except httpx.ConnectError:
        raise OllamaError("Ollama no está corriendo. Ábrelo desde el menú inicio.")
    soltar(True)
    return texto.strip()


async def llm(mensajes: list[dict], json_mode: bool = False, max_tokens: int | None = None) -> str:
    # keep_alive: el modelo se queda cargado (si no, Ollama lo suelta a los 5 min y la siguiente respuesta tarda)
    datos = await _post("/api/chat", _cuerpo_llm(mensajes, json_mode, max_tokens))
    return datos["message"]["content"].strip()


async def llm_json(prompt: str) -> dict:
    crudo = await llm([{"role": "user", "content": prompt}], json_mode=True)
    try:
        datos = json.loads(crudo)
        return datos if isinstance(datos, dict) else {}
    except json.JSONDecodeError:
        return {}


async def cerebro_en_gpu() -> int | None:
    """Porcentaje del modelo que está en la GPU (None si no está cargado). Menos de 100 = lento."""
    try:
        r = await http.get(f"{OLLAMA}/api/ps", timeout=3)
        for m in r.json().get("models", []):
            if m.get("name", "").split(":")[0] == MODELO.split(":")[0] and m.get("size"):
                return round(100 * m.get("size_vram", 0) / m["size"])
    except Exception:
        pass
    return None


async def estado_ollama() -> dict:
    try:
        r = await http.get(f"{OLLAMA}/api/tags", timeout=3)
        instalados = {m["name"] for m in r.json().get("models", [])}
    except Exception:
        return {"ok": False, "detalle": "Ollama no está corriendo"}

    def tiene(nombre: str) -> bool:
        base = nombre if ":" in nombre else nombre + ":latest"
        return base in instalados or nombre in instalados

    faltan = [m for m in (MODELO, MODELO_EMB) if not tiene(m)]
    if faltan:
        return {"ok": False, "detalle": "Faltan modelos: " + ", ".join(faltan)}
    return {"ok": True, "detalle": f"{MODELO} listo"}


# ============================================================
#  Personalidad e historial
# ============================================================

PERSONALIDAD_RESPALDO = DATOS / "personalidad_respaldo.json"


def _con_nombre(p: dict) -> dict:
    """Pone el nombre de su humano donde la personalidad dice {usuario} (vacío = todavía no lo sabe)."""
    p = dict(p)
    p["usuario"] = (p.get("usuario") or "").strip() or USUARIO
    p["usuario_completo"] = (p.get("usuario_completo") or "").strip() or p["usuario"]
    p["descripcion"] = str(p.get("descripcion", "")).replace("{usuario}", p["usuario"])
    return p


def sabe_el_nombre() -> bool:
    try:
        return bool(json.loads(PERSONALIDAD.read_text(encoding="utf-8")).get("usuario", "").strip())
    except Exception:
        return True


def guardar_nombre(nombre: str):
    """Su humano le dijo cómo se llama: queda en personalidad.json."""
    datos = json.loads(PERSONALIDAD.read_text(encoding="utf-8"))
    datos["usuario"] = nombre
    datos["usuario_completo"] = nombre
    PERSONALIDAD.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")


def personalidad() -> dict:
    return _con_nombre(_personalidad_cruda())


def _personalidad_cruda() -> dict:
    base = {"nombre": "Capri", "usuario": "", "usuario_completo": "",
            "descripcion": "Eres Capri, un constructo digital juguetón, sarcástico y caótico. Nunca suenas a asistente.",
            "ejemplos": []}
    try:
        texto = PERSONALIDAD.read_text(encoding="utf-8")
        datos = json.loads(texto)
        try:   # guarda la última versión buena por si el archivo se pierde o se daña
            if not PERSONALIDAD_RESPALDO.exists() or PERSONALIDAD_RESPALDO.read_text(encoding="utf-8") != texto:
                PERSONALIDAD_RESPALDO.write_text(texto, encoding="utf-8")
        except OSError:
            pass
        return {**base, **datos}
    except Exception as e:
        try:
            datos = json.loads(PERSONALIDAD_RESPALDO.read_text(encoding="utf-8"))
            avisar("alerta", "personalidad", f"No pude leer personalidad.json ({e}). Uso mi última copia buena.")
            return {**base, **datos}
        except Exception:
            avisar("error", "personalidad", f"No pude leer personalidad.json ({e}) y no tengo copia. Uso una básica.")
            return base


def _corte() -> int:
    try:
        return int(get_estado("corte", "0"))
    except ValueError:
        return 0


def historial(limite: int = CONTEXTO) -> list[dict]:
    """Los últimos mensajes de la charla. La ventana avanza de a 8 mensajes (no de a uno) para que
    el comienzo de la conversación se repita entre mensajes y Ollama la reutilice: más rápido."""
    corte = _corte()
    total = _sql("select count(*) as n from mensajes where id > ?", (corte,))[0]["n"]
    paso = 8
    inicio = max(0, -(-(total - limite) // paso) * paso) if total > limite else 0
    return _sql("select * from mensajes where id > ? order by id limit -1 offset ?", (corte, inicio))


def guardar_mensaje(rol: str, contenido: str, dispositivo: str) -> int:
    return _insert("insert into mensajes (rol, contenido, dispositivo, creado) values (?, ?, ?, ?)",
                   (rol, contenido, dispositivo, _ahora()))


def nueva_charla():
    """Empieza una conversación limpia. Los recuerdos se mantienen; los mensajes viejos quedan archivados."""
    ultimo = _sql("select coalesce(max(id), 0) as m from mensajes")[0]["m"]
    set_estado("corte", ultimo)
    set_estado("resumen", "")
    set_estado("resumen_hasta", ultimo)


def _fecha_humana(d: date) -> str:
    return f"{DIAS[d.weekday()]} {d:%d/%m/%Y}"


DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


# ============================================================
#  Recuerdos
# ============================================================

_cache: dict = {"ids": None, "matriz": None}


def _cargar_cache():
    filas = _sql("select id, embedding from recuerdos where archivado = 0")
    if not filas:
        _cache["ids"], _cache["matriz"] = np.array([], dtype=np.int64), None
        return
    _cache["ids"] = np.array([f["id"] for f in filas], dtype=np.int64)
    _cache["matriz"] = np.vstack([np.frombuffer(f["embedding"], dtype=np.float32) for f in filas])


def _invalidar_cache():
    _cache["ids"], _cache["matriz"] = None, None


def _similares(vector: np.ndarray, cantidad: int, umbral: float) -> list[tuple[int, float]]:
    if _cache["ids"] is None:
        _cargar_cache()
    if _cache["matriz"] is None:
        return []
    sims = _cache["matriz"] @ vector
    orden = np.argsort(-sims)[:cantidad]
    return [(int(_cache["ids"][i]), float(sims[i])) for i in orden if sims[i] >= umbral]


def _por_ids(ids: list[int]) -> list[dict]:
    if not ids:
        return []
    marcas = ",".join("?" * len(ids))
    filas = _sql(f"select id, contenido, categoria, importancia, vence from recuerdos where id in ({marcas})",
                 tuple(ids))
    orden = {i: n for n, i in enumerate(ids)}
    return sorted(filas, key=lambda f: orden[f["id"]])


def archivar_vencidos() -> int:
    """Los pendientes con fecha pasada salen de la memoria activa (no se borran)."""
    hoy = _hoy().isoformat()
    n = _sql("select count(*) as n from recuerdos where archivado = 0 and vence is not null and vence < ?",
             (hoy,))[0]["n"]
    if n:
        _sql("update recuerdos set archivado = 1 where archivado = 0 and vence is not null and vence < ?",
             (hoy,), commit=True)
        _invalidar_cache()
    return n


def _vencidos_recientes() -> list[dict]:
    desde = (_hoy() - timedelta(days=3)).isoformat()
    return _sql("select id, contenido, vence from recuerdos where archivado = 1 and preguntado = 0 "
                "and vence >= ? order by vence desc limit 3", (desde,))


MAX_DATOS = 6
UMBRAL_MOMENTO = 0.60   # los momentos solo salen si de verdad se parecen a lo que hablan
UMBRAL_SOBRE_MI = 0.50


async def buscar_recuerdos(texto: str, umbral: float = 0.42) -> list[dict]:
    vector = await embed(texto, "consulta")
    encontrados = _similares(vector, 14, umbral)
    similitud = dict(encontrados)
    filas = _por_ids([i for i, _ in encontrados])

    # Momentos que ya salieron hace poco no se repiten
    try:
        recientes = set(json.loads(get_estado("momentos_recientes", "[]")))
    except json.JSONDecodeError:
        recientes = set()

    datos = [f for f in filas if f["categoria"] not in ("momento", "sobre_mi")][:MAX_DATOS]
    momentos = [f for f in filas if f["categoria"] == "momento"
                and similitud[f["id"]] >= UMBRAL_MOMENTO and f["id"] not in recientes][:1]
    sobre_mi = [f for f in filas if f["categoria"] == "sobre_mi" and similitud[f["id"]] >= UMBRAL_SOBRE_MI][:2]

    # Lo esencial (nombre, gente cercana, metas) siempre está presente
    ya = {f["id"] for f in datos}
    fijos = _sql("select id from recuerdos where importancia >= 5 and archivado = 0 "
                 "and categoria not in ('momento', 'sobre_mi') order by id desc limit 5")
    datos += _por_ids([f["id"] for f in fijos if f["id"] not in ya])

    if momentos:
        set_estado("momentos_recientes", json.dumps((list(recientes) + [m["id"] for m in momentos])[-6:]))

    todos = datos + momentos + sobre_mi
    if todos:
        marcas = ",".join("?" * len(todos))
        _sql(f"update recuerdos set ultimo_uso = ? where id in ({marcas})",
             (_ahora(), *[t["id"] for t in todos]), commit=True)
    return todos


def _fecha_valida(texto) -> str | None:
    """Solo acepta fechas de hoy en adelante (una fecha pasada es un error del modelo)."""
    if not texto:
        return None
    try:
        d = date.fromisoformat(str(texto)[:10])
    except ValueError:
        return None
    return d.isoformat() if d >= _hoy() else None


async def guardar_recuerdo(contenido: str, categoria: str = "general", importancia: int = 3,
                           origen: int | None = None, vence: str | None = None,
                           umbral_duplicado: float = 0.90) -> int | None:
    contenido = contenido.strip()
    if not contenido:
        return None
    vector = await embed(contenido)
    if _similares(vector, 1, umbral_duplicado):  # ya sabe algo casi igual
        return None
    try:
        importancia = max(1, min(5, int(importancia)))
    except (TypeError, ValueError):
        importancia = 3
    nuevo = _insert("""insert into recuerdos (contenido, categoria, importancia, embedding, origen_mensaje,
                       creado, vence) values (?, ?, ?, ?, ?, ?, ?)""",
                    (contenido, categoria or "general", importancia, vector.tobytes(), origen,
                     _ahora(), _fecha_valida(vence)))
    _invalidar_cache()
    return nuevo


async def actualizar_recuerdo(id: int, contenido: str, vence: str | None = None) -> bool:
    contenido = contenido.strip()
    if not contenido:
        return False
    vector = await embed(contenido)
    _sql("update recuerdos set contenido = ?, embedding = ?, actualizado = ?, vence = coalesce(?, vence) "
         "where id = ?", (contenido, vector.tobytes(), _ahora(), _fecha_valida(vence), id), commit=True)
    _invalidar_cache()
    return True


def listar_recuerdos() -> list[dict]:
    return _sql("""select id, contenido, categoria, importancia, creado, vence, archivado
                   from recuerdos order by archivado asc, importancia desc, id desc""")


def contar_recuerdos() -> int:
    return _sql("select count(*) as n from recuerdos where archivado = 0")[0]["n"]


def borrar_recuerdo(id: int):
    _sql("delete from recuerdos where id = ?", (id,), commit=True)
    _invalidar_cache()


# ============================================================
#  "Recuerda que..." / "Olvida que..." por chat
# ============================================================

RE_RECORDAR = re.compile(
    r"^\s*(?:capri[\s,!]+)?(?:recuerda|acu[eé]rdate|no\s+(?:te\s+)?olvides|anota|apunta)\s+(?:de\s+)?que\s+(.{3,})$",
    re.IGNORECASE | re.DOTALL)
RE_OLVIDAR = re.compile(
    r"^\s*(?:capri[\s,!]+)?(?:olvida|olv[ií]date|borra\s+de\s+tu\s+memoria)\s+(?:de\s+que|que|lo\s+de|eso\s+de|de)\s+(.{3,})$",
    re.IGNORECASE | re.DOTALL)

PROMPT_RECORDAR = """{usuario} le pidió a su asistente que recuerde esto: "{texto}"
Hoy es {hoy} ({hoy_iso}).
Reescríbelo como un dato en tercera persona sobre {usuario}, en una frase corta, con fechas concretas si las hay.
Si es un pendiente o evento con fecha, pon "vence" con la fecha (AAAA-MM-DD) en que deja de importar; si no, null.
Responde SOLO con JSON:
{{"contenido": "...", "categoria": "gustos|personas|estudios|proyectos|pendientes|juegos|general", "importancia": 4, "vence": null}}"""


async def _comandos_memoria(mensaje: str, p: dict) -> list[str]:
    """Detecta pedidos directos de recordar u olvidar. Devuelve notas para el prompt."""
    notas = []
    texto = mensaje.strip()

    m = RE_OLVIDAR.match(texto)
    if m:
        consulta = m.group(1).strip(" .!?")
        vector = await embed(consulta, "consulta")
        candidatos = _similares(vector, 1, 0.55)
        if candidatos:
            rid = candidatos[0][0]
            fila = _por_ids([rid])
            borrar_recuerdo(rid)
            notas.append(f"[Sistema] Acabas de BORRAR de tu memoria, como pidió {p['usuario']}: \"{fila[0]['contenido']}\". Confírmaselo.")
        else:
            notas.append(f"[Sistema] {p['usuario']} te pidió olvidar \"{consulta}\", pero no tenías nada parecido guardado. Díselo.")
        return notas

    m = RE_RECORDAR.match(texto)
    if m:
        hoy = _hoy()
        datos = await llm_json(PROMPT_RECORDAR.format(
            usuario=p["usuario"], texto=m.group(1).strip(), hoy=_fecha_humana(hoy), hoy_iso=hoy.isoformat()))
        contenido = str(datos.get("contenido") or m.group(1)).strip()
        nuevo = await guardar_recuerdo(contenido, str(datos.get("categoria", "general")),
                                       datos.get("importancia", 4), vence=datos.get("vence"),
                                       umbral_duplicado=0.95)
        if nuevo:
            notas.append(f"[Sistema] Acabas de GUARDAR en tu memoria: \"{contenido}\". Confírmaselo a tu estilo.")
        else:
            notas.append(f"[Sistema] Ya sabías esto: \"{contenido}\". Díselo (puedes burlarte un poquito).")
    return notas


# ============================================================
#  Conversación
# ============================================================

SOBRE_MI = CARPETA / "sobre_mi.md"
CAMBIOS = CARPETA / "cambios.json"

RE_PREGUNTA_SOBRE_MI = re.compile(
    r"c[oó]digo|programa|versi[oó]n|actualiz|cambio|c[oó]mo (est[aá]s hecha|funcionas)|qu[eé] (eres|puedes)|"
    r"tu memoria|recuerdas|olvidas|archivo|diagn[oó]stico|ollama|modelo|python|cerebro|te (modific|program)",
    re.IGNORECASE)

RE_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")


# ============================================================
#  Emociones (para elegir con qué tono habla) y lo que escucha
# ============================================================

MUESTRAS_JSON = CARPETA / "voz" / "muestras.json"
RE_ETIQUETA = re.compile(r"^\s*\[\s*([^\]\n]{1,40}?)\s*\]\s*", re.IGNORECASE)
RE_ETIQUETA_SUELTA = re.compile(r"\[\s*(?:emoci[oó]n\s*:\s*)?[a-záéíóúñ_]{3,15}\s*\]", re.IGNORECASE)


def emociones() -> dict:
    try:
        return json.loads(MUESTRAS_JSON.read_text(encoding="utf-8")).get("emociones", {})
    except Exception:
        return {}


def _sin_tildes(t: str) -> str:
    return t.translate(str.maketrans("áéíóú", "aeiou"))


def separar_emocion(respuesta: str) -> tuple[str, str]:
    """Saca la etiqueta [emocion] del principio. Si no la puso, la adivina por el texto."""
    disponibles = emociones()
    emocion = ""
    m = RE_ETIQUETA.match(respuesta)
    if m:
        emocion = _emocion_de_etiqueta(m.group(1), disponibles)
        respuesta = respuesta[m.end():]
    respuesta = RE_ETIQUETA_SUELTA.sub("", respuesta)
    respuesta = limpiar_respuesta(respuesta)
    return respuesta, emocion or _emocion_por_texto(respuesta)


def _emocion_de_etiqueta(etiqueta: str, disponibles: dict) -> str:
    """'[Tonito sarcástico]', '[burlona]', '[emocionado]' -> la emoción que más se parece."""
    palabras = re.findall(r"[a-zñ]+", _sin_tildes(etiqueta.lower()))
    for p in palabras:
        if p in disponibles:
            return p
        for e in disponibles:
            if len(p) >= 5 and p[:-1] == e[:-1]:          # sarcastico ~ sarcastica
                return e
    return ""


RE_LINEA_BASURA = re.compile(r"^\s*[—\-–_=*·.~ ]+\s*$", re.MULTILINE)


RE_NARRACION = re.compile(r"\[[^\]\n]{12,}\]|\*[^*\n]{12,}\*")


def limpiar_respuesta(t: str) -> str:
    """Saca lo que el modelo a veces mete: narraciones entre corchetes ("[Apretas play mentalmente]"),
    líneas de puros guiones, etiquetas sueltas, espacios de más."""
    t = re.sub(r"^\s*capri\s*:\s*", "", t, flags=re.IGNORECASE)     # "Capri: Oh, humano..." -> "Oh, humano..."
    t = RE_NARRACION.sub("", t)
    t = RE_LINEA_BASURA.sub("", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _emocion_por_texto(t: str) -> str:
    tl = t.lower()
    if re.search(r"bye|chau|adi[oó]s|buenas noches|que descanses|nos vemos", tl):
        return "despedida"
    if not RE_EMOJI.search(t) and re.search(r"\b(oye|en serio|sin bromas|te escucho|para un momento)\b", tl):
        return "seria"
    if re.search(r"[A-ZÁÉÍÓÚÑ]{4,}|¡¿|!!", t):
        return "emocionada"
    if re.search(r"aburr|pfff|ugh", tl):
        return "aburrida"
    if re.search(r"\b(choom|corpo|eddies|flatline)\b", tl):
        return "callejera"
    if t.rstrip().endswith("?") and re.search(r"cu[eé]ntame|c[oó]mo|qu[eé]|cu[aá]l", tl):
        return "curiosa"
    if re.search(r"jij|jej|jaj", tl):
        return "burlona"
    return "traviesa"


# Lo que se escucha en Discord: solo en RAM, unos minutos. Nunca va a la memoria.
_escuchas: deque = deque(maxlen=120)
MINUTOS_ESCUCHA = 4


def oir(fuente: str, texto: str):
    _escuchas.append((time.time(), fuente, texto.strip()))


def _escuchas_recientes(de: str = "discord") -> list[str]:
    limite = time.time() - (45 if de == "lol" else MINUTOS_ESCUCHA) * 60   # una partida dura ~30 min
    return [f"{t}" for (momento, fuente, t) in _escuchas if momento >= limite and fuente == de][-25:]


def _sobre_mi_texto() -> str:
    try:
        return SOBRE_MI.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _ejemplos_estilo(p: dict) -> str:
    """Unos pocos ejemplos al azar, para que no copie siempre los mismos."""
    pool = [e for e in p.get("ejemplos", []) if isinstance(e, list) and len(e) == 2]
    if not pool:
        return ""
    n = max(1, min(int(p.get("ejemplos_por_mensaje", 4)), len(pool)))
    # Los mismos durante toda una charla (cambian con cada charla nueva y cada día): así el
    # comienzo del prompt no cambia y Ollama puede reutilizarlo (responde más rápido).
    elegidos = random.Random(f"{_corte()}-{date.today()}").sample(pool, n)
    return "\n".join(f"  {p.get('usuario') or 'humano'}: {a}\n  Tú: {b}" for a, b in elegidos)


def _variedad(previos: list[dict]) -> list[str]:
    """Reglas para ESTE mensaje según lo que ella dijo hace poco, para que no se repita."""
    mias = [m["contenido"] for m in previos if m["rol"] == "assistant"][-4:]
    if not mias:
        return []
    reglas = []
    if any("bzzt" in m.lower() for m in mias[-3:]):
        reglas.append("NO uses \"¡bzzt!\" en este mensaje (ya lo dijiste hace poco).")
    inicios = []
    for m in mias[-3:]:
        palabras = re.findall(r"[\wáéíóúñ¡¿!?']+", m.lower())[:2]
        if palabras:
            inicios.append(" ".join(palabras))
    if inicios:
        reglas.append("No empieces como tus últimos mensajes (" + ", ".join(f"\"{i}...\"" for i in inicios) + ").")
    if len(mias) >= 2 and all(RE_EMOJI.search(m) for m in mias[-2:]):
        reglas.append("Esta vez usa uno o ningún emoji.")
    if len(mias) >= 2 and all(m.rstrip().endswith("?") for m in mias[-2:]):
        reglas.append("Esta vez NO termines con una pregunta.")
    if any(len(m) > 350 for m in mias[-2:]):
        reglas.append("Responde más corto que antes.")
    return reglas


def _prompt_fijo(p: dict, resumen: str) -> str:
    """La parte del prompt que NO cambia entre mensajes. Así Ollama reutiliza lo que ya calculó
    (caché) y solo tiene que leer lo nuevo: responde mucho más rápido."""
    usuario = p["usuario"]
    partes = [
        f"Te llamas {p['nombre']}. {p['descripcion']}",
        f"Tu host es {p['usuario_completo']}. Llámalo {usuario} (o con tus apodos). Tú eres {p['nombre']}; "
        f"él NO se llama {p['nombre']}. Estás con él en su PC y en su celular: eres la misma en ambos.",
    ]
    ejemplos = _ejemplos_estilo(p)
    if ejemplos:
        partes.append("Así suenas tú (son EJEMPLOS INVENTADOS de tu estilo, NO pasaron de verdad: no los "
                      "menciones ni copies frases, solo imita el tono):\n" + ejemplos)
    emos = emociones()
    if emos:
        partes.append("TU TONO DE VOZ: empieza SIEMPRE tu respuesta con tu emoción entre corchetes, una de: " +
                      ", ".join(f"[{e}]" for e in emos) + ". Ejemplo: \"[burlona] Jijiji, otra vez tú...\". "
                      "La etiqueta no se muestra, solo cambia tu tono de voz.")
    partes.append(f"Antes de cada mensaje de {usuario} te llega un bloque [CONTEXTO PARA TI] con la hora, lo que "
                  "sabes de él y otras notas. Él no lo escribió ni lo ve: úsalo, pero respóndele solo a él.")
    if resumen:
        partes.append(f"Lo que ya hablaron antes en esta misma charla:\n{resumen}")
    partes.append("Responde como Capri: traviesa, sarcástica y caótica. Ni tierna ni servicial.")
    return "\n\n".join(partes)


def _contexto_del_momento(p: dict, mensaje: str, recuerdos: list[dict], dispositivo: str,
                          vencidos: list[dict], avisos: list[dict], notas: list[str], variedad: list[str]) -> str:
    """Lo que cambia en cada mensaje: va pegado al mensaje del usuario, al final."""
    ahora = datetime.now(ZONA)
    usuario = p["usuario"]

    datos = [r for r in recuerdos if r["categoria"] not in ("momento", "sobre_mi")]
    momentos = [r for r in recuerdos if r["categoria"] == "momento"]
    sobre_mi = [r for r in recuerdos if r["categoria"] == "sobre_mi"]
    if not sabe_el_nombre():
        notas = list(notas) + ["[Sistema] Todavía NO sabes cómo se llama tu humano (te acaban de instalar). En algún "
                               "momento natural de esta charla pregúntale su nombre o cómo quiere que le digas, a tu "
                               "estilo. Hasta entonces dile \"humano\"."]

    def linea(r):
        extra = f" (hasta el {date.fromisoformat(r['vence']):%d/%m})" if r.get("vence") else ""
        return f"- {r['contenido']}{extra}"

    partes = [f"Ahora te habla desde: {dispositivo}. Hoy es {_fecha_humana(ahora.date())}, {ahora:%H:%M}."]
    if dispositivo in ("voz", "discord"):
        partes.append(f"{'Te hablaron' if dispositivo == 'discord' else usuario + ' te habló'} EN VOZ ALTA y tu respuesta se va a DECIR con tu voz. Sé tú misma, con "
                      "toda tu energía: exclamaciones, risitas, muletillas, cambios de tono. Solo cuida esto: "
                      "nada de emojis ni símbolos, y no más de 3 o 4 frases (es una charla hablada). "
                      "Lo que te dijo viene de un transcriptor y puede tener errores: si no tiene sentido, pregúntale.")
    partes.append(
        f"Lo que sabes de {usuario}: es tu MUNICIÓN para molestarlo. De vez en cuando (más o menos uno de cada "
        f"tres mensajes) saca algo de aquí para una broma, una pulla o una travesura, siempre distinto y sin "
        f"repetir lo de mensajes anteriores. Nunca digas \"según mis registros\": lo sabes y punto. Si no sabes "
        f"algo, pregunta (eres chismosa):\n" +
        ("\n".join(linea(r) for r in datos) or "- (todavía no sabes mucho)"))
    if momentos:
        partes.append("Un momento que viviste con él y se parece a esto. Solo menciónalo si encaja "
                      "natural; si no, ignóralo:\n" + "\n".join(f"- {m['contenido']}" for m in momentos))
    if vencidos:
        partes.append("Pendientes suyos que ya pasaron. Si viene al caso, pregúntale cómo le fue:\n" +
                      "\n".join(f"- {v['contenido']}" for v in vencidos))
    if RE_PREGUNTA_SOBRE_MI.search(mensaje):
        texto = _sobre_mi_texto()
        if texto:
            partes.append(texto)
    if sobre_mi:
        partes.append("Cosas de tu propia historia que vienen al caso:\n" +
                      "\n".join(f"- {s['contenido']}" for s in sobre_mi))
    novedades = get_estado("novedades", "")
    if novedades:
        partes.append(f"NOVEDAD SOBRE TI (cuéntaselo a {usuario} en este mensaje, a tu manera, como algo que "
                      f"sentiste o notaste en ti misma):\n{novedades}")
    if avisos:
        partes.append("PROBLEMAS EN TU SISTEMA (detectados por tu autodiagnóstico). Avísale en este mensaje, "
                      "a tu estilo pero claro, y dile que mire el panel Sistema:\n" +
                      "\n".join(f"- [{a['nivel']}] {a['texto']}" for a in avisos))
    escuchas = _escuchas_recientes()
    if escuchas:
        partes.append(f"Lo que se escucha AHORA en el Discord de {usuario} (sus amigos hablando; cuando sale "
                      "\"Nombre: texto\" es quién lo dijo. Transcrito automáticamente, puede tener errores; NO te "
                      "hablan a ti). Úsalo si él te pregunta o si viene al caso, y puedes molestar a sus amigos "
                      "por su nombre:\n" + "\n".join(f"- {e}" for e in escuchas))
    en_partida = _escuchas_recientes("lol")
    if en_partida:
        partes.append(f"Lo que está pasando en la partida de League de {usuario} (lo ves en vivo por la API del juego; "
                      "úsalo si pregunta o para molestarlo):\n" + "\n".join(f"- {e}" for e in en_partida[-12:]))
    vistas = ojos.vistas_recientes()
    if vistas:
        partes.append(f"Lo que VISTE hace poco en las pantallas de {usuario} con tus propios ojos (lo más nuevo "
                      "al final). Úsalo si te pregunta o si viene al caso; habla de eso como algo que viste tú:\n" +
                      "\n".join(f"- {v}" for v in vistas))
    partes.extend(notas)
    if not any(x.startswith("[Sistema]") and ("Hecho en el PC" in x or "acabas de" in x.lower()) for x in notas):
        partes.append("IMPORTANTE: en este mensaje NO hiciste nada en su PC. No digas que abriste, pusiste, "
                      "cambiaste o buscaste algo. Si te pide algo así y no se hizo, dile que te lo pida claro "
                      "(por ejemplo: \"Capri, abre YouTube\").")
    partes.append("No escribas acciones ni narraciones entre corchetes o asteriscos (nada de \"[apretas play]\" "
                  "ni \"*se ríe*\"): solo lo que dices. ")
    partes.append("Nada de groserías fuertes, y nada de palabras de videojuegos o series (choom, gonk, preem, corpo, "
                  "Night City, Cyberpunk): tu mundo es el PC de tu humano.")
    if variedad:
        partes.append("Para que suenes natural en ESTE mensaje:\n" + "\n".join(f"- {v}" for v in variedad))
    partes.append("Responde como Capri: traviesa, sarcástica y caótica, con alguna travesura o pulla. "
                  "Ni tierna ni servicial. Empieza con tu [emoción].")
    return "[CONTEXTO PARA TI]\n" + "\n\n".join(partes) + "\n[FIN DEL CONTEXTO]"


async def responder(mensaje: str, dispositivo: str = "pc", notas_extra: list[str] | None = None,
                    al_frase=None) -> tuple[str, int, bool, str]:
    """Devuelve (respuesta, id del mensaje del usuario, si fue un comando, emoción).
    al_frase(frase, emocion): si se pasa, recibe cada frase apenas el cerebro la termina
    (para empezar a hablar sin esperar la respuesta completa)."""
    marcar_chat()
    p = personalidad()
    archivar_vencidos()

    # los amigos de Discord no pueden hacerle recordar ni olvidar cosas
    notas = (await _comandos_memoria(mensaje, p) if dispositivo != "discord" else []) + list(notas_extra or [])
    previos = historial()
    recuerdos = await buscar_recuerdos(mensaje)
    vencidos = _vencidos_recientes()
    avisos = _avisos_para_capri()
    resumen = get_estado("resumen", "")
    hay_novedades = bool(get_estado("novedades", ""))

    contexto = _contexto_del_momento(p, mensaje, recuerdos, dispositivo, vencidos, avisos, notas,
                                     _variedad(previos))
    conversacion = [{"role": "system", "content": _prompt_fijo(p, resumen)}]
    conversacion += [{"role": m["rol"], "content": m["contenido"]} for m in previos]
    conversacion.append({"role": "user", "content": f"{contexto}\n\n{p['usuario']}: {mensaje}"})

    limite = 220 if dispositivo in ("voz", "discord") or al_frase else 450
    if rendimiento.en_juego():
        limite = min(limite, 120)          # jugando: respuestas cortas = cerebro libre más rápido
    if al_frase:
        crudo = await llm_en_vivo(conversacion, al_frase, limite)
    else:
        crudo = await llm(conversacion, max_tokens=limite)
    respuesta, emocion = separar_emocion(crudo)
    if not respuesta:
        respuesta = "...¿eh? Se me cruzaron los cables. Dímelo otra vez."

    id_user = guardar_mensaje("user", mensaje, dispositivo)
    guardar_mensaje("assistant", respuesta, dispositivo)

    if vencidos:
        marcas = ",".join("?" * len(vencidos))
        _sql(f"update recuerdos set preguntado = 1 where id in ({marcas})",
             tuple(v["id"] for v in vencidos), commit=True)
    if avisos:
        marcas = ",".join("?" * len(avisos))
        _sql(f"update avisos set contado = 1 where id in ({marcas})", tuple(a["id"] for a in avisos), commit=True)
    if hay_novedades:
        set_estado("novedades", "")

    return respuesta, id_user, bool(notas), emocion


# ============================================================
#  Conciencia de sí misma: versiones y cambios
# ============================================================

async def registrar_version():
    """Al despertar, si la actualizaron, guarda la historia de sus versiones como recuerdos propios."""
    try:
        datos = json.loads(CAMBIOS.read_text(encoding="utf-8"))
    except Exception:
        return
    actual = str(datos.get("version", ""))
    conocida = get_estado("version_conocida", "")
    if not actual or actual == conocida:
        return

    nuevas = []
    for entrada in datos.get("historial", []):
        if str(entrada.get("version")) == conocida:
            break
        nuevas.append(entrada)

    for e in reversed(nuevas):   # de la más vieja a la más nueva
        try:
            fecha = date.fromisoformat(e["fecha"]).strftime("%d/%m/%Y")
        except Exception:
            fecha = e.get("fecha", "")
        await guardar_recuerdo(f"Versión {e['version']} ({fecha}): {e['cambios']}", "sobre_mi", 4,
                               umbral_duplicado=0.98)

    if nuevas:
        if conocida:
            set_estado("novedades", f"Te acaban de actualizar de la versión {conocida} a la {actual}. "
                                    f"{nuevas[0]['cambios']}")
        else:
            set_estado("novedades", f"Acabas de despertar en tu versión {actual} y ahora conoces tu propia "
                                    f"historia: {nuevas[0]['cambios']}")
    set_estado("version_conocida", actual)
    print(f"[conciencia] versión {conocida or '-'} -> {actual}")


async def registrar_cambios_del_usuario(archivos: list[str]):
    """El usuario confirmó que él cambió estos archivos: ella lo recuerda y lo nota."""
    if not archivos:
        return
    p = personalidad()
    hoy = _hoy().strftime("%d/%m/%Y")
    lista = ", ".join(archivos[:8]) + ("..." if len(archivos) > 8 else "")
    await guardar_recuerdo(f"El {hoy} {p['usuario']} modificó mis archivos: {lista}.", "sobre_mi", 3,
                           umbral_duplicado=0.99)
    if "personalidad.json" in archivos:
        extra = " Cambió personalidad.json, o sea, mi forma de ser. Fíjate si te sientes distinta."
    else:
        extra = ""
    set_estado("novedades", f"{p['usuario']} acaba de modificar tus archivos ({lista}) y confirmó que fue él.{extra}")


# ============================================================
#  Aprendizaje en segundo plano
# ============================================================

PROMPT_EXTRACCION = """Analiza este intercambio entre {usuario} y su asistente {asistente}.
Hoy es {hoy} ({hoy_iso}).

Recuerdos que YA existen y se relacionan con el tema:
{relacionados}

Tu trabajo:
1. "nuevos": datos DURADEROS sobre {usuario} que no estén ya guardados: gustos, personas de su vida, cursos, proyectos, metas, rutinas, fechas, pendientes.
   - En tercera persona, una frase corta, fechas concretas ("el viernes 30/10", no "el viernes").
   - "vence": si es un pendiente o evento con fecha, la fecha AAAA-MM-DD en que deja de importar; si no, null.
   - Importancia: 5 = esencial sobre quién es (nombre, familia, metas grandes), 3 = útil, 1 = detalle menor.
2. "actualizar": si {usuario} dijo algo que CAMBIA o CORRIGE un recuerdo existente, su id y el texto corregido.
3. "borrar": ids de recuerdos existentes que ahora son FALSOS (por ejemplo "ya no juego eso").

No extraigas saludos, estados de ánimo pasajeros, preguntas, ni nada que solo dijo {asistente}.
Nunca guardes avisos de su sistema (archivos modificados, diagnóstico, errores, actualizaciones): eso no es un dato de {usuario}.
No confundas el nombre de {asistente} con el de {usuario}.

Responde SOLO con JSON:
{{"nuevos": [{{"contenido": "...", "categoria": "gustos|personas|estudios|proyectos|pendientes|juegos|general", "importancia": 3, "vence": null}}],
  "actualizar": [{{"id": 0, "contenido": "..."}}],
  "borrar": []}}
Si no hay nada: {{"nuevos": [], "actualizar": [], "borrar": []}}

{usuario}: {mensaje}
{asistente}: {respuesta}"""


async def extraer_recuerdos(mensaje: str, respuesta: str, origen: int):
    p = personalidad()
    hoy = _hoy()
    vector = await embed(mensaje, "consulta")
    cercanos = [rid for rid, _ in _similares(vector, 5, 0.5)]
    relacionados = [r for r in _por_ids(cercanos) if r["categoria"] not in ("momento", "sobre_mi")]
    texto_rel = "\n".join(f"- id {r['id']}: {r['contenido']}" for r in relacionados) or "(ninguno)"

    datos = await llm_json(PROMPT_EXTRACCION.format(
        usuario=p["usuario"], asistente=p["nombre"], hoy=_fecha_humana(hoy), hoy_iso=hoy.isoformat(),
        relacionados=texto_rel, mensaje=mensaje, respuesta=respuesta))

    validos = {r["id"] for r in relacionados}   # solo puede tocar lo que se le mostró

    for rid in datos.get("borrar", []) or []:
        if isinstance(rid, int) and rid in validos:
            borrar_recuerdo(rid)
            validos.discard(rid)
            print(f"[memoria] - id {rid}")

    for d in datos.get("actualizar", []) or []:
        if isinstance(d, dict) and d.get("id") in validos and d.get("contenido"):
            await actualizar_recuerdo(d["id"], str(d["contenido"]), d.get("vence"))
            print(f"[memoria] ~ {d['contenido']}")

    for d in datos.get("nuevos", []) or []:
        if isinstance(d, dict) and d.get("contenido"):
            if await guardar_recuerdo(str(d["contenido"]), str(d.get("categoria", "general")),
                                      d.get("importancia", 3), origen, d.get("vence")):
                print(f"[memoria] + {d['contenido']}")


PROMPT_RESUMEN = """Eres {asistente}. Resume lo que han hablado tú y {usuario} en esta charla, para no olvidarlo.
Máximo 120 palabras, en tercera persona, solo lo importante: temas, decisiones, lo que quedó pendiente.

Resumen anterior (puede estar vacío):
{anterior}

Mensajes nuevos:
{mensajes}

Responde SOLO con JSON: {{"resumen": "..."}}"""


async def actualizar_resumen():
    """Cuando la charla supera lo que Capri lee, resume lo más viejo en vez de olvidarlo."""
    desde = max(_corte(), int(get_estado("resumen_hasta", "0") or 0))
    filas = _sql("select id, rol, contenido from mensajes where id > ? order by id", (desde,))
    if len(filas) <= CONTEXTO + 8:
        return
    viejos = filas[:-CONTEXTO]
    p = personalidad()
    texto = "\n".join(f"{p['usuario'] if f['rol'] == 'user' else p['nombre']}: {f['contenido']}" for f in viejos)
    datos = await llm_json(PROMPT_RESUMEN.format(
        asistente=p["nombre"], usuario=p["usuario"], anterior=get_estado("resumen", "") or "(vacío)",
        mensajes=texto[-12000:]))
    if datos.get("resumen"):
        set_estado("resumen", str(datos["resumen"]).strip())
        set_estado("resumen_hasta", viejos[-1]["id"])
        print("[memoria] resumen de la charla actualizado")


PROMPT_DIARIO = """Eres {asistente}, un constructo digital que vive con {usuario}. Esta es una charla que tuvieron el {fecha}.
Escribe tu entrada de diario sobre ella: 1 o 2 frases, en PRIMERA persona, desde tu punto de vista.
Qué pasó y qué sentiste tú (te divertiste, te aburriste, algo te dio curiosidad, fue tu primera vez viendo algo...).
Tu estilo, pero breve. Si no pasó nada que valga la pena recordar, deja "momento" vacío.

{mensajes}

Responde SOLO con JSON: {{"momento": "...", "importancia": 3}}"""


async def escribir_diario(forzar: bool = False):
    """Al terminar una charla (o al tocar Nueva), Capri escribe lo que vivió."""
    desde = int(get_estado("diario_hasta", "0") or 0)
    filas = _sql("select id, rol, contenido, creado from mensajes where id > ? order by id", (desde,))
    if not filas:
        return
    ultimo = datetime.fromisoformat(filas[-1]["creado"])
    termino = datetime.now(ZONA) - ultimo >= timedelta(minutes=MINUTOS_FIN_CHARLA)
    if not (termino or forzar):
        return
    if len(filas) < 4:  # muy corta, no vale una entrada
        set_estado("diario_hasta", filas[-1]["id"])
        return

    p = personalidad()
    fecha = datetime.fromisoformat(filas[0]["creado"]).date()
    texto = "\n".join(f"{p['usuario'] if f['rol'] == 'user' else p['nombre']}: {f['contenido']}"
                      for f in filas[-40:])
    datos = await llm_json(PROMPT_DIARIO.format(
        asistente=p["nombre"], usuario=p["usuario"], fecha=_fecha_humana(fecha), mensajes=texto[-12000:]))
    momento = str(datos.get("momento") or "").strip()
    if momento:
        await guardar_recuerdo(f"{fecha:%d/%m/%Y}: {momento}", "momento", datos.get("importancia", 3),
                               filas[-1]["id"], umbral_duplicado=0.97)
        print(f"[diario] {momento}")
    set_estado("diario_hasta", filas[-1]["id"])


_ultimo_chat = {"t": 0.0}
_aprendiendo = None   # asyncio.Lock, se crea en el loop del servidor
SEGUNDOS_SIN_HABLAR = 20


def marcar_chat():
    _ultimo_chat["t"] = time.time()


def segundos_sin_chat() -> float:
    return time.time() - _ultimo_chat["t"]


async def comentar_pantalla(descripcion: str, anterior: str = "") -> tuple[str, str] | None:
    """Modo 'ojos automáticos': Capri miró sola la pantalla. Decide si vale la pena decir algo.
    Devuelve (comentario, emoción) o None si prefiere quedarse callada."""
    p = personalidad()
    usuario = p["usuario"]
    emos = emociones()
    try:
        municion = [r["contenido"] for r in await buscar_recuerdos(descripcion, 0.45)
                    if r["categoria"] not in ("momento", "sobre_mi")][:5]
    except Exception:
        municion = []
    recientes = [m["contenido"] for m in historial(6) if m["rol"] == "assistant"][-3:]
    sistema = (
        f"Te llamas {p['nombre']}. {p['descripcion']}\n\n"
        f"Ahora mismo estás espiando por tu cuenta la pantalla de {usuario}, sin que te lo pida. "
        f"Lo que ves AHORA:\n{descripcion}\n\n"
        + (f"Lo que viste la vez anterior:\n{anterior}\n\n" if anterior else "")
        + (f"Cosas que sabes de {usuario} y que vienen al caso (munición para molestarlo):\n"
           + "\n".join(f"- {m}" for m in municion) + "\n\n" if municion else "")
        + (f"Lo último que le dijiste (no te repitas):\n" + "\n".join(f"- {r}" for r in recientes) + "\n\n"
           if recientes else "")
        + "Si hay algo que te dé ganas de comentar (algo gracioso, un error, una victoria, algo raro, algo que "
        "lleva rato igual, algo que no debería estar haciendo), suelta UNA o DOS frases cortas como si "
        "estuvieras a su lado: una pulla, una broma atrevida usando lo que sabes de él, o una travesura. "
        "Si no hay nada interesante, o es casi lo mismo que antes, responde exactamente: [nada]\n"
        "Nada de emojis (se dice en voz alta). No describas la pantalla: reacciona."
        + ("\nEmpieza con tu emoción entre corchetes, una de: " + ", ".join(f"[{e}]" for e in emos) if emos else "")
        + "\n\nResponde como Capri: traviesa, sarcástica y caótica. Ni tierna ni servicial."
    )
    texto = (await llm([{"role": "system", "content": sistema},
                        {"role": "user", "content": "(miras la pantalla)"}])).strip()
    if not texto or re.search(r"\[\s*nada\s*\]", texto, re.IGNORECASE) or len(texto) < 4:
        return None
    respuesta, emocion = separar_emocion(texto)
    if not respuesta:
        return None
    guardar_mensaje("assistant", respuesta, "pc")
    return respuesta, emocion


async def despues_de_responder(mensaje: str, respuesta: str, origen: int, fue_comando: bool):
    """Lo que Capri aprende en segundo plano. Espera a que dejen de hablar para no ocupar
    el cerebro mientras conversan (si no, tu siguiente mensaje tendría que hacer fila)."""
    global _aprendiendo
    import asyncio
    if _aprendiendo is None:
        _aprendiendo = asyncio.Lock()
    limite = time.time() + 15 * 60
    while time.time() - _ultimo_chat["t"] < SEGUNDOS_SIN_HABLAR and time.time() < limite:
        await asyncio.sleep(3)
    try:
        async with _aprendiendo:
            if not fue_comando:
                await extraer_recuerdos(mensaje, respuesta, origen)
            await actualizar_resumen()
    except OllamaError as e:
        avisar("error", "memoria", str(e))
    except httpx.TimeoutException:
        avisar("alerta", "memoria", "Mi cerebro tardó más de 5 minutos en aprender algo: probablemente no cabe en la GPU. "
                                    "Mira el panel Sistema.")
    except Exception as e:
        avisar("error", "memoria", f"Falló el aprendizaje en segundo plano: {type(e).__name__}: {e}")


RESPALDOS = CARPETA / "respaldos"
RESPALDOS_A_GUARDAR = 7


def respaldar(forzar: bool = False) -> Path | None:
    """Copia segura de la memoria, una vez al día. Guarda los últimos 7."""
    hoy = _hoy()
    destino = RESPALDOS / f"capri_{hoy:%Y-%m-%d}.db"
    if destino.exists() and not forzar:
        return None
    RESPALDOS.mkdir(exist_ok=True)
    with _lock:
        copia = sqlite3.connect(destino)
        _con.backup(copia)
        copia.close()
    for viejo in sorted(RESPALDOS.glob("capri_*.db"))[:-RESPALDOS_A_GUARDAR]:
        viejo.unlink()
    set_estado("ultimo_respaldo", _ahora())
    print(f"[respaldo] {destino.name}")
    return destino


async def mantenimiento():
    """Se ejecuta cada pocos minutos."""
    archivar_vencidos()
    respaldar()
    await escribir_diario()
