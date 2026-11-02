"""
League of Legends: Capri maneja el cliente de LoL por su conexión local oficial (LCU), sin mouse.

  "Capri, elige a Veigar" / "pickea Veigar" / "agarra Veigar"   -> lo selecciona
  "lockea" / "confirma" / "lock in"                              -> confirma el campeón
  "elige Veigar y lockea"                                        -> las dos cosas
  "banea a Yasuo"                                                -> lo banea (y confirma el ban)
  "acepta la partida"                                            -> acepta (también sola si lo activas en 🛡)
  "busca partida" / "cancela la búsqueda"
  "¿qué campeones tengo?" / "¿qué me recomiendas?"               -> le da la lista al cerebro

Funciona solo con el cliente abierto, en tu PC. No toca tu cuenta ni nada fuera del cliente.
"""
import difflib
import os
import re
import time
import unicodedata
from pathlib import Path

import httpx

_cache = {"campeones": None}


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", t)).strip()


# ------------------------------------------------------------------
#  Conexión con el cliente
# ------------------------------------------------------------------

def _credenciales() -> tuple[int, str] | None:
    """Puerto y clave del cliente (salen de la línea de comando de LeagueClientUx o del lockfile)."""
    try:
        import psutil
        for p in psutil.process_iter(["name", "cmdline"]):
            if (p.info["name"] or "").lower().startswith("leagueclientux"):
                linea = " ".join(p.info["cmdline"] or [])
                puerto = re.search(r"--app-port=(\d+)", linea)
                clave = re.search(r"--remoting-auth-token=([\w-]+)", linea)
                if puerto and clave:
                    return int(puerto.group(1)), clave.group(1)
    except Exception:
        pass
    for base in (os.getenv("LOL_CARPETA", ""), r"C:\Riot Games\League of Legends", r"D:\Riot Games\League of Legends"):
        lock = Path(base) / "lockfile" if base else None
        if lock and lock.exists():
            partes = lock.read_text().split(":")
            if len(partes) >= 5:
                return int(partes[2]), partes[3]
    return None


def abierto() -> bool:
    return _credenciales() is not None


def _llamar(metodo: str, ruta: str, json=None):
    cred = _credenciales()
    if not cred:
        raise RuntimeError("el cliente de League no está abierto")
    puerto, clave = cred
    r = httpx.request(metodo, f"https://127.0.0.1:{puerto}{ruta}", auth=("riot", clave), json=json,
                      verify=False, timeout=10)            # el cliente usa un certificado propio de Riot
    if r.status_code >= 400:
        raise RuntimeError(f"el cliente respondió {r.status_code}: {r.text[:150]}")
    return r.json() if r.content else None


# ------------------------------------------------------------------
#  Campeones
# ------------------------------------------------------------------

def campeones() -> dict[str, int]:
    """Nombre normalizado -> id (todos los campeones del juego)."""
    if _cache["campeones"] is None:
        datos = _llamar("GET", "/lol-game-data/assets/v1/champion-summary.json")
        _cache["campeones"] = {_norm(c["name"]): c["id"] for c in datos if c.get("id", -1) > 0}
        for c in datos:
            if c.get("alias"):
                _cache["campeones"].setdefault(_norm(c["alias"]), c["id"])
    return _cache["campeones"]


_SOBRA = {"por", "favor", "porfa", "capri", "ya", "ahora", "rapido", "rapidito", "plis", "pls", "ok", "porfis", "please",
          "entonces", "nomas", "pues", "y", "lockea", "lockealo", "confirma", "confirmalo", "de", "una", "el", "la"}


def buscar_campeon(nombre: str) -> tuple[str, int] | None:
    """Encuentra el campeón aunque venga con palabras de más ("veigar por favor", "a veigar capri")."""
    palabras = _norm(nombre).split()
    while palabras and palabras[0] in ("a", "al", "el", "la", "campeon", "campeona"):
        palabras = palabras[1:]
    for fin in range(len(palabras), 0, -1):
        if fin < len(palabras) and palabras[fin - 1] in _SOBRA:
            continue
        r = _buscar_exacto(" ".join(palabras[:fin]))
        if r:
            return r
    return None


