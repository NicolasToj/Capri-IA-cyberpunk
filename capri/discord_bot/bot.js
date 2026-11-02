// Oídos de Capri en Discord.
// Entra al canal de voz donde estás tú (DISCORD_USUARIO), escucha a cada persona por separado
// y le manda a Capri (http://127.0.0.1:PUERTO) el audio de cada frase con el nombre de quien habló.
// Capri lo convierte en texto en tu PC y lo recuerda solo unos minutos. Nada se graba.
// Se controla desde Capri por http://127.0.0.1:PUERTO_BOT/entrar , /salir y /estado

const http = require('http');
const { Readable } = require('stream');
const { Client, GatewayIntentBits, ChannelType } = require('discord.js');
const {
  joinVoiceChannel, getVoiceConnection, entersState, VoiceConnectionStatus, EndBehaviorType,
  createAudioPlayer, createAudioResource, AudioPlayerStatus, StreamType, NoSubscriberBehavior,
} = require('@discordjs/voice');
const prism = require('prism-media');

const TOKEN = process.env.DISCORD_BOT_TOKEN || '';
const USUARIO = (process.env.DISCORD_USUARIO || '').trim().toLowerCase();
const CAPRI = `http://127.0.0.1:${process.env.CAPRI_PUERTO || 8000}`;
const CAPRI_TOKEN = process.env.CAPRI_TOKEN || '';
const PUERTO_BOT = Number(process.env.PUERTO_BOT || 8765);

if (!TOKEN) { console.error('[discord] falta DISCORD_BOT_TOKEN en .env'); process.exit(1); }

// Leer mensajes necesita "Message Content Intent" activado en el portal de Discord (Bot -> Privileged Gateway Intents)
const LEER_TEXTO = process.env.DISCORD_TEXTO !== '0';
const intents = [GatewayIntentBits.Guilds, GatewayIntentBits.GuildVoiceStates];
if (LEER_TEXTO) intents.push(GatewayIntentBits.GuildMessages, GatewayIntentBits.MessageContent);
const client = new Client({ intents });

// Su voz dentro de Discord: frases en fila, de a una
const reproductor = createAudioPlayer({ behaviors: { noSubscriber: NoSubscriberBehavior.Pause } });
const filaVoz = [];
function siguienteFrase() {
  if (reproductor.state.status !== AudioPlayerStatus.Idle || !filaVoz.length) return;
  const pcm = filaVoz.shift();
  reproductor.play(createAudioResource(Readable.from([pcm]), { inputType: StreamType.Raw }));
}
reproductor.on(AudioPlayerStatus.Idle, siguienteFrase);
reproductor.on('error', (e) => console.error('[discord] reproductor:', e.message));
const estado = { listo: false, canal: null, servidor: null, error: '' };
const hablando = new Set();

// Te reconoce por cualquiera de tus nombres: usuario, nombre visible, apodo del server o ID
function nombresDe(member, user) {
  return [user?.id, user?.username, user?.globalName, member?.displayName, member?.nickname]
    .filter(Boolean).map((n) => String(n).toLowerCase().trim());
}

function esDueno(vs) {
  if (!USUARIO) return false;
  const nombres = nombresDe(vs.member, vs.member?.user || client.users.cache.get(vs.id));
  return vs.id === USUARIO || nombres.includes(USUARIO);
}

async function buscarCanalDelDueno() {
  const encontrados = [];
  const humanos = [];
  for (const guild of client.guilds.cache.values()) {
    for (const vs of guild.voiceStates.cache.values()) {
      if (!vs.channelId || vs.id === client.user.id) continue;
      // si ya estabas en el canal antes de que el bot se conectara, Discord no manda tus datos: se piden
      let member = vs.member;
      if (!member) member = await guild.members.fetch(vs.id).catch(() => null);
      const nombres = nombresDe(member, member?.user);
      encontrados.push(`${nombres[1] || vs.id} en #${vs.channel?.name}`);
      if (!member?.user?.bot) humanos.push(vs.channel);
      if (vs.id === USUARIO || nombres.includes(USUARIO)) return { canal: vs.channel, encontrados };
    }
  }
  // Si no sé tu usuario pero hay UNA sola persona en voz en tus servidores, eres tú
  if (!USUARIO && humanos.length === 1) return { canal: humanos[0], encontrados };
  return { canal: null, encontrados };
}

