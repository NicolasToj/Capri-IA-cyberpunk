"""
Oídos de Capri: Whisper local (faster-whisper).

- Tecla para hablar: mantienes la tecla (F9 por defecto), hablas y la sueltas.
- Su nombre: si está activado, escucha siempre y responde cuando dices "Capri".
- Discord: escucha lo que sale por VB-Cable para saber de qué hablan tus amigos.
  Eso solo vive en la RAM unos minutos; nunca se guarda en su memoria.
"""
import os
import re
import time
import queue
import threading
from collections import deque

import numpy as np

import actividad

SR = 16000          # Whisper trabaja a 16 kHz
BLOQUE = 0.1        # segundos por bloque de audio

# Whisper a veces escribe su nombre raro: Capri, Kapri, Cabri, Capry, Caprí, Kaprie...
RE_NOMBRE = re.compile(r"\b(?:c|k)a(?:p|pp|b)r(?:i|í|y|ie)\b", re.IGNORECASE)
RELLENO_ANTES = {"oye", "hey", "ey", "eh", "a", "ver", "bueno", "ya", "y", "hola", "ah", "ok", "okey", "pues", "mira"}
PALABRAS_DE_TERCERO = {"a", "de", "con", "que", "la", "le", "por", "para", "sobre", "del", "al", "es", "esta", "tu", "mi", "su"}


def dirigido_a_capri(texto: str, solo_inicio: bool = False) -> bool:
    """¿Le hablas A ELLA? "Capri, abre YouTube" / "abre YouTube, Capri" sí; "le dije a Capri que..." no
    (así no te contesta cuando hablas de ella con otra persona)."""
    palabras = re.findall(r"[\wáéíóúñü]+", texto.lower())
    for i, w in enumerate(palabras):
        if not RE_NOMBRE.fullmatch(w):
            continue
        if i <= 3 and all(p in RELLENO_ANTES for p in palabras[:i]):
            return True                                   # al principio: "Capri, ..." / "oye Capri, ..."
        if not solo_inicio and i >= len(palabras) - 2 and (i == 0 or palabras[i - 1] not in PALABRAS_DE_TERCERO):
            return True                                   # al final: "..., Capri" / "..., Capri porfa"
    return False
# Frases que Whisper "alucina" con ruido o silencio
ALUCINACIONES = re.compile(
    r"^(gracias( por ver)?|suscr[ií]bete|subt[ií]tulos|amara\.org|\.+|¡?gracias!?|m[uú]sica)\W*$", re.IGNORECASE)


def _resamplear(audio: np.ndarray, sr_origen: int) -> np.ndarray:
    if sr_origen == SR or len(audio) == 0:
        return audio
    n = int(len(audio) * SR / sr_origen)
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


class Segmentador:
    """Detecta cuándo alguien empieza y termina de hablar (por energía, con piso de ruido adaptable)."""

    def __init__(self, al_terminar, min_voz=0.35, silencio_fin=0.8, maximo=15.0, al_crecer=None,
                 todo_el_rato=False):
        self.al_terminar = al_terminar
        self.todo_el_rato = todo_el_rato
        self.al_crecer = al_crecer          # mientras hablas: cada ~0,6 s, con lo que va (para detectar "Capri" al toque)
        self.min_bloques = int(min_voz / BLOQUE)
        self.fin_bloques = int(silencio_fin / BLOQUE)
        self.max_bloques = int(maximo / BLOQUE)
        self.piso = 0.005
        self.previo = deque(maxlen=3)   # 0.3 s antes de que empiece a hablar
        self.audio: list[np.ndarray] = []
        self.voz_seguida = 0
        self.silencio_seguido = 0
        self.grabando = False

    def reiniciar(self):
        self.audio, self.voz_seguida, self.silencio_seguido, self.grabando = [], 0, 0, False

    def alimentar(self, bloque: np.ndarray):
        rms = float(np.sqrt(np.mean(bloque ** 2))) if len(bloque) else 0.0
        es_voz = rms > max(self.piso * 3.0, 0.008)
        if not es_voz:
            self.piso = 0.95 * self.piso + 0.05 * rms   # el ruido de fondo se va aprendiendo

        if not self.grabando:
            self.previo.append(bloque)
            self.voz_seguida = self.voz_seguida + 1 if es_voz else 0
            if self.voz_seguida >= self.min_bloques:
                self.grabando = True
                self.audio = list(self.previo)
                self.silencio_seguido = 0
            return

        self.audio.append(bloque)
        if self.al_crecer and len(self.audio) % max(1, int(0.5 / BLOQUE)) == 0:
            if len(self.audio) * BLOQUE <= 3.2:
                self.al_crecer(np.concatenate(self.audio))
            elif self.todo_el_rato:
                # Antes se dejaba de revisar a los 3 s: si su propia voz (o ruido) empezó el trozo, nunca
                # notaba tu "Capri" para callarla. Ahora mira siempre los últimos 2,5 s.
                self.al_crecer(np.concatenate(self.audio[-int(2.5 / BLOQUE):]))
        self.silencio_seguido = 0 if es_voz else self.silencio_seguido + 1
        if self.silencio_seguido >= self.fin_bloques or len(self.audio) >= self.max_bloques:
            audio = np.concatenate(self.audio)
            self.reiniciar()
            self.al_terminar(audio)


