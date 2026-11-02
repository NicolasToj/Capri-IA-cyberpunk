"""
Capri mira tu partida de League EN VIVO por la API oficial del juego (Live Client Data, 127.0.0.1:2999).
No mira la pantalla: lee los eventos (kills, muertes, dragones, Barón, final...) y reacciona.
Es solo lectura, oficial de Riot y casi no gasta nada.
"""
import json
import random
import re
import time
from collections import deque
from pathlib import Path

import httpx

URL = "https://127.0.0.1:2999/liveclientdata"
HISTORIAL = Path(__file__).resolve().parent / "datos" / "lol_partidas.json"
APRENDIDAS = Path(__file__).resolve().parent / "datos" / "lol_frases.json"   # las que inventa ella

# Frases al toque (sin pensar, para no dar lag). {campeon} = tu campeón, {k}/{d}/{a} = tu KDA, {victima}/{asesino}
FRASES = {
    "kill": ["¡Uy, mataste a {victima}! Jijiji, ¿ves que sí puedes?", "Uno menos. {victima} ni te vio venir.",
             "¡Eso! {k} kills ya. No te lo creas mucho.", "Jijiji, pobre {victima}.",
             "¿Fuiste tú? ¿De verdad? Bien, bien.", "¡Kill! Ahora no te mueras por ir a buscar otra."],
    "muerte": ["Jijiji, ¿otra vez muerto?", "Y ahí va mi humano al gris. {d} muertes, campeón.",
               "¿Qué fue eso? ¿Un regalo para {asesino}?", "Muerto. Aprovecha y toma agua, ¿okis?",
               "{asesino} te mandó a la base. Qué vergüenza ajena.", "Nooo. Bueno, sí. Te lo merecías."],
    "muerte_racha": ["Van {d} muertes, humano. ¿Estás jugando o donando oro?",
                     "Ya perdí la cuenta de tus muertes. Ah no, son {d}. Jijiji.",
                     "{d} muertes. Le voy a pedir a {asesino} que te cobre alquiler."],
    "first_blood": ["¡Primera sangre! ¿Quién eres y qué hiciste con mi humano?", "First blood tuya. Me impresionas un poquito."],
    "first_blood_muerte": ["Primera sangre... y fuiste tú el que murió. Jijiji, empezamos bien."],
    "doble": ["¡Doble kill! Okey, eso estuvo bien.", "¡Doble! No te emociones."],
    "triple": ["¡¿TRIPLE?! Humano, ¿estás bien? ¿Te cambiaron?", "¡Triple kill! Grítalo, que lo escuchen todos."],
    "cuadra": ["¡CUADRA! ¡Uno más, uno más!", "¡Cuádruple! ¡Ve por la penta, ya!"],
    "penta": ["¡¡PENTAKILL!! ¡Humano! ¡No lo puedo creer! ¡Captura, captura!"],
    "ace_nuestro": ["¡Ace! Se los comieron a todos.", "¡Equipo enemigo borrado! Jijiji."],
    "ace_ellos": ["Ace... a ustedes. Qué tristeza.", "Los mataron a todos. Qué lindo equipo, humano."],
    "dragon_nuestro": ["Dragón para ustedes. Bien.", "¡Dragón! Rawr."],
    "dragon_ellos": ["Se llevaron el dragón. ¿Estaban mirando las nubes?", "Dragón para ellos. Mal, mal."],
    "baron_nuestro": ["¡Barón! Ahora sí, a romper todo.", "¡Tienen el Barón! No lo desperdicien."],
    "baron_ellos": ["Ellos tienen Barón... escóndanse.", "Barón para ellos. Corre, humano, corre."],
    "robo": ["¡¿LO ROBARON?! ¡Jijiji, qué maravilla!", "¡Robado! Eso fue precioso."],
    "robo_ellos": ["Les robaron el objetivo. Qué vergüenza, de verdad."],
    "inhibidor_ellos": ["Cayó su inhibidor. Ya casi."],
    "inhibidor_nuestro": ["Les rompieron un inhibidor... a ustedes. Defiendan, ¿no?"],
    "inicio": ["¡A jugar! Te estoy mirando, {campeon}. No me hagas pasar vergüenza.",
               "Partida nueva con {campeon}. A ver cuántas veces mueres. Jijiji."],
}
# Qué tanto habla: en "importante" algunas cosas comunes solo a veces
PROBABILIDAD_IMPORTANTE = {"kill": 0.85, "muerte": 0.8, "dragon_nuestro": 0.6, "dragon_ellos": 0.6,
                           "inhibidor_ellos": 0.3, "inhibidor_nuestro": 0.5, "inicio": 1.0}