const nombresCache = new Map();
// El nombre de quien habla (se le pregunta a Discord una vez por persona; sin permisos especiales)
async function nombreDe(guild, userId) {
  if (!nombresCache.has(userId)) {
    const m = guild.members.cache.get(userId) || await guild.members.fetch(userId).catch(() => null);
    const nombre = m ? (m.displayName || m.user.globalName || m.user.username)
                     : (client.users.cache.get(userId)?.username || `alguien ${userId.slice(-4)}`);
    nombresCache.set(userId, m && esDueno({ id: userId, member: m }) ? `${nombre} (dueño)` : nombre);
  }
  return nombresCache.get(userId);
}

// 48 kHz estéreo -> 16 kHz mono (lo que necesita Whisper)
function a16kMono(pcm) {
  const entrada = new Int16Array(pcm.buffer, pcm.byteOffset, Math.floor(pcm.length / 2));
  const cuadros = Math.floor(entrada.length / 2);
  const salida = new Int16Array(Math.floor(cuadros / 3));
  for (let i = 0; i < salida.length; i++) {
    let suma = 0;
    for (let k = 0; k < 3; k++) {
      const j = (i * 3 + k) * 2;
      suma += entrada[j] + entrada[j + 1];
    }
    salida[i] = Math.max(-32768, Math.min(32767, Math.round(suma / 6)));
  }
  return Buffer.from(salida.buffer);
}

function mandarACapri(quien, pcm16) {
  console.log(`[discord] ${quien}: ${(pcm16.length / 32000).toFixed(1)} s de audio -> Capri`);
  const req = http.request(`${CAPRI}/discord/escucha?quien=${encodeURIComponent(quien)}`, {
    method: 'POST', headers: { 'x-token': CAPRI_TOKEN, 'Content-Type': 'application/octet-stream' }, timeout: 60000,
  }, (res) => res.resume());
  req.on('error', (e) => console.error('[discord] no pude hablar con Capri:', e.message));
  req.end(pcm16);
}

function escuchar(conexion, guild) {
  const receptor = conexion.receiver;
  receptor.speaking.on('start', (userId) => {
    if (hablando.has(userId) || userId === client.user.id) return;
    hablando.add(userId);
    const opus = receptor.subscribe(userId, { end: { behavior: EndBehaviorType.AfterSilence, duration: 700 } });
    const decodificador = new prism.opus.Decoder({ rate: 48000, channels: 2, frameSize: 960 });
    const trozos = [];
    let total = 0;
    opus.on('error', (e) => console.error('[discord] audio:', e.message));
    decodificador.on('error', (e) => console.error('[discord] opus:', e.message));
    decodificador.on('data', (d) => {
      trozos.push(d);
      total += d.length;
      if (total >= 48000 * 4 * 8) {          // si habla mucho rato, se lo manda a Capri de a 8 s (no espera al final)
        const pcm = a16kMono(Buffer.concat(trozos));
        nombreDe(guild, userId).then((n) => mandarACapri(n, pcm));
        trozos.length = 0;
        total = 0;
      }
    });
    const terminar = () => {
      hablando.delete(userId);
      if (total < 48000 * 4 * 0.4) return;                                   // menos de 0,4 s: ruido
      const pcm = a16kMono(Buffer.concat(trozos));
      nombreDe(guild, userId).then((n) => mandarACapri(n, pcm));
    };
    decodificador.once('end', terminar);
    opus.once('end', () => decodificador.end());
    opus.pipe(decodificador);
  });
}

