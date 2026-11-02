"""
Navegar: Capri usa el mouse y el teclado dentro de lo que tienes abierto (cualquier página o programa).

  "Capri, entra a Actividad" · "haz clic en Calificaciones" · "dale a Cursos" · "presiona Descargar"
  "baja" / "sube" (scroll) · "atrás" / "adelante" · "recarga" · "escribe hola profe" · "dale enter"
  "...y dime qué ves" -> después de hacerlo, mira la pantalla.

Cómo encuentra dónde hacer clic: lee el texto de la pantalla con OCR (lector de texto, local)
y busca lo que le dijiste. Nunca hace clic sobre su propio globo ni sobre el chat de Capri.
Si lo que vas a tocar suena peligroso (borrar, pagar, enviar, cerrar sesión...), primero te pregunta.
"""
import difflib
import re
import sys
import time
import unicodedata

PELIGROSO = re.compile(r"\b(eliminar|borrar|elimina|borra|pagar|pago|comprar|compra|enviar|envia|entregar|"
                       r"cerrar sesion|salir|desinstalar|formatear|aceptar y pagar|confirmar|publicar|descartar)\b")
_pendiente = {"pedido": None, "hasta": 0.0}
ultimo_monitor: dict = {}          # dónde fue el último clic (para mirar después)
_motor_ocr = {"motor": None, "nombre": ""}


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^\w\s/.-]", " ", t)
    t = re.sub(r"\b(?:c|k|g)a(?:p|pp|b)r(?:i|y|ie|ee|e)s?\b", "capri", t)
    return re.sub(r"\s+", " ", t).strip()


# ------------------------------------------------------------------
#  Entender el pedido
# ------------------------------------------------------------------

_PRE = r"^(?:(?:oye|ey|hey|porfa|por favor|ya)\s+)*(?:capri\s+)?(?:(?:porfa|por favor|puedes|podrias)\s+)*"
_MIRAR = r"(?:\s+y\s+(?:dime|cuentame|checa|chequea|mira|revisa|lee|ve)\b.*)?"
RE_CLIC = re.compile(_PRE + r"(?:(?:haz|dale|da|hazle|pulsa|presiona|toca|selecciona|aprieta|aplasta|clickea|cliquea|"
                     r"ejecuta|ejecutale|activa|oprime)\s+)?"
                     r"(?:(?:un\s+)?(?:clic|click|clik|clic)\s+)?(?:al\s+|en\s+|a\s+|sobre\s+)?"
                     r"(?:el\s+|la\s+|los\s+|las\s+)?(?:boton|opcion|pestana|link|enlace|menu|seccion|apartado)?\s*"
                     r"(?:de\s+|del\s+)?(.+?)" + _MIRAR + r"$")
RE_ENTRA = re.compile(_PRE + r"(?:entra|entrale|ingresa|metete|ve|vete|anda|abre|abreme|abri|abres|abra|abrir|abrime|"
                      r"abrirme|abrela|abrelo)\s+"
                      r"(?:al\s+|en\s+|a\s+|la\s+|el\s+)?(?:la\s+|el\s+)?(?:seccion|pestana|parte|apartado|opcion|menu)?\s*"
                      r"(?:de\s+|del\s+)?(.+?)" + _MIRAR + r"$")
RE_VERBO_CLIC = re.compile(_PRE + r"(?:haz|dale|da|hazle|pulsa|presiona|toca|selecciona|aprieta|aplasta|clickea|cliquea|"
                           r"clic|click|ejecuta|ejecutale|activa|oprime)\b")
RE_SCROLL = re.compile(_PRE + r"(?:(?:haz\s+)?scroll\s+(?:hacia\s+)?(abajo|arriba)|(baja|bajale|sube|subele)"
                       r"(?:\s+(?:la pagina|mas|un poco|un poquito|todo))*)" + _MIRAR + r"$")
RE_ATRAS = re.compile(_PRE + r"(?:regresa|vuelve|ve|anda)?\s*(?:atras|para atras|a la pagina anterior|pagina anterior)"
                      + _MIRAR + r"$")
