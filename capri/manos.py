"""
Manos de Capri: abre páginas, busca cosas y abre programas en el PC del usuario.

  "Capri, abre YouTube" · "entra a la página de Wikipedia" · "abre Discord" · "abre canva.com"
  "busca recetas de pollo" · "busca lofi en YouTube" · "ponme Bad Bunny en YouTube"
  "...y dime qué ves" / "...y checa" -> después de abrirla, la mira con sus ojos.

Solo abre cosas (navegador y programas instalados); no borra, no compra, no envía nada.
"""
import difflib
import os
import re
import sys
import unicodedata
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus

SITIOS = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com", "gmail": "https://mail.google.com",
    "correo": "https://mail.google.com", "drive": "https://drive.google.com", "google drive": "https://drive.google.com",
    "docs": "https://docs.google.com", "calendario": "https://calendar.google.com", "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com", "traductor": "https://translate.google.com",
    "twitch": "https://www.twitch.tv",
    "discord": "https://discord.com/app", "spotify": "https://open.spotify.com", "netflix": "https://www.netflix.com",
    "x": "https://x.com", "twitter": "https://x.com", "instagram": "https://www.instagram.com",
    "tiktok": "https://www.tiktok.com", "facebook": "https://www.facebook.com", "whatsapp": "https://web.whatsapp.com",
    "reddit": "https://www.reddit.com", "github": "https://github.com", "canva": "https://www.canva.com",
    "outlook": "https://outlook.live.com", "wikipedia": "https://es.wikipedia.org", "amazon": "https://www.amazon.com",
    "mercado libre": "https://www.mercadolibre.com.pe", "pinterest": "https://www.pinterest.com",
    "itch": "https://itch.io",
    "steam": "https://store.steampowered.com", "crunchyroll": "https://www.crunchyroll.com",
    "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
}
APPS_DIRECTAS = {
    "bloc de notas": "notepad.exe", "notas": "notepad.exe", "calculadora": "calc.exe", "paint": "mspaint.exe",
    "explorador": "explorer.exe", "explorador de archivos": "explorer.exe", "mis archivos": "explorer.exe",
    "configuracion": "ms-settings:", "ajustes": "ms-settings:", "administrador de tareas": "taskmgr.exe",
    "terminal": "wt.exe", "cmd": "cmd.exe",
}
# Apps que prefieren abrirse como programa (si está instalado) antes que como página
PREFIERE_APP = {"discord", "spotify", "steam", "whatsapp", "obs", "league of legends", "riot client", "epic games"}

# Whisper a veces escribe "abres", "abra", "abri"... por eso los verbos son flexibles
_ABRIR = (r"(?:abr[eiao]s?(?:me|la|lo|le)?|abrir(?:me|la|lo|le)?|abrime|abrime|lanza(?:me)?|corre(?:me)?|arranca(?:me)?|entra(?:s|me)?|ingresa(?:s)?|metete|ve|vas a|anda|vete|"
          r"llevame|lanzame|inicia(?:s)?|ejecuta(?:s)?|prende(?:s)?|pon(?:es|me)?|carga(?:me)?)")
_RELLENO = (r"(?:a\s+|en\s+|al\s+)?(?:la\s+|el\s+|mi\s+|mis\s+|una\s+|un\s+)?(?:pagina|web|sitio|app|aplicacion|programa|"
            r"juego|archivo|documento|carpeta|foto|imagen|pdf)?\s*(?:de\s+|del\s+|que se llama\s+|llamad[oa]\s+)?(?:la\s+|el\s+)?")
_MIRAR_DESPUES = r"(?:\s*,?\s*y\s+(?:dime|cuentame|checa|chequea|mira|revisa|lee|ve)\b.*)?"
_PREFIJO = r"^(?:(?:oye|ey|hey|porfa|por favor)\s+)*(?:capri\s+)?(?:(?:porfa|por favor|puedes|podrias)\s+)*"

