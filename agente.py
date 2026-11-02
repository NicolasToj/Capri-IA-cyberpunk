"""
Agente: Capri "piensa" antes de usar el mouse y el teclado.

En vez de buscar el texto exacto que dijiste, lee TODO lo que hay en tu pantalla, se lo muestra a su
cerebro junto con lo que pediste, y el cerebro decide qué hacer (clic, escribir, una tecla, bajar,
abrir algo...). Después vuelve a mirar si ya se logró, y si no, da otro paso (máximo 4).
Así entiende "dale a LinkedIn" aunque la pestaña diga "Feed | LinkedIn", "pon Good Kid" aunque el título
sea larguísimo, o un nombre que el micro escuchó mal.

Nunca hace clic en sus propias ventanas, y antes de algo peligroso (borrar, pagar, enviar, publicar,
cerrar sesión...) se detiene y te pregunta.
"""
import difflib
import json
import os
import re
import time

import navegar

PASOS_MAX = 3
TIEMPO_MAX = 30          # segundos: si no lo logra en este rato, se rinde (antes podía tardar minutos)
TECLAS = {   # combinaciones permitidas (nombre -> códigos de Windows)
    "enter": (0x0D,), "escape": (0x1B,), "tab": (0x09,), "espacio": (0x20,), "f5": (0x74,), "f11": (0x7A,),
    "re_pag": (0x21,), "av_pag": (0x22,), "inicio": (0x24,), "fin": (0x23,),
    "ctrl+t": (0x11, 0x54), "ctrl+w": (0x11, 0x57), "ctrl+tab": (0x11, 0x09), "ctrl+shift+tab": (0x11, 0x10, 0x09),
    "ctrl+shift+t": (0x11, 0x10, 0x54), "ctrl+l": (0x11, 0x4C), "ctrl+f": (0x11, 0x46), "ctrl+a": (0x11, 0x41),
    "ctrl+c": (0x11, 0x43), "ctrl+v": (0x11, 0x56), "ctrl+z": (0x11, 0x5A), "alt+izquierda": (0x12, 0x25),
    "alt+derecha": (0x12, 0x27), "win+d": (0x5B, 0x44), "alt+tab": (0x12, 0x09),
}

INSTRUCCIONES = """Eres las MANOS de Capri en el PC de tu humano. Tu humano le pidió algo por voz (la transcripción puede tener
errores, sobre todo con nombres en inglés u otros idiomas). Ves la lista numerada de textos que hay AHORA en su
pantalla (incluye pestañas del navegador, menús, botones, títulos de videos). Decide UN paso a la vez.

Piensa con criterio antes de elegir:
- ¿Qué quiere lograr el usuario de verdad?
- ¿Qué elemento de la lista corresponde? Compara por significado y por cómo suena, no letra por letra:
  "dale a LinkedIn" -> la pestaña "Feed | LinkedIn"; "pon good kid" -> "Good Kid - Cicada | COVER...";
  "abre Ana Torres" -> la pestaña "AnaTorr"; "entra a actividad" -> "Actividad".
- Una pestaña del navegador se abre haciendo clic en su título.
- Ignora los textos que son el propio pedido del usuario o mensajes del chat de Capri (son eco, no botones).
- Si lo que pidió ya está hecho (lo ves en pantalla), responde "listo".
- En el Explorador de archivos o el escritorio, para abrir un archivo o carpeta usa "doble_clic".
- Si no está en pantalla pero es una página, programa, juego o archivo de su PC, usa "abrir" con su nombre. Si es un video o canción que no
  ves, usa "youtube". Si es una búsqueda, usa "google".
- No inventes elementos: el número debe existir en la lista.
- Si hay varias cosas que podrían ser (ej. dos botones "Play" en ventanas distintas) y no está claro cuál, usa
  "preguntar" en vez de adivinar.

Acciones posibles (responde SOLO un JSON):
{"pienso": "razonamiento corto", "accion": "clic", "n": 12}
{"pienso": "...", "accion": "doble_clic", "n": 12}
{"pienso": "...", "accion": "escribir", "texto": "lo que hay que escribir", "enter": true}
{"pienso": "...", "accion": "tecla", "tecla": "ctrl+t"}      (teclas: """ + ", ".join(TECLAS) + """)
{"pienso": "...", "accion": "scroll", "dir": "abajo"}         (o "arriba")
{"pienso": "...", "accion": "abrir", "que": "youtube"}        (página o programa por nombre o dirección)
{"pienso": "...", "accion": "youtube", "que": "good kid cicada"}
{"pienso": "...", "accion": "google", "que": "qué buscar"}
{"pienso": "...", "accion": "listo", "resumen": "qué quedó hecho"}
{"pienso": "...", "accion": "no_puedo", "motivo": "por qué"}
{"pienso": "...", "accion": "preguntar", "pregunta": "¿el Play de YouTube o el de League?"}
{"pienso": "...", "accion": "no_es_accion"}   (si en realidad el usuario solo está conversando y no pide hacer nada en el PC)"""