RE_ADELANTE = re.compile(_PRE + r"(?:ve\s+)?(?:adelante|pagina siguiente)" + _MIRAR + r"$")
RE_RECARGA = re.compile(_PRE + r"(?:recarga(?:la)?|refresca(?:la)?|actualiza la pagina)" + _MIRAR + r"$")
RE_ESCRIBE = re.compile(_PRE + r"(?:escribe|escribeme|teclea|pon(?:le)? el texto)\s+(.+?)(\s+y\s+(?:dale\s+)?enter)?$")
RE_ENTER = re.compile(_PRE + r"(?:dale|presiona|pulsa|aprieta)\s+enter$")
RE_MIRAR = re.compile(r"\by\s+(?:dime|cuentame|checa|chequea|mira|revisa|lee|ve)\b")
RE_DOBLE = re.compile(_PRE + r"(?:haz\s+|dale\s+)?doble\s+(?:clic|click)\s+(?:en|a|al|sobre)\s+(?:el\s+|la\s+)?(.+?)" + _MIRAR + r"$")
RE_DERECHO = re.compile(_PRE + r"(?:haz\s+|dale\s+)?(?:clic|click)\s+derecho\s+(?:en|a|al|sobre)\s+(?:el\s+|la\s+)?(.+?)$")
RE_BUSCA_PAGINA = re.compile(_PRE + r"(?:busca|encuentra)\s+(.+?)\s+en\s+(?:la|esta)\s+pagina$")
ATAJOS = [   # (patrón, teclas, qué hizo)
    (r"(?:abre(?:me)?\s+)?(?:una\s+|otra\s+)?(?:nueva\s+pestana|pestana\s+nueva|otra\s+pestana)", (0x11, 0x54), "abriste una pestaña nueva"),
    (r"cierra\s+(?:esta\s+|la\s+)?pestana", (0x11, 0x57), "cerraste la pestaña"),
    (r"(?:siguiente|otra)\s+pestana|cambia\s+de\s+pestana", (0x11, 0x09), "pasaste a la siguiente pestaña"),
    (r"pestana\s+anterior", (0x11, 0x10, 0x09), "volviste a la pestaña anterior"),
    (r"(?:reabre|recupera)\s+(?:la\s+)?pestana", (0x11, 0x10, 0x54), "reabriste la última pestaña cerrada"),
    (r"copia(?:lo|la)?(?:\s+eso)?", (0x11, 0x43), "copiaste lo seleccionado"),
    (r"pega(?:lo|la)?(?:\s+eso)?", (0x11, 0x56), "pegaste"),
    (r"selecciona\s+todo", (0x11, 0x41), "seleccionaste todo"),
    (r"deshaz(?:lo)?|deshacer", (0x11, 0x5A), "deshiciste lo último"),
    (r"(?:ponlo\s+en\s+)?pantalla\s+completa", (0x7A,), "pusiste pantalla completa (F11)"),
    (r"acerca(?:la)?|zoom\s+(?:in|mas)|agranda\s+(?:la\s+)?(?:pagina|letra)", (0x11, 0xBB), "acercaste la página"),
    (r"aleja(?:la)?|zoom\s+(?:out|menos)|achica\s+(?:la\s+)?(?:pagina|letra)", (0x11, 0xBD), "alejaste la página"),
    (r"(?:pausa|pausala|pausalo|play|dale play|reanuda|continua)(?:\s+(?:la\s+)?(?:musica|cancion|video))?", (0xB3,), "pusiste pausa/play"),
    (r"(?:siguiente|pasa(?:la)?|salta(?:la)?)\s+(?:cancion|tema|video)|siguiente cancion", (0xB0,), "pasaste a la siguiente canción"),
    (r"(?:cancion|tema|video)\s+anterior", (0xB1,), "volviste a la canción anterior"),
    (r"sube\s+(?:el\s+)?volumen\s+(?:de\s+la\s+|del\s+)(?:compu|pc|computadora|musica|sistema)", (0xAF, 0xAF, 0xAF), "subiste el volumen del PC"),
    (r"baja\s+(?:el\s+)?volumen\s+(?:de\s+la\s+|del\s+)(?:compu|pc|computadora|musica|sistema)", (0xAE, 0xAE, 0xAE), "bajaste el volumen del PC"),
    (r"(?:silencia|mutea)\s+(?:la\s+|el\s+)?(?:compu|pc|computadora|musica|sistema)", (0xAD,), "silenciaste el PC"),
    (r"minimiza(?:la|lo)?(?:\s+(?:la|esta)\s+ventana)?", (0x5B, 0x28), "minimizaste la ventana"),
    (r"escritorio|muestra\s+el\s+escritorio", (0x5B, 0x44), "mostraste el escritorio"),
]
_ATAJOS = [(re.compile(_PRE + p + r"$"), t, q) for p, t, q in ATAJOS]
# teclas que no se apretan juntas sino de a una (multimedia y volumen)
_DE_A_UNA = {0xAF, 0xAE}
RE_PON = re.compile(_PRE + r"(?:pon(?:me|le)?|reproduce(?:me)?|dale play a|play a|mira(?:mos)?|veamos|abre|abreme|abri|"
                    r"abres|entra a|entra al|selecciona|elige|escoge)\s+(?:el\s+|la\s+|un\s+|una\s+)?"
                    r"(?:video|cancion|tema|short|reel|clip|capitulo|episodio|playlist)\s+(?:de\s+|del\s+|que dice\s+)?(.+?)"
                    + _MIRAR + r"$")
