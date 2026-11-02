"""
Autodiagnóstico de Capri.
Vigila su propia carpeta y su salud. NO es un antivirus: es una primera alarma
para enterarte si algo tocó su código o si algo se rompió.
"""
import hashlib
import json
import shutil
from datetime import datetime

import nucleo

CARPETA = nucleo.CARPETA
HUELLAS = nucleo.DATOS / "huellas.json"

# Carpetas que cambian solas y no se vigilan
IGNORAR = {"venv", ".venv", "datos", "respaldos", "__pycache__", ".git", "node_modules"}
# Archivos que pueden ejecutar código: si aparece uno nuevo, es alerta
EJECUTABLES = {".py", ".pyw", ".bat", ".cmd", ".vbs", ".ps1", ".exe", ".dll", ".scr", ".js", ".jar", ".lnk", ".msi"}
# Archivos que es normal que el usuario edite a mano
EDITABLES = {"personalidad.json", ".env"}
MIN_DISCO_GB = 5


def _archivos():
    for ruta in CARPETA.rglob("*"):
        if not ruta.is_file():
            continue
        partes = ruta.relative_to(CARPETA).parts
        if partes[0] in IGNORAR or "node_modules" in partes or ruta.name == "package-lock.json":
            continue
        yield ruta


def _hash(ruta) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(65536), b""):
            h.update(bloque)
    return h.hexdigest()


def huellas_actuales() -> dict:
    return {ruta.relative_to(CARPETA).as_posix(): _hash(ruta) for ruta in _archivos()}


def cambios_pendientes() -> list[str]:
    """Archivos que difieren de la última huella de confianza."""
    if not HUELLAS.exists():
        return []
    try:
        base = json.loads(HUELLAS.read_text(encoding="utf-8"))["archivos"]
    except Exception:
        return []
    actual = huellas_actuales()
    cambiados = [n for n in actual if n in base and actual[n] != base[n]]
    nuevos = [n for n in actual if n not in base]
    borrados = [n for n in base if n not in actual]
    return sorted(cambiados + nuevos) + [f"{n} (borrado)" for n in sorted(borrados)]


def aceptar_cambios():
    """El usuario confirma que los cambios son suyos: la versión actual pasa a ser la de confianza."""
    HUELLAS.write_text(json.dumps({"fecha": nucleo._ahora(), "archivos": huellas_actuales()}, indent=1),
                       encoding="utf-8")
    nucleo.marcar_avisos_vistos("codigo")


def revisar_codigo() -> list[tuple[str, str]]:
    if not HUELLAS.exists():
        aceptar_cambios()
        return [("info", "Guardé la huella de mi código. Desde ahora te aviso si algo lo modifica.")]

    try:
        base = json.loads(HUELLAS.read_text(encoding="utf-8"))["archivos"]
    except Exception:
        return [("alerta", "El archivo de huellas de mi código está dañado. Si no lo tocaste tú, es raro. "
                           "Revisa y toca 'Los cambios los hice yo' para regenerarlo.")]

    actual = huellas_actuales()
    problemas = []

    for nombre in sorted(actual.keys() & base.keys()):
        if actual[nombre] != base[nombre]:
            if nombre in EDITABLES:
                problemas.append(("info", f"Cambió {nombre} (normal si lo editaste tú)."))
            else:
                problemas.append(("alerta", f"Alguien modificó mi archivo {nombre}."))

    for nombre in sorted(actual.keys() - base.keys()):
        ext = "." + nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""
        if ext in EJECUTABLES:
            problemas.append(("alerta", f"Apareció un archivo ejecutable nuevo en mi carpeta: {nombre}."))
        else:
            problemas.append(("info", f"Apareció un archivo nuevo en mi carpeta: {nombre}."))

    for nombre in sorted(base.keys() - actual.keys()):
        problemas.append(("alerta", f"Desapareció mi archivo {nombre}."))

    return problemas


def revisar_memoria() -> list[tuple[str, str]]:
    try:
        r = nucleo._sql("pragma quick_check")
        estado = r[0][next(iter(r[0]))] if r else "?"
        if estado != "ok":
            return [("error", f"Mi memoria (capricorn.db) tiene daños: {estado}. Copia la carpeta datos/ como respaldo YA.")]
    except Exception as e:
        return [("error", f"No pude revisar mi memoria: {e}")]
    return []


def revisar_disco() -> list[tuple[str, str]]:
    libre = shutil.disk_usage(CARPETA).free / 1024 ** 3
    if libre < MIN_DISCO_GB:
        return [("alerta", f"Queda poco espacio en el disco ({libre:.1f} GB). Si se llena, puedo perder memoria.")]
    return []


async def revisar_cerebro() -> list[tuple[str, str]]:
    est = await nucleo.estado_ollama()
    if not est["ok"]:
        return [("error", f"Mi cerebro no responde: {est['detalle']}.")]
    gpu = await nucleo.cerebro_en_gpu()
    if gpu is not None and gpu < 90:
        return [("alerta", f"Mi cerebro solo cabe un {gpu}% en la GPU y el resto va al CPU: por eso tardo en pensar. "
                           "Pon el tipo de voz en Ligera (libera la GPU) o cierra juegos/OBS mientras hablamos.")]
    return []


def revisar_respaldo() -> list[tuple[str, str]]:
    """Avisa si el respaldo automático diario dejó de funcionar."""
    ultimo = nucleo.get_estado("ultimo_respaldo", "")
    if ultimo and (datetime.now(nucleo.ZONA) - datetime.fromisoformat(ultimo)).days >= 3:
        return [("alerta", "Mi respaldo automático no se ha hecho en 3 días o más.")]
    return []


async def diagnosticar() -> dict:
    hallazgos = []
    for revision in (revisar_codigo, revisar_memoria, revisar_disco, revisar_respaldo):
        try:
            hallazgos += revision()
        except Exception as e:
            hallazgos.append(("error", f"Falló la revisión {revision.__name__}: {e}"))
    hallazgos += await revisar_cerebro()

    for nivel, texto in hallazgos:
        origen = "codigo" if ("archivo" in texto or "huella" in texto) else "diagnostico"
        nucleo.avisar(nivel, origen, texto)

    graves = [t for n, t in hallazgos if n in ("alerta", "error")]
    nucleo.set_estado("ultimo_diagnostico", nucleo._ahora())
    return {"ok": not graves, "problemas": graves, "revisado": nucleo.get_estado("ultimo_diagnostico")}
