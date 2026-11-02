"""
Control de Capri desde el propio chat (PC o celular): apagar, reiniciar y actualizarse sola.
"""
import io
import os
import sys
import json
import time
import hashlib
import zipfile
import threading
import subprocess
import importlib.util
from datetime import datetime
from pathlib import Path

import nucleo

CARPETA = nucleo.CARPETA
RESPALDOS = CARPETA / "respaldos"
# Nunca se tocan al actualizar: su memoria, la instalación y tu configuración
PROTEGIDOS = {"datos", "venv", ".venv", "respaldos", ".env", "__pycache__", ".git", "node_modules"}
MANIFIESTO = "manifiesto.json"      # lista de archivos de cada versión (para borrar los que ya no se usan)
# Archivos de versiones viejas que ya no sirven (por si no hay manifiesto anterior)
OBSOLETOS = {"iniciar_oculto.vbs", "chat.html", "schema.sql", "README.md", "web/icono.svg"}
CARPETAS_DE_VERSION = ("voz/rvc/", "voz/muestras/")   # lo que no venga en el zip nuevo aquí, sobra
MAX_ZIP = 400 * 1024 * 1024
REQUISITOS = {                      # archivo -> módulo que indica que esa parte está instalada
    "requirements.txt": None,
    "requirements_voz.txt": "TTS",
    "requirements_ligera.txt": "kokoro_onnx",
}
VOCES_BASE = ("jf_alpha", "jf_nezumi", "jf_gongitsune", "jf_tebukuro", "ef_dora")
CONFIGURABLES = {
    "cfg_voz": ("0", "1"), "cfg_voz_chat": ("0", "1"), "cfg_nombre": ("0", "1"),
    "cfg_discord": ("0", "1"), "cfg_indicador": ("0", "1"), "cfg_motor": ("auto", "xtts", "ligera", "nitida"),
    "cfg_voz_base": VOCES_BASE, "cfg_tono": tuple(str(i) for i in range(-6, 7)),
    "cfg_acento": ("latino", "suave", "fuerte"),
    "cfg_voz_nitida": ("es-MX-DaliaNeural", "es-US-PalomaNeural", "es-CO-SalomeNeural", "es-AR-ElenaNeural"),
    "cfg_nitida_timbre": ("0", "1"), "cfg_holograma": ("apagado", "suave", "fuerte"),
    "cfg_cerebro_juego": ("0", "1"),
    "cfg_volumen": tuple(str(v) for v in range(10, 101, 10)),
    "cfg_ojo": ("0", "1"), "cfg_cuadro_modo": ("globo", "fijo", "manual"), "cfg_agente": ("0", "1"), "cfg_lol_aceptar": ("0", "1"), "cfg_lol_reacciones": ("apagado", "importante", "todo"), "cfg_ojos_en_juego": ("0", "1"), "cfg_timbre_en_juego": ("0", "1"), "cfg_discord_voz": ("0", "1"), "cfg_discord_texto": ("0", "1"), "cfg_discord_amigos": ("0", "1"), "cfg_si_voz": ("0", "1"), "cfg_interrumpir": ("0", "1"), "cfg_pasear": ("0", "1"), "cfg_monitor_vive": ("principal", "1", "2", "3", "4"),
    "cfg_monitor_mira": ("mouse", "principal", "1", "2", "3", "4", "todas"),
    "cfg_ojos": ("0", "1"), "cfg_ojos_auto": ("0", "1"), "cfg_ojos_cada": ("1", "2", "5", "10", "20"),
}
DEFECTOS = {"cfg_lol_reacciones": "importante", "cfg_ojos_en_juego": "0", "cfg_timbre_en_juego": "0", "cfg_lol_aceptar": "0", "cfg_cuadro_modo": "globo", "cfg_si_voz": "0", "cfg_motor": "nitida", "cfg_volumen": "80", "cfg_monitor_vive": "principal", "cfg_monitor_mira": "mouse", "cfg_voz_base": "jf_alpha", "cfg_tono": "0", "cfg_acento": "fuerte",
            "cfg_ojos_auto": "1", "cfg_ojos_cada": "2",
            "cfg_voz_nitida": "es-MX-DaliaNeural", "cfg_holograma": "apagado"}

AL_APAGAR = None   # la bandeja lo reemplaza para cerrar el icono, la voz y los oídos


def version() -> str:
    try:
        return json.loads((CARPETA / "cambios.json").read_text(encoding="utf-8")).get("version", "?")
    except Exception:
        return "?"


# ============================================================
#  Apagar y reiniciar
# ============================================================

def _salir():
    """Cierra todo y termina el proceso. Si algo se traba al cerrar (el micrófono a veces lo hace),
    a los 8 segundos se termina igual: así nunca queda una Capri 'zombi' ocupando el puerto."""
    def a_la_fuerza():
        time.sleep(8)
        print("[control] algo se trabó al cerrar: salgo a la fuerza")
        os._exit(0)
    threading.Thread(target=a_la_fuerza, daemon=True).start()
    try:
        if AL_APAGAR:
            AL_APAGAR()
    except Exception as e:
        print(f"[control] al apagar: {e}")
    try:
        from rendimiento import soltar_todo
        soltar_todo()                     # que no quede nada suyo en la GPU
    except Exception:
        pass
    time.sleep(0.5)
    os._exit(0)


