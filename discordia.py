"""
Capri en Discord (bot): arranca el bot de Node.js (discord_bot/) y habla con él.

- "Capri, entra al Discord": el bot entra al canal de voz donde estás tú.
- Escucha a cada persona por separado y le manda a Capri el audio con el NOMBRE de quien habló.
- Capri lo transcribe en tu PC (Whisper) y lo recuerda solo unos minutos (nunca se guarda).
- "Capri, sal del Discord": se va. Si te vas del canal, ella también.

Necesita: Node.js instalado y, en .env (o en 🛡), DISCORD_BOT_TOKEN y DISCORD_USUARIO.
"""
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import httpx

CARPETA = Path(__file__).resolve().parent
BOT = CARPETA / "discord_bot"
PUERTO_BOT = int(os.getenv("PUERTO_BOT", "8765"))
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

estado = {"estado": "apagado", "detalle": ""}   # apagado | sin configurar | instalando | listo | error
_proceso = {"p": None, "puerto": 8000, "token_capri": ""}


def _npm() -> str | None:
    return shutil.which("npm.cmd") or shutil.which("npm")


def configurado() -> bool:
    return bool(os.getenv("DISCORD_BOT_TOKEN", "").strip())


def guardar_config(token: str | None, usuario: str | None):
    """Escribe DISCORD_BOT_TOKEN / DISCORD_USUARIO en .env (solo en tu PC)."""
    env = CARPETA / ".env"
    lineas = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    for clave, valor in (("DISCORD_BOT_TOKEN", token), ("DISCORD_USUARIO", usuario)):
        if valor is None or (clave == "DISCORD_USUARIO" and not valor.strip()):
            continue                     # un usuario vacío no borra el que ya estaba
        valor = valor.strip()
        lineas = [l for l in lineas if not re.match(rf"\s*{clave}\s*=", l)]
        lineas.append(f"{clave}={valor}")
        os.environ[clave] = valor
    env.write_text("\n".join(lineas) + "\n", encoding="utf-8")


_opciones = {"leer_texto": True}


def iniciar(puerto_capri: int, token_capri: str, leer_texto: bool | None = None):
    """Arranca el bot (instala sus librerías la primera vez). Se llama en segundo plano."""
    _proceso.update(puerto=puerto_capri, token_capri=token_capri)
    if leer_texto is not None:
        _opciones["leer_texto"] = leer_texto
    detener()
    if not configurado():
        estado.update(estado="sin configurar", detalle="Falta el token del bot (🛡 → Discord)")
        return
    node = shutil.which("node")
    if not node:
        estado.update(estado="error", detalle="No encontré Node.js. Instálalo desde nodejs.org (LTS) y reinicia a Capri.")
        return
    if not (BOT / "node_modules" / "@discordjs" / "voice").exists():
        npm = _npm()
        if not npm:
            estado.update(estado="error", detalle="Tengo Node.js pero no npm. Reinstala Node.js.")
            return
        estado.update(estado="instalando", detalle="Instalando las librerías del bot (solo la primera vez)...")
        r = subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=BOT, capture_output=True, text=True,
                           creationflags=SIN_VENTANA)
        if r.returncode != 0:
            estado.update(estado="error", detalle="npm install falló: " + (r.stderr or r.stdout)[-300:])
            return
    _matar_bots_viejos()
    entorno = {**os.environ, "CAPRI_PID": str(os.getpid()), "DISCORD_USUARIO": os.getenv("DISCORD_USUARIO", "").strip(),
               "DISCORD_TEXTO": "1" if _opciones["leer_texto"] else "0",
               "CAPRI_PUERTO": str(puerto_capri), "CAPRI_TOKEN": token_capri,
               "PUERTO_BOT": str(PUERTO_BOT)}
    log = open(CARPETA / "datos" / "discord.log", "a", encoding="utf-8")
    _proceso["p"] = subprocess.Popen([node, "bot.js"], cwd=BOT, env=entorno, stdout=log, stderr=log,
                                     creationflags=SIN_VENTANA)
    estado.update(estado="listo", detalle="Bot conectado. Di \"Capri, entra al Discord\" cuando estés en un canal.")


def _matar_bots_viejos():
    """Bots que quedaron vivos de una Capri anterior (al actualizar/reiniciar): ocupaban el puerto,
    contestaban \"conectado\" y no entraban, o hacían que todo se oyera dos veces."""
    try:
        import psutil
    except Exception:
        return
    carpeta = str(BOT).lower()
    for p in psutil.process_iter(["name", "cmdline", "cwd"]):
        try:
            if "node" not in (p.info["name"] or "").lower():
                continue
            linea = " ".join(p.info["cmdline"] or []).lower()
            if "bot.js" in linea and (carpeta in linea or (p.info["cwd"] or "").lower() == carpeta):
                print(f"[discord] cierro un bot viejo que seguía vivo (pid {p.pid})")
                p.kill()
        except Exception:
            continue


