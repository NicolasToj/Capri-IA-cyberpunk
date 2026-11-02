"""
Rendimiento de Capri: que use lo menos posible y no le quite potencia a tus juegos.

- Ollama optimizado (flash attention + memoria de conversación comprimida): el cerebro ocupa menos GPU.
- Prioridad baja: Windows siempre prefiere tu juego antes que a Capri.
- Modo juego: con un juego en pantalla completa usa un cerebro chico y suelta el grande.
- Al apagarse descarga sus modelos de la GPU (no se quedan ocupando memoria).
- Limpieza: muestra qué está pesando en tu PC y modelos que no usa, para borrarlos si quieres.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

OLLAMA = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
MODELO_JUEGO = os.getenv("MODELO_JUEGO", "qwen2.5:3b")
AJUSTES_OLLAMA = {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

estado = {"juego_modelo": "sin revisar", "ollama_optimizado": None}
_cache_juego = {"t": 0.0, "v": False}


# ------------------------------------------------------------------
#  ¿Estás jugando?
# ------------------------------------------------------------------

# Juegos que se detectan aunque no estén en pantalla completa (LoL en ventana sin bordes, etc.)
JUEGOS = {"league of legends.exe", "valorant-win64-shipping.exe", "cs2.exe", "fortniteclient-win64-shipping.exe",
          "gta5.exe", "cyberpunk2077.exe", "eldenring.exe", "r5apex.exe", "overwatch.exe", "rocketleague.exe",
          "minecraft.windows.exe", "javaw.exe", "robloxplayerbeta.exe", "genshinimpact.exe", "dota2.exe",
          "starrail.exe", "zenlesszonezero.exe", "marvel-win64-shipping.exe", "deadlock.exe", "tft.exe"}
_cache_proc = {"t": 0.0, "v": False}


def jugando_proceso() -> bool:
    """¿Hay un juego conocido corriendo? (se revisa como mucho cada 10 s; es barato)."""
    if time.time() - _cache_proc["t"] > 10:
        v = False
        try:
            import psutil
            extra = {n.strip().lower() for n in os.getenv("JUEGOS_EXTRA", "").split(",") if n.strip()}
            for p in psutil.process_iter(["name"]):
                if (p.info["name"] or "").lower() in JUEGOS | extra:
                    v = True
                    break
        except Exception:
            pass
        _cache_proc.update(t=time.time(), v=v)
    return _cache_proc["v"]


NAVEGADORES = {"chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "opera_gx.exe", "brave.exe", "vivaldi.exe",
               "vlc.exe", "mpc-hc64.exe", "potplayermini64.exe", "obs64.exe", "explorer.exe"}


def _al_frente_es_navegador() -> bool:
    """Un video de YouTube en pantalla completa no es un juego."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import psutil
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(), ctypes.byref(pid))
        return psutil.Process(pid.value).name().lower() in NAVEGADORES
    except Exception:
        return False


def en_juego() -> bool:
    """Estás JUGANDO: un juego en pantalla completa al frente (no basta con tener el Riot Client abierto).
    Se revisa como mucho cada 5 s."""
    if time.time() - _cache_juego["t"] > 5:
        try:
            from voz import app_en_pantalla_completa
            _cache_juego["v"] = app_en_pantalla_completa() and not _al_frente_es_navegador()
        except Exception:
            _cache_juego["v"] = False
        _cache_juego["t"] = time.time()
    return _cache_juego["v"]


# ------------------------------------------------------------------
#  Prioridad baja
# ------------------------------------------------------------------