def _zona_de_trabajo(monitores: list[dict], monitor_mouse: dict | None) -> tuple[dict, float]:
    """Qué parte de la pantalla leer: la ventana que tienes al frente (con zoom) o el monitor del mouse."""
    zona = navegar.ventana_activa_zona()
    if zona:
        return zona, 1.5
    return (monitor_mouse or (monitores[0] if monitores else {"izq": 0, "arriba": 0, "ancho": 1920, "alto": 1080})), 1.0


def _elementos(zona: dict, zoom: float, excluir: list[tuple], pedido: str) -> list[tuple]:
    cajas = navegar.leer_pantalla(zona, zoom)
    pedido_n = navegar._norm(pedido)
    vistos, lista = set(), []
    # solo líneas (no palabras sueltas repetidas), sin sus propias ventanas ni el eco del pedido
    for t, x1, y1, x2, y2 in sorted(cajas, key=lambda c: (round(c[2] / 12), c[1])):
        t = t.strip()
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        if len(t) < 2 or any(a <= cx <= c and b <= cy <= d for a, b, c, d in excluir):
            continue
        clave = (t.lower(), round(cx / 40), round(cy / 25))
        if clave in vistos:
            continue
        if len(t) > 12 and difflib.SequenceMatcher(None, navegar._norm(t), pedido_n).ratio() > 0.8:
            continue                                        # es el eco de lo que dijo (en el chat)
        vistos.add(clave)
        lista.append((t, cx, cy, x2 - x1))
    # si una línea larga contiene palabras sueltas repetidas, dejar la línea (más contexto para el cerebro)
    return lista[:150]


def _donde(cx: float, cy: float, zona: dict) -> str:
    v = "arriba" if cy < zona["arriba"] + zona["alto"] * 0.2 else ("abajo" if cy > zona["arriba"] + zona["alto"] * 0.8 else "")
    h = "izq" if cx < zona["izq"] + zona["ancho"] * 0.25 else ("der" if cx > zona["izq"] + zona["ancho"] * 0.75 else "")
    return f"{v}-{h}".strip("-") or "centro"


def _preguntar_cerebro(pedido: str, elementos: list[tuple], zona: dict, historia: list[str]) -> dict:
    import httpx
    lista = "\n".join(f"{i}. [{_donde(cx, cy, zona)}] {t[:90]}" for i, (t, cx, cy, _w) in enumerate(elementos))
    hechos = ("\nPasos que ya diste:\n" + "\n".join(f"- {h}" for h in historia)) if historia else ""
    contenido = (f"{INSTRUCCIONES}\n\nTu humano pidió: \"{pedido}\"{hechos}\n\nTextos en su pantalla ahora:\n{lista or '(no se lee nada)'}")
    r = httpx.post(os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/") + "/api/chat", timeout=90,
                   json={"model": os.getenv("MODELO_CHAT", "qwen2.5:7b"), "stream": False, "format": "json",
                         "options": {"temperature": 0.1, "num_ctx": int(os.getenv("CONTEXTO_TOKENS", "6144"))},
                         "keep_alive": os.getenv("OLLAMA_KEEP_ALIVE", "20m"),
                         "messages": [{"role": "user", "content": contenido}]})
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])


