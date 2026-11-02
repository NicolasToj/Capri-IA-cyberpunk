"""
Voz de Capri. Tiene dos motores:

  XTTS     clonada de voz/muestras/, con emoción. Pesada (~2 GB de GPU).
  LIGERA   Kokoro (CPU) + tu modelo RVC de voz/rvc/. Liviana, ideal para jugar.

Modo automático: usa XTTS normalmente y cambia a la ligera cuando hay un juego
(o cualquier app) en pantalla completa; si sigues jugando, libera la GPU de XTTS.

Uso directo (para probar):
    python voz.py --descargar      descarga lo necesario
    python voz.py --probar         dice frases con cada motor y emoción
    python voz.py --dispositivos   lista tus parlantes y micrófonos
"""
import os
import re
import io
import gc
import sys
import json
import time
import queue
import hashlib
import threading
import urllib.request
from pathlib import Path

import numpy as np

import acento

import actividad

CARPETA = Path(__file__).resolve().parent
DATOS = CARPETA / "datos"
DATOS.mkdir(exist_ok=True)
MODELOS = DATOS / "modelos"
MUESTRAS = CARPETA / "voz" / "muestras"
CONFIG = CARPETA / "voz" / "muestras.json"
CARPETA_RVC = CARPETA / "voz" / "rvc"
CACHE_LATENTES = DATOS / "voz_latentes.pt"
LICENCIA = DATOS / "xtts_licencia_aceptada.txt"
MODELO_XTTS = "tts_models/multilingual/multi-dataset/xtts_v2"

KOKORO_URLS = {
    "kokoro-v1.0.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}
RMVPE_URL = "https://huggingface.co/r3gm/sonitranslate_voice_models/resolve/main/rmvpe.pt"

try:
    from dotenv import load_dotenv
    load_dotenv(CARPETA / ".env")
except ImportError:
    pass

RE_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]")
MAX_FRASE = 200

# Voz ligera: como Kokoro habla plano, la emoción se imita con velocidad y tono
# Voces base para la voz ligera. Las japonesas leyendo español = español con acento japonés.
VOCES_BASE = {
    "jf_alpha": "Japonesa 1 (Alpha)",
    "jf_nezumi": "Japonesa 2 (Nezumi)",
    "jf_gongitsune": "Japonesa 3 (Gongitsune)",
    "jf_tebukuro": "Japonesa 4 (Tebukuro)",
    "ef_dora": "Española (Dora)",
}

PROSODIA = {               # (velocidad, semitonos extra)
    "emocionada": (1.15, 2), "exigente": (1.08, 1), "curiosa": (1.05, 1), "traviesa": (1.05, 1),
    "burlona": (1.04, 1), "inocente": (1.0, 2), "callejera": (1.03, 0), "sarcastica": (0.97, 0),
    "despedida": (0.95, 0), "seria": (0.92, -1), "pensativa": (0.9, -1), "aburrida": (0.88, -2),
    "presumida": (1.0, 1), "asustada": (1.12, 2), "explicando": (0.97, 0),
}


def config_emociones() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {"por_defecto": "traviesa", "emociones": {}}


def archivos_de(datos: dict) -> list[Path]:
    """Muestras de una emoción (acepta el formato viejo "archivo" y el nuevo "archivos")."""
    nombres = datos.get("archivos") or ([datos["archivo"]] if datos.get("archivo") else [])
    return [MUESTRAS / n for n in nombres if (MUESTRAS / n).exists()]


# ============================================================
#  Preparar el texto para hablar
# ============================================================

def _bajar_mayusculas(m: re.Match) -> str:
    palabra = m.group(0)
    # Siglas cortas (PC, GPU, OK) se quedan; los gritos ("QUÉÉÉ", "INCREÍBLE") se bajan
    return palabra if len(palabra) <= 3 else palabra.lower()