RE_PON_SIMPLE = re.compile(_PRE + r"(?:pon(?:me|le)?|reproduce(?:me)?|dale play a)\s+(?!en\s)(.+?)" + _MIRAR + r"$")
SI = re.compile(r"^(?:capri\s+)?(?:si|dale|hazlo|confirmo|ok|okay|de una|claro)\b")


def entender(texto: str, sitios_conocidos=()) -> dict | None:
    """¿Le pidió hacer algo dentro de la pantalla? Devuelve el pedido o None."""
    t = _norm(texto)
    if not t or len(t.split()) > 14:
        return None
    if _pendiente["pedido"] and time.time() < _pendiente["hasta"] and SI.match(t):
        pedido = dict(_pendiente["pedido"], confirmado=True)
        _pendiente["pedido"] = None
        return pedido
    mirar = bool(RE_MIRAR.search(t))
    for patron, tecla, que in _ATAJOS:
        if patron.match(t):
            return {"accion": "atajo", "teclas": tecla, "que": que, "mirar": False}
    m = RE_DOBLE.match(t)
    if m:
        return {"accion": "clic", "objetivo": m.group(1).strip(), "mirar": mirar, "estricto": True, "veces": 2}
    m = RE_DERECHO.match(t)
    if m:
        return {"accion": "clic", "objetivo": m.group(1).strip(), "mirar": False, "estricto": True, "boton": "derecho"}
    m = RE_BUSCA_PAGINA.match(t)
    if m:
        original = re.split(r"(?i)\b(?:busca|encuentra)\b", texto, 1)
        que = re.sub(r"(?i)\s+en\s+(?:la|esta)\s+p[aá]gina\W*$", "", original[1]).strip() if len(original) > 1 else m.group(1)
        return {"accion": "buscar_pagina", "texto": que, "mirar": False}
    m = RE_SCROLL.match(t)
    if m:
        arriba = (m.group(1) == "arriba") or (m.group(2) or "").startswith("sub")
        return {"accion": "scroll", "arriba": arriba, "mucho": " todo" in f" {t}", "mirar": mirar}
    if RE_ATRAS.match(t):
        return {"accion": "atras", "mirar": mirar}
    if RE_ADELANTE.match(t):
        return {"accion": "adelante", "mirar": mirar}
    if RE_RECARGA.match(t):
        return {"accion": "recargar", "mirar": mirar}
    if RE_ENTER.match(t):
        return {"accion": "enter", "mirar": False}
    m = RE_ESCRIBE.match(t)
    if m:
        # el texto a escribir sale del mensaje original (con mayúsculas y tildes)
        original = re.split(r"(?i)\b(?:escribe|escríbeme|escribeme|teclea|ponle el texto|pon el texto)\b", texto, 1)
        a_escribir = original[1].strip(" :,") if len(original) > 1 else m.group(1)
        enter = bool(m.group(2))
        if enter:
            a_escribir = re.sub(r"(?i)\s+y\s+(dale\s+)?enter\W*$", "", a_escribir)
        return {"accion": "escribir", "texto": a_escribir, "enter": enter, "mirar": False}
    m = RE_PON.match(t) or RE_PON_SIMPLE.match(t)
    if m and m.group(1).strip() and " en youtube" not in f" {t}" and not re.search(r"\bvolumen\b", t):
        return {"accion": "clic", "objetivo": m.group(1).strip(), "mirar": mirar, "estricto": False,
                "reproducir": True, "original": texto}
    if RE_VERBO_CLIC.match(t):
        m = RE_CLIC.match(t)
        if m and m.group(1).strip():
            return {"accion": "clic", "objetivo": m.group(1).strip(), "mirar": mirar, "estricto": True,
                    "original": texto}
    m = RE_ENTRA.match(t)
    if m:
        objetivo = m.group(1).strip()
        if objetivo and len(objetivo.split()) <= 6:
            # "entra a Actividad": primero se busca en la pantalla; si no está, manos.py lo abre como página
            return {"accion": "clic", "objetivo": objetivo, "mirar": mirar, "estricto": False, "original": texto}
    return None