GRANDES = {"penta", "cuadra", "triple", "robo", "robo_ellos", "baron_nuestro", "baron_ellos", "ace_nuestro",
           "ace_ellos", "first_blood", "first_blood_muerte", "fin"}
EMOCION = {"kill": "emocionada", "muerte": "burlona", "muerte_racha": "burlona", "first_blood": "emocionada",
           "first_blood_muerte": "burlona", "doble": "emocionada", "triple": "emocionada", "cuadra": "emocionada",
           "penta": "emocionada", "ace_nuestro": "emocionada", "ace_ellos": "burlona", "dragon_nuestro": "traviesa",
           "dragon_ellos": "burlona", "baron_nuestro": "emocionada", "baron_ellos": "seria", "robo": "emocionada",
           "robo_ellos": "burlona", "inhibidor_ellos": "traviesa", "inhibidor_nuestro": "exigente",
           "inicio": "traviesa", "fin": "burlona"}


_cliente = httpx.Client(verify=False, trust_env=False)   # certificado propio de Riot; sin proxys (es tu PC)


def _get(ruta: str, espera: float = 1.0):
    r = _cliente.get(f"{URL}/{ruta}", timeout=espera)
    r.raise_for_status()
    return r.json()


ultimo_error = {"texto": "", "t": 0.0}


def juego_abierto() -> bool:
    try:
        import psutil
        return any((x.info["name"] or "").lower() == "league of legends.exe" for x in psutil.process_iter(["name"]))
    except Exception:
        return False


def en_partida() -> bool:
    try:
        _get("gamestats", 2.0)
        return True
    except Exception as e:
        ultimo_error.update(texto=f"{type(e).__name__}: {e}"[:200], t=time.time())
        return False


def _nombres(j: dict) -> set[str]:
    s = set()
    for k in ("riotIdGameName", "summonerName", "riotId"):
        v = (j.get(k) or "").strip()
        if v:
            s.add(v.lower())
            s.add(v.split("#")[0].lower())
    return s


