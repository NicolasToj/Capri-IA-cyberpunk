"""
Capri en la bandeja de Windows (junto al reloj).
Un solo acceso directo: si está apagada, la prende; si ya está prendida, abre el chat.
Clic en el icono = abrir chat. Clic derecho = menú.
"""
import os
import sys
import time
import threading
import subprocess
import webbrowser
from pathlib import Path

CARPETA = Path(__file__).resolve().parent
os.chdir(CARPETA)
sys.path.insert(0, str(CARPETA))

import servidor  # noqa: E402  (también redirige los logs a datos/capricorn.log)
import nucleo    # noqa: E402
import control   # noqa: E402
import actividad  # noqa: E402
import escritorio  # noqa: E402
import uvicorn   # noqa: E402
import httpx     # noqa: E402

PUERTO = servidor.PUERTO
URL_LOCAL = f"http://localhost:{PUERTO}/?t={servidor.TOKEN}"
CLAVE_INICIO = r"Software\Microsoft\Windows\CurrentVersion\Run"
NOMBRE_INICIO = "Capri"
LANZADOR = CARPETA / "Capri.vbs"
ICONO_ICO = nucleo.DATOS / "capri.ico"


# ============================================================
#  Motor: el servidor corriendo en un hilo
# ============================================================

class Motor:
    def __init__(self):
        self.server = None
        self.hilo = None

    @property
    def activo(self) -> bool:
        return self.hilo is not None and self.hilo.is_alive()

    def iniciar(self):
        if self.activo:
            return
        config = uvicorn.Config(servidor.app, host="0.0.0.0", port=PUERTO, log_level="warning")
        self.server = uvicorn.Server(config)
        self.hilo = threading.Thread(target=self.server.run, daemon=True)
        self.hilo.start()
        for _ in range(900):  # espera hasta 90 s (la primera vez optimiza Ollama y eso tarda)
            if self.server.started or not self.hilo.is_alive():
                break
            time.sleep(0.1)

    def detener(self):
        if self.server:
            self.server.should_exit = True
        if self.hilo:
            self.hilo.join(timeout=10)
        self.server, self.hilo = None, None

    def reiniciar(self):
        self.detener()
        self.iniciar()


# ============================================================
#  Utilidades de Windows
# ============================================================