def apagar(retraso: float = 1.0):
    print("[control] apagándome por pedido del usuario")
    threading.Timer(retraso, _salir).start()


def _comando_reinicio() -> list[str] | str:
    vbs = CARPETA / "Capri.vbs"
    if sys.platform == "win32" and vbs.exists():
        # ping = espera de ~10 s que funciona sin consola (timeout no); da tiempo a que la vieja termine
        return f'cmd /c ping -n 11 127.0.0.1 >nul & wscript.exe "{vbs}" --inicio'
    script = " ".join(f'"{a}"' for a in [sys.executable, *sys.argv])
    return ["sh", "-c", f"sleep 3; exec {script}"]


def reiniciar(retraso: float = 1.0):
    def hacer():
        comando = _comando_reinicio()
        try:
            if sys.platform == "win32":
                subprocess.Popen(comando, cwd=CARPETA, close_fds=True,
                                 creationflags=0x00000008 | 0x00000200 | 0x08000000)
            else:
                subprocess.Popen(comando, cwd=CARPETA, start_new_session=True)
        except Exception as e:
            nucleo.avisar("error", "control", f"No pude programar el reinicio: {e}")
            return
        _salir()
    print("[control] reiniciándome")
    threading.Timer(retraso, hacer).start()


# ============================================================
#  Configuración desde el chat
# ============================================================

def leer_config() -> dict:
    datos = {c: nucleo.get_estado(c, DEFECTOS.get(c, "1")) for c in CONFIGURABLES}
    datos["version"] = version()
    return datos


def cambiar_config(clave: str, valor: str):
    if clave not in CONFIGURABLES or valor not in CONFIGURABLES[clave]:
        raise ValueError("Opción no válida")
    nucleo.set_estado(clave, valor)


# ============================================================
#  Actualizarse sola con un zip
# ============================================================