def limpiar_para_hablar(texto: str) -> str:
    t = RE_EMOJI.sub("", texto)
    # "¡¿QUÉÉÉ?!" -> "¡¿quééé?!": en mayúsculas la voz lo lee letra por letra, como sigla
    t = re.sub(r"\b[A-ZÁÉÍÓÚÑÜ]{2,}\b", _bajar_mayusculas, t)
    t = t.replace("~", "")
    t = re.sub(r"\[[^\]]{1,20}\]", "", t)
    t = re.sub(r"[*_#`~>|]", "", t)
    t = re.sub(r"¡?\bbzzt\b!?", "bzz!", t, flags=re.IGNORECASE)
    t = re.sub(r"(.)\1{3,}", r"\1\1\1", t)
    t = re.sub(r"https?://\S+", "un link", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def partir_en_frases(texto: str) -> list[str]:
    crudas = re.split(r"(?<=[.!?…])\s+", texto)
    frases, actual = [], ""
    for f in crudas:
        f = f.strip()
        if not f:
            continue
        while len(f) > MAX_FRASE:
            corte = f.rfind(",", 0, MAX_FRASE)
            corte = corte if corte > 40 else f.rfind(" ", 0, MAX_FRASE)
            corte = corte if corte > 0 else MAX_FRASE
            frases.append(f[:corte + 1].strip())
            f = f[corte + 1:].strip()
        if actual and len(actual) + len(f) + 1 <= 180:
            actual += " " + f
        else:
            if actual:
                frases.append(actual)
            actual = f
    if actual:
        frases.append(actual)
    return [f for f in frases if re.search(r"\w", f)]


# ============================================================
#  Dispositivos y pantalla completa
# ============================================================

def buscar_dispositivo(nombre: str, tipo: str) -> int | None:
    if not nombre:
        return None
    import sounddevice as sd
    campo = "max_output_channels" if tipo == "salida" else "max_input_channels"
    for i, d in enumerate(sd.query_devices()):
        if d[campo] > 0 and nombre.lower() in d["name"].lower():
            return i
    return None


def listar_dispositivos() -> str:
    import sounddevice as sd
    lineas = []
    for i, d in enumerate(sd.query_devices()):
        tipos = [t for t, c in (("entrada", "max_input_channels"), ("salida", "max_output_channels")) if d[c] > 0]
        lineas.append(f"[{i}] {d['name']}  ({', '.join(tipos)})")
    return "\n".join(lineas)


_dpi_listo = False


def app_en_pantalla_completa() -> bool:
    """True si la ventana activa ocupa todo su monitor (juegos, videos a pantalla completa)."""
    global _dpi_listo
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        if not _dpi_listo:
            user32.SetProcessDPIAware()
            _dpi_listo = True
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        clase = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, clase, 256)
        if clase.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return False
        WS_CAPTION = 0x00C00000
        if (user32.GetWindowLongW(hwnd, -16) & WS_CAPTION) == WS_CAPTION:
            return False      # ventana normal o maximizada (navegador, Discord...), no un juego

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        ventana = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(ventana))
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))
        m = info.rcMonitor
        return (ventana.left <= m.left and ventana.top <= m.top and
                ventana.right >= m.right and ventana.bottom >= m.bottom)
    except Exception:
        return False


def _descargar(url: str, destino: Path):
    if destino.exists() and destino.stat().st_size > 0:
        return
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(destino.suffix + ".part")
    print(f"  descargando {destino.name}...")
    urllib.request.urlretrieve(url, tmp)
    tmp.replace(destino)


# ============================================================
#  Motor XTTS (con emoción, pesado)
# ============================================================

class MotorXTTS:
    nombre = "xtts"

    def __init__(self, leer_cfg=None):
        self.leer_cfg = leer_cfg or (lambda clave, defecto: defecto)
        self.estado = "apagado"
        self.error = ""
        self.modelo = None
        self.sr = 24000
        self.latentes: dict = {}
        self.velocidad = float(os.getenv("VOZ_VELOCIDAD", "1.1"))
        self.temperatura = float(os.getenv("VOZ_TEMPERATURA", "0.82"))
        self.rtf = 0.0
        self.lock = threading.Lock()

    @staticmethod
    def instalado() -> bool:
        import importlib.util
        return bool(importlib.util.find_spec("TTS")) and LICENCIA.exists()

    def cargar(self) -> bool:
        with self.lock:
            if self.estado == "lista":
                return True
            self.estado = "cargando"
            try:
                if not LICENCIA.exists():
                    raise RuntimeError("Falta aceptar la licencia de XTTS. Ejecuta instalar_voz.bat")
                os.environ["COQUI_TOS_AGREED"] = "1"
                import torch
                from TTS.api import TTS
                quiere = os.getenv("VOZ_DISPOSITIVO", "cuda").lower()
                self.dispositivo = "cuda" if quiere != "cpu" and torch.cuda.is_available() else "cpu"
                tts = TTS(MODELO_XTTS, progress_bar=False).to(self.dispositivo)
                self.modelo = tts.synthesizer.tts_model
                self.sr = int(getattr(self.modelo.config.audio, "output_sample_rate", 24000))
                self._preparar_latentes()
                if not self.latentes:
                    raise RuntimeError("No encontré muestras de voz en voz/muestras/")
                self.estado = "lista"
                return True
            except ImportError:
                self.estado, self.error = "error", "XTTS no está instalado (instalar_voz.bat)"
            except Exception as e:
                self.estado, self.error = "error", f"{type(e).__name__}: {e}"
            return False

    def liberar(self):
        """Suelta la memoria de la GPU (para jugar)."""
        with self.lock:
            if self.modelo is None:
                return
            self.modelo = None
            self.estado = "apagado"
            gc.collect()
            try:
                import torch
                torch.cuda.empty_cache()
            except Exception:
                pass
            print("[voz] XTTS liberada para dejarle la GPU al juego")

    def _preparar_latentes(self):
        import torch
        try:
            cache = torch.load(CACHE_LATENTES, weights_only=False) if CACHE_LATENTES.exists() else {}
        except Exception:
            cache = {}
        cambio = False
        por_emocion = {}
        for emocion, d in config_emociones()["emociones"].items():
            rutas = archivos_de(d)
            if not rutas:
                continue
            # v3: varias muestras por emoción (la entonación sale de todas ellas)
            huella = "v3:" + hashlib.sha256(b"".join(r.read_bytes() for r in rutas)).hexdigest()
            if emocion in cache and cache[emocion]["huella"] == huella:
                gpt, spk = cache[emocion]["gpt"], cache[emocion]["spk"]
            else:
                gpt, spk = self.modelo.get_conditioning_latents(
                    audio_path=[str(r) for r in rutas], gpt_cond_len=min(30, 12 * len(rutas)),
                    gpt_cond_chunk_len=4, max_ref_length=14)
                cache[emocion] = {"huella": huella, "gpt": gpt.cpu(), "spk": spk.cpu()}
                cambio = True
            por_emocion[emocion] = (gpt, spk)
        # emociones que ya no existen: fuera de la caché (no ocupar disco de gusto)
        for vieja in [e for e in cache if e not in config_emociones()["emociones"]]:
            del cache[vieja]
            cambio = True
        if cambio:
            torch.save(cache, CACHE_LATENTES)
        if not por_emocion:
            return
        # El timbre (quién es) sale del promedio de TODAS las muestras: más estable.
        # La entonación (cómo lo dice) sale de la muestra de esa emoción.
        timbre = torch.stack([spk for _, spk in por_emocion.values()]).mean(dim=0)
        self.latentes = {e: (gpt, timbre) for e, (gpt, _) in por_emocion.items()}

    def sintetizar(self, frase: str, emocion: str, voz_base: str | None = None) -> np.ndarray:
        defecto = config_emociones().get("por_defecto", "traviesa")
        gpt, spk = self.latentes.get(emocion) or self.latentes.get(defecto) or next(iter(self.latentes.values()))
        with self.lock:
            if self.modelo is None:
                raise RuntimeError("XTTS no está cargada")
            try:
                frase = acento.texto_japones(frase, self.leer_cfg("cfg_acento", "fuerte"))
            except Exception as e:
                print(f"[voz] acento: {e}")
            salida = self.modelo.inference(frase, "es", gpt, spk, temperature=self.temperatura,
                                           top_p=0.9, top_k=60, repetition_penalty=8.0,
                                           speed=self.velocidad, enable_text_splitting=False)
        return np.asarray(salida["wav"], dtype=np.float32)