def _buscar_exacto(nombre: str) -> tuple[str, int] | None:
    todos = campeones()
    n = _norm(nombre)
    if not n:
        return None
    if n in todos:
        return n, todos[n]
    parecido = difflib.get_close_matches(n, list(todos), n=1, cutoff=0.75)
    if parecido:
        return parecido[0], todos[parecido[0]]
    for nombre_c, cid in todos.items():           # "twisted" -> "twisted fate"
        if len(n) >= 4 and (nombre_c.startswith(n) or n in nombre_c.split()):
            return nombre_c, cid
    return None


def mis_campeones() -> list[str]:
    try:
        datos = _llamar("GET", "/lol-champions/v1/owned-champions-minimal")
        return sorted(c["name"] for c in datos if c.get("ownership", {}).get("owned"))
    except Exception:
        return []


# ------------------------------------------------------------------
#  Selección de campeones
# ------------------------------------------------------------------

def _mi_accion(tipo: str, solo_en_curso: bool = False) -> dict | None:
    sesion = _llamar("GET", "/lol-champ-select/v1/session")
    yo = sesion.get("localPlayerCellId")
    pendientes = [a for grupo in sesion.get("actions", []) for a in grupo
                  if a.get("actorCellId") == yo and a.get("type") == tipo and not a.get("completed")]
    en_curso = [a for a in pendientes if a.get("isInProgress")]
    if en_curso:
        return en_curso[0]
    return None if solo_en_curso else (pendientes[0] if pendientes else None)


# Lo que pidió antes de su turno ("banea a Yasuo" cuando todavía no tocaba): se hace solo cuando llegue
pendiente: dict = {}


def revisar_pendiente() -> str | None:
    """Lo llama el vigilante cada 2 s: si ya es su turno de lo que pidió (ban y/o pick), lo hace."""
    hechos = []
    for tipo in ("ban", "pick"):
        datos = pendiente.get(tipo)
        if not datos:
            continue
        if time.time() - datos.get("t", 0) > 600:
            pendiente.pop(tipo, None)
            continue
        try:
            accion = _mi_accion(tipo, solo_en_curso=True)
        except Exception:
            pendiente.clear()          # salió de la selección
            return None
        if not accion:
            continue
        pendiente.pop(tipo, None)
        _llamar("PATCH", f"/lol-champ-select/v1/session/actions/{accion['id']}", {"championId": datos["cid"]})
        if tipo == "ban" or datos.get("lock"):
            _llamar("POST", f"/lol-champ-select/v1/session/actions/{accion['id']}/complete")
        hechos.append(("baneé a " if tipo == "ban" else ("elegí y confirmé a " if datos.get("lock") else "seleccioné a "))
                      + datos["nombre"].title())
    return " y ".join(hechos) or None


def en_seleccion() -> bool:
    try:
        _llamar("GET", "/lol-champ-select/v1/session")
        return True
    except Exception:
        return False