async function entrar() {
  if (!estado.listo) return { ok: false, motivo: 'el bot todavía no se conecta a Discord' };
  // una conexión vieja medio muerta impide volver a entrar: se tira
  for (const g of client.guilds.cache.values()) {
    const vieja = getVoiceConnection(g.id);
    if (vieja && vieja.state.status !== VoiceConnectionStatus.Ready) { vieja.destroy(); estado.canal = null; }
  }
  const { canal, encontrados } = await buscarCanalDelDueno();
  console.log(`[discord] buscando a "${USUARIO}"... ${encontrados.length ? 'en voz: ' + encontrados.join(', ') : 'nadie en voz'}`);
  if (!canal) {
    const servidores = client.guilds.cache.map((g) => g.name).join(', ') || 'ninguno';
    const quienes = encontrados.length ? `En voz veo a: ${encontrados.join(', ')}.` : 'No veo a nadie en canales de voz.';
    return { ok: false, motivo: `no te encuentro como "${USUARIO}" en un canal de voz. Estoy en: ${servidores}. ${quienes}` };
  }
  console.log(`[discord] entrando a #${canal.name} (${canal.guild.name})...`);
  const conexion = joinVoiceChannel({
    channelId: canal.id, guildId: canal.guild.id, adapterCreator: canal.guild.voiceAdapterCreator,
    selfDeaf: false, selfMute: false,      // sin mute: así puede hablar en el canal
  });
  conexion.subscribe(reproductor);
  conexion.on('stateChange', async (a, b) => {
    console.log(`[discord] conexión: ${a.status} -> ${b.status}`);
    if (b.status === VoiceConnectionStatus.Disconnected) {
      // Discord a veces corta un segundo (cambio de región): espera a que vuelva; si no, sale de verdad
      try {
        await Promise.race([entersState(conexion, VoiceConnectionStatus.Signalling, 5000),
                            entersState(conexion, VoiceConnectionStatus.Connecting, 5000)]);
      } catch { try { conexion.destroy(); } catch {} }
    }
    if (b.status === VoiceConnectionStatus.Destroyed) {
      estado.canal = null; estado.servidor = null; estado.canalId = null; filaVoz.length = 0;   // así su voz vuelve a tus parlantes
    }
  });
  conexion.on('error', (e) => console.error('[discord] error de conexión:', e.message));
  try {
    await entersState(conexion, VoiceConnectionStatus.Ready, 20000);
  } catch (e) {
    conexion.destroy();
    return { ok: false, motivo: `no pude conectarme al canal (${e.message})` };
  }
  escuchar(conexion, canal.guild);
  estado.canal = canal.name;
  estado.canalId = canal.id;
  estado.servidor = canal.guild.name;
  console.log(`[discord] escuchando en #${canal.name} (${canal.guild.name})`);
  return { ok: true, canal: canal.name, servidor: canal.guild.name };
}

function salir() {
  let salio = false;
  for (const guild of client.guilds.cache.values()) {
    const c = getVoiceConnection(guild.id);
    if (c) { c.destroy(); salio = true; }
  }
  estado.canal = null;
  estado.servidor = null;
  estado.canalId = null;
  return { ok: true, estaba: salio };
}

// Si sales del canal, ella también sale
client.on('voiceStateUpdate', (antes, despues) => {
  if (antes.id === despues.id && esDueno(despues) && antes.channelId && !despues.channelId && estado.canal) {
    salir();
    console.log('[discord] el usuario se fue del canal: salgo yo también');
  }
});

client.once('ready', () => {
  estado.listo = true;
  console.log(`[discord] conectada como ${client.user.tag} en ${client.guilds.cache.size} servidor(es)`);
});