# ============================================================
#  Motor ligero: Kokoro (CPU) + RVC (tu modelo RVC)
# ============================================================

class MotorLigero:
    nombre = "ligera"

    def __init__(self, leer_cfg=None):
        self.estado = "apagado"
        self.error = ""
        self.kokoro = None
        self.rvc = None
        self.sr = 40000
        self.rtf = 0.0
        self.leer_cfg = leer_cfg or (lambda clave, defecto: defecto)
        self.voz_base = os.getenv("KOKORO_VOZ", "jf_alpha")
        self.idioma = os.getenv("KOKORO_IDIOMA", "es-419")
        self.pitch = int(os.getenv("RVC_PITCH", "9"))
        self.lock = threading.Lock()

    @staticmethod
    def archivos_rvc() -> tuple[Path | None, Path | None]:
        pths = sorted(CARPETA_RVC.glob("*.pth"))
        indices = sorted(CARPETA_RVC.glob("*.index"))
        return (pths[-1] if pths else None), (indices[-1] if indices else None)

    @staticmethod
    def instalado() -> bool:
        import importlib.util
        pth, _ = MotorLigero.archivos_rvc()
        return (pth is not None and bool(importlib.util.find_spec("kokoro_onnx"))
                and bool(importlib.util.find_spec("infer_rvc_python")))

    @staticmethod
    def descargar():
        for nombre, url in KOKORO_URLS.items():
            _descargar(url, MODELOS / nombre)
        _descargar(RMVPE_URL, MODELOS / "rmvpe.pt")

    def cargar(self) -> bool:
        with self.lock:
            if self.estado == "lista":
                return True
            self.estado = "cargando"
            try:
                pth, indice = self.archivos_rvc()
                if pth is None:
                    raise RuntimeError("No hay modelo RVC en voz/rvc/")
                self.descargar()
                from kokoro_onnx import Kokoro
                from infer_rvc_python import BaseLoader

                self.kokoro = Kokoro(str(MODELOS / "kokoro-v1.0.onnx"), str(MODELOS / "voices-v1.0.bin"))
                solo_cpu = os.getenv("RVC_DISPOSITIVO", "cuda").lower() == "cpu"
                self.rvc = BaseLoader(only_cpu=solo_cpu, rmvpe_path=str(MODELOS / "rmvpe.pt"))
                self.rvc.apply_conf(
                    tag="capri", file_model=str(pth), pitch_algo="rmvpe", pitch_lvl=self.pitch,
                    file_index=str(indice) if indice else "",
                    index_influence=float(os.getenv("RVC_INDEX", "0.75")),
                    respiration_median_filtering=3,
                    envelope_ratio=float(os.getenv("RVC_ENVOLVENTE", "1.0")),
                    consonant_breath_protection=float(os.getenv("RVC_PROTEGER", "0.5")),
                )
                self.estado = "lista"
                return True
            except ImportError:
                self.estado, self.error = "error", "La voz ligera no está instalada (instalar_voz_ligera.bat)"
            except Exception as e:
                self.estado, self.error = "error", f"{type(e).__name__}: {e}"
            return False

    def _kokoro(self, frase: str, velocidad: float, voz: str) -> tuple[np.ndarray, int]:
        nivel = self.leer_cfg("cfg_acento", "fuerte")
        if nivel in ("suave", "fuerte"):
            # acento japonés: fonemas del español latino pasados por los sonidos del japonés
            try:
                tok = getattr(self.kokoro, "tokenizer", None)
                if tok is not None:
                    ipa = tok.phonemize(frase, self.idioma)
                else:
                    import phonemizer
                    ipa = phonemizer.phonemize(frase, self.idioma, preserve_punctuation=True, with_stress=True)
                fon = acento.fonemas_japoneses(ipa, nivel).replace("¿", "").replace("¡", "")
                return self.kokoro.create(fon, voice=voz, speed=velocidad, is_phonemes=True)
            except Exception as e:
                print(f"[voz] acento japonés no disponible, uso el normal: {e}")
        try:
            return self.kokoro.create(frase, voice=voz, speed=velocidad, lang=self.idioma)
        except Exception:
            if self.idioma != "es":   # si el dialecto no existe en su espeak, usa español general
                self.idioma = "es"
                return self.kokoro.create(frase, voice=voz, speed=velocidad, lang="es")
            raise

    def sintetizar(self, frase: str, emocion: str, voz_base: str | None = None) -> np.ndarray:
        velocidad, semitonos = PROSODIA.get(emocion, (1.0, 0))
        voz = voz_base or self.leer_cfg("cfg_voz_base", self.voz_base)
        if voz not in VOCES_BASE:
            voz = self.voz_base
        try:
            semitonos += int(self.leer_cfg("cfg_tono", "0"))
        except ValueError:
            pass
        with self.lock:
            if self.kokoro is None or self.rvc is None:
                raise RuntimeError("La voz ligera no está cargada")
            base, sr_base = self._kokoro(frase, velocidad, voz)
        audio, self.sr = self.pintar(base, sr_base, semitonos)
        return audio

    def pintar(self, base, sr_base: int, semitonos: int = 0) -> tuple[np.ndarray, int]:
        """Pasa cualquier audio por el modelo RVC: le pone el timbre de Capri."""
        base = np.asarray(base, dtype=np.float32)
        with self.lock:
            if self.rvc is None:
                raise RuntimeError("La voz ligera no está cargada")
            if semitonos:
                import librosa
                base = librosa.effects.pitch_shift(base, sr=sr_base, n_steps=semitonos)
            audio, sr = self.rvc.generate_from_cache(audio_data=(base, sr_base), tag="capri")
        audio = np.asarray(audio)
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        return audio.astype(np.float32), int(sr)