def elegir(nombre: str, confirmar: bool = False, tipo: str = "pick") -> str:
    hallado = buscar_campeon(nombre)
    if not hallado:
        return f"no existe un campeón que se llame parecido a \"{nombre}\""
    nombre_c, cid = hallado
    en_curso = _mi_accion(tipo, solo_en_curso=True)
    if not en_curso:
        if tipo == "pick" and _mi_accion("pick"):
            # todavía no es su turno: se marca como intención (lo que ven sus aliados) y se elige cuando toque
            accion = _mi_accion("pick")
            try:
                _llamar("PATCH", f"/lol-champ-select/v1/session/actions/{accion['id']}", {"championId": cid})
            except Exception:
                pass
            pendiente["pick"] = dict(cid=cid, nombre=nombre_c, lock=confirmar, t=time.time())
            return (f"todavía no era su turno de elegir: marcaste a {nombre_c.title()} como intención y lo vas a "
                    f"{'elegir y confirmar' if confirmar else 'seleccionar'} sola cuando le toque")
        if tipo == "ban" and _mi_accion("ban"):
            pendiente["ban"] = dict(cid=cid, nombre=nombre_c, t=time.time())
            return f"todavía no es la fase de baneos: vas a banear a {nombre_c.title()} sola apenas le toque"
        return f"no le toca {'elegir' if tipo == 'pick' else 'banear'} (o ya lo hizo)"
    _llamar("PATCH", f"/lol-champ-select/v1/session/actions/{en_curso['id']}", {"championId": cid})
    if confirmar or tipo == "ban":
        _llamar("POST", f"/lol-champ-select/v1/session/actions/{en_curso['id']}/complete")
    verbo = "baneaste" if tipo == "ban" else ("elegiste y confirmaste" if confirmar else "seleccionaste")
    return f"{verbo} a {nombre_c.title()}"


def confirmar() -> str:
    accion = _mi_accion("pick", solo_en_curso=True)
    if not accion:
        if pendiente.get("pick"):
            pendiente["pick"]["lock"] = True
            return f"todavía no es su turno; cuando le toque vas a elegir y confirmar a {pendiente['pick']['nombre'].title()}"
        return "todavía no es su turno de elegir"
    if not accion.get("championId"):
        return "no hay ningún campeón seleccionado para confirmar"
    _llamar("POST", f"/lol-champ-select/v1/session/actions/{accion['id']}/complete")
    return "confirmaste tu campeón (lock in)"


def aceptar() -> str:
    _llamar("POST", "/lol-matchmaking/v1/ready-check/accept")
    return "aceptaste la partida"


def buscar_partida() -> str:
    _llamar("POST", "/lol-lobby/v2/lobby/matchmaking/search")
    return "empezaste a buscar partida"


def cancelar_busqueda() -> str:
    _llamar("DELETE", "/lol-lobby/v2/lobby/matchmaking/search")
    return "cancelaste la búsqueda de partida"


COLAS = {"ranked": 420, "rankeds": 420, "clasificatoria": 420, "solo": 420, "solo duo": 420, "soloq": 420,
         "flex": 440, "normal": 400, "normales": 400, "draft": 400, "reclutamiento": 400, "blind": 430,
         "a ciegas": 430, "aram": 450, "arena": 1700, "swiftplay": 480, "rapida": 480, "partida rapida": 480,
         "tft": 1090, "teamfight tactics": 1090}


def _cola_de(texto: str) -> int | None:
    t = _norm(texto)
    for nombre in sorted(COLAS, key=len, reverse=True):
        if re.search(rf"\b{nombre}\b", t):
            return COLAS[nombre]
    return None


def cliente_al_frente() -> bool:
    """¿La ventana que el usuario tiene al frente es el cliente de League?"""
    try:
        import ctypes
        import psutil
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(), ctypes.byref(pid))
        return psutil.Process(pid.value).name().lower().startswith(("leagueclient", "riot client"))
    except Exception:
        return False


def jugar(texto: str = "") -> str:
    """El botón Play: crea la sala (de la cola que dijo) o, si ya está en una, busca partida."""
    cola = _cola_de(texto)
    try:
        sala = _llamar("GET", "/lol-lobby/v2/lobby")
    except Exception:
        sala = None
    if sala and (cola is None or sala.get("gameConfig", {}).get("queueId") == cola):
        return buscar_partida()
    cola = cola or int(os.getenv("LOL_COLA", "400"))
    _llamar("POST", "/lol-lobby/v2/lobby", {"queueId": cola})
    nombre = next((k for k, v in COLAS.items() if v == cola), str(cola))
    return f"le diste a Play y creaste una sala de {nombre} (si quiere buscar partida, que te diga \"busca partida\")"


