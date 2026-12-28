'use strict';
const $ = id => document.getElementById(id);
const SCHEMA = window.CONFIG_SCHEMA;
const CATEGORIES = {
  bot: 'Bot status', roles: 'Roles and permissions', autoleave: 'Leaving the voice channel', audio: 'Audio and queue', features: 'Commands',
  downloads: 'Downloads', cache: 'Cache', security: 'Security', webpanel: 'Web panel', advanced: 'Advanced',
};
// View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Connect, Speak
const PERMISSIONS = 3263488;
const HIDDEN = ['webpanel_password', 'radio_stations'];
const config = Object.fromEntries(Object.entries(SCHEMA).map(([key, info]) => [key, info.default]));
const errors = {};

// Works for forks and renamed repositories too.
const pages = location.hostname.match(/^([a-z0-9-]+)\.github\.io$/i);
const repoName = (location.pathname.split('/')[1] || '').match(/^[\w.-]+$/)?.[0];
const REPO = pages && repoName && !repoName.endsWith('.html') ? `${pages[1]}/${repoName}` : 'VulcanoSoftware/VulcanoMusicPublic';
const FOLDER = REPO.split('/')[1];

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

// === Validation (the bot checks everything again when it starts) ===
const isUrl = value => { try { return !/\s/.test(value) && ['http:', 'https:'].includes(new URL(value).protocol); } catch { return false; } };

function parseSetting(info, raw) {
  if (info.type === 'bool') return { value: raw };
  const text = raw.trim();
  if (info.type === 'int' || info.type === 'float') {
    const value = Number(text);
    if (!text || !Number.isFinite(value) || value < info.min || value > info.max || (info.type === 'int' && !Number.isInteger(value))) {
      return { error: `Enter a ${info.type === 'int' ? 'whole ' : ''}number between ${info.min} and ${info.max}.` };
    }
    return { value };
  }
  if (info.type === 'role') return /^\d{0,20}$/.test(text) ? { value: text || '0' } : { error: 'Enter the numeric role ID.' };
  if (info.type === 'url') return !text ? { value: null } : isUrl(text) ? { value: text } : { error: 'Enter an address that starts with http:// or https://.' };
  if (info.type === 'cookiefile') return /^[\w.-]+\.txt$/.test(text) ? { value: text } : { error: 'Enter the name of a .txt file.' };
  if (text.length > (info.max_length ?? 128)) return { error: 'This text is too long.' };
  return { value: text };
}

function setError(key, input, message, text) {
  if (text) errors[key] = text; else delete errors[key];
  input.setAttribute('aria-invalid', String(Boolean(text)));
  if (message) { message.textContent = text || ''; message.classList.add('error'); }
}

// === Settings, built from the bot's own schema ===
function buildSettings() {
  for (const [category, title] of Object.entries(CATEGORIES)) {
    const body = el('div', { className: 'body' });
    if (category === 'roles') {
      body.append(el('p', { textContent: 'Without roles, everyone in your server can control the bot. To get a role ID, turn on Developer Mode in Discord under Settings > Advanced, then right-click the role and choose Copy Role ID.' }));
    }
    for (const [key, info] of Object.entries(SCHEMA)) {
      if (info.category === category && !HIDDEN.includes(key)) body.append(settingRow(key, info));
    }
    if (body.querySelector('.setting')) $('settings').append(el('details', {}, el('summary', { textContent: title }), body));
  }
}

function settingRow(key, info) {
  let input;
  if (info.type === 'select') {
    input = el('select', {}, ...info.options.map(o => el('option', { value: o, textContent: o[0].toUpperCase() + o.slice(1) })));
    input.value = info.default;
  } else if (info.type === 'bool') {
    input = el('input', { type: 'checkbox', checked: info.default });
  } else {
    const number = info.type === 'int' || info.type === 'float';
    input = el('input', { type: number ? 'number' : 'text', autocomplete: 'off', value: info.type === 'role' && info.default === '0' ? '' : info.default ?? '' });
    if (number) Object.assign(input, { min: info.min, max: info.max, step: info.type === 'int' ? 1 : 'any' });
    if (info.type === 'role') input.placeholder = 'No role';
  }
  input.id = 'set-' + key;
  const message = el('p', { className: 'msg' });
  input.addEventListener('input', () => {
    const { value, error } = parseSetting(info, info.type === 'bool' ? input.checked : input.value);
    if (!error) config[key] = value;
    setError(key, input, message, error);
    update();
  });
  return el('div', { className: 'setting' },
    el('label', { htmlFor: input.id }, el('b', { textContent: info.label }), el('span', { textContent: info.description })), input, message);
}