# ============================================================
#  Motor nítido: voz neuronal de Microsoft (por internet) + timbre de Capri (RVC, local)
# ============================================================

VOCES_NITIDAS = {
    "es-MX-DaliaNeural": "México (Dalia)",
    "es-US-PalomaNeural": "Latina EE. UU. (Paloma)",
    "es-CO-SalomeNeural": "Colombia (Salomé)",
    "es-AR-ElenaNeural": "Argentina (Elena)",
}


class MotorNitido:
    """Muy nítida y casi no usa la GPU. El TEXTO de lo que dice viaja a Microsoft (edge-tts);
    tu voz, tu memoria y tus pantallas no. Sin internet, vuelve sola a la voz local."""
    nombre = "nitida"

    def __init__(self, ligera: "MotorLigero", leer_cfg=None):
        self.ligera = ligera
        self.leer_cfg = leer_cfg or (lambda clave, defecto: defecto)
        self.estado = "apagado"
        self.error = ""
        self.sr = 24000
        self.rtf = 0.0
        self.fallos_seguidos = 0

    @staticmethod
    def instalado() -> bool:
        import importlib.util
        return bool(importlib.util.find_spec("edge_tts"))

    def cargar(self) -> bool:
        if not self.instalado():
            self.estado, self.error = "error", "Falta edge-tts (actualizar.bat)"
            return False
        self.estado, self.error = "lista", ""
        return True

    def liberar(self):
        pass

    def _pedir(self, texto: str, voz: str, velocidad: str, tono: str) -> bytes:
        import asyncio
        import edge_tts

        async def bajar():
            com = edge_tts.Communicate(texto, voz, rate=velocidad, pitch=tono)
            partes = []
            async for trozo in com.stream():
                if trozo.get("type") == "audio":
                    partes.append(trozo["data"])
            return b"".join(partes)

        return asyncio.run(asyncio.wait_for(bajar(), timeout=20))

    @staticmethod
    def _decodificar(mp3: bytes) -> tuple[np.ndarray, int]:
        try:
            import soundfile as sf
            audio, sr = sf.read(io.BytesIO(mp3), dtype="float32")
        except Exception:
            import librosa
            audio, sr = librosa.load(io.BytesIO(mp3), sr=None, mono=True)
        audio = np.asarray(audio, dtype=np.float32)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        return audio, int(sr)

    def sintetizar(self, frase: str, emocion: str, voz_base: str | None = None) -> np.ndarray:
        velocidad, semitonos = PROSODIA.get(emocion, (1.0, 0))
        voz = self.leer_cfg("cfg_voz_nitida", "es-MX-DaliaNeural")
        if voz not in VOCES_NITIDAS:
            voz = "es-MX-DaliaNeural"
        try:
            texto = acento.texto_japones(frase, self.leer_cfg("cfg_acento", "fuerte"))
        except Exception:
            texto = frase
        try:
            mp3 = self._pedir(texto, voz, f"{round((velocidad * 1.08 - 1) * 100):+d}%", f"{semitonos * 8:+d}Hz")
            if not mp3:
                raise RuntimeError("Microsoft no devolvió audio")
            audio, sr = self._decodificar(mp3)
            self.fallos_seguidos = 0
        except Exception as e:
            # Sin internet o si Microsoft cambió algo: habla con la voz local
            self.fallos_seguidos += 1
            self.error = f"Voz nítida sin conexión ({type(e).__name__}): usé la voz local"
            print(f"[voz] nítida: {e}")
            if self.ligera.estado == "lista":
                audio = self.ligera.sintetizar(frase, emocion)
                self.sr = self.ligera.sr
                return audio
            raise
        # Su timbre: la pasamos por tu modelo RVC (si la voz ligera está instalada). Jugando se salta:
        # RVC usa la GPU y eso le daría tirones al juego.
        import rendimiento
        jugando = rendimiento.en_juego() and self.leer_cfg("cfg_timbre_en_juego", "0") != "1"
        if self.leer_cfg("cfg_nitida_timbre", "1") == "1" and self.ligera.estado == "lista" and not jugando:
            try:
                tono = int(self.leer_cfg("cfg_tono", "0"))
            except ValueError:
                tono = 0
            audio, sr = self.ligera.pintar(audio, sr, tono)
        self.sr = sr
        return audio