def _crear_icono():
    from PIL import Image, ImageDraw
    png = CARPETA / "web" / "icono.png"
    if png.exists():
        try:
            img = Image.open(png).convert("RGBA")
            try:
                img.save(ICONO_ICO, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
            except Exception:
                pass
            return img.resize((64, 64), Image.LANCZOS)
        except Exception:
            pass
    img = Image.new("RGBA", (64, 64), (11, 11, 16, 255))
    d = ImageDraw.Draw(img)
    d.polygon([(32, 8), (54, 22), (48, 50), (16, 50), (10, 22)], outline=(255, 46, 77, 255), width=3)
    d.polygon([(32, 8), (32, 30), (54, 22)], fill=(255, 46, 77, 220))
    d.polygon([(32, 30), (10, 22), (16, 50)], fill=(255, 46, 77, 120))
    d.polygon([(32, 30), (48, 50), (16, 50)], fill=(255, 46, 77, 70))
    d.ellipse([29, 27, 35, 33], fill=(255, 255, 255, 255))
    try:
        img.save(ICONO_ICO, sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    except Exception:
        pass
    return img


def _link_celular() -> str | None:
    for nombre, ip in servidor._ips():
        if "Tailscale" in nombre:
            return f"http://{ip}:{PUERTO}/?t={servidor.TOKEN}"
    return None


def _copiar(texto: str):
    subprocess.run("clip", input=texto.encode("utf-16-le"), shell=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _inicio_activo() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLAVE_INICIO) as k:
            winreg.QueryValueEx(k, NOMBRE_INICIO)
            return True
    except (OSError, ImportError):
        return False


def _cambiar_inicio(activar: bool):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLAVE_INICIO, 0, winreg.KEY_SET_VALUE) as k:
        if activar:
            winreg.SetValueEx(k, NOMBRE_INICIO, 0, winreg.REG_SZ, f'wscript.exe "{LANZADOR}" --inicio')
        else:
            try:
                winreg.DeleteValue(k, NOMBRE_INICIO)
            except OSError:
                pass


def _acceso_directo_escritorio() -> bool:
    ps = (
        "$d=[Environment]::GetFolderPath('Desktop');"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(\"$d\\Capri.lnk\");"
        "$s.TargetPath='wscript.exe';"
        f"$s.Arguments='\"{LANZADOR}\"';"
        f"$s.WorkingDirectory='{CARPETA}';"
        f"$s.IconLocation='{ICONO_ICO}';"
        "$s.Description='Capri';$s.Save()"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode == 0


# ============================================================
#  Voz y oídos (opcionales: solo si se instaló instalar_voz.bat)
# ============================================================

def _voz_instalada() -> bool:
    import importlib.util
    base = all(importlib.util.find_spec(m) for m in ("faster_whisper", "sounddevice", "pynput"))
    if not base:
        return False
    from voz import MotorXTTS, MotorLigero, MotorNitido
    return MotorXTTS.instalado() or MotorLigero.instalado() or MotorNitido.instalado()


def modo_voz() -> str:
    return nucleo.get_estado("cfg_motor", "auto")


def preguntar_a_capri(texto: str) -> tuple[str, str, bool]:
    r = httpx.post(f"http://127.0.0.1:{PUERTO}/chat", headers={"x-token": servidor.TOKEN},
                   json={"mensaje": texto, "dispositivo": "voz"}, timeout=180)
    r.raise_for_status()
    datos = r.json()
    if datos.get("hablado"):
        return datos["respuesta"], datos.get("emocion", ""), None   # ya la está diciendo mientras pensaba
    return datos["respuesta"], datos.get("emocion", ""), bool(datos.get("callar"))


def despertar_sentidos(icon=None):
    """Carga la voz y los oídos en segundo plano (tarda un rato la primera vez)."""
    if not _voz_instalada():
        return
    from voz import Voz
    from oidos import Oidos

    voz = Voz(leer_modo=modo_voz, leer_cfg=nucleo.get_estado)
    servidor.VOZ = voz
    # Si está en una llamada de Discord, habla allá (todos la oyen, tú también)
    import discordia
    voz.destino_externo = lambda audio, sr: servidor.cfg("cfg_discord_voz") and discordia.hablar(audio, sr)
    voz.al_callar = discordia.callar
    if voz.cargar():
        if icon:
            icon.notify(f"Ya tengo voz ({voz.describir()}). Mantén F9 para hablarme.", "Capri")
    else:
        nucleo.avisar("error", "voz", voz.error)

    def comando(texto: str):
        print(f"[oidos] usuario: {texto}")
        try:
            respuesta, emocion, callar = preguntar_a_capri(texto)
            if callar is None:
                pass
            elif not callar and servidor.cfg("cfg_voz") and voz.estado == "lista":
                voz.hablar(respuesta, emocion)
            else:
                actividad.terminar("pensando")
        except Exception as e:
            actividad.poner("inactivo")
            nucleo.avisar("error", "oidos", f"No pude responder lo que escuché: {e}")

    def discord(texto: str):
        nucleo.oir("discord", texto)

    oidos = Oidos(voz=voz, al_escuchar_comando=comando, al_escuchar_discord=discord,
                  estado_cfg=lambda clave, defecto="1": servidor.cfg(clave, defecto))
    servidor.OIDOS = oidos
    if not oidos.cargar():
        nucleo.avisar("error", "oidos", oidos.error)
    elif servidor.cfg("cfg_discord") and not oidos.discord_activo:
        nucleo.avisar("info", "oidos", f"No encontré '{oidos.discord}' (VB-Cable). No puedo escuchar Discord todavía.")


# ============================================================
#  Bandeja
# ============================================================

def _responde() -> bool:
    """¿La Capri que ocupa el puerto está viva de verdad?"""
    for _ in range(3):
        try:
            if httpx.get(f"http://127.0.0.1:{PUERTO}/manifest.webmanifest", timeout=4).status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def _cerrar_capri_zombi():
    yo = os.getpid()
    try:
        import psutil
        for p in psutil.process_iter(["pid", "cmdline"]):
            linea = " ".join(p.info["cmdline"] or []).lower()
            if p.info["pid"] != yo and "python" in linea and ("capri.pyw" in linea or "servidor.py" in linea):
                p.kill()
        return
    except ImportError:
        pass
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*.exe' -and $_.ProcessId -ne "
                    f"{yo} -and ($_.CommandLine -like '*servidor.py*' -or $_.CommandLine -like '*capri.pyw*') }} | "
                    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                   capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _mensaje_windows(texto: str, titulo: str = "Capri"):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, texto, titulo, 0x40)
    except Exception:
        print(f"[{titulo}] {texto}")


def main():
    al_iniciar_windows = "--inicio" in sys.argv

    # Si ya está prendida, solo abre el chat. Pero si la que está prendida no responde
    # (quedó "zombi" de un apagado o reinicio que se trabó), la cierra y arranca de nuevo.
    if servidor._puerto_ocupado():
        if _responde():
            if not al_iniciar_windows:
                webbrowser.open(URL_LOCAL)
            return
        _cerrar_capri_zombi()
        for _ in range(20):
            if not servidor._puerto_ocupado():
                break
            time.sleep(0.5)

    motor = Motor()
    motor.iniciar()
    if not motor.activo:
        _mensaje_windows("No pude despertar. Abre iniciar.bat para ver el error.", "Capri no pudo iniciar")
        return
    if not al_iniciar_windows:
        webbrowser.open(URL_LOCAL)        # así siempre ves que despertó

    estado_icono = {"icono": None}

    def apagar_todo():
        # Primero se apaga el servidor (así el puerto queda libre aunque algo se trabe después)
        motor.detener()
        if servidor.VOZ:
            servidor.VOZ.callar()
        if servidor.OIDOS:
            servidor.OIDOS.cerrar()
        if estado_icono["icono"] is not None:
            try:
                estado_icono["icono"].stop()
            except Exception:
                pass

    control.AL_APAGAR = apagar_todo
    # El ojo flotante + el cuadro tipo terminal (o la pastillita si el ojo está apagado)
    escritorio.iniciar(servidor.TOKEN, PUERTO, nucleo.get_estado, lambda: servidor.OIDOS,
                       lambda: webbrowser.open(URL_LOCAL))

    try:
        import pystray
        from pystray import Menu, MenuItem as Item
    except Exception as e:
        # Sin icono igual funciona: todo se maneja desde el chat (panel 🛡)
        nucleo.avisar("alerta", "icono", f"No pude mostrar el icono junto al reloj ({e}). "
                                         "Ejecuta actualizar.bat. Mientras tanto, apágame o reiníciame desde el panel Sistema del chat.")
        despertar_sentidos(None)
        while True:
            time.sleep(5)

    imagen = _crear_icono()
    ultimo_aviso = {"id": max([a["id"] for a in nucleo.listar_avisos(1)] or [0])}

    def abrir(icon, item=None):
        webbrowser.open(URL_LOCAL)

    def copiar_celular(icon, item):
        link = _link_celular()
        if link:
            _copiar(link)
            icon.notify("Link del celular copiado. Pégatelo por WhatsApp y ábrelo en Chrome.", "Capri")
        else:
            icon.notify("No encontré Tailscale. ¿Está abierto y con sesión iniciada?", "Capri")

    def reiniciar(icon, item):
        icon.title = "Capri · reiniciando..."
        motor.reiniciar()
        icon.title = "Capri · despierta" if motor.activo else "Capri · no pudo iniciar"
        icon.notify("Lista otra vez ¡bzzt!" if motor.activo else "No pude reiniciar. Revisa datos/capricorn.log", "Capri")

    def alternar_inicio(icon, item):
        try:
            _cambiar_inicio(not _inicio_activo())
        except Exception as e:
            icon.notify(f"No pude cambiar el inicio automático: {e}", "Capri")

    def crear_acceso(icon, item):
        ok = _acceso_directo_escritorio()
        icon.notify("Acceso directo creado en el escritorio." if ok else "No pude crear el acceso directo.", "Capri")

    def abrir_carpeta(icon, item):
        os.startfile(CARPETA)

    def interruptor(clave):
        def cambiar(icon, item):
            nucleo.set_estado(clave, "0" if servidor.cfg(clave) else "1")
            if clave == "cfg_voz" and servidor.VOZ and not servidor.cfg(clave):
                servidor.VOZ.callar()
        return cambiar

    def marcado(clave):
        return lambda item: servidor.cfg(clave)

    def elegir_motor(modo):
        def cambiar(icon, item):
            nucleo.set_estado("cfg_motor", modo)
            icon.notify({"auto": "Voz automática: con emoción normalmente, ligera cuando juegas.",
                         "xtts": "Voz con emoción. Puede tardar unos segundos en cargar.",
                         "ligera": "Voz ligera. En un minuto suelto la GPU.",
                         "nitida": "Voz nítida: el texto de lo que digo pasa por Microsoft."}[modo], "Capri")
        return cambiar

    def motor_es(modo):
        return lambda item: modo_voz() == modo

    def sentidos_listos(item) -> bool:
        return servidor.VOZ is not None and servidor.VOZ.estado == "lista"

    def callar(icon, item):
        if servidor.VOZ:
            servidor.VOZ.callar()

    def probar_voz(icon, item):
        if servidor.VOZ and servidor.VOZ.estado == "lista":
            from voz import FRASES_PRUEBA
            for emocion in list(servidor.VOZ.latentes)[:4]:
                servidor.VOZ.hablar(FRASES_PRUEBA.get(emocion, "Hola, soy Capri."), emocion)
        else:
            estado = servidor.VOZ.error if servidor.VOZ else "La voz no está instalada (instalar_voz.bat)."
            icon.notify(estado or "Mi voz todavía está cargando...", "Capri")

    def apagar(icon, item):
        icon.title = "Capri · apagando..."
        apagar_todo()

    def vigilar(icon):
        """Avisa con una notificación de Windows si el autodiagnóstico encuentra algo grave."""
        icon.visible = True
        if not al_iniciar_windows:
            icon.notify("Estoy aquí junto al reloj. Si no me ves, busca en la flechita ^.", "Capri despertó")
        threading.Thread(target=despertar_sentidos, args=(icon,), daemon=True, name="sentidos").start()
        while icon.visible:
            time.sleep(60)
            try:
                nuevos = [a for a in nucleo.listar_avisos(10)
                          if a["id"] > ultimo_aviso["id"] and a["nivel"] in ("alerta", "error")]
                if nuevos:
                    ultimo_aviso["id"] = max(a["id"] for a in nuevos)
                    icon.notify(nuevos[0]["texto"][:200], "Capri detectó un problema")
                if not motor.activo:
                    icon.title = "Capri · se cayó, usa Reiniciar"
            except Exception:
                pass

    menu = Menu(
        Item("Abrir chat", abrir, default=True),
        Item("Copiar link para el celular", copiar_celular),
        Menu.SEPARATOR,
        Item("Hablar en voz alta", interruptor("cfg_voz"), checked=marcado("cfg_voz")),
        Item("Tipo de voz", Menu(
            Item("Automática (ligera al jugar)", elegir_motor("auto"), checked=motor_es("auto"), radio=True),
            Item("Con emoción (XTTS, pesada)", elegir_motor("xtts"), checked=motor_es("xtts"), radio=True),
            Item("Ligera (Kokoro + RVC)", elegir_motor("ligera"), checked=motor_es("ligera"), radio=True),
            Item("Nítida (Microsoft + RVC, por internet)", elegir_motor("nitida"), checked=motor_es("nitida"), radio=True),
        )),
        Item("Decir en voz alta lo que le escribo", interruptor("cfg_voz_chat"), checked=marcado("cfg_voz_chat")),
        Item("Escuchar cuando digo \"Capri\"", interruptor("cfg_nombre"), checked=marcado("cfg_nombre")),
        Item("Escuchar Discord", interruptor("cfg_discord"), checked=marcado("cfg_discord")),
        Item("Mostrar indicador en pantalla", interruptor("cfg_indicador"), checked=marcado("cfg_indicador")),
        Item("Callarla ahora", callar, enabled=sentidos_listos),
        Item("Probar su voz", probar_voz),
        Menu.SEPARATOR,
        Item("Reiniciar", reiniciar),
        Item("Iniciar con Windows", alternar_inicio, checked=lambda item: _inicio_activo()),
        Item("Crear acceso directo en el escritorio", crear_acceso),
        Item("Abrir carpeta de Capri", abrir_carpeta),
        Menu.SEPARATOR,
        Item("Apagar Capri", apagar),
    )
    titulo = "Capri · despierta" if motor.activo else "Capri · no pudo iniciar"
    try:
        icono = pystray.Icon("Capri", imagen, titulo, menu)
        estado_icono["icono"] = icono
        icono.run(setup=vigilar)
    except Exception as e:
        nucleo.avisar("alerta", "icono", f"El icono junto al reloj falló ({e}). "
                                         "Sigo funcionando: apágame o reiníciame desde el panel Sistema del chat.")
        despertar_sentidos(None)
        while True:
            time.sleep(5)
    # El icono se cerró (Apagar Capri): terminar el proceso por completo
    os._exit(0)


if __name__ == "__main__":
    main()