// === Radio stations ===
function addStation(station = { emoji: '🎵', name: '', url: '' }, id = null) {
  const field = (key, label, type) => {
    const input = el('input', { type, value: station[key], className: key, placeholder: label, autocomplete: 'off' });
    input.setAttribute('aria-label', label);
    input.addEventListener('input', update);
    return input;
  };
  const remove = el('button', { type: 'button', className: 'ghost', textContent: 'Remove' });
  const row = el('div', { className: 'station' }, field('emoji', 'Emoji', 'text'), field('name', 'Name', 'text'), field('url', 'Stream address', 'url'), remove);
  row.station = { id, image: station.image || null };
  remove.addEventListener('click', () => { row.remove(); update(); });
  $('stations').append(row);
  return row;
}

function readStations() {
  const stations = {};
  delete errors.stations;
  for (const row of $('stations').children) {
    const [emoji, name, url] = ['emoji', 'name', 'url'].map(c => row.querySelector('.' + c).value.trim());
    const valid = !name && !url || isUrl(url);
    row.querySelector('.url').setAttribute('aria-invalid', String(!valid));
    if (!valid) { errors.stations = `Radio station "${name || 'without a name'}" needs a stream address that starts with http:// or https://.`; continue; }
    if (!url) continue;
    const base = row.station.id || name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 50) || 'station';
    let id = base;
    for (let n = 2; Object.hasOwn(stations, id); n++) id = `${base}-${n}`;
    stations[id] = { name: (name || id).slice(0, 80), url, emoji: emoji || '🎵', image: row.station.image };
  }
  return stations;
}

// === Output files ===
const platform = () => document.querySelector('input[name=platform]:checked').value;

function buildEnv() {
  const docker = platform() === 'docker';
  const lines = ['# Keep this file private. Never put it on GitHub.', `DISCORD_TOKEN=${$('token').value.trim()}`];
  if ($('password').value) lines.push(`WEBPANEL_PASSWORD=${$('password').value}`);
  lines.push(`${docker ? 'WEBPANEL_BIND' : 'WEBPANEL_HOST'}=${$('access').value}`);
  if (docker && config.webpanel_port !== 8080) lines.push(`WEBPANEL_PORT=${config.webpanel_port}`);
  for (const [name, id] of [['YOUTUBE_API_KEY', 'youtube'], ['SPOTIFY_CLIENT_ID', 'spotify-id'], ['SPOTIFY_CLIENT_SECRET', 'spotify-secret']]) {
    if ($(id).value.trim()) lines.push(`${name}=${$(id).value.trim()}`);
  }
  return lines.join('\n') + '\n';
}

function toYaml(object, indent = '') {
  return Object.entries(object).map(([key, value]) => {
    // A JSON string, number, boolean or null is valid YAML.
    if (value === null || typeof value !== 'object') return `${indent}${key}: ${JSON.stringify(value)}\n`;
    return Object.keys(value).length ? `${indent}${key}:\n${toYaml(value, indent + '  ')}` : `${indent}${key}: {}\n`;
  }).join('');
}

function buildConfig() {
  const data = { ...config, webpanel_password: '', radio_stations: readStations() };
  // In Docker the port inside the container is fixed; WEBPANEL_PORT in .env is the outside port.
  if (platform() === 'docker') data.webpanel_port = 8080;
  return '# Made with the VulcanoMusic config generator.\n' + toYaml(data);
}

// Minimal ZIP writer without compression. A ZIP keeps the name ".env" intact, which browsers often change.
function crc32(bytes) {
  let crc = ~0;
  for (const byte of bytes) {
    crc ^= byte;
    for (let i = 0; i < 8; i++) crc = (crc >>> 1) ^ (0xEDB88320 & -(crc & 1));
  }
  return ~crc >>> 0;
}