# ============================================================
#  Efecto holograma: eco + flanger + reverberación ligera (todo local)
# ============================================================

_IR_CACHE: dict = {}


def efecto_holograma(audio: np.ndarray, sr: int, nivel: str = "suave") -> np.ndarray:
    if nivel not in ("suave", "fuerte") or len(audio) < 100:
        return audio
    fuerte = nivel == "fuerte"
    x = audio.astype(np.float32)
    n = len(x)
    t = np.arange(n) / sr
    # flanger: una copia con un retraso que oscila (el brillo "digital")
    retraso = (0.002 + 0.0015 * (1 + np.sin(2 * np.pi * 0.3 * t)) / 2) * sr
    idx = np.clip(np.arange(n) - retraso, 0, n - 1)
    i0 = np.floor(idx).astype(np.int64)
    frac = (idx - i0).astype(np.float32)
    i1 = np.minimum(i0 + 1, n - 1)
    flanger = x[i0] * (1 - frac) + x[i1] * frac
    y = x + (0.38 if fuerte else 0.25) * flanger
    # eco
    cola = int(sr * (0.5 if fuerte else 0.35))
    y = np.concatenate([y, np.zeros(cola, dtype=np.float32)])
    for seg, g in ((0.11, 0.22 if fuerte else 0.13), (0.22, 0.10 if fuerte else 0.05)):
        d = int(sr * seg)
        y[d:d + n] += g * x
    # reverberación ligera: respuesta al impulso sintética (ruido que se apaga)
    clave = (sr, nivel)
    if clave not in _IR_CACHE:
        largo = int(sr * 0.35)
        rng = np.random.default_rng(7)
        ir = rng.standard_normal(largo).astype(np.float32) * np.exp(-np.linspace(0, 7, largo)).astype(np.float32)
        _IR_CACHE[clave] = ir / np.sqrt(np.sum(ir ** 2))
    ir = _IR_CACHE[clave]
    m = len(y) + len(ir) - 1
    tam = 1 << (m - 1).bit_length()
    reverb = np.fft.irfft(np.fft.rfft(y, tam) * np.fft.rfft(ir, tam), tam)[:len(y)].astype(np.float32)
    y = y + (0.16 if fuerte else 0.09) * reverb
    # mismo volumen máximo que el original (sin saturar)
    pico = float(np.max(np.abs(y))) or 1.0
    objetivo = min(0.95, float(np.max(np.abs(x))) or 0.95)
    return (y * (objetivo / pico)).astype(np.float32)


# ============================================================
#  La voz: elige motor, cola y reproducción
# ============================================================