# ------------------------------------------------------------------
#  Leer la pantalla (OCR)
# ------------------------------------------------------------------

def _ocr_windows(img):
    """OCR de Windows (rápido, entiende tildes). Necesita el paquete winocr."""
    import winocr
    res = None
    for idioma in (_motor_ocr.get("idioma"), "es-MX", "es-ES", "es", "en-US"):
        if not idioma:
            continue
        try:
            res = winocr.recognize_pil_sync(img, idioma)
            _motor_ocr["idioma"] = idioma
            break
        except AssertionError:          # ese idioma de OCR no está instalado en Windows
            continue
    if res is None:
        raise RuntimeError("Windows no tiene OCR en español ni en inglés")
    cajas = []
    for linea in res.get("lines", []):
        palabras = linea.get("words", [])
        if not palabras:
            continue
        xs = [w["bounding_rect"]["x"] for w in palabras]
        ys = [w["bounding_rect"]["y"] for w in palabras]
        x2 = [w["bounding_rect"]["x"] + w["bounding_rect"]["width"] for w in palabras]
        y2 = [w["bounding_rect"]["y"] + w["bounding_rect"]["height"] for w in palabras]
        cajas.append((linea.get("text", ""), min(xs), min(ys), max(x2), max(y2)))
        for w in palabras:
            r = w["bounding_rect"]
            cajas.append((w.get("text", ""), r["x"], r["y"], r["x"] + r["width"], r["y"] + r["height"]))
    return cajas


def _ocr_rapido(img):
    """RapidOCR (funciona en cualquier PC, un poco más lento)."""
    import numpy as np
    if _motor_ocr["motor"] is None:
        from rapidocr_onnxruntime import RapidOCR
        _motor_ocr["motor"] = RapidOCR()
    res, _ = _motor_ocr["motor"](np.asarray(img))
    cajas = []
    for caja, texto, _conf in res or []:
        xs = [p[0] for p in caja]
        ys = [p[1] for p in caja]
        cajas.append((texto, min(xs), min(ys), max(xs), max(ys)))
    return cajas


