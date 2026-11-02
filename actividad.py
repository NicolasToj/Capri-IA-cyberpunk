"""
Qué está haciendo Capri en este momento (lo usan el indicador flotante y el chat).
  inactivo | escuchando | entendiendo | mirando | pensando | hablando
"""
import time
import threading

_lock = threading.Lock()
_estado = {"estado": "inactivo", "texto": "", "desde": time.time()}

TEXTOS = {
    "escuchando": "Te escucho...",
    "entendiendo": "Entendiendo...",
    "pensando": "Pensando...",
    "mirando": "Mirando...",
    "hablando": "Hablando...",
}


def poner(estado: str, texto: str = ""):
    with _lock:
        _estado.update(estado=estado, texto=texto or TEXTOS.get(estado, ""), desde=time.time())


def leer() -> dict:
    with _lock:
        datos = dict(_estado)
    # Por si algo se queda colgado: a los 3 minutos vuelve a inactivo
    limite = 15 if datos["estado"] in ("escuchando", "entendiendo") else 180   # "escuchando" no se queda pegado
    if datos["estado"] != "inactivo" and time.time() - datos["desde"] > limite:
        poner("inactivo")
        return leer()
    return datos


def terminar(si_estaba: str):
    """Vuelve a inactivo solo si sigue en ese estado (para no pisar uno más nuevo)."""
    with _lock:
        if _estado["estado"] == si_estaba:
            _estado.update(estado="inactivo", texto="", desde=time.time())