class Voz:
    def __init__(self, leer_modo=None, leer_cfg=None):
        """leer_modo() -> 'auto' | 'xtts' | 'ligera'. leer_cfg(clave, defecto) lee opciones del chat."""
        self.leer_modo = leer_modo or (lambda: os.getenv("VOZ_MODO", "auto"))
        self.leer_cfg = leer_cfg or (lambda clave, defecto: defecto)
        self.xtts = MotorXTTS(leer_cfg)
        self.ligera = MotorLigero(leer_cfg)
        self.nitida = MotorNitido(self.ligera, leer_cfg)
        self._ultimo_uso = time.time()
        self.minutos_reposo = float(os.getenv("VOZ_REPOSO_MIN", "20"))
        self.prueba = ""          # estado de la última prueba de voz (para el chat)
        self.destino_externo = None   # función (audio, sr) -> bool: si devuelve True, la frase sonó en otro lado (Discord)
        self.al_callar = None
        self._recientes = []      # lo último que dijo (para que sus oídos no la confundan con el usuario)
        self.ultimo_fallo = ""    # último error al hablar (se ve en el panel 🛡)
        self.salida = os.getenv("VOZ_SALIDA", "").strip()
        self.cola: queue.Queue = queue.Queue()
        self.hablando = threading.Event()
        self._interrumpir = threading.Event()
        self.en_juego = False
        self._juego_desde = 0.0
        self.error = ""
        self.rtf = 0.0

    # ---------- Estado ----------

    @property
    def estado(self) -> str:
        if "lista" in (self.xtts.estado, self.ligera.estado, self.nitida.estado):
            return "lista"
        if "cargando" in (self.xtts.estado, self.ligera.estado):
            return "cargando"
        if self.xtts.estado == "error" or self.ligera.estado == "error":
            return "error"
        return "apagada"

    @property
    def latentes(self) -> dict:
        return self.xtts.latentes or {e: None for e in PROSODIA}

    def describir(self) -> str:
        m = self.motor_para_hablar()
        return m.nombre if m else "ninguna"

    # ---------- Carga ----------

    def cargar(self) -> bool:
        modo = self.leer_modo()
        if MotorNitido.instalado():
            self.nitida.cargar()     # no pesa nada: solo se usa si la eliges
        if MotorLigero.instalado() and modo in ("auto", "ligera", "nitida"):
            if not self.ligera.cargar():
                print(f"[voz] ligera: {self.ligera.error}")
        if MotorXTTS.instalado() and modo in ("auto", "xtts") and not app_en_pantalla_completa():
            if not self.xtts.cargar():
                print(f"[voz] xtts: {self.xtts.error}")
        self.error = " | ".join(e for e in (self.xtts.error, self.ligera.error) if e)
        threading.Thread(target=self._reproductor, daemon=True, name="voz").start()
        threading.Thread(target=self._vigilar_modo, daemon=True, name="voz-modo").start()
        return self.estado == "lista"

    def _vigilar_modo(self):
        """Cada 10 s: si hay juego en pantalla completa por más de 1 min, libera XTTS; si no, la vuelve a cargar."""
        while True:
            time.sleep(10)
            try:
                modo = self.leer_modo()
                import rendimiento
                juego = rendimiento.en_juego()
                if juego and not self.en_juego:
                    self._juego_desde = time.time()
                self.en_juego = juego
                ligera_ok = MotorLigero.instalado()
                # En reposo (mucho rato sin hablar): suelta la voz pesada de la GPU hasta que la necesites
                reposo = time.time() - self._ultimo_uso > self.minutos_reposo * 60
                if reposo:
                    if self.xtts.estado == "lista" and not self.hablando.is_set():
                        print("[voz] reposo: suelto XTTS de la GPU")
                        self.xtts.liberar()
                    continue

                if modo in ("ligera", "nitida") or (modo == "auto" and juego):
                    if ligera_ok and self.ligera.estado == "apagado":
                        self.ligera.cargar()
                    jugando_rato = juego and time.time() - self._juego_desde > 60
                    if self.xtts.estado == "lista" and ligera_ok and self.ligera.estado == "lista" \
                            and (modo in ("ligera", "nitida") or jugando_rato) and not self.hablando.is_set():
                        self.xtts.liberar()
                else:  # xtts o auto sin juego
                    if self.xtts.estado == "apagado" and MotorXTTS.instalado():
                        self.xtts.cargar()
            except Exception as e:
                print(f"[voz] vigilante: {e}")

    def motor_para_hablar(self):
        modo = self.leer_modo()
        quiere_ligera = modo == "ligera" or (modo == "auto" and self.en_juego)
        if modo == "nitida":
            orden = (self.nitida, self.ligera, self.xtts)
        elif quiere_ligera:
            orden = (self.ligera, self.xtts)
        else:
            orden = (self.xtts, self.ligera)
        for motor in orden:
            if motor.estado == "lista":
                return motor
        return None

    # ---------- Generar ----------

    def generar_wav(self, texto: str, emocion: str = "") -> bytes:
        motor = self.motor_para_hablar()
        if motor is None:
            raise RuntimeError(self.error or "La voz todavía no está lista")
        import soundfile as sf
        partes = []
        self._ultimo_uso = time.time()
        for frase in partir_en_frases(limpiar_para_hablar(texto)):
            audio = motor.sintetizar(frase, emocion, None)
            partes.append(efecto_holograma(audio, motor.sr, self.leer_cfg("cfg_holograma", "apagado")))
            partes.append(np.zeros(int(motor.sr * 0.18), dtype=np.float32))
        audio = np.concatenate(partes) if partes else np.zeros(1000, dtype=np.float32)
        buf = io.BytesIO()
        sf.write(buf, audio, motor.sr, format="WAV", subtype="PCM_16")
        return buf.getvalue()

    # ---------- Hablar por los parlantes ----------

    def hablar(self, texto: str, emocion: str = "", opciones: dict | None = None):
        if self.estado == "lista" and texto.strip():
            self.cola.put((texto, emocion, opciones or {}))
        elif (opciones or {}).get("prueba"):
            self.prueba = f"error: la voz está {self.estado}"

    def _despertar_si_hace_falta(self):
        """Si XTTS estaba en reposo y es la voz que toca, la carga de fondo (mientras, habla otra)."""
        modo = self.leer_modo()
        if modo in ("xtts", "auto") and not self.en_juego and self.xtts.estado == "apagado" \
                and MotorXTTS.instalado() and self.ligera.estado == "lista":
            threading.Thread(target=self.xtts.cargar, daemon=True, name="voz-despertar").start()

    @property
    def frase_actual(self) -> str:
        return " ".join(self._recientes)

    def empezar_flujo(self, emocion: str = "") -> "Flujo":
        """Para hablar mientras el cerebro todavía está pensando: se le van agregando frases."""
        flujo = Flujo(emocion)
        if self.estado == "lista":
            self.cola.put((flujo, emocion, {}))
        return flujo

    def probar_voz_base(self, voz_base: str) -> bool:
        """Dice una frase con la voz ligera y esa voz base (para elegir desde el chat)."""
        if voz_base not in VOCES_BASE:
            return False
        if self.ligera.estado == "lista":
            opciones = {"motor": "ligera", "voz_base": voz_base}
        elif self.xtts.estado == "lista":
            opciones = {"motor": "xtts"}
        else:
            return False
        self.callar()
        self.prueba = "generando"
        self.hablar("¡Hola, humano! Soy Capri. ¿Así me prefieres? Jijiji, decide rápido que me aburro.",
                    "traviesa", {**opciones, "prueba": True})
        return True

    def callar(self):
        self._interrumpir.set()
        if self.al_callar is not None:
            try:
                self.al_callar()                # también la calla en Discord
            except Exception:
                pass
        while not self.cola.empty():
            try:
                self.cola.get_nowait()
            except queue.Empty:
                break

    def _medir(self, motor, tardo: float, dura: float):
        if dura > 0:
            rtf = tardo / dura
            motor.rtf = rtf if not motor.rtf else 0.7 * motor.rtf + 0.3 * rtf
            self.rtf = motor.rtf
            print(f"[voz] {motor.nombre}: {dura:.1f}s de audio en {tardo:.1f}s (x{rtf:.2f})")

    def _reproductor(self):
        """Cada frase se genera COMPLETA antes de sonar (no se corta) y la siguiente
        se prepara mientras suena la actual."""
        import sounddevice as sd
        while True:
            texto, emocion, opciones = self.cola.get()
            self._ultimo_uso = time.time()
            self._despertar_si_hace_falta()
            flujo = texto if isinstance(texto, Flujo) else None
            es_prueba = bool(opciones.get("prueba"))
            motor = self.motor_para_hablar()
            if opciones.get("motor") == "ligera" and self.ligera.estado == "lista":
                motor = self.ligera
            voz_base = opciones.get("voz_base")
            if motor is None and MotorXTTS.instalado() and self.xtts.estado == "apagado":
                self.xtts.cargar()           # estaba en reposo y no hay otra voz: la despierto ya
                motor = self.motor_para_hablar()
            if motor is None:
                actividad.terminar("pensando")
                if es_prueba:
                    self.prueba = "error: ninguna voz está lista"
                continue
            self._interrumpir.clear()
            self.hablando.set()
            frases = flujo.frases(self._interrumpir) if flujo else partir_en_frases(limpiar_para_hablar(texto))
            listas: queue.Queue = queue.Queue(maxsize=3)

            def productor():
                for frase in frases:
                    if self._interrumpir.is_set():
                        break
                    try:
                        inicio = time.time()
                        self._recientes = (self._recientes + [frase])[-3:]
                        audio = motor.sintetizar(frase, flujo.emocion if flujo else emocion, voz_base)
                        audio = efecto_holograma(audio, motor.sr, self.leer_cfg("cfg_holograma", "apagado"))
                        self._medir(motor, time.time() - inicio, len(audio) / motor.sr)
                        poner((audio, motor.sr))
                    except Exception as e:
                        poner(e)
                        return
                poner(None)

            def poner(item):
                # si la callaron, no se queda esperando para siempre a que alguien lo saque
                while not self._interrumpir.is_set():
                    try:
                        listas.put(item, timeout=0.2)
                        return
                    except queue.Full:
                        continue

            def tomar():
                while not self._interrumpir.is_set():
                    try:
                        return listas.get(timeout=0.2)
                    except queue.Empty:
                        continue
                return None

            # Si el motor genera más lento de lo que habla, se prepara TODO antes de sonar:
            # tarda un poco más en empezar, pero no se traba ni habla "por partes".
            # (en vivo siempre suena apenas hay una frase lista: no sabemos cuántas vendrán)
            rapido = bool(flujo) or (0 < motor.rtf < 0.8 and len(frases) > 1)
            threading.Thread(target=productor, daemon=True, name="voz-gen").start()
            try:
                stream, sr_actual = None, None
                salida = buscar_dispositivo(self.salida, "salida")
                if rapido:
                    pendientes = None
                else:
                    pendientes = []
                    while True:
                        item = tomar()
                        pendientes.append(item)
                        if item is None or isinstance(item, Exception) or self._interrumpir.is_set():
                            break
                while True:
                    item = tomar() if pendientes is None else (pendientes.pop(0) if pendientes else None)
                    if item is None:
                        break
                    if isinstance(item, Exception):
                        raise item
                    audio, sr = item
                    actividad.poner("hablando")
                    if es_prueba:
                        self.prueba = f"sonando ({motor.nombre}, por {salida if salida is not None else 'la salida de audio de Windows'})"
                    # ¿Está en una llamada de Discord? Entonces habla ALLÁ (tú la oyes por Discord, igual que tus amigos)
                    destino = self.destino_externo
                    if destino is not None and not es_prueba:
                        try:
                            vol = int(self.leer_cfg("cfg_volumen", "80")) / 100.0
                        except ValueError:
                            vol = 0.8
                        if destino(audio * vol, sr):
                            fin = time.time() + len(audio) / sr + 0.12
                            while time.time() < fin and not self._interrumpir.is_set():
                                time.sleep(0.05)
                            if self._interrumpir.is_set():
                                break
                            continue
                    if stream is None or sr != sr_actual:
                        if stream is not None:
                            stream.close()
                        stream = sd.OutputStream(samplerate=sr, channels=1, dtype="float32",
                                                 device=salida, latency="high")
                        stream.start()
                        sr_actual = sr
                    try:
                        audio = audio * (int(self.leer_cfg("cfg_volumen", "80")) / 100.0)
                    except ValueError:
                        pass
                    audio = audio.reshape(-1, 1)
                    trozo = int(sr * 0.2)
                    for i in range(0, len(audio), trozo):
                        if self._interrumpir.is_set():
                            break
                        stream.write(audio[i:i + trozo])
                    if self._interrumpir.is_set():
                        break
                    stream.write(np.zeros((int(sr * 0.12), 1), dtype=np.float32))
                if stream is not None:
                    stream.close()
                self.ultimo_fallo = ""
                if es_prueba and self.prueba == "generando":
                    self.prueba = "error: no generó audio"
                elif es_prueba:
                    self.prueba = "ok " + self.prueba[len("sonando "):]
            except Exception as e:
                self.ultimo_fallo = f"Falló al hablar ({motor.nombre}): {type(e).__name__}: {e}"
                print(f"[voz] {self.ultimo_fallo}")
                if es_prueba:
                    self.prueba = "error: " + self.ultimo_fallo
            finally:
                self.hablando.clear()
                if self.cola.empty():
                    actividad.terminar("hablando")
                    actividad.terminar("pensando")