// Mensajes de texto: SOLO mientras Capri está en la llamada, y solo de ese servidor
client.on('messageCreate', async (m) => {
  if (!m.author.bot && /^\s*!capri\b/i.test(m.content || '') && !estado.canal) {
    console.log('[discord] !capri ignorado: Capri no está en una llamada');
    m.react('💤').catch(() => {});
    return;
  }
  if (!estado.canal || m.author.bot || !m.guild || m.guild.name !== estado.servidor || !m.content) return;
  const quien = await nombreDe(m.guild, m.author.id);
  const cmd = m.content.match(/^\s*!capri\b[\s,:]*(.*)$/is);
  if (cmd) {
    if (!cmd[1].trim()) { m.reply('¿Qué? Escribe algo después de !capri, genio.').catch(() => {}); return; }
    console.log(`[discord] !capri de ${quien} en #${m.channel.name}: ${cmd[1].trim().slice(0, 80)}`);
    m.react('👀').catch((e) => console.error('[discord] no pude reaccionar (¿permisos?):', e.message));
    m.channel.sendTyping().catch(() => {});
    const r = await preguntarACapri(m, quien, cmd[1].trim());
    console.log(`[discord] !capri -> ${r.respuesta ? 'respondo' : (r.ocupada ? 'ocupada con el usuario' : 'sin respuesta')}`);
    if (!r.respuesta && !r.ocupada && r.error) m.reply('Me trabé pensando 😵 intenta otra vez.').catch(() => {});
    if (r.respuesta) m.reply({ content: r.respuesta.slice(0, 1900), allowedMentions: { repliedUser: false, parse: [] } })
      .catch((e) => console.error('[discord] no pude responder (¿permiso de Enviar mensajes?):', e.message));
    else if (r.ocupada) m.react('⏳').catch(() => {});
    return;
  }
  const datos = JSON.stringify({ quien, canal: m.channel.name, texto: m.content.slice(0, 500) });
  const req = http.request(`${CAPRI}/discord/mensaje`, {
    method: 'POST', headers: { 'x-token': CAPRI_TOKEN, 'Content-Type': 'application/json' }, timeout: 10000,
  }, (res) => res.resume());
  req.on('error', () => {});
  req.end(datos);
});

// Quiénes están en la llamada (la de Capri, o la del usuario si ella no está en ninguna)
async function quienes() {
  let canal = estado.canalId ? client.channels.cache.get(estado.canalId) : null;
  if (!canal) canal = (await buscarCanalDelDueno()).canal;
  if (!canal) return { ok: false, motivo: 'No estás en ningún canal de voz que yo vea' };
  const personas = [];
  for (const [id, vs] of canal.guild.voiceStates.cache) {
    if (vs.channelId !== canal.id || id === client.user.id) continue;
    const n = await nombreDe(canal.guild, id);
    const marcas = [vs.selfMute || vs.serverMute ? 'muteado' : '', vs.selfDeaf || vs.serverDeaf ? 'ensordecido' : '',
                    vs.streaming ? 'transmitiendo' : '', vs.selfVideo ? 'con cámara' : ''].filter(Boolean);
    personas.push(marcas.length ? `${n} (${marcas.join(', ')})` : n);
  }
  const textos = canal.guild.channels.cache.filter((c) => c.type === ChannelType.GuildText && c.viewable).map((c) => c.name);
  return { ok: true, canal: canal.name, servidor: canal.guild.name, personas, canales_texto: textos.slice(0, 30),
           capri_dentro: estado.canalId === canal.id };
}

// "!capri ..." en el chat: responde por escrito (solo mientras está en la llamada y si el usuario no le está hablando)
function preguntarACapri(m, quien, texto) {
  return new Promise((ok) => {
    const datos = JSON.stringify({ quien, canal: m.channel.name, texto: texto.slice(0, 500) });
    const req = http.request(`${CAPRI}/discord/pregunta`, {
      method: 'POST', headers: { 'x-token': CAPRI_TOKEN, 'Content-Type': 'application/json' }, timeout: 120000,
    }, (res) => {
      const p = []; res.on('data', (d) => p.push(d));
      res.on('end', () => { try { ok(JSON.parse(Buffer.concat(p).toString())); } catch { ok({}); } });
    });
    req.on('error', () => ok({}));
    req.on('timeout', () => { req.destroy(); ok({}); });
    req.end(datos);
  });
}