def _huella(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest() if ruta.exists() else ""


def _estado(fase: str, mensaje: str, **extra):
    nucleo.set_estado("actualizacion", json.dumps({"fase": fase, "mensaje": mensaje, "hora": nucleo._ahora(), **extra},
                                                  ensure_ascii=False))
    print(f"[actualizar] {fase}: {mensaje}")


def estado_actualizacion() -> dict:
    try:
        return json.loads(nucleo.get_estado("actualizacion", "{}"))
    except json.JSONDecodeError:
        return {}


def aplicar_zip(datos: bytes) -> dict:
    """Revisa el zip, guarda copia de lo que va a cambiar y copia los archivos nuevos."""
    if len(datos) > MAX_ZIP:
        raise ValueError("El zip es demasiado grande.")
    try:
        z = zipfile.ZipFile(io.BytesIO(datos))
    except zipfile.BadZipFile:
        raise ValueError("Eso no es un archivo .zip válido.")

    nombres = [n for n in z.namelist() if not n.endswith("/")]
    raiz = None
    for n in sorted(nombres, key=len):
        if n.endswith("nucleo.py") and n.count("/") <= 1:
            raiz = n[: -len("nucleo.py")]
            break
    if raiz is None or f"{raiz}servidor.py" not in nombres:
        raise ValueError("Este zip no parece una versión de Capri (le faltan nucleo.py y servidor.py).")
    try:
        nueva = json.loads(z.read(f"{raiz}cambios.json")).get("version", "?")
    except Exception:
        nueva = "?"

    plan = []
    for n in nombres:
        if not n.startswith(raiz):
            continue
        rel = n[len(raiz):].replace("\\", "/")
        partes = Path(rel).parts
        if not partes or rel.startswith("/") or ".." in partes or ":" in partes[0]:
            continue                            # rutas peligrosas: se ignoran
        if partes[0] in PROTEGIDOS:
            continue
        plan.append((n, rel))

    cambios = []
    for n, rel in plan:
        destino = CARPETA / rel
        nuevo = z.read(n)
        if not destino.exists() or destino.read_bytes() != nuevo:
            cambios.append((rel, nuevo))
    sobran = archivos_que_sobran({rel for _, rel in plan})
    if not cambios and not sobran:
        return {"version": nueva, "cambiados": [], "borrados": [], "respaldo": None, "requisitos": []}

    # Copia de seguridad de lo que se va a reemplazar (para volver atrás si algo sale mal)
    RESPALDOS.mkdir(exist_ok=True)
    copia = RESPALDOS / f"codigo_v{version()}_{datetime.now():%Y-%m-%d_%H%M%S}.zip"
    with zipfile.ZipFile(copia, "w", zipfile.ZIP_DEFLATED) as out:
        for rel in [r for r, _ in cambios] + sobran:
            actual = CARPETA / rel
            if actual.exists():
                out.write(actual, rel)
    for viejo in sorted(RESPALDOS.glob("codigo_*.zip"))[:-5]:
        viejo.unlink()

    antes = {r: _huella(CARPETA / r) for r in REQUISITOS}
    for rel, contenido in cambios:
        destino = CARPETA / rel
        destino.parent.mkdir(parents=True, exist_ok=True)
        temporal = destino.with_name(destino.name + ".nuevo")
        temporal.write_bytes(contenido)
        os.replace(temporal, destino)
    requisitos = [r for r in REQUISITOS if _huella(CARPETA / r) != antes[r]
                  and (REQUISITOS[r] is None or importlib.util.find_spec(REQUISITOS[r]))]
    borrados = []
    for rel in sobran:                      # ya quedaron guardados en la copia de seguridad
        try:
            (CARPETA / rel).unlink()
            borrados.append(rel)
        except OSError:
            pass

    return {"version": nueva, "cambiados": [rel for rel, _ in cambios] + [f"{b} (borrado)" for b in borrados],
            "borrados": borrados, "respaldo": copia.name, "requisitos": requisitos}


def limpiar_sobrantes() -> list[str]:
    """Al despertar después de una actualización: borra los archivos suyos que la versión actual ya no
    trae (según manifiesto.json). Antes los guarda en respaldos/. Devuelve la lista de borrados."""
    try:
        actuales = set(json.loads((CARPETA / MANIFIESTO).read_text(encoding="utf-8")).get("archivos", []))
    except Exception:
        return []
    if not actuales:
        return []
    sobran = archivos_que_sobran(actuales, usar_manifiesto=False)
    if not sobran:
        return []
    RESPALDOS.mkdir(exist_ok=True)
    copia = RESPALDOS / f"codigo_sobrante_{datetime.now():%Y-%m-%d_%H%M%S}.zip"
    with zipfile.ZipFile(copia, "w", zipfile.ZIP_DEFLATED) as out:
        for rel in sobran:
            out.write(CARPETA / rel, rel)
    borrados = []
    for rel in sobran:
        try:
            (CARPETA / rel).unlink()
            borrados.append(rel)
        except OSError:
            pass
    # que el autodiagnóstico no lo tome como "desapareció un archivo"
    huellas = nucleo.DATOS / "huellas.json"
    try:
        datos = json.loads(huellas.read_text(encoding="utf-8"))
        for rel in borrados:
            datos.get("archivos", {}).pop(rel, None)
        huellas.write_text(json.dumps(datos, indent=1), encoding="utf-8")
    except Exception:
        pass
    return borrados


def archivos_que_sobran(nuevos: set[str], usar_manifiesto: bool = True) -> list[str]:
    """Archivos de Capri que la versión nueva ya no trae: código viejo, iconos, modelos o muestras reemplazados.
    Nunca toca datos/, venv/, respaldos/ ni .env, ni archivos tuyos que Capri no conoce."""
    candidatos = set(OBSOLETOS)
    if usar_manifiesto:
        try:
            candidatos |= set(json.loads((CARPETA / MANIFIESTO).read_text(encoding="utf-8")).get("archivos", []))
        except Exception:
            pass
    for carpeta in CARPETAS_DE_VERSION:
        base = CARPETA / carpeta
        if base.exists() and any(n.startswith(carpeta) for n in nuevos):
            candidatos |= {f.relative_to(CARPETA).as_posix() for f in base.rglob("*") if f.is_file()}
    sobran = []
    for rel in sorted(candidatos - nuevos):
        partes = Path(rel).parts
        if not partes or ".." in partes or partes[0] in PROTEGIDOS or "node_modules" in partes \
                or Path(rel).name == "package-lock.json":
            continue
        if (CARPETA / rel).is_file():
            sobran.append(rel)
    return sobran


def _python_consola() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        candidato = exe.with_name("python.exe")
        if candidato.exists():
            return str(candidato)
    return str(exe)


def terminar_actualizacion(resultado: dict):
    """En segundo plano: instala librerías nuevas si hacen falta y se reinicia."""
    try:
        for req in resultado.get("requisitos", []):
            _estado("instalando", f"Instalando librerías de {req} (puede tardar)...")
            r = subprocess.run([_python_consola(), "-m", "pip", "install", "-r", str(CARPETA / req)],
                               cwd=CARPETA, capture_output=True, text=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0:
                ultimo = (r.stderr or r.stdout).strip().splitlines()[-3:]
                nucleo.avisar("error", "actualizar", f"Falló pip con {req}: {' '.join(ultimo)[:300]}")
        _estado("reiniciando", f"Reiniciando en la versión {resultado.get('version', '?')}...",
                version=resultado.get("version"))
        reiniciar(1.0)
    except Exception as e:
        _estado("error", f"{type(e).__name__}: {e}")
        nucleo.avisar("error", "actualizar", f"La actualización falló: {e}")