class Flujo:
    """Frases que van llegando del cerebro mientras piensa. Se terminan con terminar()."""

    def __init__(self, emocion: str = ""):
        self.emocion = emocion
        self._cola: queue.Queue = queue.Queue()
        self.alguna = False

    def agregar(self, frase: str, emocion: str = ""):
        if emocion and not self.alguna:
            self.emocion = emocion
        self.alguna = True
        self._cola.put(frase)

    def terminar(self):
        self._cola.put(None)

    def frases(self, interrumpir: threading.Event | None = None):
        """Va entregando frases. Se corta si la callan (interrumpir) o si pasan 4 min sin nada."""
        limite = time.time() + 240
        while time.time() < limite:
            if interrumpir is not None and interrumpir.is_set():
                return
            try:
                texto = self._cola.get(timeout=0.2)
            except queue.Empty:
                continue
            if texto is None:
                return
            limite = time.time() + 240
            yield from partir_en_frases(limpiar_para_hablar(texto))


# ============================================================
#  Pruebas desde la consola
# ============================================================

FRASES_PRUEBA = {
    "aburrida": "Pfff. Nada que hacer otra vez. Qué aburrido es ser un programa.",
    "burlona": "¿Otra vez perdiste? Jijiji, eres un desastre precioso.",
    "emocionada": "¡¿Lo lograste?! ¡Sabía que podías!",
    "traviesa": "Uh-oh. Te voy a robar un ratito, ¿okis?",
    "exigente": "Ponme algo divertido ya. Exijo entretenimiento.",
    "curiosa": "Espera, ¿y cómo era? ¡Cuéntamelo todo!",
    "inocente": "¿Yo? Nooo, yo no fui. Bueno, solo un poquito.",
    "pensativa": "A veces me pregunto si lo que siento es mío.",
    "seria": "Oye. Ya es tarde. Cierra todo y duerme.",
    "sarcastica": "Ah, sí, qué gran idea. Brillante.",
    "despedida": "Okis, bye-bye. Que descanses, host.",
    "callejera": "Escucha, choom. Esto es trabajo sucio y paga cero.",
}

