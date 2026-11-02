"""
Ojos de Capri: mira las pantallas del usuario con un modelo de visión LOCAL (Ollama).

- Las capturas NUNCA se guardan: se miran, se describen en texto y se borran.
- Lo que vio queda solo unos minutos en la RAM (como lo que escucha de Discord).
- Por defecto mira el monitor donde está el mouse (donde estás mirando tú).

Modelo: qwen2.5vl:3b (unos 3 GB). Se cambia con OJOS_MODELO en .env.
"""
import asyncio
import base64
import io
import os
import re
import sys
import time
import unicodedata
from collections import deque

import httpx

OLLAMA = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
MODELO = os.getenv("OJOS_MODELO", "qwen2.5vl:3b")
ANCHO_MAX = int(os.getenv("OJOS_ANCHO", "1280"))
MINUTOS_RECUERDO = 10

estado = {"modelo": "sin revisar", "error": ""}     # sin revisar | descargando | listo | error
_vistas: deque = deque(maxlen=12)                   # (momento, monitor, descripción)
_lock = asyncio.Lock()


# ------------------------------------------------------------------
#  ¿El usuario le pidió que mire?
# ------------------------------------------------------------------

def _normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFD", texto.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", t)).strip()


_PIDE_MIRAR = re.compile(
    r"\b(?:mira|miralo|mirame|checa|chequea|observa|fijate(?: en)?|echale un ojo(?: a)?|ve)\b.{0,40}?"
    r"\b(?:pantalla|pantallas|monitor|monitores|esto|eso|aca|aqui|juego|partida|video|lo que (?:estoy|juego|hago|veo|tengo))"
    r"|\bque (?:ves|estas viendo|opinas de (?:esto|mi pantalla|lo que (?:juego|hago|veo)))\b"
    r"|\b(?:ves|viste) (?:esto|eso|mi pantalla|lo que)\b"
    r"|^(?:capri )?mira(?: capri)?$")
_NUMEROS = {"uno": 1, "1": 1, "primer": 1, "primero": 1, "dos": 2, "2": 2, "segundo": 2,
            "tres": 3, "3": 3, "tercer": 3, "tercero": 3}


def quiere_que_mire(texto: str):
    """None si no pidió mirar. Si pidió: 'mouse', 'todas', 'izquierda', 'derecha', 'principal' o un número."""
    t = _normalizar(texto)
    if not _PIDE_MIRAR.search(t):
        return None
    if re.search(r"\b(?:todas|todos|las tres|los tres|mis pantallas|mis monitores)\b", t):
        return "todas"
    m = re.search(r"\b(?:monitor|pantalla)\s+(uno|dos|tres|1|2|3)\b|\b(primer|primero|segundo|tercer|tercero)\s+(?:monitor|pantalla)\b", t)
    if m:
        return _NUMEROS[m.group(1) or m.group(2)]
    if re.search(r"\bizquierd", t):
        return "izquierda"
    if re.search(r"\bderech", t):
        return "derecha"
    if re.search(r"\b(?:principal|central|del medio)\b", t):
        return "principal"
    return "mouse"


# ------------------------------------------------------------------
#  Captura
# ------------------------------------------------------------------

def _cursor():
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        p = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y
    except Exception:
        return None


