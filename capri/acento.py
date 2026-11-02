"""
Acento japonés para la voz de Capri.

Español con acento japonés = el español pasado por los sonidos que existen en japonés:
  - la L se vuelve R suave ("hola" -> "hora")
  - no hay consonantes sueltas: se les pega una vocal ("trabajo" -> "torabajo", "el" -> "eru");
    la S final se deja tal cual para que no suene a "-asu" todo el rato
  - la U es sin redondear, la F suena entre F y J, "si" suena "shi"
  - nada de la Z/C española (ceceo): siempre S

Niveles (cfg_acento):
  latino  -> español latino normal (sin ceceo)
  suave   -> R en vez de L y vocal al final de las palabras
  fuerte  -> todo lo anterior + rompe los grupos de consonantes (el más japonés)

Para la voz ligera (Kokoro) se trabaja sobre fonemas, así la voz japonesa los lee como suyos.
Para la voz con emoción (XTTS) se reescribe el texto para que lo lea así.
"""
import re

NIVELES = ("latino", "suave", "fuerte")

# ------------------------------------------------------------------
#  Fonemas (voz ligera)
# ------------------------------------------------------------------
VOCALES_F = set("aeioɯ")
NASALES_F = set("nmŋɲ")

_CAMBIOS_F = [            # fonema del español -> fonema japonés
    ("tʃ", "ʨ"), ("ɪ", "i"), ("ʊ", "ɯ"), ("ɛ", "e"), ("ɔ", "o"), ("β", "b"), ("ð", "d"), ("ɣ", "ɡ"), ("x", "h"),
    ("ʝ", "j"), ("ʎ", "j"), ("θ", "s"), ("ʃ", "ɕ"), ("f", "ɸ"), ("u", "ɯ"), ("r", "ɾ"),
    ("l", "ɾ"), ("v", "b"), ("z", "s"), ("g", "ɡ"),
]


def _palabra_fonemas(p: str, nivel: str) -> str:
    for a, b in _CAMBIOS_F:
        p = p.replace(a, b)
    p = re.sub("ɾ+", "ɾ", p)
    p = re.sub(r"s(?=i|j)", "ɕ", p)          # si -> shi
    p = re.sub(r"ɕj", "ɕ", p)
    p = re.sub(r"h(?=i)", "ç", p)            # ji -> hi japonés
    p = re.sub(r"ɸ(?=ɯ)", "ɸ", p)
    p = p.replace("tɯ", "ʦɯ") if nivel == "fuerte" else p

    salida = []
    for i, c in enumerate(p):
        sig = p[i + 1] if i + 1 < len(p) else ""
        ant = salida[-1] if salida else ""
        # semivocal al final de un diptongo ("hay", "auto") -> vocal
        if c in "jw" and ant in VOCALES_F and sig not in VOCALES_F:
            salida.append("i" if c == "j" else "ɯ")
            continue
        salida.append(c)
        if c in VOCALES_F or c in "jw":
            continue
        if sig in VOCALES_F or sig in ("j", "w"):
            continue
        # consonante sin vocal detrás
        if c in NASALES_F:
            salida[-1] = "ɴ" if not sig else ("m" if sig in "pbm" else "ɴ")
            continue
        final = not sig
        if final and c == "s":          # la S final se queda S: nada de "estásu"
            continue
        if final or nivel == "fuerte":
            salida.append("o" if c in "td" else "ɯ")
    return "".join(salida)


def fonemas_japoneses(ipa: str, nivel: str = "fuerte") -> str:
    """Convierte los fonemas de espeak (es-419) a fonemas con acento japonés."""
    if nivel not in ("suave", "fuerte"):
        return ipa.replace("θ", "s")
    ipa = ipa.replace("ˈ", "").replace("ˌ", "").replace("ː", "")
    return re.sub(r"[^\s,.;:!?¿¡\"()—…]+", lambda m: _palabra_fonemas(m.group(0), nivel), ipa)


# ------------------------------------------------------------------
#  Texto (voz con emoción, XTTS)
# ------------------------------------------------------------------
VOCALES_T = set("aeiouáéíóúü")
LETRA = r"[a-záéíóúüñ]+"


def _palabra_texto(p: str, nivel: str) -> str:
    # sin ceceo, en todos los niveles
    p = re.sub(r"c(?=[eiéí])", "s", p).replace("z", "s")
    if nivel == "latino":
        return p
    p = p.replace("qu", "k").replace("ll", "y").replace("rr", "r").replace("l", "r").replace("v", "b")
    p = re.sub(r"c(?!h)", "k", p).replace("x", "ks").replace("ch", "\x00")
    p = re.sub(r"h", "", p).replace("\x00", "ch")
    if p.endswith("y") and len(p) > 1:
        p = p[:-1] + "i"

    salida = []
    i = 0
    while i < len(p):
        c = p[i]
        if p.startswith("ch", i):
            salida.append("ch")
            i += 2
            continue
        salida.append(c)
        sig = p[i + 1] if i + 1 < len(p) else ""
        i += 1
        if c in VOCALES_T or c == "ñ" or c == "y" or sig in VOCALES_T or (c == "g" and sig == "u"):
            continue
        if c in "nm":
            continue
        if c == "s" and sig == "":      # la S final se queda S: nada de "estásu"
            continue
        if not sig or nivel == "fuerte":
            salida.append("o" if c in "td" else "u")
    return "".join(salida)


def texto_japones(texto: str, nivel: str = "fuerte") -> str:
    """Reescribe el texto en español para que se lea con acento japonés."""
    if nivel not in NIVELES:
        nivel = "fuerte"

    def cambiar(m):
        palabra = m.group(0)
        nueva = _palabra_texto(palabra.lower(), nivel)
        return nueva.capitalize() if palabra[:1].isupper() else nueva

    return re.sub(LETRA, cambiar, texto, flags=re.IGNORECASE)


if __name__ == "__main__":
    prueba = "Hola humano, ¿qué estás haciendo? Necesito ayuda con la cerveza y el trabajo, ¡de veras!"
    for n in NIVELES:
        print(n, "->", texto_japones(prueba, n))
