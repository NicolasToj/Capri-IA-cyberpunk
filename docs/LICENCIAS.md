# ⚖️ Licencias

## El código de Capri

El código de este repositorio usa la licencia **[MIT](../LICENSE)**: puedes usarlo, copiarlo, modificarlo y compartirlo, también con fines comerciales, siempre que mantengas el aviso de copyright y la licencia.

Este repositorio **no incluye** ningún modelo de IA, voz ni grabación: se descargan o los pones tú al instalar. Cada uno tiene **su propia licencia**, y algunas **no permiten uso comercial**.

## 🤖 Modelos de IA (se descargan al instalar)

| Modelo | Para qué | Licencia | ¿Uso comercial? |
|---|---|---|---|
| Qwen2.5 7B (`qwen2.5:7b`) | Cerebro | Apache-2.0 | ✅ Sí |
| Qwen2.5 3B (`qwen2.5:3b`) | Cerebro en modo juego | Qwen Research License | ❌ No (solo investigación / personal) |
| Qwen2.5-VL 3B (`qwen2.5vl:3b`) | Ojos (visión) | [Qwen Research License](https://huggingface.co/Qwen/Qwen2.5-VL-3B-Instruct/blob/main/LICENSE) | ❌ No |
| nomic-embed-text | Memoria (embeddings) | Apache-2.0 | ✅ Sí |
| Whisper (faster-whisper) | Oídos | MIT | ✅ Sí |
| XTTS v2 (Coqui) | Voz con emoción | Coqui Public Model License (CPML) | ❌ No |
| Kokoro-82M | Voz ligera (base) | Apache-2.0 | ✅ Sí |
| Microsoft Edge TTS (servicio en línea) | Voz nítida | Términos de servicio de Microsoft | ⚠️ Revisa sus términos |

> **En resumen:** para uso personal no hay problema. Si quieres usar a Capri en algo que genere dinero (streams monetizados, videos con anuncios, un producto), cambia el cerebro de juego y los ojos por modelos con licencia comercial y no uses la voz XTTS.

## 🐍 Librerías de Python

| Librería | Licencia |
|---|---|
| FastAPI | MIT |
| Uvicorn | BSD-3-Clause |
| HTTPX | BSD-3-Clause |
| NumPy | BSD-3-Clause |
| python-dotenv | BSD-3-Clause |
| tzdata | Apache-2.0 |
| Pillow | MIT-CMU |
| mss | MIT |
| psutil | BSD-3-Clause |
| pystray | LGPL-3.0 |
| edge-tts | LGPL-3.0 |
| soundfile | BSD-3-Clause |
| sounddevice | MIT |
| pynput | LGPL-3.0 |
| RapidOCR (onnxruntime) | Apache-2.0 |
| ONNX Runtime | MIT |
| winocr | MIT |
| faster-whisper | MIT |
| coqui-tts | MPL-2.0 |
| kokoro-onnx | MIT |
| infer-rvc-python | MIT |
| librosa | ISC |

Las librerías LGPL y MPL se usan sin modificarlas y se instalan por separado (con `pip`), así que no afectan la licencia MIT del código de Capri.

## 🟩 Librerías de Node.js (bot de Discord)

| Librería | Licencia |
|---|---|
| discord.js | Apache-2.0 |
| @discordjs/voice | Apache-2.0 |
| @snazzah/davey | MIT |
| prism-media | Apache-2.0 |
| opusscript | MIT |
| libsodium-wrappers | ISC |

## 🎮 Servicios y marcas

- **League of Legends** es una marca de Riot Games, Inc. Capri usa las APIs **locales** que el propio cliente y el juego exponen en tu PC (LCU y Live Client Data). Este proyecto no está afiliado ni respaldado por Riot Games.
- **Discord** es una marca de Discord Inc. El bot usa la API oficial de bots.
- El ojo, el icono y el banner de este repositorio están dibujados por código (`escritorio.py`), no son imágenes de terceros.

## 🎙️ Voces

No se incluye ninguna voz. Si pones audios en `voz/muestras/` o un modelo RVC en `voz/rvc/`, **usa solo voces que tengas derecho a usar**: tu propia voz, una voz con permiso o una voz sintética. No clones la voz de nadie sin su consentimiento.