def leer_pantalla(monitor: dict, zoom: float = 1.0) -> list[tuple[str, float, float, float, float]]:
    """Texto visible de una zona (monitor o ventana) con su posición real: (texto, x1, y1, x2, y2).
    zoom > 1 agranda la imagen antes de leer: así encuentra botones y letras chiquitas."""
    import mss
    from PIL import Image
    with mss.mss() as sct:
        f = sct.grab({"left": monitor["izq"], "top": monitor["arriba"], "width": monitor["ancho"],
                      "height": monitor["alto"]})
    img = Image.frombytes("RGB", f.size, f.rgb)
    escala = 1.0
    if zoom > 1 and _motor_ocr["nombre"] != "rapido":
        z = min(zoom, 3800 / max(img.width, img.height))
        if z > 1.05:
            img = img.resize((round(img.width * z), round(img.height * z)), Image.LANCZOS)
            escala = 1 / z
    elif img.width > 1920:
        escala = img.width / 1920
        img = img.resize((1920, round(img.height / escala)))
    cajas = None
    if sys.platform == "win32" and _motor_ocr["nombre"] != "rapido":
        try:
            cajas = _ocr_windows(img)
            _motor_ocr["nombre"] = "windows"
        except Exception as e:
            print(f"[navegar] OCR de Windows no disponible ({e}); uso RapidOCR")
            _motor_ocr["nombre"] = "rapido"
    if cajas is None:
        cajas = _ocr_rapido(img)
    return [(t, monitor["izq"] + x1 * escala, monitor["arriba"] + y1 * escala,
             monitor["izq"] + x2 * escala, monitor["arriba"] + y2 * escala) for t, x1, y1, x2, y2 in cajas]


def _puntaje(objetivo: str, texto: str) -> float:
    o, t = _norm(objetivo), _norm(texto)
    if not o or not t:
        return 0.0
    if t == o:
        return 1.0
    if t.startswith(o) and len(t) <= len(o) + 4:
        return 0.93
    sim = difflib.SequenceMatcher(None, o, t).ratio()
    if sim >= 0.82:
        return 0.75 + 0.15 * sim
    if o.startswith(t) and len(t) >= 0.5 * len(o):
        return 0.7                                    # botón partido en dos líneas ("Página de la / institución")
    palabras = t.split()
    contenido = 0.0
    if o in palabras or (len(o.split()) > 1 and f" {o} " in f" {t} "):
        contenido = 0.7 + 0.15 * min(1.0, len(o) / max(1, len(t)) * 2)   # aparece dentro de un texto más largo
    # cada palabra que dijiste, parecida a alguna del texto ("gud kid" ~ "Good Kid - Cicada | COVER...")
    utiles = [w for w in o.split() if len(w) >= 2 and w not in _RELLENO_PALABRAS]
    if utiles and palabras:
        fon = [_fonetica(x) for x in palabras]
        aciertos = sum(1 for w in utiles
                       if max(difflib.SequenceMatcher(None, _fonetica(w), x).ratio() for x in fon) >= 0.75)
        cobertura = aciertos / len(utiles)
        if cobertura >= 0.75 and (aciertos >= 2 or len(utiles) == 1):
            return max(contenido, 0.56 + 0.2 * cobertura + 0.1 * min(1.0, len(o) / max(1, len(t))))
    return contenido


def _fonetica(w: str) -> str:
    """Cómo suena (aprox.): así 'good' y 'gud', 'cool' y 'kul', 'phone' y 'fon' se parecen."""
    for a, b in (("ph", "f"), ("th", "t"), ("sh", "ch"), ("oo", "u"), ("ee", "i"), ("ea", "i"), ("ou", "au"),
                 ("w", "u"), ("y", "i"), ("q", "k"), ("ck", "k"), ("c", "k"), ("z", "s"), ("v", "b"), ("h", "")):
        w = w.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", w)


_RELLENO_PALABRAS = {"el", "la", "los", "las", "de", "del", "un", "una", "y", "en", "que", "video", "cancion"}