function makeZip(files) {
  const encoder = new TextEncoder(), parts = [], directory = [];
  const now = new Date();
  const time = now.getHours() << 11 | now.getMinutes() << 5 | now.getSeconds() >> 1;
  const date = now.getFullYear() - 1980 << 9 | now.getMonth() + 1 << 5 | now.getDate();
  const pack = fields => {
    const view = new DataView(new ArrayBuffer(fields.reduce((sum, [size]) => sum + size, 0)));
    let at = 0;
    for (const [size, value] of fields) { size === 2 ? view.setUint16(at, value, true) : view.setUint32(at, value, true); at += size; }
    return new Uint8Array(view.buffer);
  };
  let offset = 0;
  for (const [name, text] of Object.entries(files)) {
    const nameBytes = encoder.encode(name), data = encoder.encode(text);
    const shared = [[2, 20], [2, 0x800], [2, 0], [2, time], [2, date], [4, crc32(data)], [4, data.length], [4, data.length], [2, nameBytes.length], [2, 0]];
    const local = pack([[4, 0x04034b50], ...shared]);
    directory.push(pack([[4, 0x02014b50], [2, 20], ...shared, [2, 0], [2, 0], [2, 0], [4, 0], [4, offset]]), nameBytes);
    parts.push(local, nameBytes, data);
    offset += local.length + nameBytes.length + data.length;
  }
  const count = Object.keys(files).length, size = directory.reduce((sum, p) => sum + p.length, 0);
  return new Blob([...parts, ...directory, pack([[4, 0x06054b50], [2, 0], [2, 0], [2, count], [2, count], [4, size], [4, offset], [2, 0]])], { type: 'application/zip' });
}

// === Start guide ===
function command(text) {
  const button = el('button', { type: 'button', className: 'ghost', textContent: 'Copy' });
  button.addEventListener('click', () => copy(text, button));
  return el('div', { className: 'command' }, el('pre', { textContent: text }), button);
}
const link = (href, textContent) => el('a', { href, textContent, target: '_blank', rel: 'noopener' });
const code = textContent => el('code', { textContent });

function renderGuide() {
  const kind = platform(), port = config.webpanel_port;
  const clone = command(`git clone https://github.com/${REPO}.git\ncd ${FOLDER}`);
  const extract = ['Download the zip below and extract it into the ', code(FOLDER), ' folder. Replace ', code('config.yml'), ' when asked.'];
  const steps = {
    docker: [
      ['Install ', link('https://docs.docker.com/get-started/get-docker/', 'Docker'), ' and ', link('https://git-scm.com/downloads', 'Git'), '. On Windows and macOS, start Docker Desktop.'],
      ['Open a terminal and download the bot:', clone],
      extract,
      ['Start the bot. The first time takes a few minutes:', command('docker compose up -d --build')],
      ['Check the log. You should see "Logged in as":', command('docker compose logs -f')],
    ],
    unix: [
      ['Install Git, Python 3.11 or 3.12, FFmpeg and ', link('https://docs.deno.com/runtime/getting_started/installation/', 'Deno'), ' (YouTube needs it). On Debian or Ubuntu:', command('sudo apt install -y git python3-venv ffmpeg'), 'On macOS with Homebrew:', command('brew install git python@3.12 ffmpeg deno')],
      ['Download the bot:', clone],
      extract,
      ['Install the Python packages:', command('python3 -m venv .venv\n.venv/bin/pip install -r requirements.txt')],
      ['Start the bot. You should see "Logged in as":', command('.venv/bin/python main.py')],
    ],
    windows: [
      ['Open PowerShell and install what the bot needs:', command('winget install Git.Git\nwinget install Python.Python.3.12\nwinget install Gyan.FFmpeg\nwinget install DenoLand.Deno')],
      ['Close PowerShell, open it again and download the bot:', clone],
      extract,
      ['Install the Python packages:', command('py -3.12 -m venv .venv\n.venv\\Scripts\\pip install -r requirements.txt')],
      ['Start the bot. You should see "Logged in as":', command('.venv\\Scripts\\python main.py')],
    ],
  }[kind];
  steps.push(['Join a voice channel in Discord and type ', code('/play'), ' followed by a song.']);
  if (config.webpanel_enabled) {
    const address = `http://localhost:${port}`;
    steps.push(['Open the web panel at ', link(address, address), $('password').value ? ' and log in with your web panel password.' : '. The temporary password is in the log.']);
  }
  $('guide').replaceChildren(...steps.map(parts => el('li', {}, ...parts)));
}

async function copy(text, button) {
  let done = 'Copied';
  try { await navigator.clipboard.writeText(text); } catch { done = 'Copy failed'; }
  button.textContent = done;
  setTimeout(() => { button.textContent = 'Copy'; }, 1500);
}