class Oidos:
    def __init__(self, voz=None, al_escuchar_comando=None, al_escuchar_discord=None, estado_cfg=None):
        """
        al_escuchar_comando(texto): El usuario le habló a Capri (tecla o nombre).
        al_escuchar_discord(texto): algo que se dijo en Discord.
        estado_cfg(clave) -> bool: lee los interruptores (escuchar nombre, escuchar Discord).
        """
        self.voz = voz
        self._al_comando_real = al_escuchar_comando or (lambda t: None)
        self._comandos: queue.Queue = queue.Queue()     # órdenes en fila (las viejas se descartan)
        self.al_discord = al_escuchar_discord or (lambda t: None)
        self.cfg = estado_cfg or (lambda clave, defecto="1": True)

        self.tecla = os.getenv("TECLA_HABLAR", "f9").lower()
        self.mic = os.getenv("MICROFONO", "").strip()
        self.discord = os.getenv("DISCORD_ENTRADA", "CABLE Output").strip()
        self.modelo_nombre = os.getenv("MODELO_WHISPER", "small")
        self.dispositivo = os.getenv("WHISPER_DISPOSITIVO", "cpu").lower()

        self.estado = "apagado"
        self.error = ""
        self.discord_activo = False
        self.whisper = None
        self._trabajo: queue.Queue = queue.Queue()
        self._ptt = False
        self._ptt_audio: list[np.ndarray] = []
        self._escucha_hasta = 0.0     # después de decir "Capri" solo, escucha la siguiente frase
        # 0.9 s de silencio para cortar: si haces una pausa después de "Capri," no te corta la frase
        self._seg_mic = Segmentador(lambda a: self._trabajo.put(("nombre", a)), silencio_fin=0.9,
                                    al_crecer=lambda a: self._revisar_nombre(a, False))
        # Mientras ELLA habla: escucha aparte, por si dices "Capri" para interrumpirla
        self._seg_cortar = Segmentador(self._fin_interrupcion, silencio_fin=0.9, maximo=30.0, min_voz=0.2,
                                       al_crecer=lambda a: self._revisar_nombre(a, True), todo_el_rato=True)
        self.whisper_rapido = None        # Whisper "tiny": solo para notar su nombre al instante
        self._rapido_ocupado = threading.Lock()
        self._nombre_en_curso = False     # ya dijiste "Capri" en esta frase
        self._interrumpiendo = False
        self.ultima_vez_usuario = 0.0
        self._seg_discord = Segmentador(lambda a: self._trabajo.put(("discord", a)), silencio_fin=0.6)
        self._streams = []

    # ---------- Carga ----------

    def cargar(self) -> bool:
        self.estado = "cargando"
        try:
            from faster_whisper import WhisperModel
            import sounddevice  # noqa: F401  (solo verificar que está)
            tipo = "float16" if self.dispositivo == "cuda" else "int8"
            # Más hilos del CPU = entiende más rápido (tu Ryzen tiene 12; dejamos aire para el resto)
            hilos = int(os.getenv("WHISPER_HILOS", str(min(8, max(2, (os.cpu_count() or 4) - 2)))))
            self.whisper = WhisperModel(self.modelo_nombre, device=self.dispositivo, compute_type=tipo,
                                        cpu_threads=hilos)
            threading.Thread(target=self._trabajador, daemon=True, name="oidos").start()
            threading.Thread(target=self._despachador, daemon=True, name="oidos-ordenes").start()
            threading.Thread(target=self._cargar_rapido, daemon=True, name="oidos-rapido").start()
            self._abrir_micro()
            self._abrir_discord()
            self._escuchar_tecla()
            self.estado = "listo"
            return True
        except ImportError:
            self.estado, self.error = "error", "Los oídos no están instalados. Ejecuta instalar_voz.bat"
        except Exception as e:
            self.estado, self.error = "error", f"{type(e).__name__}: {e}"
        return False

    def _abrir_stream(self, nombre: str, callback):
        import sounddevice as sd
        from voz import buscar_dispositivo
        indice = buscar_dispositivo(nombre, "entrada") if nombre else None
        if nombre and indice is None:
            return None
        info = sd.query_devices(indice if indice is not None else sd.default.device[0])
        for sr in (SR, int(info["default_samplerate"])):
            try:
                stream = sd.InputStream(samplerate=sr, channels=1, dtype="float32", device=indice,
                                        blocksize=int(sr * BLOQUE),
                                        callback=lambda datos, n, t, s, sr=sr: callback(_resamplear(datos[:, 0].copy(), sr)))
                stream.start()
                self._streams.append(stream)
                return stream
            except Exception:
                continue
        raise RuntimeError(f"No pude abrir el dispositivo de audio '{nombre or 'micrófono por defecto'}'")

    def _abrir_micro(self):
        if self._abrir_stream(self.mic, self._bloque_micro) is None:
            raise RuntimeError(f"No encontré el micrófono '{self.mic}'. Revisa MICROFONO en .env")

    def _abrir_discord(self):
        try:
            self.discord_activo = self._abrir_stream(self.discord, self._bloque_discord) is not None
        except Exception:
            self.discord_activo = False

    # ---------- Audio entrante ----------

    def _bloque_micro(self, bloque: np.ndarray):
        # Seguro anti "se queda escuchando": si algo quedó a medias más de 12 s, se suelta
        if (self._interrumpiendo or self._nombre_en_curso) and time.time() - getattr(self, "_nombre_desde", 0) > 12:
            self._interrumpiendo = self._nombre_en_curso = False
            self._seg_cortar.reiniciar()
            actividad.terminar("escuchando")
        if self._ptt:
            self._ptt_audio.append(bloque)
            return
        # Mientras ella habla (o la estás interrumpiendo) el audio va a un detector aparte:
        # solo reacciona si dices "Capri" (así no se oye a sí misma por los parlantes)
        if self._interrumpiendo or (self.voz is not None and self.voz.hablando.is_set()):
            self._seg_mic.reiniciar()
            if self.cfg("cfg_nombre") and self.cfg("cfg_interrumpir", "1"):
                self._seg_cortar.alimentar(bloque)
            return
        if self.cfg("cfg_nombre") or time.time() < self._escucha_hasta:
            self._seg_mic.alimentar(bloque)

    # ---------- Detectar "Capri" al instante ----------

    def _cargar_rapido(self):
        try:
            from faster_whisper import WhisperModel
            self.whisper_rapido = WhisperModel(os.getenv("WHISPER_RAPIDO", "tiny"), device="cpu",
                                               compute_type="int8", cpu_threads=2)
        except Exception as e:
            print(f"[oidos] sin detector rápido de nombre: {e}")

    def _dice_nombre(self, audio: np.ndarray, interrumpe: bool = False) -> bool:
        if self.whisper_rapido is None:
            return False
        if interrumpe:
            audio = audio[-int(SR * 3):]          # solo lo último: lo de antes puede ser su propia voz o ruido
        segs, _ = self.whisper_rapido.transcribe(audio, language="es", beam_size=1, without_timestamps=True,
                                                 initial_prompt="Capri", condition_on_previous_text=False,
                                                 vad_filter=False)
        texto = " ".join(s.text for s in segs)
        if interrumpe:
            if not RE_NOMBRE.search(texto):                   # para callarla basta con que digas "Capri"
                return False
        elif not dirigido_a_capri(texto, solo_inicio=True):   # solo si la frase EMPIEZA llamándola
            return False
        # ¿lo dijo ella misma? (lo que está diciendo ahora tiene su nombre)
        propio = getattr(self.voz, "frase_actual", "") if self.voz is not None else ""
        return not (propio and RE_NOMBRE.search(propio) and self.voz.hablando.is_set())

    def _revisar_nombre(self, audio: np.ndarray, interrumpe: bool):
        """Mientras hablas: si ya se oye "Capri", reacciona sin esperar a que termines."""
        if (self._nombre_en_curso and not interrumpe) or (interrumpe and self._interrumpiendo):
            return
        if not self._rapido_ocupado.acquire(blocking=False):
            return                                           # el anterior todavía está revisando

        def revisar():
            try:
                if not self._dice_nombre(audio, interrumpe):
                    return
                self._nombre_desde = time.time()
                if interrumpe:
                    self._interrumpiendo = True
                    if self.voz is not None:
                        self.voz.callar()                    # "¡Capri!" -> se calla al instante
                    self._vaciar_ordenes()                   # y lo que le digas ahora va PRIMERO
                else:
                    self._nombre_en_curso = True
                actividad.poner("escuchando", "Te escucho...")
            except Exception as e:
                print(f"[oidos] detector rápido: {e}")
            finally:
                self._rapido_ocupado.release()
        threading.Thread(target=revisar, daemon=True).start()

    def _fin_interrupcion(self, audio: np.ndarray):
        """Terminó la frase que dijiste mientras ella hablaba."""
        if self._interrumpiendo:
            self._interrumpiendo = False
            self._escucha_hasta = time.time() + 10           # lo que digas ahora va para ella
            self._trabajo.put(("corte", audio))

    def _vaciar_ordenes(self):
        while True:
            try:
                self._comandos.get_nowait()
            except queue.Empty:
                break
        self.ultima_vez_usuario = time.time()

    def _bloque_discord(self, bloque: np.ndarray):
        if self.cfg("cfg_discord"):
            self._seg_discord.alimentar(bloque)

    # ---------- Tecla para hablar ----------

    def _escuchar_tecla(self):
        from pynput import keyboard

        def es_mi_tecla(k) -> bool:
            nombre = getattr(k, "name", None) or getattr(k, "char", None) or ""
            return str(nombre).lower() == self.tecla

        def presionar(k):
            if es_mi_tecla(k) and not self._ptt:
                if self.voz is not None:
                    self.voz.callar()          # si estaba hablando, la interrumpes
                self._ptt_audio = []
                self._ptt = True
                actividad.poner("escuchando")

        def soltar(k):
            if es_mi_tecla(k) and self._ptt:
                self._ptt = False
                if self._ptt_audio:
                    actividad.poner("entendiendo")
                    self._trabajo.put(("tecla", np.concatenate(self._ptt_audio)))
                else:
                    actividad.terminar("escuchando")
                self._ptt_audio = []

        oyente = keyboard.Listener(on_press=presionar, on_release=soltar)
        oyente.daemon = True
        oyente.start()

    # ---------- Transcribir ----------

    def transcribir(self, audio: np.ndarray, contexto: str = "Capri. Capri, abre League of Legends. Dale clic a "
                    "Play. Entra al Discord. Pon YouTube. Palworld, Valorant, Steam.") -> str:
        if len(audio) < SR * 0.3:
            return ""
        segmentos, _ = self.whisper.transcribe(audio, language="es", beam_size=1, vad_filter=True, without_timestamps=True,
                                               initial_prompt=contexto, condition_on_previous_text=False)
        texto = " ".join(s.text.strip() for s in segmentos).strip()
        return "" if ALUCINACIONES.match(texto) else texto

    def _trabajador(self):
        while True:
            origen, audio, *extra = self._trabajo.get()
            habia_nombre = self._nombre_en_curso
            if origen == "corte":
                try:
                    texto = self.transcribir(audio)
                    m = RE_NOMBRE.search(texto or "")
                    resto = (texto[m.end():] if m else texto or "").strip(" ,.!?¿¡")
                    self._escucha_hasta = 0
                    if len(resto.split()) >= 1:
                        actividad.poner("pensando")
                        self._encolar_orden(resto)
                    else:                                    # solo "Capri": te escucha la próxima frase
                        self._escucha_hasta = time.time() + 10
                        actividad.poner("escuchando", "Te escucho...")
                except Exception as e:
                    print(f"[oidos] corte: {e}")
                continue
            if origen == "nombre":
                self._nombre_en_curso = False
            try:
                if origen == "discord":
                    texto = self.transcribir(audio, "Conversación entre amigos.")
                    if texto:
                        quien = extra[0] if extra else ""
                        self.al_discord(f"{quien}: {texto}" if quien else texto)
                        # un amigo la llama por su nombre en la llamada -> le responde (en Discord)
                        if quien and "(dueño)" not in quien and dirigido_a_capri(texto) \
                                and self.cfg("cfg_discord_amigos", "1"):
                            self._encolar_orden(f"[Discord] {quien}: {texto}")
                    continue

                texto = self.transcribir(audio)
                if not texto:
                    actividad.terminar("entendiendo")
                    if habia_nombre:
                        actividad.terminar("escuchando")
                    continue
                if origen == "tecla":
                    actividad.poner("pensando")
                    self._encolar_orden(texto)
                    continue

                # origen == "nombre"
                if time.time() < self._escucha_hasta:      # ya la había llamado
                    self._escucha_hasta = 0
                    actividad.poner("pensando")
                    self._encolar_orden(texto)
                    continue
                m = RE_NOMBRE.search(texto)
                if not m or not dirigido_a_capri(texto):
                    if habia_nombre:
                        actividad.terminar("escuchando")
                    continue                                # habla de ella o con otra persona: no es para ella
                resto = (texto[:m.start()] + " " + texto[m.end():]).strip(" ,.!?¿¡")
                resto = re.sub(r"^(?:oye|hey|ey|eh|a ver|bueno)\W*$", "", resto, flags=re.IGNORECASE).strip()
                if len(resto.split()) >= 1:          # "Capri, despliégate" / "abre youtube, Capri" también cuentan
                    actividad.poner("pensando")
                    self._encolar_orden(texto)
                else:                                       # solo dijo "Capri": espera la siguiente frase
                    # Solo dijo "Capri": la escucha sigue abierta. Sin decir "¿Sí?" en voz alta (mientras
                    # habla no oye, y se perdía lo que dijiste después); se ve en su ojo / indicador.
                    self._escucha_hasta = time.time() + 10
                    actividad.poner("escuchando", "Dime...")
                    if self.voz is not None and self.cfg("cfg_si_voz", "0"):
                        self.voz.hablar("¿Sí?", "curiosa")
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
                print(f"[oidos] {self.error}")

    def _encolar_orden(self, texto: str):
        if not texto.startswith("[Discord]"):
            self.ultima_vez_usuario = time.time()       # El usuario le está hablando (los !capri de Discord esperan)
        self._comandos.put((time.time(), texto))

    def _despachador(self):
        """Ejecuta las órdenes de a una. Si una esperó demasiado (porque la anterior tardó), se descarta:
        así no hace cosas 10 minutos después de que se las pediste."""
        while True:
            momento, texto = self._comandos.get()
            espera = time.time() - momento
            if espera > float(os.getenv("ORDEN_CADUCA_S", "45")):
                print(f"[oidos] descarto una orden vieja ({espera:.0f} s): {texto}")
                continue
            try:
                self._al_comando_real(texto)
            except Exception as e:
                print(f"[oidos] orden: {e}")

    def oir_discord(self, audio: np.ndarray, quien: str):
        """Audio de una persona de Discord (lo manda el bot), con su nombre."""
        self._trabajo.put(("discord", audio, quien))

    def escuchar_ya(self, segundos: float = 12):
        """Escucha la próxima frase sin F9 ni decir "Capri" (Ctrl+clic en su ojo)."""
        if self.voz is not None:
            self.voz.callar()
        self._escucha_hasta = time.time() + segundos
        self._seg_mic.reiniciar()
        actividad.poner("escuchando", "Te escucho...")

    def cerrar(self):
        streams, self._streams = self._streams, []

        def cerrar_todos():
            for s in streams:
                try:
                    s.abort()          # abort no espera a que se vacíe el búfer (stop a veces se traba)
                    s.close()
                except Exception:
                    pass
        hilo = threading.Thread(target=cerrar_todos, daemon=True)
        hilo.start()
        hilo.join(timeout=3)