def iniciar_en_fondo(puerto_capri: int, token_capri: str, leer_texto: bool | None = None):
    threading.Thread(target=iniciar, args=(puerto_capri, token_capri, leer_texto), daemon=True, name="discord").start()


def detener():
    p = _proceso.get("p")
    if p and p.poll() is None:
        try:
            httpx.get(f"http://127.0.0.1:{PUERTO_BOT}/salir", timeout=3)
        except Exception:
            pass
        p.terminate()
    _proceso["p"] = None
    if estado["estado"] == "listo":
        estado.update(estado="apagado", detalle="")


def _pedir(ruta: str) -> dict:
    p = _proceso.get("p")
    if not p or p.poll() is not None:
        if p is not None and estado["estado"] == "listo":
            ultima = ""
            try:
                lineas = (CARPETA / "datos" / "discord.log").read_text(encoding="utf-8", errors="ignore").strip().splitlines()
                ultima = lineas[-1][-200:] if lineas else ""
            except Exception:
                pass
            estado.update(estado="error", detalle="El bot se cerró. " + ultima)
        raise RuntimeError(estado["detalle"] or "el bot de Discord no está corriendo")
    return httpx.get(f"http://127.0.0.1:{PUERTO_BOT}{ruta}", timeout=30).json()


def entrar() -> dict:
    return _pedir("/entrar")


def salir() -> dict:
    return _pedir("/salir")


def info() -> dict:
    p = _proceso.get("p")
    if p is not None and p.poll() is not None and estado["estado"] == "listo":
        try:
            _pedir("/estado")
        except Exception:
            pass
    datos = dict(estado)
    try:
        datos.update(bot=_pedir("/estado"))
    except Exception:
        pass
    datos["usuario"] = os.getenv("DISCORD_USUARIO", "").strip()
    datos["tiene_token"] = configurado()
    return datos


def quienes() -> dict:
    """Quiénes están en la llamada (la de Capri, o la del usuario)."""
    p = _proceso.get("p")
    if not p or p.poll() is not None:
        return {"ok": False}
    try:
        return httpx.get(f"http://127.0.0.1:{PUERTO_BOT}/quienes", timeout=4).json()
    except Exception:
        return {"ok": False}


def en_llamada() -> bool:
    p = _proceso.get("p")
    if not p or p.poll() is not None:
        return False
    try:
        return bool(httpx.get(f"http://127.0.0.1:{PUERTO_BOT}/estado", timeout=2).json().get("canal"))
    except Exception:
        return False


def corriendo() -> bool:
    p = _proceso.get("p")
    return bool(p and p.poll() is None)


def hablar(audio, sr: int) -> bool:
    """Manda una frase de Capri a la llamada (48 kHz estéreo). False si no está en una llamada."""
    if not corriendo():
        return False
    import numpy as np
    audio = np.asarray(audio, dtype=np.float32)
    if sr != 48000 and len(audio):
        n = int(len(audio) * 48000 / sr)
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    estereo = np.repeat(pcm, 2).tobytes()
    try:
        return bool(httpx.post(f"http://127.0.0.1:{PUERTO_BOT}/hablar", content=estereo, timeout=10).json().get("ok"))
    except Exception:
        return False


def callar():
    if corriendo():
        try:
            httpx.get(f"http://127.0.0.1:{PUERTO_BOT}/callar", timeout=3)
        except Exception:
            pass


def leer(canal: str = "", cuantos: int = 20) -> dict:
    return httpx.get(f"http://127.0.0.1:{PUERTO_BOT}/leer", params={"canal": canal, "n": cuantos}, timeout=20).json()


RE_LEER = re.compile(r"\b(?:lee(?:me)?|leeme|revisa|checa|que (?:escribieron|dicen|pusieron|mandaron))\b.{0,40}?"
                     r"(?:mensajes?|chat|canal|discord|escribieron|dicen|pusieron|mandaron)"
                     r"(?:.{0,25}?(?:de|del|en|el canal)\s+#?([\w-]+(?:\s[\w-]+)?))?")


def entender_lectura(texto: str) -> dict | None:
    """'Capri, lee los mensajes de general' / '¿qué escribieron en el chat?' / 'lee el discord'."""
    import unicodedata
    t = unicodedata.normalize("NFD", texto.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[¿?¡!,.]", " ", t)
    if not re.search(r"discord|mensaje|chat|escribieron|\bcanal\b", t):
        return None
    m = RE_LEER.search(t)
    if not m:
        return None
    canal = (m.group(1) or "").strip()
    if canal in ("discord", "la llamada", "llamada", "aqui", "ahi", "el", "la"):
        canal = ""
    return {"canal": canal}