if __name__ == "__main__":
    if "--dispositivos" in sys.argv:
        print(listar_dispositivos())
        sys.exit(0)

    if "--ligera" in sys.argv:
        print("Preparando la voz ligera (Kokoro + RVC)...")
        MotorLigero.descargar()
        m = MotorLigero()
        if not m.cargar():
            print("[X]", m.error)
            sys.exit(1)
        print("Voz ligera lista.")
        if "--probar" in sys.argv:
            import sounddevice as sd
            for emocion in ("traviesa", "emocionada", "seria"):
                print(f"  -> {emocion}")
                inicio = time.time()
                audio = m.sintetizar(FRASES_PRUEBA[emocion], emocion)
                print(f"     ({len(audio) / m.sr:.1f}s de audio en {time.time() - inicio:.1f}s)")
                sd.play(audio, m.sr)
                sd.wait()
        sys.exit(0)

    print("Cargando XTTS (la primera vez descarga unos 2 GB)...")
    m = MotorXTTS()
    if not m.cargar():
        print("[X]", m.error)
        sys.exit(1)
    print(f"XTTS lista en {m.dispositivo}. Emociones: {', '.join(m.latentes)}")
    if "--probar" in sys.argv:
        import sounddevice as sd
        for emocion in m.latentes:
            print(f"  -> {emocion}")
            inicio = time.time()
            audio = m.sintetizar(FRASES_PRUEBA.get(emocion, "Hola, soy Capri."), emocion)
            print(f"     ({len(audio) / m.sr:.1f}s de audio en {time.time() - inicio:.1f}s)")
            sd.play(audio, m.sr)
            sd.wait()
        print("Listo.")