// === Main update ===
function checkToken() {
  const token = $('token').value.trim(), message = $('token-msg');
  const valid = /^[\w-]{20,}\.[\w-]{5,}\.[\w-]{20,}$/.test(token);
  $('invite').hidden = true;
  $('token').setAttribute('aria-invalid', String(Boolean(token) && !valid));
  message.classList.toggle('error', Boolean(token) && !valid);
  if (!token) message.textContent = 'Treat the token like a password. Anyone who has it controls your bot.';
  else if (!valid) message.textContent = 'This does not look like a bot token. Copy it from the Bot page, not the client secret or public key.';
  else {
    message.textContent = 'The token looks right.';
    // The first part of a token is the bot's own ID.
    let id = '';
    try { id = atob(token.split('.')[0].replace(/-/g, '+').replace(/_/g, '/')); } catch { /* no invite link then */ }
    if (/^\d{15,22}$/.test(id)) {
      $('invite-link').href = `https://discord.com/oauth2/authorize?client_id=${id}&permissions=${PERMISSIONS}&scope=bot+applications.commands`;
      $('invite').hidden = false;
    }
  }
  return valid;
}

function update() {
  const tokenOk = checkToken();
  const password = $('password').value;
  const passwordError = password && !/^[\w!@%^*+=.,:?~-]{8,128}$/.test(password)
    ? 'Use at least 8 letters, digits or ! @ % ^ * _ + = . , : ? ~ -' : '';
  setError('password', $('password'), null, passwordError);
  $('password-msg').textContent = passwordError || (password ? 'You need this to log in to the web panel, so keep it somewhere safe.' : 'Without a password, the bot shows a temporary one in its log at every start.');
  $('password-msg').classList.toggle('error', Boolean(passwordError));

  const [youtube, spotifyId, spotifySecret] = ['youtube', 'spotify-id', 'spotify-secret'].map(id => $(id).value.trim());
  delete errors.keys;
  if ([youtube, spotifyId, spotifySecret].some(k => k && !/^[\w-]{10,200}$/.test(k))) errors.keys = 'An API key contains spaces or unexpected characters. Copy it again.';
  else if (Boolean(spotifyId) !== Boolean(spotifySecret)) errors.keys = 'Spotify needs both the client ID and the client secret.';
  $('keys-msg').textContent = errors.keys || '';

  $('config-file').textContent = buildConfig();
  $('env-file').textContent = buildEnv();
  renderGuide();
  const problems = [...(tokenOk ? [] : ['Fill in your Discord bot token in step 1.']),
    ...Object.entries(errors).map(([key, text]) => SCHEMA[key] ? `${SCHEMA[key].label}: ${text}` : key === 'password' ? `Web panel password: ${text}` : text)];
  $('problems').textContent = problems.join(' ');
  $('download').disabled = problems.length > 0;
}

function generatePassword() {
  const letters = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789';
  let password = '';
  while (password.length < 20) {
    const [byte] = crypto.getRandomValues(new Uint8Array(1));
    if (byte < letters.length * 4) password += letters[byte % letters.length];
  }
  $('password').value = password;
}

document.querySelector('.repo-link').href = `https://github.com/${REPO}`;
buildSettings();
for (const [id, station] of Object.entries(SCHEMA.radio_stations.default)) addStation(station, id);
generatePassword();
for (const id of ['token', 'password', 'access', 'youtube', 'spotify-id', 'spotify-secret']) $(id).addEventListener('input', update);
document.querySelectorAll('input[name=platform]').forEach(input => input.addEventListener('change', update));
$('new-password').addEventListener('click', () => { generatePassword(); update(); });
$('add-station').addEventListener('click', () => { addStation().querySelector('.name').focus(); update(); });
document.querySelector('[data-show]').addEventListener('click', e => {
  const input = $(e.target.dataset.show), hidden = input.type === 'password';
  input.type = hidden ? 'text' : 'password';
  e.target.textContent = hidden ? 'Hide' : 'Show';
});
document.querySelectorAll('[data-copy]').forEach(button => button.addEventListener('click', () => copy($(button.dataset.copy).textContent, button)));
$('download').addEventListener('click', () => {
  const url = URL.createObjectURL(makeZip({ '.env': buildEnv(), 'config.yml': buildConfig() }));
  el('a', { href: url, download: 'vulcanomusic-config.zip' }).click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
});
update();