class Partida:
    """Sigue una partida: guarda quién eres, tu equipo y qué eventos ya vio."""

    def __init__(self):
        self.ultimo_evento = -1
        self.yo: set[str] = set()
        self.campeon = ""
        self.mi_equipo: set[str] = set()
        self.equipo_nombre = ""
        self.kda = [0, 0, 0]
        self.muertes_seguidas = 0
        self.empezo = time.time()
        self.terminada = False
        self.resumen: list[str] = []      # lo que pasó (para que lo recuerde si le preguntas)

    def preparar(self):
        activo = _get("activeplayer")
        self.yo = _nombres(activo)
        jugadores = _get("playerlist")
        for j in jugadores:
            if _nombres(j) & self.yo:
                self.campeon = j.get("championName", "")
                self.equipo_nombre = j.get("team", "")
        self.mi_equipo = set()
        for j in jugadores:
            if j.get("team") == self.equipo_nombre:
                self.mi_equipo |= _nombres(j)
        eventos = _get("eventdata").get("Events", [])
        # lo que ya pasó antes de que Capri llegara no se comenta
        self.ultimo_evento = max((e.get("EventID", -1) for e in eventos), default=-1)
        ya_empezo = any(e.get("EventName") == "MinionsSpawning" for e in eventos)
        return not ya_empezo

    def _soy(self, nombre: str) -> bool:
        return (nombre or "").lower() in self.yo

    def _nuestro(self, nombre: str) -> bool:
        n = (nombre or "").lower()
        if n in self.mi_equipo:
            return True
        # súbditos y torres: T100 = equipo azul (ORDER), T200 = rojo (CHAOS)
        if "t100" in n:
            return self.equipo_nombre == "ORDER"
        if "t200" in n:
            return self.equipo_nombre == "CHAOS"
        return False

    def _actualizar_kda(self):
        try:
            for j in _get("playerlist"):
                if _nombres(j) & self.yo:
                    s = j.get("scores", {})
                    self.kda = [s.get("kills", 0), s.get("deaths", 0), s.get("assists", 0)]
        except Exception:
            pass

    def novedades(self) -> list[tuple[str, dict]]:
        """Eventos nuevos traducidos a lo que le importa a Capri: [(tipo, datos)]."""
        eventos = [e for e in _get("eventdata").get("Events", []) if e.get("EventID", -1) > self.ultimo_evento]
        if not eventos:
            return []
        self.ultimo_evento = max(e["EventID"] for e in eventos)
        antes = list(self.kda)
        self._actualizar_kda()
        salida = []
        for e in eventos:
            n = e.get("EventName")
            if n == "ChampionKill":
                if self._soy(e.get("KillerName")):
                    self.muertes_seguidas = 0
                    salida.append(("kill", {"victima": e.get("VictimName", "")}))
                elif self._soy(e.get("VictimName")):
                    self.muertes_seguidas += 1
                    tipo = "muerte_racha" if self.kda[1] >= 5 and self.muertes_seguidas >= 2 else "muerte"
                    salida.append((tipo, {"asesino": e.get("KillerName", "")}))
            elif n == "Multikill" and self._soy(e.get("KillerName")):
                tipo = {2: "doble", 3: "triple", 4: "cuadra", 5: "penta"}.get(int(e.get("KillStreak", 0)))
                if tipo:
                    salida.append((tipo, {}))
            elif n == "FirstBlood":
                if self._soy(e.get("Recipient")):
                    salida.append(("first_blood", {}))
            elif n == "Ace":
                nuestro = (e.get("AcingTeam") or "").upper() == self.equipo_nombre
                salida.append(("ace_nuestro" if nuestro else "ace_ellos", {}))
            elif n in ("DragonKill", "BaronKill"):
                nuestro = self._nuestro(e.get("KillerName"))
                robado = str(e.get("Stolen", "False")).lower() == "true"
                if robado:
                    salida.append(("robo" if nuestro else "robo_ellos", {"que": "Barón" if n == "BaronKill" else "dragón"}))
                else:
                    base = "baron" if n == "BaronKill" else "dragon"
                    salida.append((f"{base}_{'nuestro' if nuestro else 'ellos'}", {}))
            elif n == "InhibKilled":
                nuestro = self._nuestro(e.get("KillerName"))
                salida.append(("inhibidor_ellos" if nuestro else "inhibidor_nuestro", {}))
            elif n == "GameEnd":
                self.terminada = True
                salida.append(("fin", {"resultado": e.get("Result", "")}))
        # Por si Riot cambió cómo escribe tu nombre en los eventos: si tu marcador subió y no lo detecté, igual cuenta
        tipos = {t for t, _ in salida}
        if self.kda[0] > antes[0] and not tipos & {"kill", "doble", "triple", "cuadra", "penta", "first_blood"}:
            salida.append(("kill", {}))
        if self.kda[1] > antes[1] and not tipos & {"muerte", "muerte_racha", "first_blood_muerte"}:
            self.muertes_seguidas += 1
            salida.append(("muerte_racha" if self.kda[1] >= 5 and self.muertes_seguidas >= 2 else "muerte", {}))
        # si en el mismo segundo hubo kill + multikill, basta con el multikill
        if any(t in ("doble", "triple", "cuadra", "penta") for t, _ in salida):
            salida = [(t, d) for t, d in salida if t != "kill"]
        for t, d in salida:
            self.resumen.append(f"{time.strftime('%H:%M')} {t} {d}".strip())
        return salida

    def valores(self, datos: dict) -> dict:
        k, d, a = self.kda
        return {"campeon": self.campeon or "campeón", "k": k, "d": d, "a": a,
                "victima": datos.get("victima") or "ese", "asesino": datos.get("asesino") or "alguien"}

    def frase(self, tipo: str, datos: dict) -> str | None:
        """Elige entre sus frases de siempre y las que fue inventando ella (las que te gustaron, más seguido)."""
        plantilla = elegir_plantilla(tipo)
        if not plantilla:
            return None
        ultima_dicha.update(tipo=tipo, plantilla=plantilla, texto="", t=time.time())
        try:
            texto = plantilla.format(**self.valores(datos))
        except (KeyError, IndexError, ValueError):
            texto = re.sub(r"\{[^}]*\}", "", plantilla)
        ultima_dicha["texto"] = texto
        return texto

    def guardar(self, resultado: str):
        try:
            datos = json.loads(HISTORIAL.read_text(encoding="utf-8")) if HISTORIAL.exists() else []
        except Exception:
            datos = []
        datos.append({"fecha": time.strftime("%Y-%m-%d %H:%M"), "campeon": self.campeon, "kda": self.kda,
                      "resultado": resultado, "minutos": round((time.time() - self.empezo) / 60)})
        HISTORIAL.parent.mkdir(exist_ok=True)
        HISTORIAL.write_text(json.dumps(datos[-50:], ensure_ascii=False, indent=1), encoding="utf-8")


