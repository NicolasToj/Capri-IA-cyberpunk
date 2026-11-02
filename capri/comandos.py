"""
Comandos que Capri entiende por voz o por chat ("Capri, cállate", "Capri, usa la voz ligera"...).
Solo se activan si la frase es claramente una orden, al principio y corta.
"""
import re
import time
import random
import unicodedata

PREFIJO = r"^(?:(?:oye|ey|hey|porfa|por favor|ya|ahora|eh)\s+)*(?:capri\s+)?(?:(?:oye|porfa|por favor|ya|ahora)\s+)*"
SUFIJO = r"(?:\s+(?:por favor|porfa|ya|ahora|ahorita|un rato|plis|pls|ok))*$"

# (acción, patrón de la orden). El orden importa: lo más específico primero.
ORDENES = [
    ("voz_ligera", r"(?:(?:usa|pon|ponte|cambia a|cambiate a|activa|pasa a)\s+)?(?:la\s+|tu\s+)?voz\s+(?:ligera|liviana|rapida)"),
    ("voz_xtts", r"(?:(?:usa|pon|ponte|cambia a|cambiate a|activa|pasa a)\s+)?(?:la\s+|tu\s+)?voz\s+(?:con emocion|normal|pesada|xtts|buena)"),
    ("voz_nitida", r"(?:(?:usa|pon|ponte|cambia a|cambiate a|activa|pasa a)\s+)?(?:la\s+|tu\s+)?voz\s+(?:nitida|clara|de microsoft|online|en linea)"),
    ("voz_privada", r"(?:(?:usa|pon|ponte|cambia a|cambiate a|activa|pasa a)\s+)?(?:la\s+|tu\s+)?voz\s+(?:privada|local|offline)|modo privado"),
    ("volumen_fijar", r"(?:pon(?:te)?|deja|ajusta)?\s*(?:el\s+|tu\s+)?volumen\s+(?:al?\s+|en\s+)?\d{1,3}(?:\s*(?:%|por ciento))?"),
    ("volumen_bajar", r"(?:baja(?:te)?|bajale|bajate|menos)\s+(?:a\s+)?(?:el\s+|tu\s+|la\s+)?(?:volumen|voz)|habla mas (?:bajo|despacio|suave)|mas bajo"),
    ("volumen_subir", r"(?:sube(?:te)?|subele|mas)\s+(?:a\s+)?(?:el\s+|tu\s+|la\s+)?(?:volumen|voz)|habla mas (?:alto|fuerte)|mas alto"),
    ("ventana_completa", r"(?:(?:abre|pon|ponte|abrete|muestra)\s+(?:en\s+)?(?:la\s+|tu\s+)?)?ventana\s+(?:completa|grande)|agrandate"),
    ("ventana_abrir", r"despliega(?:te)?|desplegate|(?:abre|muestra)\s+(?:la\s+|tu\s+)?(?:ventana|cuadro|terminal|consola)|abrete"),
    ("ventana_cerrar", r"escondete|ocultate|repliega(?:te)?|minimiza(?:te)?|(?:cierra|esconde|oculta|quita)\s+(?:la\s+|tu\s+)?(?:ventana|cuadro|terminal|consola)"),
    ("venir", r"(?:ven|vente|veni)\s+(?:aqui|aca|para aca|conmigo|a mi lado)"),
    ("mover_monitor", r"(?:ve|vete|muevete|pasate|pasa|anda|cambiate|vuela|salta|mudate)\s+(?:te\s+)?(?:al|a la|a|para el|para la|en el|en la)\s+"
                      r"(?:monitor|pantalla)\s+(?:\d|uno|dos|tres|cuatro|izquierd[oa]|derech[oa]|principal|del medio|central)"),
    ("identificar", r"(?:identifica|muestra|numera)\s+(?:los\s+|mis\s+)?(?:monitores|pantallas)"),
    ("voz_auto", r"(?:(?:usa|pon|ponte|cambia a|cambiate a|activa|pasa a)\s+)?(?:la\s+|tu\s+)?voz\s+(?:automatica|auto)"),
    ("voz_off", r"(?:no hables|modo silencio|solo (?:escribe|texto|por chat)|deja de usar (?:tu |la )?voz|apaga (?:tu |la )?voz)"),
    ("voz_on", r"(?:vuelve a hablar|habla otra vez|activa (?:tu |la )?voz|usa (?:tu |la )?voz|prende (?:tu |la )?voz)"),
    ("discord_entrar", r"(?:entra|entras|entrale|ingresa|ingresas|unete|unes|metete|conectate|conecta|ven|vente|anda|ve|acompaname)\s+(?:al|a|en|a mi|en mi)\s+(?:la\s+)?(?:canal\s+(?:de\s+)?)?(?:discord|disco|llamada)"),
    ("discord_salir", r"(?:sal(?:te)?|vete|desconectate|salte|abandona)\s+(?:del|de|de la|de mi)\s+(?:canal\s+(?:de\s+)?)?(?:discord|disco|llamada)"),
    ("discord_off", r"(?:deja de escuchar|no escuches|apaga|desactiva)\s+(?:el\s+)?discord"),
    ("discord_on", r"(?:escucha|activa|prende|vuelve a escuchar)\s+(?:el\s+)?discord"),
    ("indicador_off", r"(?:oculta|quita|apaga|esconde|desactiva)\s+(?:el\s+|la\s+|tu\s+)?(?:indicador|pastilla|pastillita)"),
    ("indicador_on", r"(?:muestra|pon|activa|prende|ensena)\s+(?:el\s+|la\s+|tu\s+)?(?:indicador|pastilla|pastillita)"),
    ("revisar", r"(?:revisa|diagnostica|chequea|checa|analiza)\s+(?:tu\s+|el\s+)?(?:sistema|diagnostico|codigo)|(?:haz(?:te)?|corre)\s+(?:un\s+)?(?:autodiagnostico|diagnostico)"),
    ("respaldar", r"(?:haz|crea|guarda|saca)\s+(?:un\s+|una\s+)?(?:respaldo|backup|copia de seguridad)"),
    ("reiniciar", r"(?:reiniciate|reinicia|rebootea(?:te)?|reinicio)"),
    ("apagar", r"(?:apagate|apaga(?:te)? ya|desconectate|shutdown)"),
    ("callar", r"(?:callate|silencio|shh+|basta|para de hablar|deja de hablar|ya callate)"),
]
_COMPILADAS = [(accion, re.compile(PREFIJO + f"(?:{patron})" + SUFIJO)) for accion, patron in ORDENES]