ROLES = {"top": "TOP", "arriba": "TOP", "jungla": "JUNGLE", "jungle": "JUNGLE", "jg": "JUNGLE", "mid": "MIDDLE",
         "medio": "MIDDLE", "central": "MIDDLE", "adc": "BOTTOM", "bot": "BOTTOM", "tirador": "BOTTOM",
         "abajo": "BOTTOM", "support": "UTILITY", "soporte": "UTILITY", "supp": "UTILITY", "sup": "UTILITY",
         "cualquiera": "FILL", "fill": "FILL", "relleno": "FILL"}


def poner_roles(texto: str) -> str:
    """"pon mid y support" -> primera y segunda posición en la sala."""
    t = _norm(texto)
    elegidos = []
    for palabra in t.split():
        r = ROLES.get(palabra)
        if r and r not in elegidos:
            elegidos.append(r)
    if not elegidos:
        return "no entendiste qué posición quiere (top, jungla, mid, adc o support)"
    primera = elegidos[0]
    segunda = elegidos[1] if len(elegidos) > 1 else ("UNSELECTED" if primera == "FILL" else "FILL")
    _llamar("PUT", "/lol-lobby/v2/lobby/members/localMember/position-preferences",
            {"firstPreference": primera, "secondPreference": segunda})
    nombres = {v: k for k, v in ROLES.items() if k in ("top", "jungla", "mid", "adc", "support", "fill")}
    return f"pusiste sus posiciones: {nombres.get(primera, primera)}" + \
        (f" y {nombres.get(segunda, segunda)}" if segunda not in ("UNSELECTED",) else "")


def hay_partida_para_aceptar() -> bool:
    try:
        r = _llamar("GET", "/lol-matchmaking/v1/ready-check")
        return r.get("state") == "InProgress" and r.get("playerResponse") == "None"
    except Exception:
        return False


# ------------------------------------------------------------------
#  Entender el pedido
# ------------------------------------------------------------------

_PRE = r"^(?:(?:oye|ey|hey|porfa|por favor|ya|ahora|bueno)\s+)*(?:capri\s+)?(?:(?:porfa|por favor|puedes|podrias)\s+)*"
RE_ELEGIR = re.compile(_PRE + r"(?:elige|elegi|eligeme|escoge|pickea|pickeame|agarra|agarrame|selecciona|toma|pon(?:me)?|"
                       r"juega(?:me)?|dame)\s+(?:a\s+|al\s+|el\s+campeon\s+|la\s+campeona\s+)?(.+?)"
                       r"(?:\s+y\s+(?:lockea(?:lo|la)?|confirma(?:lo|la)?|bloquea(?:lo|la)?|lock in))?$")
RE_BANEAR = re.compile(_PRE + r"(?:banea(?:me)?|bloquea a|prohibe a|ban a)\s+(?:a\s+|al\s+)?(.+?)$")
RE_LOCK = re.compile(_PRE + r"(?:lockea(?:lo|la)?|confirma(?:lo|la)?|lock in|loquea(?:lo|la)?|bloquea(?:lo|la)?|"
                     r"dale lock|dale lock in)$")
RE_ACEPTAR = re.compile(_PRE + r"(?:acepta|aceptala|dale aceptar)\s*(?:la\s+)?(?:partida|cola|match|juego)?$")
RE_BUSCAR = re.compile(_PRE + r"(?:busca(?:me)?|encuentra(?:me)?|inicia|empieza|dale a buscar)\s+(?:una\s+)?"
                       r"(?:partida|cola|match|juego)$")