def hacer(pedido: str, monitores: list[dict], excluir: list[tuple], monitor_mouse: dict | None,
          confirmado: bool = False, objetivo: str | None = None) -> dict:
    """Cumple el pedido paso a paso. Devuelve {"hecho": [...], "final": "listo|no_puedo|preguntar|max", "detalle": str}."""
    import manos
    historia, hecho = [], []
    inicio = time.time()
    for paso in range(PASOS_MAX):
        if time.time() - inicio > TIEMPO_MAX:
            return {"hecho": hecho, "final": "max" if hecho else "no_puedo", "detalle": "se me acabó el tiempo"}
        zona, zoom = _zona_de_trabajo(monitores, monitor_mouse)
        elementos = _elementos(zona, zoom, excluir, pedido)
        # Atajo rápido: si dijo exactamente un texto que está en pantalla una sola vez, no hace falta pensar
        if paso == 0 and objetivo and not confirmado:
            exactos = [e for e in elementos if navegar._puntaje(objetivo, e[0]) >= 0.97]
            if len(exactos) == 1 and not navegar.PELIGROSO.search(navegar._norm(exactos[0][0])):
                t, cx, cy, _w = exactos[0]
                if not navegar._ventana_es_de_capri(cx, cy):
                    navegar.clic(cx, cy)
                    return {"hecho": [f"clic en \"{t}\""], "final": "listo", "detalle": ""}
        try:
            d = _preguntar_cerebro(pedido, elementos, zona, historia)
        except Exception as e:
            return {"hecho": hecho, "final": "no_puedo", "detalle": f"mi cerebro no respondió ({e})"}
        acc = str(d.get("accion", "")).lower()
        print(f"[agente] paso {paso + 1}: {d}")
        if not acc:
            return {"hecho": hecho, "final": "no_puedo", "detalle": "no supe qué hacer"}
        if acc == "listo":
            return {"hecho": hecho, "final": "listo", "detalle": d.get("resumen", "")}
        if acc == "no_puedo":
            return {"hecho": hecho, "final": "no_puedo", "detalle": d.get("motivo", "")}
        if acc == "preguntar":
            return {"hecho": hecho, "final": "duda", "detalle": str(d.get("pregunta", "¿cuál de todos?"))}
        if acc == "no_es_accion" and not hecho:
            return {"hecho": [], "final": "no_es_accion", "detalle": ""}
        try:
            if acc in ("clic", "doble_clic"):
                n = int(d.get("n", -1))
                if not 0 <= n < len(elementos):
                    historia.append(f"elegiste el número {n}, que no existe en la lista")
                    continue
                t, cx, cy, ancho = elementos[n]
                if navegar.PELIGROSO.search(navegar._norm(t)) and not confirmado:
                    navegar._pendiente.update(pedido={"accion": "agente", "original": pedido}, hasta=time.time() + 40)
                    return {"hecho": hecho, "final": "preguntar",
                            "detalle": f"ibas a hacer clic en \"{t}\", que suena delicado"}
                if navegar._ventana_es_de_capri(cx, cy):
                    historia.append(f"\"{t}\" es una ventana tuya (no se toca)")
                    continue
                navegar.clic(cx, cy, 2 if acc == "doble_clic" else 1)
                hecho.append(f"{'doble ' if acc == 'doble_clic' else ''}clic en \"{t}\"")
            elif acc == "escribir":
                texto = str(d.get("texto", ""))[:300]
                navegar.escribir(texto)
                if d.get("enter"):
                    navegar.teclas(0x0D)
                hecho.append(f"escribiste \"{texto}\"" + (" + Enter" if d.get("enter") else ""))
            elif acc == "tecla":
                nombre = str(d.get("tecla", "")).lower().replace(" ", "")
                if nombre not in TECLAS:
                    historia.append(f"la tecla {nombre} no está permitida")
                    continue
                navegar.teclas(*TECLAS[nombre])
                hecho.append(f"apretaste {nombre}")
            elif acc == "scroll":
                navegar.rueda(str(d.get("dir", "abajo")).startswith("arr"), False)
                hecho.append("bajaste" if not str(d.get("dir", "")).startswith("arr") else "subiste")
            elif acc in ("abrir", "youtube", "google"):
                que = str(d.get("que", "")).strip()
                if not que:
                    historia.append("no dijiste qué abrir")
                    continue
                m = {"abrir": "abrir", "youtube": "youtube", "google": "buscar"}[acc]
                hecho.append(manos.hacer({"accion": m, "que": que.lower() if m == "abrir" else que}))
            else:
                historia.append(f"la acción \"{acc}\" no existe")
                continue
        except Exception as e:
            return {"hecho": hecho, "final": "no_puedo", "detalle": f"falló al usar el mouse/teclado ({e})"}
        historia.append(hecho[-1] + (f" (pensaste: {d.get('pienso')})" if d.get("pienso") else ""))
        time.sleep(2.0 if acc in ("abrir", "youtube", "google") else 1.2)   # que la pantalla cambie antes de mirar
    return {"hecho": hecho, "final": "max", "detalle": "di varios pasos; puede que falte algo"}


# ¿Suena a que quiere que hagas algo en la pantalla?
_VERBOS = (r"abre|abreme|abri|abres|abra|abrir|abrirme|abrime|abrela|abrelo|ejecuta|ejecutale|inicia|lanza|activa|"
           r"oprime|aplasta|entra|entrale|ingresa|metete|ve|vete|anda|llevame|dale|da|haz|hazle|pon|ponme|"
           r"ponle|reproduce|busca|buscame|selecciona|elige|escoge|toca|presiona|pulsa|aprieta|clickea|cliquea|"
           r"cierra|cierrame|escribe|escribeme|regresa|vuelve|sube|baja|cambia|pasa|quiero ver|muestrame")
RE_ACCION = re.compile(r"^(?:(?:oye|ey|hey|porfa|por favor|ya|ahora|bueno)\s+)*(?:capri\s+)?"
                       r"(?:(?:porfa|por favor|puedes|podrias|me puedes)\s+)*(?:" + _VERBOS + r")\b")


def parece_accion(texto: str) -> bool:
    t = navegar._norm(texto)
    return bool(t) and len(t.split()) <= 25 and bool(RE_ACCION.match(t))