SI = re.compile(r"^(?:capri\s+)?(?:si|dale|confirmo|hazlo|ok|okay|claro|de una|afirmativo|si seguro|seguro)\b")
NO = re.compile(r"^(?:capri\s+)?(?:no|nel|cancela|mejor no|espera|nop)\b")

CALLARSE = [
    "Okis, me callo... pero que conste que tenía algo genial que decir 😤",
    "Hmph. Silencio total. Disfrútalo mientras dure.",
    "Ya, ya. Boca cerrada. Bueno, no tengo boca, pero entiendes.",
    "Muteada. Qué grosero, humano. 🙄",
]

_pendiente = {"accion": None, "hasta": 0.0}


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFD", texto.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")     # sin tildes
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\b(?:c|k|g)a(?:p|pp|b)r(?:i|y|ie|ee|e)s?\b", "capri", t)   # Kapri, Cabri, Capry... = Capri
    return re.sub(r"\s+", " ", t).strip()


RE_DISCORD_ENTRAR = re.compile(r"\b(?:entra|entrale|unete|metete|conectate|ven|vente|anda|ingresa)\s+(?:al|a|en)\s+"
                               r"(?:mi\s+|la\s+|el\s+)?(?:canal\s+(?:de\s+(?:voz\s+(?:de\s+|del\s+)?)?)?|"
                               r"llamada\s+(?:de\s+|del\s+)?)?(?:discord|disco)\b")
RE_DISCORD_SALIR = re.compile(r"\b(?:sal(?:te)?|vete|desconectate|salte|abandona)\s+(?:del|de)\s+(?:la\s+|mi\s+)?"
                              r"(?:canal\s+(?:de\s+)?|llamada\s+(?:de\s+|del\s+)?)?(?:discord|disco)\b")


def detectar(texto: str) -> str | None:
    """Devuelve la acción si la frase es una orden clara; si no, None."""
    t = normalizar(texto)
    # Discord: aunque la frase traiga más cosas ("Capri, entra al Discord que están hablando de ti")
    if t and len(t.split()) <= 16 and not re.search(r"\babr[eiao]", t):
        if RE_DISCORD_SALIR.search(t):
            return "discord_salir"
        if RE_DISCORD_ENTRAR.search(t):
            return "discord_entrar"
    if not t or len(t.split()) > 9:
        return None
    for accion, patron in _COMPILADAS:
        if patron.match(t):
            return accion
    return None


def pedir_confirmacion(accion: str, segundos: int = 45):
    _pendiente.update(accion=accion, hasta=time.time() + segundos)


def respuesta_a_confirmacion(texto: str) -> tuple[str | None, bool | None]:
    """Si había algo esperando confirmación: (acción, True=sí / False=no / None=habló de otra cosa)."""
    accion = _pendiente["accion"]
    if not accion:
        return None, None
    if time.time() > _pendiente["hasta"]:
        _pendiente["accion"] = None
        return None, None
    t = normalizar(texto)
    _pendiente["accion"] = None
    if SI.match(t):
        return accion, True
    if NO.match(t):
        return accion, False
    return accion, None


def frase_para_callarse() -> str:
    return random.choice(CALLARSE)