RE_CANCELAR = re.compile(_PRE + r"(?:cancela|para|deten)\s+(?:la\s+)?(?:busqueda|cola|partida)$")
RE_PLAY = re.compile(_PRE + r"(?:(?:dale|da|haz clic|haz click|presiona|pulsa|toca|aprieta|aplasta|ejecuta|oprime|"
                     r"clickea|cliquea)\s+)?(?:(?:a|al|en)\s+)?(?:el\s+)?(?:boton\s+(?:de\s+)?)?(?:play|jugar)"
                     r"(?:\s+(?:a|en|de)\s+.+)?$")
RE_SALA = re.compile(_PRE + r"(?:crea(?:me)?|arma(?:me)?|haz(?:me)?|abre(?:me)?|entra a|metete a|ve a)\s+(?:una\s+|la\s+)?"
                     r"(?:sala|lobby|cola|partida)?\s*(?:de\s+)?(?:ranked|rankeds|clasificatoria|solo duo|soloq|flex|"
                     r"normal|normales|draft|blind|a ciegas|aram|arena|swiftplay|partida rapida|tft)\b.*$")
RE_ROLES = re.compile(_PRE + r"(?:pon(?:me)?|elige|selecciona|quiero|juego|marca(?:me)?)\s+(?:de\s+|el\s+rol\s+|la\s+posicion\s+|"
                      r"(?:los\s+)?roles\s+)?(?:top|arriba|jungla|jungle|jg|mid|medio|adc|bot|tirador|support|soporte|supp|"
                      r"sup|fill|relleno|cualquiera)\b(?:\s+(?:y|o|de segunda|segundo)?\s*(?:top|jungla|jungle|jg|mid|medio|"
                      r"adc|bot|tirador|support|soporte|supp|sup|fill|relleno|cualquiera))*$")
RE_INFO = re.compile(r"\b(?:que campeones tengo|mis campeones|que me recomiendas|recomiendame|a quien elijo|"
                     r"que elijo|con quien juego)\b")


def entender(texto: str) -> dict | None:
    t = _norm(texto)
    if not t or len(t.split()) > 12:
        return None
    if RE_LOCK.match(t):
        return {"accion": "lock"}
    if RE_ROLES.match(t):
        return {"accion": "roles", "texto": t}
    if RE_PLAY.match(t) or RE_SALA.match(t):
        return {"accion": "play", "texto": t}
    if RE_ACEPTAR.match(t):
        return {"accion": "aceptar"}
    if RE_BUSCAR.match(t):
        return {"accion": "buscar"}
    if RE_CANCELAR.match(t):
        return {"accion": "cancelar"}
    m = RE_BANEAR.match(t)
    if m:
        return {"accion": "ban", "campeon": m.group(1)}
    m = RE_ELEGIR.match(t)
    if m:
        lock = bool(re.search(r"\b(lockea|confirma|bloquea|lock in)", t))
        return {"accion": "pick", "campeon": m.group(1), "lock": lock}
    if RE_INFO.search(t):
        return {"accion": "info"}
    return None


def hacer(pedido: dict) -> str:
    acc = pedido["accion"]
    if acc == "lock":
        return confirmar()
    if acc == "aceptar":
        return aceptar()
    if acc == "buscar":
        return buscar_partida()
    if acc == "cancelar":
        return cancelar_busqueda()
    if acc == "ban":
        if not buscar_campeon(pedido["campeon"]):
            raise LookupError(pedido["campeon"])
        return elegir(pedido["campeon"], tipo="ban")
    if acc == "pick":
        if not buscar_campeon(pedido["campeon"]):
            raise LookupError(pedido["campeon"])           # no es un campeón: que lo vea el agente
        return elegir(pedido["campeon"], confirmar=pedido.get("lock", False))
    if acc == "roles":
        return poner_roles(pedido.get("texto", ""))
    if acc == "play":
        return jugar(pedido.get("texto", ""))
    if acc == "info":
        mios = mis_campeones()
        return ("tus campeones son: " + ", ".join(mios)) if mios else "no pude ver tus campeones"
    raise ValueError(acc)