def partidas_anteriores(n: int = 5) -> list[dict]:
    try:
        return json.loads(HISTORIAL.read_text(encoding="utf-8"))[-n:]
    except Exception:
        return []


def debe_hablar(tipo: str, nivel: str) -> bool:
    if nivel == "todo":
        return True
    if tipo in GRANDES or tipo in ("muerte_racha", "doble"):
        return True
    return random.random() < PROBABILIDAD_IMPORTANTE.get(tipo, 0.5)


# ------------------------------------------------------------------
#  Cómo va la partida (para contestar "¿quién va con más kills?", "¿a qué minuto salió el Barón?"...)
# ------------------------------------------------------------------

EQUIPO_NOMBRE = {"ORDER": "azul", "CHAOS": "rojo"}
DRAGONES = {"Fire": "infernal (fuego)", "Water": "oceánico (agua)", "Air": "de nubes (aire)", "Earth": "de montaña (tierra)",
            "Hextech": "hextech", "Chemtech": "quimtech", "Elder": "ANCESTRAL"}


def _mmss(segundos) -> str:
    s = int(float(segundos or 0))
    return f"{s // 60}:{s % 60:02d}"


def _estado_texto(p: "Partida") -> str:
    d = _get("allgamedata", 1.5)
    t = d.get("gameData", {}).get("gameTime", 0)
    jugadores = d.get("allPlayers", [])
    equipo_de = {}
    for j in jugadores:
        for n in _nombres(j):
            equipo_de[n] = j.get("team", "")

    def equipo_txt(eq):
        base = EQUIPO_NOMBRE.get(eq, eq)
        return f"{base}{' (el de tu humano)' if eq == p.equipo_nombre else ' (enemigo)'}"

    def de_quien(nombre):
        n = (nombre or "").lower()
        eq = equipo_de.get(n) or ("ORDER" if "t100" in n else "CHAOS" if "t200" in n else "")
        return equipo_txt(eq) if eq else "?"

    lineas = [f"Tiempo de partida: {_mmss(t)} (modo {d.get('gameData', {}).get('gameMode', '')})."]
    kills_eq = {}
    filas = []
    for j in jugadores:
        s = j.get("scores", {})
        k, m, a = s.get("kills", 0), s.get("deaths", 0), s.get("assists", 0)
        eq = j.get("team", "")
        kills_eq[eq] = kills_eq.get(eq, 0) + k
        nombre = j.get("riotIdGameName") or j.get("summonerName", "").split("#")[0]
        soy = bool(_nombres(j) & p.yo)
        estado = f", MUERTO (revive en {int(j.get('respawnTimer', 0))} s)" if j.get("isDead") else ""
        filas.append((eq, k, f"- {nombre}{' (TU HUMANO)' if soy else ''}: {j.get('championName', '')} nivel {j.get('level', '?')}, "
                          f"KDA {k}/{m}/{a}, {s.get('creepScore', 0)} de farm{estado}"))
    for eq in ("ORDER", "CHAOS"):
        lineas.append(f"Equipo {equipo_txt(eq)} — {kills_eq.get(eq, 0)} kills en total:")
        lineas += [f for e, _, f in sorted(filas, key=lambda x: -x[1]) if e == eq]
    if filas:
        mas = max(jugadores, key=lambda j: j.get("scores", {}).get("kills", 0))
        lineas.append(f"Quien va con más kills de toda la partida: {mas.get('riotIdGameName') or mas.get('summonerName')} "
                      f"({mas.get('championName')}, {mas.get('scores', {}).get('kills', 0)}).")

    objetivos, torres = [], {"ORDER": 0, "CHAOS": 0}
    proximo = {}
    for e in d.get("events", {}).get("Events", []):
        n, cuando = e.get("EventName"), e.get("EventTime", 0)
        robado = " (ROBADO)" if str(e.get("Stolen", "False")).lower() == "true" else ""
        if n == "DragonKill":
            tipo = DRAGONES.get(e.get("DragonType", ""), e.get("DragonType", ""))
            objetivos.append(f"{_mmss(cuando)} dragón {tipo} para el equipo {de_quien(e.get('KillerName'))}{robado}")
            proximo["dragón"] = cuando + (360 if e.get("DragonType") == "Elder" else 300)
        elif n == "BaronKill":
            objetivos.append(f"{_mmss(cuando)} Barón Nashor para el equipo {de_quien(e.get('KillerName'))}{robado}")
            proximo["Barón"] = cuando + 360
        elif n == "HeraldKill":
            objetivos.append(f"{_mmss(cuando)} Heraldo para el equipo {de_quien(e.get('KillerName'))}{robado}")
        elif n in ("HordeKill", "VoidgrubKill"):
            objetivos.append(f"{_mmss(cuando)} larvas del vacío para el equipo {de_quien(e.get('KillerName'))}")
        elif "atakhan" in (n or "").lower():
            objetivos.append(f"{_mmss(cuando)} Atakhan para el equipo {de_quien(e.get('KillerName'))}")
        elif n == "TurretKilled":
            muerta = e.get("TurretKilled", "")
            dueno = "ORDER" if "_T1_" in muerta else "CHAOS" if "_T2_" in muerta else ""
            if dueno:
                torres[dueno] += 1
        elif n == "InhibKilled":
            objetivos.append(f"{_mmss(cuando)} inhibidor destruido por el equipo {de_quien(e.get('KillerName'))}")
        elif n == "FirstBlood":
            objetivos.append(f"{_mmss(cuando)} primera sangre: {e.get('Recipient', '')}")
        elif n == "Ace":
            objetivos.append(f"{_mmss(cuando)} ace del equipo {equipo_txt(e.get('AcingTeam', ''))}")
        elif n == "Multikill" and int(e.get("KillStreak", 0)) >= 3:
            nombre = {3: "triple", 4: "cuádruple", 5: "PENTA"}.get(int(e.get("KillStreak", 0)), "")
            objetivos.append(f"{_mmss(cuando)} {nombre} kill de {e.get('KillerName', '')}")
    lineas.append("Objetivos y momentos (minuto:segundo de partida): " + ("; ".join(objetivos) if objetivos else "ninguno todavía") + ".")
    lineas.append(f"Torres perdidas: equipo de tu humano {torres.get(p.equipo_nombre, 0)}, enemigo "
                  f"{torres.get('CHAOS' if p.equipo_nombre == 'ORDER' else 'ORDER', 0)}.")
    for que, cuando in proximo.items():
        if cuando > t:
            lineas.append(f"El {que} vuelve a aparecer aprox. a los {_mmss(cuando)} (en {_mmss(cuando - t)}).")
        else:
            lineas.append(f"El {que} ya debería estar disponible (reapareció aprox. a los {_mmss(cuando)}).")
    yo = d.get("activePlayer", {})
    if yo:
        lineas.append(f"Tu humano tiene {int(yo.get('currentGold', 0))} de oro y es nivel {yo.get('level', '?')}.")
    return "\n".join(lineas)