def buscar_en_pantalla(objetivo: str, monitores: list[dict], excluir: list[tuple],
                       zoom_primero: dict | None = None) -> tuple | None:
    """Busca el texto: primero en la ventana activa con zoom (botones chicos), luego en los monitores."""
    zonas = ([(zoom_primero, 2.0)] if zoom_primero else []) + [(m, 1.0) for m in monitores]
    global_mejor = None
    leidos.clear()
    for m, zoom in zonas:
        cajas = leer_pantalla(m, zoom)
        leidos.extend(c for c in cajas
                      if not any(a <= (c[1] + c[3]) / 2 <= cc and b <= (c[2] + c[4]) / 2 <= d for a, b, cc, d in excluir))
        mejores = []
        for texto, x1, y1, x2, y2 in cajas:
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            if any(a <= cx <= c and b <= cy <= d for a, b, c, d in excluir):
                continue                      # su propio globo / ojo: nunca
            p = _puntaje(objetivo, texto)
            if p > 0:
                if p < 0.9:                          # está dentro de un texto más largo: apuntar a esa parte
                    t, o = _norm(texto), _norm(objetivo)
                    i = t.find(o)
                    if i >= 0 and len(t) > 0:
                        cx = x1 + (x2 - x1) * (i + len(o) / 2) / len(t)
                mejores.append((p, -(x2 - x1), cx, cy, texto))
        if mejores:
            p, _, cx, cy, texto = max(mejores)
            if p >= 0.9:
                return cx, cy, texto, p                    # clarísimo: no hace falta leer las otras pantallas
            if p >= 0.55 and (global_mejor is None or p > global_mejor[3]):
                global_mejor = (cx, cy, texto, p)
    return global_mejor


leidos: list = []      # lo último que leyó en pantalla (para que el cerebro elija si no hay coincidencia clara)


def elegir_con_cerebro(pedido_original: str, cajas: list) -> tuple | None:
    """Si no encontró el texto tal cual, le muestra al cerebro lo que hay en pantalla y le pregunta
    qué quiso decir el usuario (sirve cuando el micro entendió mal o dijo solo una parte del título)."""
    import os
    import json as _json
    import httpx
    vistos, lista = set(), []
    for c in cajas:
        t = c[0].strip()
        if len(t) >= 3 and t.lower() not in vistos:
            vistos.add(t.lower())
            lista.append(c)
    lista = lista[:70]
    if not lista:
        return None
    numerados = "\n".join(f"{i}. {c[0]}" for i, c in enumerate(lista))
    prompt = (f"Tu humano le pidió a su asistente por voz (la transcripción puede tener errores, sobre todo con nombres "
              f"en inglés u otros idiomas): \"{pedido_original}\"\n\nTextos que se ven ahora en su pantalla:\n"
              f"{numerados}\n\n¿En cuál quiere que haga clic? Elige el que mejor corresponda aunque no sea "
              f"idéntico (pudo decir solo una parte, o sonar parecido). Si ninguno tiene sentido, -1.\n"
              f'Responde SOLO JSON: {{"n": numero}}')
    try:
        r = httpx.post(os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/") + "/api/chat", timeout=60,
                       json={"model": os.getenv("MODELO_CHAT", "qwen2.5:7b"), "stream": False, "format": "json",
                             "options": {"temperature": 0, "num_ctx": int(os.getenv("CONTEXTO_TOKENS", "6144"))},
                             "keep_alive": os.getenv("OLLAMA_KEEP_ALIVE", "20m"),
                             "messages": [{"role": "user", "content": prompt}]})
        n = int(_json.loads(r.json()["message"]["content"]).get("n", -1))
    except Exception as e:
        print(f"[navegar] el cerebro no pudo elegir: {e}")
        return None
    if 0 <= n < len(lista):
        t, x1, y1, x2, y2 = lista[n]
        return (x1 + x2) / 2, (y1 + y2) / 2, t, 0.6
    return None


# ------------------------------------------------------------------
#  Mouse y teclado (Windows)
# ------------------------------------------------------------------