// Leer los últimos mensajes de un canal (cuando el usuario se lo pide)
function parecido(a, b) {
  a = a.toLowerCase().replace(/[^a-z0-9ñáéíóú]/g, ''); b = b.toLowerCase().replace(/[^a-z0-9ñáéíóú]/g, '');
  return a && b && (a === b || a.includes(b) || b.includes(a));
}
async function leer(nombreCanal, cuantos) {
  if (!LEER_TEXTO) return { ok: false, motivo: 'leer mensajes está apagado' };
  const servidores = estado.servidor ? client.guilds.cache.filter((g) => g.name === estado.servidor) : client.guilds.cache;
  let canal = null;
  for (const g of servidores.values()) {
    const textos = g.channels.cache.filter((c) => c.isTextBased && c.isTextBased() && c.viewable);
    canal = nombreCanal ? textos.find((c) => parecido(c.name, nombreCanal))
                        : (textos.find((c) => c.name === estado.canal) || textos.find((c) => c.type === ChannelType.GuildText));
    if (canal) break;
  }
  if (!canal) return { ok: false, motivo: `no encontré un canal de texto "${nombreCanal || ''}"` };
  try {
    const msgs = await canal.messages.fetch({ limit: Math.min(50, cuantos || 20) });
    const lista = [];
    for (const m of [...msgs.values()].reverse()) {
      if (!m.content) continue;
      lista.push({ quien: m.author.bot ? m.author.username : await nombreDe(canal.guild, m.author.id),
                   texto: m.content.slice(0, 400), hace: Math.round((Date.now() - m.createdTimestamp) / 60000) });
    }
    return { ok: true, canal: canal.name, mensajes: lista };
  } catch (e) {
    return { ok: false, motivo: `no pude leer #${canal.name} (${e.message}). ¿Activaste "Message Content Intent"?` };
  }
}

function leerCuerpo(req) {
  return new Promise((ok) => { const p = []; req.on('data', (d) => p.push(d)); req.on('end', () => ok(Buffer.concat(p))); });
}

http.createServer(async (req, res) => {
  let r;
  try {
    if (req.url.startsWith('/hablar')) {
      // audio de Capri: 48 kHz, estéreo, 16 bits
      const pcm = await leerCuerpo(req);
      if (!estado.canal) r = { ok: false, motivo: 'no estoy en una llamada' };
      else { filaVoz.push(pcm); siguienteFrase(); r = { ok: true, segundos: pcm.length / 192000 }; }
    } else if (req.url.startsWith('/callar')) {
      filaVoz.length = 0; reproductor.stop(true); r = { ok: true };
    } else if (req.url.startsWith('/quienes')) {
      r = await quienes();
    } else if (req.url.startsWith('/leer')) {
      const u = new URL(req.url, 'http://x');
      r = await leer(u.searchParams.get('canal') || '', Number(u.searchParams.get('n') || 20));
    } else
    if (req.url.startsWith('/entrar')) r = await entrar();
    else if (req.url.startsWith('/salir')) r = salir();
    else r = { ...estado };
  } catch (e) {
    r = { ok: false, motivo: e.message };
  }
  res.writeHead(200, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(r));
}).on('error', (e) => {
  console.error(`[discord] no pude abrir el puerto ${PUERTO_BOT} (${e.message}). ¿Quedó otro bot abierto? Reinicia a Capri.`);
  process.exit(1);
}).listen(PUERTO_BOT, '127.0.0.1');

// Si la Capri que me abrió ya no existe (se reinició o actualizó), me cierro al toque
const CAPRI_PID = Number(process.env.CAPRI_PID || 0);
if (CAPRI_PID) setInterval(() => {
  try { process.kill(CAPRI_PID, 0); } catch { salir(); process.exit(0); }
}, 5000);

// Si Capri se apaga, el bot también (para que no quede colgado en tu Discord)
let fallos = 0;
setInterval(() => {
  http.get(`${CAPRI}/manifest.webmanifest`, (res) => { fallos = 0; res.resume(); })
    .on('error', () => { if (++fallos >= 3) { salir(); process.exit(0); } });
}, 15000);

client.login(TOKEN).catch((e) => {
  estado.error = /disallowed intents/i.test(e.message)
    ? 'Para leer mensajes activa "Message Content Intent" en el portal de Discord (Bot -> Privileged Gateway Intents), o apaga "Leer mensajes" en Capri.'
    : e.message;
  console.error('[discord] no pude iniciar sesión (¿token correcto?):', e.message);
});