RE_YOUTUBE = re.compile(_PREFIJO + r"(?:pon(?:me)?|reproduce|busca(?:me)?)\s+(.+?)\s+en\s+youtube" + _MIRAR_DESPUES + r"$")
RE_BUSCAR = re.compile(_PREFIJO + r"(?:busca(?:me)?|googlea|investiga)\s+(.+?)(?:\s+en\s+(google|internet|la web))?"
                       + _MIRAR_DESPUES + r"$")
RE_ABRIR = re.compile(_PREFIJO + _ABRIR + r"\s+" + _RELLENO + r"(.+?)" + _MIRAR_DESPUES + r"$")
RE_QUIERE_MIRAR = re.compile(r"\by\s+(?:dime|cuentame|checa|chequea|mira|revisa|lee|ve)\b")


def _normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFD", texto.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[¡!¿?\"“”]", " ", t)
    t = re.sub(r"[,;:]+", " ", t)
    t = re.sub(r"\b(?:c|k|g)a(?:p|pp|b)r(?:i|y|ie|ee|e)s?\b", "capri", t)
    return re.sub(r"\s+", " ", t).strip(" .,")


def entender(texto: str) -> dict | None:
    """¿Le pidió abrir o buscar algo? Devuelve {"accion", "que", "mirar"} o None."""
    t = _normalizar(texto)
    if not t or len(t.split()) > 14:
        return None
    mirar = bool(RE_QUIERE_MIRAR.search(t))
    m = RE_YOUTUBE.match(t)
    if m:
        return {"accion": "youtube", "que": m.group(1).strip(" ,"), "mirar": mirar}
    m = RE_BUSCAR.match(t)
    if m:
        return {"accion": "buscar", "que": m.group(1).strip(" ,"), "mirar": mirar}
    m = RE_ABRIR.match(t)
    if m:
        que = m.group(1).strip(" ,")
        que = re.sub(r"^(?:a|en|al)\s+", "", que)
        # "pon música", "prende la luz"... solo si suena a algo que se abre
        if not que or len(que.split()) > 6 or que in ("musica", "la luz", "algo", "eso", "esto"):
            return None
        return {"accion": "abrir", "que": que, "mirar": mirar,
                "web": bool(re.search(r"\b(?:pagina|web|sitio|link|enlace)\b", t)),
                "archivo": bool(re.search(r"\b(?:archivo|documento|carpeta|foto|imagen|video|pdf|tarea|trabajo)\b", t))}
    return None


# ------------------------------------------------------------------
#  Programas, juegos y archivos de la PC (se indexan una vez y se refrescan cada 10 min)
# ------------------------------------------------------------------

import json
import threading
import time

ALIAS = {"lol": "league of legends", "el lol": "league of legends", "league": "league of legends",
         "liga de leyendas": "league of legends", "valo": "valorant", "cs": "counter strike 2",
         "minecraft": "minecraft launcher", "epic": "epic games launcher", "obs": "obs studio",
         "word": "word", "excel": "excel", "power point": "powerpoint", "vs code": "visual studio code",
         "visual": "visual studio code", "chrome": "google chrome", "el riot": "riot client", "riot": "riot client"}
CARPETAS_DE_ARCHIVOS = ("Desktop", "Escritorio", "Documents", "Documentos", "Downloads", "Descargas", "Pictures",
                        "Imágenes", "Videos", "Vídeos", "Music", "Música", "OneDrive")
SALTAR = {"node_modules", ".git", "appdata", "$recycle.bin", "venv", ".venv", "__pycache__", "cache", "temp", "tmp"}
_indice = {"apps": {}, "archivos": {}, "t": 0.0}
_indice_lock = threading.Lock()