def _ventana_es_de_capri(x: int, y: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        h = u.GetAncestor(u.WindowFromPoint(wintypes.POINT(int(x), int(y))), 2)
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        clase = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(h, clase, 256)
        # Solo sus ventanas propias (el ojo y el globo son ventanas Tk). El navegador NO, aunque la pestaña
        # activa sea el chat de Capri (antes eso bloqueaba todos los clics en pestañas y páginas).
        return clase.value.startswith("Tk")
    except Exception:
        return False


def es_lista_de_archivos(x: float, y: float) -> bool:
    """¿En ese punto hay archivos/carpetas del Explorador o del escritorio? (ahí abrir = doble clic)"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        h = u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        hijo, raiz = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
        u.GetClassNameW(h, hijo, 256)
        u.GetClassNameW(u.GetAncestor(h, 2), raiz, 256)
        return hijo.value in ("DirectUIHWND", "SysListView32") and \
            raiz.value in ("CabinetWClass", "Progman", "WorkerW", "#32770")
    except Exception:
        return False


def clic(x: float, y: float, veces: int = 1, boton: str = "izquierdo"):
    import ctypes
    if veces == 1 and boton == "izquierdo" and es_lista_de_archivos(x, y):
        veces = 2              # un archivo o carpeta se abre con doble clic (con uno solo solo se marca)
    u = ctypes.windll.user32
    # Como una persona: llega al botón, se mueve un pelito encima (así el botón "se entera" del hover: los de
    # Riot/Chromium ignoraban el clic si el mouse aparecía de golpe) y recién aprieta, sin soltar al instante.
    u.SetCursorPos(int(x) - 6, int(y) - 3)
    time.sleep(0.04)
    u.SetCursorPos(int(x), int(y))
    u.mouse_event(0x0001, 1, 0, 0, 0)
    u.mouse_event(0x0001, -1, 0, 0, 0)
    time.sleep(0.15)
    abajo, arriba = (0x0008, 0x0010) if boton == "derecho" else (0x0002, 0x0004)
    for _ in range(veces):
        u.mouse_event(abajo, 0, 0, 0, 0)
        time.sleep(0.05)
        u.mouse_event(arriba, 0, 0, 0, 0)
        time.sleep(0.07)


def rueda(arriba: bool, mucho: bool):
    import ctypes
    pasos = 10 if mucho else 4
    for _ in range(pasos):
        ctypes.windll.user32.mouse_event(0x0800, 0, 0, 120 if arriba else -120, 0)
        time.sleep(0.02)


def teclas(*codigos: int):
    """Aprieta una combinación (ej. Alt+Izquierda)."""
    import ctypes
    u = ctypes.windll.user32
    for c in codigos:
        u.keybd_event(c, 0, 0, 0)
    for c in reversed(codigos):
        u.keybd_event(c, 0, 2, 0)


def escribir(texto: str):
    """Escribe texto en lo que tenga el foco (funciona con tildes y ñ)."""
    import ctypes
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("relleno", ctypes.c_byte * 32)]
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    KEYEVENTF_UNICODE, KEYEVENTF_KEYUP = 0x0004, 0x0002
    for ch in texto:
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = INPUT(type=1)
            inp.ki = KEYBDINPUT(0, ord(ch), flags, 0, 0)
            ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        time.sleep(0.012)


def _monitor_de_ventana_activa(monitores: list[dict]) -> dict | None:
    """El monitor de la ventana que tienes al frente (si no es de Capri)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        r = wintypes.RECT()
        u.GetWindowRect(h, ctypes.byref(r))
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        clase = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(h, clase, 256)
        if buf.value.lower().startswith("capri") or clase.value.startswith("Tk"):
            return None
        cx, cy = (r.left + r.right) / 2, (r.top + r.bottom) / 2
        for m in monitores:
            if m["izq"] <= cx < m["izq"] + m["ancho"] and m["arriba"] <= cy < m["arriba"] + m["alto"]:
                return m
    except Exception:
        pass
    return None


# ------------------------------------------------------------------
#  Hacer
# ------------------------------------------------------------------

def ventana_activa_zona() -> dict | None:
    """El rectángulo de la ventana que tienes al frente (si no es de Capri), para leerla con zoom."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        r = wintypes.RECT()
        u.GetWindowRect(h, ctypes.byref(r))
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        clase = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(h, clase, 256)
        if buf.value.lower().startswith("capri") or clase.value.startswith("Tk") or clase.value in ("Progman", "WorkerW"):
            return None
        ancho, alto = r.right - r.left, r.bottom - r.top
        if ancho < 200 or alto < 150:
            return None
        return {"izq": r.left, "arriba": r.top, "ancho": ancho, "alto": alto}
    except Exception:
        return None


class NoEncontrado(Exception):
    pass


def hacer(pedido: dict, monitores: list[dict], excluir: list[tuple], monitor_mouse: dict | None) -> str:
    """Hace el pedido y devuelve qué hizo. Lanza NoEncontrado si no ve el texto en pantalla."""
    if sys.platform != "win32":
        raise RuntimeError("Solo funciona en Windows")
    acc = pedido["accion"]
    if acc == "atajo":
        if set(pedido["teclas"]) <= _DE_A_UNA:
            for t in pedido["teclas"]:
                teclas(t)
        else:
            teclas(*pedido["teclas"])
        return pedido["que"]
    if acc == "buscar_pagina":
        teclas(0x11, 0x46)          # Ctrl + F
        time.sleep(0.25)
        escribir(pedido["texto"])
        teclas(0x0D)
        return f"buscaste \"{pedido['texto']}\" dentro de la página"
    if acc == "scroll":
        rueda(pedido["arriba"], pedido.get("mucho", False))
        return "subiste la página" if pedido["arriba"] else "bajaste la página"
    if acc == "atras":
        teclas(0x12, 0x25)          # Alt + ←
        return "volviste a la página anterior"
    if acc == "adelante":
        teclas(0x12, 0x27)          # Alt + →
        return "fuiste a la página siguiente"
    if acc == "recargar":
        teclas(0x74)                # F5
        return "recargaste la página"
    if acc == "enter":
        teclas(0x0D)
        return "apretaste Enter"
    if acc == "escribir":
        escribir(pedido["texto"])
        if pedido.get("enter"):
            teclas(0x0D)
        return f"escribiste \"{pedido['texto']}\"" + (" y le diste Enter" if pedido.get("enter") else "")

    # clic: buscar el texto en pantalla, empezando por donde está lo que estás usando
    orden = []
    for m in (_monitor_de_ventana_activa(monitores), monitor_mouse, *monitores):
        if m and m not in orden:
            orden.append(m)
    hallado = buscar_en_pantalla(pedido["objetivo"], orden, excluir, zoom_primero=ventana_activa_zona())
    if (not hallado or hallado[3] < 0.7) and leidos:
        elegido = elegir_con_cerebro(pedido.get("original") or pedido["objetivo"], leidos)
        if elegido:
            hallado = elegido
    if not hallado:
        raise NoEncontrado(pedido["objetivo"])
    x, y, texto, _ = hallado
    for m in orden:
        if m["izq"] <= x < m["izq"] + m["ancho"] and m["arriba"] <= y < m["arriba"] + m["alto"]:
            ultimo_monitor.clear()
            ultimo_monitor.update(m)
    return clic_seguro(x, y, texto, pedido)


def clic_seguro(x: float, y: float, texto: str, pedido: dict) -> str:
    """Hace el clic (o pregunta antes si suena peligroso). También lo usan los ojos cuando el OCR no alcanza."""
    if _ventana_es_de_capri(x, y):
        raise NoEncontrado(pedido["objetivo"])
    if PELIGROSO.search(_norm(texto)) and not pedido.get("confirmado"):
        _pendiente.update(pedido=dict(pedido), hasta=time.time() + 40)
        return f"PREGUNTAR: encontraste \"{texto}\" pero suena delicado; pregúntale si de verdad quiere que le des clic (que diga \"sí\")"
    clic(x, y, pedido.get("veces", 1), pedido.get("boton", "izquierdo"))
    como = {2: "doble clic", 1: "clic"}[min(2, pedido.get("veces", 1))]
    if pedido.get("boton") == "derecho":
        como = "clic derecho"
    return f"hiciste {como} en \"{texto}\""