def ventana_activa() -> str:
    """Título de la ventana que el usuario tiene al frente (ayuda a saber qué juego o app es)."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        largo = u.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(largo + 1)
        u.GetWindowTextW(h, buf, largo + 1)
        return buf.value.strip()
    except Exception:
        return ""


def _elegir(monitores: list[dict], cual) -> tuple[list[dict], str]:
    """monitores = los de mss sin el [0] (que es todo junto)."""
    por_x = sorted(monitores, key=lambda m: m["left"])
    if cual == "todas":
        return por_x, "todas las pantallas"
    if isinstance(cual, int):
        i = min(max(cual, 1), len(por_x)) - 1
        return [por_x[i]], f"monitor {i + 1}"
    if cual == "izquierda":
        return [por_x[0]], "el monitor de la izquierda"
    if cual == "derecha":
        return [por_x[-1]], "el monitor de la derecha"
    principal = next((m for m in monitores if m["left"] == 0 and m["top"] == 0), monitores[0])
    if cual == "principal":
        return [principal], "el monitor principal"
    c = _cursor()
    if c:
        for i, m in enumerate(por_x):
            if m["left"] <= c[0] < m["left"] + m["width"] and m["top"] <= c[1] < m["top"] + m["height"]:
                return [m], f"el monitor donde tiene el mouse (monitor {i + 1})"
    return [principal], "el monitor principal"


def miniatura(cual="mouse"):
    """Foto chiquita en gris (64x36) para notar si la pantalla cambió, sin gastar la GPU."""
    import mss
    import numpy as np
    from PIL import Image
    with mss.mss() as sct:
        elegidos, _ = _elegir(sct.monitors[1:] or sct.monitors, cual)
        f = sct.grab(elegidos[0])
    img = Image.frombytes("RGB", f.size, f.rgb).convert("L").resize((64, 36))
    return np.asarray(img, dtype=np.float32)


def cuanto_cambio(a, b) -> float:
    """0 = idéntica, 255 = totalmente distinta."""
    import numpy as np
    if a is None or b is None or a.shape != b.shape:
        return 255.0
    return float(np.mean(np.abs(a - b)))


def capturar(cual="mouse") -> tuple[str, str]:
    """Devuelve (imagen JPEG en base64, qué monitor fue). La imagen no se guarda en disco."""
    import mss
    from PIL import Image

    with mss.mss() as sct:
        elegidos, nombre = _elegir(sct.monitors[1:] or sct.monitors, cual)
        fotos = [sct.grab(m) for m in elegidos]
    imagenes = [Image.frombytes("RGB", f.size, f.rgb) for f in fotos]
    if len(imagenes) > 1:   # varias pantallas: una al lado de otra
        alto = max(i.height for i in imagenes)
        lienzo = Image.new("RGB", (sum(i.width for i in imagenes), alto))
        x = 0
        for i in imagenes:
            lienzo.paste(i, (x, 0))
            x += i.width
        img = lienzo
        ancho_max = ANCHO_MAX * 2
    else:
        img = imagenes[0]
        ancho_max = ANCHO_MAX
    if img.width > ancho_max:
        img = img.resize((ancho_max, round(img.height * ancho_max / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82)
    return base64.b64encode(buf.getvalue()).decode(), nombre


# ------------------------------------------------------------------
#  Modelo de visión
# ------------------------------------------------------------------

async def asegurar_modelo() -> bool:
    """Si el modelo de visión no está, lo descarga (una sola vez, unos 3 GB)."""
    if estado["modelo"] in ("listo", "descargando"):
        return estado["modelo"] == "listo"
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            tags = (await c.get(f"{OLLAMA}/api/tags")).json().get("models", [])
        nombres = {m.get("name", "") for m in tags} | {m.get("model", "") for m in tags}
        if MODELO in nombres or f"{MODELO}:latest" in nombres:
            estado.update(modelo="listo", error="")
            return True
        estado.update(modelo="descargando", error="")
        async with httpx.AsyncClient(timeout=None) as c:
            r = await c.post(f"{OLLAMA}/api/pull", json={"model": MODELO, "stream": False})
            if r.status_code >= 400:
                raise RuntimeError(r.text[:200])
        estado.update(modelo="listo", error="")
        return True
    except Exception as e:
        estado.update(modelo="error", error=f"{type(e).__name__}: {e}")
        return False


PROMPT_VER = (
    "Describe en español lo que se ve en esta captura de pantalla de un PC, para alguien que no la puede ver. "
    "Di qué programa, juego, página o video es, qué está pasando ahora mismo y cualquier texto importante "
    "que se lea (nombres, números, mensajes, menús, vida, puntaje). Si es un juego, di el momento: combate, "
    "menú, muerte, victoria, diálogo, exploración. Sé concreto y objetivo, 3 a 6 frases, sin opinar."
)


async def describir(img_b64: str, pista: str = "", pregunta: str = "") -> str:
    extra = ""
    if pista:
        extra += f"\nPista: la ventana activa se llama \"{pista}\"."
    if pregunta:
        extra += f"\nLa persona preguntó: \"{pregunta}\". Fíjate sobre todo en lo que tenga que ver con eso."
    cuerpo = {"model": MODELO, "stream": False, "keep_alive": os.getenv("OJOS_KEEP_ALIVE", "3m"),
              "options": {"temperature": 0.2, "num_ctx": 4096},
              "messages": [{"role": "user", "content": PROMPT_VER + extra, "images": [img_b64]}]}
    async with httpx.AsyncClient(timeout=httpx.Timeout(240, connect=10)) as c:
        r = await c.post(f"{OLLAMA}/api/chat", json=cuerpo)
    if r.status_code == 404:
        raise RuntimeError(f"Falta el modelo de visión {MODELO} (ollama pull {MODELO})")
    if r.status_code >= 400:
        raise RuntimeError(f"Ollama: {r.status_code} {r.text[:200]}")
    return r.json()["message"]["content"].strip()


async def mirar(cual="mouse", pregunta: str = "") -> tuple[str, str]:
    """Captura + descripción. Devuelve (descripción, qué monitor)."""
    async with _lock:
        if not await asegurar_modelo():
            if estado["modelo"] == "descargando":
                raise RuntimeError("todavía estoy descargando mis ojos (unos 3 GB), dame unos minutos")
            raise RuntimeError(estado["error"] or "no tengo modelo de visión")
        pista = ventana_activa()
        img, nombre = await asyncio.to_thread(capturar, cual)
        inicio = time.time()
        texto = await describir(img, pista, pregunta)
        print(f"[ojos] {nombre}: descrito en {time.time() - inicio:.1f}s")
        del img
        if pista:
            texto = f"(Ventana activa: {pista}) {texto}"
        _vistas.append((time.time(), nombre, texto))
        return texto, nombre


def vistas_recientes() -> list[str]:
    limite = time.time() - MINUTOS_RECUERDO * 60
    salida = []
    for momento, nombre, texto in _vistas:
        if momento >= limite:
            minutos = int((time.time() - momento) // 60)
            cuando = "hace un momento" if minutos < 1 else f"hace {minutos} min"
            salida.append(f"[{cuando}, {nombre}] {texto}")
    return salida[-3:]


def ultima_vista():
    return _vistas[-1] if _vistas else None


# ------------------------------------------------------------------
#  Ubicar cosas en la pantalla (para hacer clic en iconos o botones que el OCR no lee)
# ------------------------------------------------------------------

async def ubicar(objetivo: str, zona: dict) -> tuple[float, float] | None:
    """Pregunta al modelo de visión dónde está algo (botón, icono, enlace) y devuelve (x, y) en la pantalla real.
    zona = {"izq", "arriba", "ancho", "alto"} (la ventana activa o un monitor)."""
    import json
    import math
    import mss
    from PIL import Image
    async with _lock:
        if not await asegurar_modelo():
            return None
        def tomar():
            with mss.mss() as sct:
                f = sct.grab({"left": zona["izq"], "top": zona["arriba"], "width": zona["ancho"], "height": zona["alto"]})
            return Image.frombytes("RGB", f.size, f.rgb)
        img = await asyncio.to_thread(tomar)
        W, H = img.size
        # Qwen2.5-VL trabaja en múltiplos de 28 y hasta ~1 megapíxel: así sus coordenadas calzan con la imagen
        f = min(1.0, math.sqrt(1_000_000 / (W * H)))
        w, h = max(28, round(W * f / 28) * 28), max(28, round(H * f / 28) * 28)
        img = img.resize((w, h), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88)
        prompt = (f"En esta captura de pantalla, ¿dónde está \"{objetivo}\"? Puede ser un botón, un icono, un enlace, "
                  "una pestaña o un texto. Responde SOLO con JSON: {\"bbox_2d\": [x1, y1, x2, y2]} en píxeles de esta "
                  "imagen, o {\"bbox_2d\": null} si no lo ves.")
        cuerpo = {"model": MODELO, "stream": False, "format": "json", "keep_alive": os.getenv("OJOS_KEEP_ALIVE", "3m"),
                  "options": {"temperature": 0, "num_ctx": 4096},
                  "messages": [{"role": "user", "content": prompt,
                                "images": [base64.b64encode(buf.getvalue()).decode()]}]}
        async with httpx.AsyncClient(timeout=httpx.Timeout(240, connect=10)) as c:
            r = await c.post(f"{OLLAMA}/api/chat", json=cuerpo)
        if r.status_code >= 400:
            return None
        try:
            datos = json.loads(r.json()["message"]["content"])
            caja = datos.get("bbox_2d") if isinstance(datos, dict) else None
            if isinstance(caja, list) and caja and isinstance(caja[0], list):
                caja = caja[0]
            x1, y1, x2, y2 = [float(v) for v in caja]
        except Exception:
            return None
        if not (0 <= x1 < x2 <= w + 2 and 0 <= y1 < y2 <= h + 2):
            return None
        cx, cy = (x1 + x2) / 2 * W / w, (y1 + y2) / 2 * H / h
        print(f"[ojos] '{objetivo}' está en ({cx:.0f}, {cy:.0f}) de la zona")
        return zona["izq"] + cx, zona["arriba"] + cy