def _compacto(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", t)


def _sonido(t: str) -> str:
    """Cómo suena: así 'lig of leyends' ~ 'league of legends', 'paul world' ~ 'palworld'."""
    t = _compacto(t)
    for a, b in (("ph", "f"), ("th", "t"), ("sh", "ch"), ("oo", "u"), ("ee", "i"), ("ea", "i"), ("ue", "e"),
                 ("ou", "u"), ("au", "a"), ("w", "u"), ("y", "i"), ("q", "k"), ("ck", "k"), ("c", "k"), ("z", "s"),
                 ("v", "b"), ("h", "")):
        t = t.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", t)


def _steam() -> dict:
    """Juegos de Steam instalados -> steam://rungameid/ID (aunque no tengan acceso directo)."""
    juegos = {}
    raices = [Path(os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam",
              Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "Steam"]
    bibliotecas = set()
    for r in raices:
        vdf = r / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            bibliotecas.add(r / "steamapps")
            for ruta in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
                bibliotecas.add(Path(ruta.replace("\\\\", "\\")) / "steamapps")
    for b in bibliotecas:
        for acf in b.glob("appmanifest_*.acf"):
            try:
                txt = acf.read_text(encoding="utf-8", errors="ignore")
                nombre = re.search(r'"name"\s+"([^"]+)"', txt).group(1)
                appid = re.search(r'"appid"\s+"(\d+)"', txt).group(1)
                if "redistributable" not in nombre.lower() and "steamworks" not in nombre.lower():
                    juegos[_normalizar(nombre)] = f"steam://rungameid/{appid}"
            except Exception:
                continue
    return juegos


def _epic() -> dict:
    juegos = {}
    carpeta = Path(os.getenv("ProgramData", r"C:\ProgramData")) / "Epic/EpicGamesLauncher/Data/Manifests"
    for item in carpeta.glob("*.item") if carpeta.exists() else []:
        try:
            d = json.loads(item.read_text(encoding="utf-8", errors="ignore"))
            juegos[_normalizar(d["DisplayName"])] = \
                f"com.epicgames.launcher://apps/{d['AppName']}?action=launch&silent=true"
        except Exception:
            continue
    return juegos


def _riot() -> dict:
    """League y Valorant se abren por el Riot Client (como hace su acceso directo)."""
    juegos = {}
    try:
        info = Path(os.getenv("ProgramData", r"C:\ProgramData")) / "Riot Games/RiotClientInstalls.json"
        cliente = json.loads(info.read_text(encoding="utf-8")).get("rc_default") if info.exists() else None
        if not cliente:
            for c in (r"C:\Riot Games\Riot Client\RiotClientServices.exe", r"D:\Riot Games\Riot Client\RiotClientServices.exe"):
                if Path(c).exists():
                    cliente = c
                    break
        if cliente and Path(cliente).exists():
            juegos["league of legends"] = [cliente, "--launch-product=league_of_legends", "--launch-patchline=live"]
            juegos["valorant"] = [cliente, "--launch-product=valorant", "--launch-patchline=live"]
            juegos["riot client"] = [cliente]
    except Exception:
        pass
    return juegos


def _archivos_del_usuario(limite: int = 40000) -> dict:
    """Archivos y carpetas de Escritorio, Documentos, Descargas, etc. (hasta 4 carpetas de profundidad)."""
    archivos = {}
    casa = Path.home()
    raices = [casa / c for c in CARPETAS_DE_ARCHIVOS]
    raices += [p / c for p in casa.glob("OneDrive*") for c in ("Desktop", "Escritorio", "Documents", "Documentos")]
    vistos = 0
    for raiz in raices:
        if not raiz.exists():
            continue
        pila = [(raiz, 0)]
        while pila and vistos < limite:
            carpeta, nivel = pila.pop()
            try:
                with os.scandir(carpeta) as it:
                    for e in it:
                        vistos += 1
                        nombre = e.name
                        if nombre.startswith(".") or nombre.lower() in SALTAR or nombre.lower() == "desktop.ini":
                            continue
                        clave = _normalizar(Path(nombre).stem if e.is_file() else nombre)
                        if clave:
                            archivos.setdefault(clave, e.path)
                            if e.is_file():
                                archivos.setdefault(_normalizar(nombre), e.path)      # con extensión: "tarea.pdf"
                        if e.is_dir(follow_symlinks=False) and nivel < 4:
                            pila.append((Path(e.path), nivel + 1))
            except OSError:
                continue
    return archivos


def _indexar():
    apps = {}
    carpetas = [Path(os.getenv("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
                Path(os.getenv("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
                Path.home() / "Desktop", Path(os.getenv("PUBLIC", r"C:\Users\Public")) / "Desktop"]
    carpetas += [p / "Desktop" for p in Path.home().glob("OneDrive*")] + \
                [p / "Escritorio" for p in Path.home().glob("OneDrive*")]
    for c in carpetas:
        if not c.exists():
            continue
        for f in c.rglob("*"):
            if f.suffix.lower() in (".lnk", ".url", ".exe") and "uninstall" not in f.stem.lower() \
                    and "desinstalar" not in f.stem.lower():
                apps.setdefault(_normalizar(f.stem), str(f))
    for fuente in (_steam, _epic, _riot):
        try:
            apps.update(fuente())          # los de Steam/Epic/Riot ganan: abren el juego directo
        except Exception as e:
            print(f"[manos] {fuente.__name__}: {e}")
    archivos = _archivos_del_usuario()
    with _indice_lock:
        _indice.update(apps=apps, archivos=archivos, t=time.time())
    print(f"[manos] conozco {len(apps)} programas/juegos y {len(archivos)} archivos/carpetas")


def preparar_en_fondo():
    threading.Thread(target=_indexar, daemon=True, name="manos-indice").start()


def _datos() -> tuple[dict, dict]:
    if time.time() - _indice["t"] > 600:
        if _indice["t"] == 0:
            _indexar()                     # la primera vez se espera (unos segundos)
        else:
            preparar_en_fondo()            # luego se refresca de fondo
    return _indice["apps"], _indice["archivos"]


_VACIAS = {"de", "del", "la", "el", "los", "las", "mi", "mis", "un", "una", "y", "en", "que", "se", "llama"}


def _puntaje(pedido: str, nombre: str) -> float:
    if pedido == nombre:
        return 1.0
    cp, cn = _compacto(pedido), _compacto(nombre)
    if not cp or not cn:
        return 0.0
    if cp == cn:
        return 0.98
    sp, sn = _sonido(pedido), _sonido(nombre)
    if sp == sn:
        return 0.95
    p = 0.0
    if cn.startswith(cp) and len(cp) >= 3:
        p = 0.8 + 0.1 * len(cp) / len(cn)
    palabras_p = [w for w in pedido.split() if w not in _VACIAS] or pedido.split()
    palabras_n = nombre.split()

    def igual(w, x):
        if _sonido(w) == _sonido(x) or (len(w) >= 3 and x.startswith(w)):
            return True
        return len(w) >= 3 and difflib.SequenceMatcher(None, _sonido(w), _sonido(x)).ratio() >= 0.67

    if palabras_p and all(any(igual(w, x) for x in palabras_n) for w in palabras_p):
        p = max(p, 0.78 + 0.1 * len(palabras_p) / max(1, len(palabras_n)))
    p = max(p, difflib.SequenceMatcher(None, sp, sn).ratio() * 0.92)
    return p


def _mejor(pedido: str, opciones: dict, minimo: float = 0.74):
    pedido = ALIAS.get(pedido, pedido)
    mejor, puntos = None, 0.0
    for nombre, destino in opciones.items():
        s = _puntaje(pedido, nombre)
        if s > puntos or (s == puntos and mejor and len(nombre) < len(mejor[0])):
            mejor, puntos = (nombre, destino), s
    return (mejor, puntos) if mejor and puntos >= minimo else (None, puntos)


def parecidos(pedido: str, n: int = 3) -> list[str]:
    apps, archivos = _datos()
    todos = {**archivos, **apps}
    return sorted(todos, key=lambda k: -_puntaje(ALIAS.get(pedido, pedido), k))[:n]


def buscar_local(que: str, preferir_archivo: bool = False):
    """(nombre, destino, tipo) de lo más parecido en la PC, o None. tipo: 'programa' o 'archivo'."""
    apps, archivos = _datos()
    app, pa = _mejor(que, apps)
    arch, pf = _mejor(que, archivos, 0.8)
    if preferir_archivo and arch and pf >= pa - 0.05:
        return arch[0], arch[1], "archivo", pf
    if app and pa >= pf - 0.02:
        return app[0], app[1], "programa", pa
    if arch:
        return arch[0], arch[1], "archivo", pf
    return None


def _buscar_app(nombre: str):
    r = buscar_local(nombre)
    return Path(r[1]) if r and r[2] == "programa" and isinstance(r[1], str) and not r[1].startswith(("steam:", "com.")) \
        else None


def _abrir_archivo(ruta):
    if isinstance(ruta, list):          # programa con argumentos (Riot Client -> League)
        import subprocess
        subprocess.Popen(ruta, close_fds=True)
    elif sys.platform == "win32":
        os.startfile(ruta)              # noqa: S606 (abre como doble clic; steam:// y com.epicgames:// también)
    else:
        webbrowser.open(ruta)


# ------------------------------------------------------------------
#  Hacer
# ------------------------------------------------------------------

def es_conocido(que: str) -> bool:
    """¿Es una página o programa que conozco por nombre (y no un botón de la pantalla)?"""
    return (que in SITIOS or que in APPS_DIRECTAS or que in PREFIERE_APP or que in ALIAS
            or bool(re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?", que.replace(" punto ", "."))))


def hacer(pedido: dict) -> str:
    """Hace lo pedido y devuelve qué hizo (para que Capri lo cuente)."""
    accion, que = pedido["accion"], pedido["que"]
    if accion == "youtube":
        webbrowser.open(f"https://www.youtube.com/results?search_query={quote_plus(que)}")
        return f"abriste YouTube buscando \"{que}\""
    if accion == "buscar":
        webbrowser.open(f"https://www.google.com/search?q={quote_plus(que)}")
        return f"buscaste \"{que}\" en Google"

    # abrir: programa / juego / archivo de la PC, sitio conocido, dirección o (si pidió una página) internet
    if que in APPS_DIRECTAS and sys.platform == "win32":
        _abrir_archivo(APPS_DIRECTAS[que])
        return f"abriste {que}"
    es_url = re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?", que.replace(" punto ", ".")) and \
        not re.search(r"\.(pdf|docx?|xlsx?|pptx?|txt|png|jpe?g|mp4|mp3|zip|exe)$", que)
    if (que in PREFIERE_APP or que not in SITIOS) and not es_url and not pedido.get("web"):
        local = buscar_local(que, pedido.get("archivo", False))
        if local:
            nombre, destino, tipo = local[:3]
            _abrir_archivo(destino)
            return f"abriste {'el archivo' if tipo == 'archivo' else 'el programa'} \"{nombre}\" de su PC"
    if que in SITIOS:
        webbrowser.open(SITIOS[que])
        return f"abriste {que} en el navegador"
    if es_url:
        url = que.replace(" punto ", ".")
        webbrowser.open(url if url.startswith("http") else f"https://{url}")
        return f"abriste {url}"
    if pedido.get("web"):
        webbrowser.open(f"https://duckduckgo.com/?q=!ducky+{quote_plus(que)}")
        return f"abriste la primera página que salió en internet para \"{que}\""
    # No está en su PC: NO se abre internet a lo loco
    sug = parecidos(que)
    raise LookupError(f"no encontraste \"{que}\" en su PC (ni programa, ni juego, ni archivo). "
                      f"Lo más parecido que tiene: {', '.join(sug) if sug else 'nada'}. Pregúntale si era alguno de "
                      "esos o si quería una página web")