def prioridad_baja():
    """Capri usa lo que sobra: si estás jugando, Windows le da preferencia al juego."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        BELOW_NORMAL = 0x00004000
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), BELOW_NORMAL)
    except Exception as e:
        print(f"[rendimiento] prioridad: {e}")


# ------------------------------------------------------------------
#  Ollama optimizado
# ------------------------------------------------------------------

def _leer_variable(nombre: str) -> str:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, nombre)[0])
    except OSError:
        return ""


def _poner_variable(nombre: str, valor: str):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, nombre, 0, winreg.REG_SZ, valor)


def _avisar_cambio_de_entorno():
    try:
        import ctypes
        HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x1A, 0x2
        ctypes.windll.user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
                                                 SMTO_ABORTIFHUNG, 3000, None)
    except Exception:
        pass


def _exe_ollama() -> Path | None:
    for base in (os.getenv("LOCALAPPDATA", ""), os.getenv("ProgramFiles", "")):
        for ruta in (Path(base) / "Programs" / "Ollama" / "ollama app.exe", Path(base) / "Ollama" / "ollama app.exe"):
            if base and ruta.exists():
                return ruta
    return None


def _ollama_responde() -> bool:
    try:
        return httpx.get(f"{OLLAMA}/api/version", timeout=2).status_code == 200
    except Exception:
        return False


def optimizar_ollama() -> str:
    """Activa flash attention y la caché comprimida (una sola vez) y reinicia Ollama para que lo use.
    Devuelve un texto para el aviso, o "" si ya estaba."""
    if sys.platform != "win32":
        return ""
    faltan = {k: v for k, v in AJUSTES_OLLAMA.items() if _leer_variable(k) != v}
    if not faltan:
        estado["ollama_optimizado"] = True
        return ""
    for k, v in faltan.items():
        _poner_variable(k, v)
        os.environ[k] = v
    _avisar_cambio_de_entorno()
    exe = _exe_ollama()
    if exe is None:
        estado["ollama_optimizado"] = False
        return ("Activé la optimización de Ollama, pero no encontré Ollama para reiniciarlo: "
                "ciérralo desde la bandeja y ábrelo de nuevo.")
    # Reiniciar Ollama para que tome los ajustes nuevos
    for proceso in ("ollama app.exe", "ollama.exe"):
        subprocess.run(["taskkill", "/IM", proceso, "/F"], capture_output=True, creationflags=SIN_VENTANA)
    time.sleep(2)
    entorno = {**os.environ, **AJUSTES_OLLAMA}
    subprocess.Popen([str(exe)], env=entorno, creationflags=SIN_VENTANA | getattr(subprocess, "DETACHED_PROCESS", 0))
    for _ in range(30):
        if _ollama_responde():
            break
        time.sleep(1)
    estado["ollama_optimizado"] = True
    return "Optimicé Ollama (flash attention + memoria comprimida): mi cerebro ahora ocupa menos GPU."


# ------------------------------------------------------------------
#  Modelos: cerebro de juego, descargar de la GPU, limpieza
# ------------------------------------------------------------------

def modelos_instalados() -> list[dict]:
    try:
        return httpx.get(f"{OLLAMA}/api/tags", timeout=10).json().get("models", [])
    except Exception:
        return []


def _tiene(modelos: list[dict], nombre: str) -> bool:
    nombres = {m.get("name", "") for m in modelos} | {m.get("model", "") for m in modelos}
    return nombre in nombres or f"{nombre}:latest" in nombres


def preparar_cerebro_de_juego() -> bool:
    """Descarga el cerebro chico para jugar (una vez, unos 2 GB)."""
    if _tiene(modelos_instalados(), MODELO_JUEGO):
        estado["juego_modelo"] = "listo"
        return True
    estado["juego_modelo"] = "descargando"
    try:
        r = httpx.post(f"{OLLAMA}/api/pull", json={"model": MODELO_JUEGO, "stream": False}, timeout=None)
        r.raise_for_status()
        estado["juego_modelo"] = "listo"
        return True
    except Exception as e:
        estado["juego_modelo"] = f"error: {e}"
        return False


def cerebro_para_ahora(normal: str, activado: bool) -> str:
    """El cerebro que conviene usar: el chico si estás jugando (y ya está descargado)."""
    if activado and estado["juego_modelo"] == "listo" and en_juego():
        return MODELO_JUEGO
    return normal


def soltar_modelo(nombre: str):
    """Descarga un modelo de la GPU ya mismo (no lo borra del disco)."""
    try:
        httpx.post(f"{OLLAMA}/api/generate", json={"model": nombre, "keep_alive": 0}, timeout=15)
    except Exception:
        pass


def soltar_todo():
    """Al apagarse Capri: que no quede nada suyo ocupando la GPU."""
    try:
        cargados = httpx.get(f"{OLLAMA}/api/ps", timeout=5).json().get("models", [])
    except Exception:
        return
    for m in cargados:
        soltar_modelo(m.get("name") or m.get("model", ""))


def borrar_modelo(nombre: str):
    r = httpx.request("DELETE", f"{OLLAMA}/api/delete", json={"model": nombre}, timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(r.text[:200])


# ------------------------------------------------------------------
#  Qué está pesando en el PC (para el panel)
# ------------------------------------------------------------------

def _inicio_de_windows() -> list[dict]:
    """Programas que arrancan solos con Windows (solo los de tu usuario se pueden quitar desde aquí)."""
    if sys.platform != "win32":
        return []
    import winreg
    salida = []
    for raiz, nombre_raiz, editable in ((winreg.HKEY_CURRENT_USER, "usuario", True),
                                        (winreg.HKEY_LOCAL_MACHINE, "equipo", False)):
        try:
            with winreg.OpenKey(raiz, r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
                i = 0
                while True:
                    try:
                        nombre, valor, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    salida.append({"nombre": nombre, "comando": str(valor)[:160], "donde": nombre_raiz,
                                   "quitable": editable and nombre != "Capri"})
                    i += 1
        except OSError:
            pass
    carpeta = Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    if carpeta.exists():
        for f in carpeta.iterdir():
            if f.suffix.lower() in (".lnk", ".bat", ".cmd", ".vbs", ".exe"):
                salida.append({"nombre": f.stem, "comando": str(f), "donde": "carpeta inicio", "quitable": True})
    return salida


def quitar_del_inicio(nombre: str, donde: str, respaldo: Path):
    """Lo saca del arranque de Windows pero guarda cómo era, por si lo quieres devolver."""
    previos = json.loads(respaldo.read_text(encoding="utf-8")) if respaldo.exists() else []
    if donde == "usuario":
        import winreg
        clave = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, clave, 0, winreg.KEY_ALL_ACCESS) as k:
            valor = winreg.QueryValueEx(k, nombre)[0]
            previos.append({"nombre": nombre, "donde": donde, "valor": valor, "fecha": time.strftime("%Y-%m-%d %H:%M")})
            winreg.DeleteValue(k, nombre)
    elif donde == "carpeta inicio":
        carpeta = Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        archivo = next((f for f in carpeta.iterdir() if f.stem == nombre), None)
        if archivo is None:
            raise FileNotFoundError(nombre)
        guardado = respaldo.parent / "inicio_quitado"
        guardado.mkdir(exist_ok=True)
        archivo.replace(guardado / archivo.name)
        previos.append({"nombre": nombre, "donde": donde, "valor": str(guardado / archivo.name),
                        "fecha": time.strftime("%Y-%m-%d %H:%M")})
    else:
        raise PermissionError("Ese se quita desde el Administrador de tareas → Aplicaciones de arranque.")
    respaldo.write_text(json.dumps(previos, ensure_ascii=False, indent=1), encoding="utf-8")


def procesos_pesados(n: int = 8) -> list[dict]:
    try:
        import psutil
    except ImportError:
        return []
    procs = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            procs.append({"pid": p.info["pid"], "nombre": p.info["name"] or "?",
                          "ram_mb": round((p.info["memory_info"].rss if p.info["memory_info"] else 0) / 2**20)})
        except Exception:
            continue
    # agrupar por nombre (Chrome tiene 30 procesos)
    grupos: dict[str, dict] = {}
    for p in procs:
        g = grupos.setdefault(p["nombre"], {"nombre": p["nombre"], "ram_mb": 0, "procesos": 0})
        g["ram_mb"] += p["ram_mb"]
        g["procesos"] += 1
    return sorted(grupos.values(), key=lambda g: g["ram_mb"], reverse=True)[:n]


def capris_viejas() -> list[int]:
    """Otras copias de Capri que quedaron colgadas (gastan RAM y GPU sin que lo sepas)."""
    try:
        import psutil
    except ImportError:
        return []
    yo = os.getpid()
    padre = os.getppid()
    viejas = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            linea = " ".join(p.info["cmdline"] or []).lower()
            if p.info["pid"] not in (yo, padre) and ("capri.pyw" in linea or "servidor.py" in linea) \
                    and "python" in linea:
                viejas.append(p.info["pid"])
        except Exception:
            continue
    return viejas


def cerrar_capris_viejas() -> int:
    import psutil
    n = 0
    for pid in capris_viejas():
        try:
            psutil.Process(pid).kill()
            n += 1
        except Exception:
            pass
    return n


def resumen(usados: set[str]) -> dict:
    """Todo lo que muestra el panel de rendimiento."""
    modelos = modelos_instalados()
    lista = []
    for m in modelos:
        nombre = m.get("name") or m.get("model", "")
        base = nombre.removesuffix(":latest")
        lista.append({"nombre": nombre, "gb": round(m.get("size", 0) / 2**30, 1),
                      "lo_usa": nombre in usados or base in usados})
    try:
        cargados = httpx.get(f"{OLLAMA}/api/ps", timeout=5).json().get("models", [])
        en_gpu = [{"nombre": m.get("name", ""), "gb_gpu": round(m.get("size_vram", 0) / 2**30, 1)} for m in cargados]
    except Exception:
        en_gpu = []
    ram_libre = None
    try:
        import psutil
        ram_libre = round(psutil.virtual_memory().available / 2**30, 1)
    except Exception:
        pass
    return {"modelos": lista, "en_gpu": en_gpu, "pesados": procesos_pesados(), "inicio": _inicio_de_windows(),
            "capris_viejas": len(capris_viejas()), "ram_libre_gb": ram_libre, "jugando": en_juego(),
            "ollama_optimizado": estado["ollama_optimizado"], "cerebro_juego": estado["juego_modelo"],
            "modelo_juego": MODELO_JUEGO}