def estado_para_capri(p: "Partida") -> str:
    """Nota para el cerebro con TODO lo que pasa en la partida, con datos exactos."""
    try:
        return ("[Partida en vivo] Tu humano está jugando League AHORA y tú ves la partida por la API del juego. Datos "
                "exactos de este momento (si te pregunta algo de la partida, contesta con ESTOS datos, corto y a tu "
                "estilo; no inventes nada que no esté aquí; los tiempos son minuto:segundo de partida):\n"
                + _estado_texto(p))
    except Exception as e:
        return f"[Partida en vivo] Tu humano está jugando League, pero ahora no pudiste leer los datos ({type(e).__name__})."


# ------------------------------------------------------------------
#  Sus propias frases: las inventa después de cada partida y aprende cuáles te gustan
# ------------------------------------------------------------------

_recientes: deque = deque(maxlen=20)          # para no repetir la misma frase seguido
ultima_dicha = {"tipo": "", "plantilla": "", "texto": "", "t": 0.0}
CAMPOS = {"campeon", "k", "d", "a", "victima", "asesino"}
TIPOS_A_APRENDER = ["kill", "muerte", "muerte_racha", "first_blood", "doble", "triple", "ace_nuestro", "ace_ellos",
                    "dragon_nuestro", "dragon_ellos", "baron_nuestro", "baron_ellos", "robo", "robo_ellos", "inicio"]


def aprendidas() -> dict:
    try:
        return json.loads(APRENDIDAS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _guardar_aprendidas(datos: dict):
    APRENDIDAS.parent.mkdir(exist_ok=True)
    APRENDIDAS.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")


def elegir_plantilla(tipo: str) -> str | None:
    base = [(f, 1.0) for f in FRASES.get(tipo, [])]
    propias = [(x["t"], max(0.2, 1.6 + 0.6 * x.get("puntos", 0))) for x in aprendidas().get(tipo, [])
               if x.get("puntos", 0) > -3]
    todas = [(f, w) for f, w in base + propias if f not in _recientes] or base + propias
    if not todas:
        return None
    elegida = random.choices([f for f, _ in todas], weights=[w for _, w in todas])[0]
    _recientes.append(elegida)
    return elegida


def limpiar_plantilla(t: str) -> str | None:
    t = re.sub(r"\s+", " ", str(t)).strip(" \"'-")
    t = re.sub(r"\[[^\]]*\]|\*[^*]*\*", "", t).strip()       # nada de [narraciones] ni *acciones*
    if not (8 <= len(t) <= 160):
        return None
    for campo in re.findall(r"\{([^}]*)\}", t):
        if campo not in CAMPOS:
            t = t.replace("{" + campo + "}", "")
    return t.strip() or None


def agregar_aprendidas(nuevas: dict, maximo_por_tipo: int = 30) -> int:
    datos = aprendidas()
    agregadas = 0
    for tipo, frases in (nuevas or {}).items():
        if tipo not in FRASES or not isinstance(frases, list):
            continue
        actuales = datos.setdefault(tipo, [])
        ya = {x["t"].lower() for x in actuales} | {f.lower() for f in FRASES[tipo]}
        for f in frases[:3]:
            limpia = limpiar_plantilla(f)
            if limpia and limpia.lower() not in ya:
                actuales.append({"t": limpia, "puntos": 0, "creada": time.strftime("%Y-%m-%d")})
                ya.add(limpia.lower())
                agregadas += 1
        # si ya son muchas, se van las que menos te gustaron
        actuales.sort(key=lambda x: (x.get("puntos", 0), x.get("creada", "")), reverse=True)
        del actuales[maximo_por_tipo:]
    _guardar_aprendidas(datos)
    return agregadas


def calificar_ultima(puntos: int) -> str | None:
    """El usuario se rió (o le dijo que fue malísima) justo después de una frase: aprende de eso."""
    if not ultima_dicha["plantilla"] or time.time() - ultima_dicha["t"] > 30:
        return None
    datos = aprendidas()
    tipo, plantilla = ultima_dicha["tipo"], ultima_dicha["plantilla"]
    for x in datos.get(tipo, []):
        if x["t"] == plantilla:
            x["puntos"] = x.get("puntos", 0) + puntos
            break
    else:
        if puntos > 0 and tipo in FRASES and plantilla not in FRASES[tipo]:
            datos.setdefault(tipo, []).append({"t": plantilla, "puntos": puntos, "creada": time.strftime("%Y-%m-%d")})
    _guardar_aprendidas(datos)
    ultima_dicha["plantilla"] = ""
    return tipo


RE_LE_GUSTO = re.compile(r"\b(?:ja(?:ja)+|je(?:je)+|js(?:js)+|xd+|buena|buenisima|me mate|me muero|jajaj\w*|"
                         r"que risa|me encanto|esa estuvo buena|crack)\b", re.I)
RE_NO_LE_GUSTO = re.compile(r"\b(?:que aburrid\w*|no da risa|mala esa|siempre dices lo mismo|otra vez lo mismo|"
                            r"te repites|que fome|que cringe|cringe|no me gusto)\b", re.I)
