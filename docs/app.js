'use strict';
const $ = id => document.getElementById(id);
const SCHEMA = window.CONFIG_SCHEMA;
const CATEGORIES = {
  bot: 'Bot status', roles: 'Roles and permissions', autoleave: 'Leaving the voice channel', audio: 'Audio and queue', features: 'Commands',
  downloads: 'Downloads', cache: 'Cache', security: 'Security', webpanel: 'Control panel', advanced: 'Advanced',
};
// View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Connect, Speak
const PERMISSIONS = 3263488;
// The only settings most people care about, in plain words. The rest is under "More settings".
const QUICK = {
  presence_name: { label: 'Status text', description: 'Shown under the bot\'s name in Discord.' },
  default_volume_percent: { label: 'Volume', description: 'How loud the bot starts.', slider: true },
};
// With Docker, this page puts the port in .env by itself.
SCHEMA.webpanel_port.description = 'The port on your computer.';
const HIDDEN = ['webpanel_password', 'radio_stations', 'control_role_id', ...Object.keys(QUICK)];
// Settings that only matter when another one is on.
const ONLY_IF = {
  presence_stream_url: () => config.presence_type === 'streaming',
  auto_leave_timeout_seconds: () => config.auto_leave_enabled,
  auto_leave_only_when_idle: () => config.auto_leave_enabled,
  auto_leave_only_when_empty: () => config.auto_leave_enabled,
  lofi_url: () => config.enable_lofi_command,
  linganguli_url: () => config.enable_ling_command,
  radio_image: () => config.enable_radio_commands,
  cache_max_storage_gb: () => config.cache_enabled,
  webpanel_port: () => config.webpanel_enabled,
};

// Works for forks and renamed repositories too.
const pages = location.hostname.match(/^([a-z0-9-]+)\.github\.io$/i);
const repoName = (location.pathname.split('/')[1] || '').match(/^[\w.-]+$/)?.[0];
const REPO = pages && repoName && !repoName.endsWith('.html') ? `${pages[1]}/${repoName}` : 'VulcanoSoftware/VulcanoMusic';

// A preview of a pull request lives at /preview/pr-<number>/ and installs the bot from that same pull request.
const PREVIEW = location.pathname.match(/\/preview\/pr-(\d+)\//)?.[1];
// Its own folder and port, so testing never touches a bot you already run.
const FOLDER = PREVIEW ? `vulcanomusic-pr-${PREVIEW}` : 'vulcanomusic';
const DEFAULTS = Object.fromEntries(Object.entries(SCHEMA).map(([key, info]) => [key, info.default])); // of the bot itself
if (PREVIEW) SCHEMA.webpanel_port.default = 8081;
const IMAGE = `ghcr.io/${REPO.toLowerCase()}:${PREVIEW ? `preview-pr-${PREVIEW}` : 'latest'}`;
const DEFAULT_IMAGE = 'ghcr.io/vulcanosoftware/vulcanomusic:latest'; // the same as in docker-compose.yml

const config = Object.fromEntries(Object.entries(SCHEMA).map(([key, info]) => [key, info.default]));
const errors = {};
// Filled when someone loads the settings of an existing bot (see import.js).
const knownImages = new Set(); // names of images that are already in the assets folder of that bot
let keptPassword = '', imported = false;
// Everything that only the advanced view shows (see advanced.js). The simple view uses these values too.
const extra = { image: IMAGE, memory: '', autoUpdate: true, autoRestart: true, weekday: '6', timezone: '', lines: [], onlyChanged: false };
let advancedView = false;
const PASSWORD = /^[\w!@%^*+=.,:?~-]{8,128}$/;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

// === Validation (the bot checks everything again when it starts) ===
const isUrl = value => { try { return !/\s/.test(value) && ['http:', 'https:'].includes(new URL(value).protocol); } catch { return false; } };

// An image is a web address, or the name of a file that was uploaded here.
const isImage = value => isUrl(value) || Object.hasOwn(uploads, value) || knownImages.has(value);
const IMAGE_HELP = 'Paste an address that starts with http:// or https://, or choose Upload.';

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
  if (info.type === 'image') return !text ? { value: null } : isImage(text) ? { value: text } : { error: IMAGE_HELP };
  if (info.type === 'cookiefile') return /^[\w.-]+(\/[\w.-]+)*\.txt$/.test(text) && !text.split('/').includes('..') ? { value: text } : { error: 'Enter the name of a .txt file.' };
  if (text.length > (info.max_length ?? 128)) return { error: 'This text is too long.' };
  return { value: text };
}

function setError(key, input, message, text) {
  if (text) errors[key] = text; else delete errors[key];
  input.setAttribute('aria-invalid', String(Boolean(text)));
  if (message) { message.textContent = text || ''; message.classList.add('error'); }
}

// === Images ===
const uploads = {}; // {file name: bytes}; they go into the download, not to a server
const MAX_IMAGE_BYTES = 8 * 1024 * 1024;

// Look at the content: the file extension is not always right.
function imageExtension(bytes) {
  const text = String.fromCharCode(...bytes.slice(0, 12));
  if (text.startsWith('\x89PNG\r\n')) return '.png';
  if (text.startsWith('\xff\xd8\xff')) return '.jpg';
  if (/^GIF8[79]a/.test(text)) return '.gif';
  if (/^RIFF[^]{4}WEBP/.test(text)) return '.webp';
  return null;
}

function storeUpload(name, bytes) {
  const extension = imageExtension(bytes);
  if (!extension) throw new Error('This is not a PNG, JPG, GIF or WEBP image.');
  if (bytes.length > MAX_IMAGE_BYTES) throw new Error('This image is larger than 8 MB. Choose a smaller one.');
  const base = name.replace(/\.[^.]*$/, '').replace(/[^A-Za-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60) || 'image';
  let stored = base + extension;
  for (let n = 2; Object.hasOwn(uploads, stored); n++) stored = `${base}_${n}${extension}`;
  uploads[stored] = bytes;
  return stored;
}

// Turns a text field into an image picker: type an address, or upload a file.
function imagePicker(input) {
  const file = el('input', { type: 'file', accept: 'image/png,image/jpeg,image/gif,image/webp', hidden: true });
  const upload = el('button', { type: 'button', className: 'ghost', textContent: 'Upload' });
  const preview = el('img', { alt: '', hidden: true }), problem = el('p', { className: 'msg error' });
  problem.setAttribute('role', 'status');
  const refresh = () => {
    URL.revokeObjectURL(preview.src);
    const bytes = Object.hasOwn(uploads, input.value.trim()) ? uploads[input.value.trim()] : null;
    preview.hidden = !bytes;
    // Only uploads get a preview: loading a web address would contact that website.
    if (bytes) preview.src = URL.createObjectURL(new Blob([bytes])); else preview.removeAttribute('src');
    problem.textContent = '';
  };
  input.addEventListener('input', refresh);
  upload.addEventListener('click', () => file.click());
  file.addEventListener('change', async () => {
    if (!file.files[0]) return;
    try {
      input.value = storeUpload(file.files[0].name, new Uint8Array(await file.files[0].arrayBuffer()));
      input.dispatchEvent(new Event('input'));
    } catch (error) { problem.textContent = error.message; }
    file.value = '';
  });
  return el('div', { className: 'image' }, el('div', { className: 'row' }, preview, input, upload), file, problem);
}

// === Settings, built from the bot's own schema ===
function buildSettings() {
  for (const [key, info] of Object.entries(QUICK)) $('quick').append(settingRow(key, { ...SCHEMA[key], ...info }));
  for (const [category, title] of Object.entries(CATEGORIES)) {
    const body = el('div', { className: 'body' });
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
    if (info.slider) input.type = 'range';
  }
  input.id = 'set-' + key;
  const message = el('p', { className: 'msg' });
  const label = el('b', { textContent: info.label });
  const range = info.min === undefined ? '' : `, ${info.min} to ${info.max}`;
  const technical = el('small', { className: 'technical' }, code(key), ` default ${JSON.stringify(info.default)}${range}`);
  const showValue = () => { if (info.slider) label.textContent = `${info.label}: ${input.value}%`; };
  showValue();
  input.addEventListener('input', () => {
    const { value, error } = parseSetting(info, info.type === 'bool' ? input.checked : input.value);
    if (!error) config[key] = value;
    setError(key, input, message, error);
    showValue();
    update();
  });
  return el('div', { className: 'setting pair', id: 'row-' + key },
    el('label', { htmlFor: input.id }, label, el('span', { textContent: info.type === 'image' ? 'Optional picture above the /radio menu. Paste its address or upload it.' : info.description }), technical),
    info.type === 'image' ? imagePicker(input) : input, message);
}

// === Radio stations ===
function addStation(station = { emoji: '🎵', name: '', url: '', image: '' }, id = null) {
  const field = (name, label, type) => {
    const key = name === 'logo' ? 'image' : name;
    const input = el('input', { type, value: station[key] ?? '', className: name, placeholder: label, autocomplete: 'off' });
    input.setAttribute('aria-label', label);
    input.addEventListener('input', update);
    return input;
  };
  const remove = el('button', { type: 'button', className: 'ghost', textContent: 'Remove' });
  const row = el('div', { className: 'station' }, field('emoji', 'Emoji', 'text'), field('name', 'Name', 'text'), field('url', 'Stream address', 'url'), remove,
    imagePicker(field('logo', 'Logo: address of an image (optional)', 'text')));
  row.stationId = id;
  remove.addEventListener('click', () => { row.remove(); update(); });
  $('stations').append(row);
  return row;
}

function readStations() {
  const stations = {};
  delete errors.stations;
  for (const row of $('stations').children) {
    const [emoji, name, url, logo] = ['emoji', 'name', 'url', 'logo'].map(c => row.querySelector('.' + c).value.trim());
    const valid = !name && !url && !logo || isUrl(url), logoValid = !logo || isImage(logo);
    row.querySelector('.url').setAttribute('aria-invalid', String(!valid));
    row.querySelector('.logo').setAttribute('aria-invalid', String(!logoValid));
    if (!logoValid) { errors.stations = `The logo of radio station "${name || 'without a name'}" is not right. ${IMAGE_HELP}`; continue; }
    if (!valid) { errors.stations = `Radio station "${name || 'without a name'}" needs a stream address that starts with http:// or https://.`; continue; }
    if (!url) continue;
    const base = row.stationId || name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 50) || 'station';
    let id = base;
    for (let n = 2; Object.hasOwn(stations, id); n++) id = `${base}-${n}`;
    stations[id] = { name: (name || id).slice(0, 80), url, emoji: emoji || '🎵', image: logo || null };
  }
  return stations;
}

// === Output files ===
const system = () => document.querySelector('input[name=system]:checked').value;
// The simple view always uses the start file.
const method = () => advancedView ? document.querySelector('input[name=method]:checked').value : 'script';
const usesDocker = () => method() !== 'python';

function buildEnv() {
  const docker = usesDocker();
  const lines = ['# Keep this file private. Never put it on GitHub.', `DISCORD_TOKEN=${readToken()}`];
  if ($('password').value) lines.push(`WEBPANEL_PASSWORD=${$('password').value}`);
  lines.push(`${docker ? 'WEBPANEL_BIND' : 'WEBPANEL_HOST'}=${$('access').value}`);
  if (docker && config.webpanel_port !== 8080) lines.push(`WEBPANEL_PORT=${config.webpanel_port}`);
  if (docker && extra.image !== DEFAULT_IMAGE) lines.push(`VULCANOMUSIC_IMAGE=${extra.image}`);
  for (const [name, id] of [['YOUTUBE_API_KEY', 'youtube'], ['SPOTIFY_CLIENT_ID', 'spotify-id'], ['SPOTIFY_CLIENT_SECRET', 'spotify-secret']]) {
    if ($(id).value.trim()) lines.push(`${name}=${$(id).value.trim()}`);
  }
  if (!extra.autoUpdate) lines.push('VULCANOMUSIC_AUTO_UPDATE=0');
  if (!extra.autoRestart) lines.push('VULCANOMUSIC_AUTO_RESTART=0');
  if (extra.weekday !== '6') lines.push(`VULCANOMUSIC_RESTART_WEEKDAY=${extra.weekday}`);
  // Windows itself reads TZ in another way, so only the container gets it.
  if (docker && extra.timezone) lines.push(`TZ=${extra.timezone}`);
  lines.push(...extra.lines);
  return lines.join('\n') + '\n';
}

function toYaml(object, indent = '') {
  return Object.entries(object).map(([key, value]) => {
    // A JSON string, number, boolean or null is valid YAML.
    if (value === null || typeof value !== 'object') return `${indent}${key}: ${JSON.stringify(value)}\n`;
    return Object.keys(value).length ? `${indent}${key}:\n${toYaml(value, indent + '  ')}` : `${indent}${key}: {}\n`;
  }).join('');
}

function buildConfig(change = data => data) {
  let data = { ...config, webpanel_password: $('password').value ? '' : keptPassword, radio_stations: readStations() };
  // In Docker the port inside the container is fixed; WEBPANEL_PORT in .env is the outside port.
  if (usesDocker()) data.webpanel_port = 8080;
  if (extra.onlyChanged) {
    // The status text always stays, so the file is never empty.
    data = Object.fromEntries(Object.entries(data).filter(([key, value]) => key === 'presence_name' || JSON.stringify(value) !== JSON.stringify(DEFAULTS[key])));
  }
  data = change(data);
  return '# Made with the VulcanoMusic config generator.\n' + toYaml(data);
}

// The latest tested release. The code on the main branch is only used by copies of this project without releases.
const ARCHIVE = `https://github.com/${REPO}/archive/${PREVIEW ? `refs/pull/${PREVIEW}/head` : 'HEAD'}.tar.gz`;
const RELEASE = PREVIEW ? ARCHIVE : `https://github.com/${REPO}/releases/latest/download/vulcanomusic.tar.gz`;

// The start file checks Docker, downloads the bot, starts it and says in plain words how it went.
function startWindows() {
  const panel = config.webpanel_enabled;
  return `@echo off
setlocal
title VulcanoMusic
cd /d "%~dp0"
if not exist ".env" goto notextracted

:docker
docker info >nul 2>&1
if not errorlevel 1 goto files
echo.
echo Docker is not running yet.
echo Open Docker Desktop from the Start menu and wait until it says "Engine running".
echo Not installed yet? Get it at https://www.docker.com/products/docker-desktop/
echo.
pause
goto docker

:files
rem Older versions do not know the ready-made image yet, so they are downloaded again.
if not exist "main.py" goto download
findstr /C:"VULCANOMUSIC_IMAGE" docker-compose.yml >nul 2>&1
if not errorlevel 1 goto start

:download
echo Downloading the bot...
curl.exe -fL -o bot.tar.gz ${RELEASE} || curl.exe -fL -o bot.tar.gz ${ARCHIVE}
if errorlevel 1 goto nodownload
tar.exe -xzf bot.tar.gz --strip-components=1 --exclude=*/config.yml
if errorlevel 1 goto nodownload
del bot.tar.gz

:start
rem Gets the newest version. Without internet, the version you already have is started.
echo Starting the bot. The first time takes a few minutes...
docker compose pull
docker compose up -d --force-recreate
if errorlevel 1 goto failed
set tries=0

:wait
docker compose logs 2>&1 | findstr /C:"Logged in as" >nul
if not errorlevel 1 goto ready
docker compose logs 2>&1 | findstr /C:"refused the token" >nul
if not errorlevel 1 goto badtoken
set /a tries+=1
if %tries% geq 45 goto failed
timeout /t 2 /nobreak >nul
goto wait

:ready
echo.
echo Your bot is online! Join a voice channel in Discord and type /play
echo You can close this window. The bot keeps running.
${panel ? `start "" http://localhost:${config.webpanel_port}\n` : ''}echo.
pause
exit /b 0

:badtoken
docker compose stop >nul 2>&1
echo.
echo Discord refused the token. Make a new one on the Discord website,
echo paste it on the setup page, delete this folder and the zip, and download again.
echo.
pause
exit /b 1

:notextracted
echo Close this window. Right-click the downloaded zip file, choose "Extract All",
echo and open this file again from the new folder.
echo.
pause
exit /b 1

:nodownload
if exist "main.py" del main.py
echo.
echo The download failed. Check your internet connection and try again.
echo.
pause
exit /b 1

:failed
echo.
echo The bot did not come online. These are its last messages:
docker compose logs --tail 20
echo.
pause
exit /b 1
`.replace(/\n/g, '\r\n');
}

function startUnix() {
  const port = config.webpanel_port;
  return `#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1
chmod 600 .env

if ! docker compose version >/dev/null 2>&1; then
  echo "Docker is not installed yet. Get it at https://docs.docker.com/get-started/get-docker/ and try again."
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker is not running, or you may not use it."
  echo "Mac: open Docker Desktop, wait until it says \\"Engine running\\" and try again."
  echo "Linux: try again with: sudo bash start.sh"
  exit 1
fi

# Older versions do not know the ready-made image yet, so they are downloaded again.
if [ ! -f main.py ] || ! grep -q VULCANOMUSIC_IMAGE docker-compose.yml; then
  echo "Downloading the bot..."
  if ! { curl -fL -o bot.tar.gz ${RELEASE} || curl -fL -o bot.tar.gz ${ARCHIVE}; } || ! tar -xzf bot.tar.gz --strip-components=1 --exclude='*/config.yml'; then
    rm -f main.py bot.tar.gz
    echo "The download failed. Check your internet connection and try again."
    exit 1
  fi
  rm -f bot.tar.gz
fi

# In the container the bot is user 1000, which must be able to save settings.
if [ "$(uname)" = Linux ] && [ "$(id -u)" != 1000 ]; then
  chown -R 1000 config.yml assets 2>/dev/null || echo "To save settings in the control panel, run: sudo chown -R 1000 config.yml assets"
fi

# Gets the newest version. Without internet, the version you already have is started.
echo "Starting the bot. The first time takes a few minutes..."
docker compose pull
docker compose up -d --force-recreate || exit 1
for _ in $(seq 45); do
  logs=$(docker compose logs 2>&1)
  case $logs in
    *"Logged in as"*)
      echo
      echo "Your bot is online! Join a voice channel in Discord and type /play"
${config.webpanel_enabled ? `      echo "Control panel: http://localhost:${port}"\n` : ''}      exit 0 ;;
    *"refused the token"*)
      docker compose stop >/dev/null 2>&1
      echo
      echo "Discord refused the token. Make a new one on the Discord website,"
      echo "paste it on the setup page, delete this folder and the zip, and download again."
      exit 1 ;;
  esac
  sleep 2
done
echo
echo "The bot did not come online. These are its last messages:"
docker compose logs --tail 20
exit 1
`;
}

const usedImages = () => [config.radio_image, ...Object.values(readStations()).map(station => station.image)];
// Chosen in the loaded config.yml, but the image itself was not loaded.
const missingImages = () => [...new Set(usedImages())].filter(name => name && !isUrl(name) && !Object.hasOwn(uploads, name));

function buildFiles() {
  const files = { '.env': buildEnv(), 'config.yml': buildConfig() };
  if (method() === 'script') files[system() === 'windows' ? 'start.bat' : 'start.sh'] = system() === 'windows' ? startWindows() : startUnix();
  if (method() === 'compose') files['docker-compose.yml'] = buildCompose();
  // Only the uploads that are still chosen somewhere.
  const used = usedImages();
  for (const name of Object.keys(uploads)) if (used.includes(name)) files[`assets/${name}`] = uploads[name];
  return files;
}

function save(name, content) {
  const url = URL.createObjectURL(new Blob([content]));
  el('a', { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

function downloadAll() {
  // One folder, so nothing ends up loose between other downloads.
  save(`${FOLDER}.zip`, makeZip(Object.fromEntries(Object.entries(buildFiles()).map(([name, text]) => [`${FOLDER}/${name}`, text]))));
  downloaded = true;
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
    const nameBytes = encoder.encode(name), data = typeof text === 'string' ? encoder.encode(text) : text;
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

// Built once, so it keeps its state while the guide around it is drawn again.
const downloadButton = el('button', { type: 'button', className: 'button', id: 'download', textContent: 'Download my bot' });

// Safari on a Mac already unpacks a zip by itself.
const unpackCommand = os => ({
  windows: `cd ~/Downloads\nExpand-Archive ${FOLDER}.zip . -Force`,
  mac: `cd ~/Downloads\n[ -d ${FOLDER} ] || unzip ${FOLDER}.zip`,
  linux: `cd ~/Downloads\nunzip -o ${FOLDER}.zip`,
}[os] + `\ncd ${FOLDER}`);

function renderGuide() {
  const os = system();
  const play = ['Join a voice channel in Discord and type ', code('/play'), ' followed by a song. Enjoy!'];
  const extract = os === 'windows'
    ? ['Open your ', code('Downloads'), ' folder, right-click ', code(`${FOLDER}.zip`), ' and choose ', el('b', { textContent: 'Extract All' }), '.']
    : null;
  const dockerPage = os === 'linux' ? 'https://docs.docker.com/engine/install/' : 'https://www.docker.com/products/docker-desktop/';
  const install = os === 'linux'
    ? ['Install ', link(dockerPage, 'Docker'), '. This free program runs the bot for you.']
    : ['Install ', link(dockerPage, 'Docker Desktop'), ' and open it. This free program runs the bot for you. You do not need an account.'];
  const steps = os === 'windows' ? [
    install,
    ['Download your bot: ', downloadButton],
    extract,
    ['In the new folder, open ', code(FOLDER), ' and double-click ', code('start.bat'), '. If Windows shows a blue warning, choose ', el('b', { textContent: 'More info' }), ' and then ', el('b', { textContent: 'Run anyway' }), '. The first start takes a few minutes.'],
  ] : [
    install,
    ['Download your bot: ', downloadButton],
    [os === 'mac' ? 'Open the Terminal app (press Command + Space and type Terminal). Paste this and press Enter. The first start takes a few minutes:' : 'Open a terminal, paste this and press Enter. The first start takes a few minutes:',
      command(`${unpackCommand(os)}\nbash start.sh`)],
  ];
  steps.push(play);
  $('guide').replaceChildren(...steps.map(parts => el('li', {}, ...parts)));

  const address = `http://localhost:${config.webpanel_port}`;
  $('panel-info').hidden = !config.webpanel_enabled;
  Object.assign($('panel-link'), { href: address, textContent: address });
  $('panel-password').textContent = $('password').value || (keptPassword ? 'The password you already use' : 'See the bot log: a new one at every start');
  $('existing').hidden = !imported || Boolean(PREVIEW) || !usesDocker();
  const missing = missingImages();
  $('missing-images').textContent = missing.length ? `Not in the download: ${missing.join(', ')}. Copy these from the assets folder of your bot if you start in a new folder.` : '';
}

async function copy(text, button) {
  let done = 'Copied';
  try { await navigator.clipboard.writeText(text); } catch { done = 'Copy failed'; }
  const label = button.dataset.label ||= button.textContent;
  button.textContent = done;
  setTimeout(() => { button.textContent = label; }, 1500);
}

// === Live example of the bot in Discord ===
function renderExample() {
  const verb = { playing: 'Playing', listening: 'Listening to', watching: 'Watching', streaming: 'Streaming', competing: 'Competing in' }[config.presence_type];
  $('demo-status').textContent = config.presence_name ? `${verb} ${config.presence_name}` : '';
  $('demo-volume').textContent = `Volume ${config.default_volume_percent}%`;
  const limited = document.querySelector('input[name=control]:checked').value === 'role';
  $('demo-control').textContent = limited ? 'Only people with your chosen role can use the buttons.' : 'Everyone in your server can use the buttons.';
}

// === Main update ===
// People often copy a bit too much, such as quotes or "Bot " in front.
const readToken = () => $('token').value.trim().replace(/^DISCORD_TOKEN=/, '').replace(/^["']|["']$/g, '').replace(/^Bot\s+/i, '').trim();

// The first part of a token is the bot's own ID.
function botId() {
  const token = readToken();
  if (!/^[\w-]{20,}\.[\w-]{5,}\.[\w-]{20,}$/.test(token)) return null;
  try { return atob(token.split('.')[0].replace(/-/g, '+').replace(/_/g, '/')).match(/^\d{15,22}$/)?.[0] ?? null; } catch { return null; }
}

function tokenProblem() {
  const token = readToken();
  if (!token) return 'Paste your bot token first.';
  if (botId()) return '';
  if (/^\d{15,22}$/.test(token)) return 'This is the Application ID. You need the token: choose Bot in the menu, then Reset Token.';
  if (/^[0-9a-f]{64}$/i.test(token)) return 'This is the Public Key. You need the token: choose Bot in the menu, then Reset Token.';
  if (/^[\w-]{32}$/.test(token)) return 'This looks like the Client Secret. You need the token: choose Bot in the menu, then Reset Token.';
  return 'This is not a complete bot token. Choose Reset Token on the Bot page and copy it with the Copy button.';
}

function checkToken(strict = false) {
  const problem = tokenProblem(), show = Boolean(problem) && (strict || Boolean(readToken()));
  $('token').setAttribute('aria-invalid', String(show));
  $('token-msg').textContent = show ? problem : problem ? '' : 'Looks good!';
  $('token-msg').className = show ? 'msg error' : 'msg ok';
  if (!problem) $('invite-link').href = `https://discord.com/oauth2/authorize?client_id=${botId()}&permissions=${PERMISSIONS}&scope=bot+applications.commands`;
  return !problem;
}

function checkRole() {
  const limited = document.querySelector('input[name=control]:checked').value === 'role', id = $('role').value.trim();
  $('role-field').hidden = !limited;
  const valid = !limited || /^\d{15,22}$/.test(id);
  config.control_role_id = limited && valid ? id : '0';
  // An empty field is only a mistake once someone wants to continue.
  setError('role', $('role'), null, valid ? '' : id ? 'A role ID is a long number, not the name of the role.' : 'Fill in the role ID, or choose Everyone.');
  if (!id) $('role').setAttribute('aria-invalid', 'false');
  $('role-msg').textContent = id ? errors.role || '' : '';
}

function update() {
  const tokenOk = checkToken();
  checkRole();
  for (const [key, needed] of Object.entries(ONLY_IF)) $('row-' + key).hidden = !needed();
  const password = $('password').value;
  const passwordError = password && !PASSWORD.test(password)
    ? 'Use at least 8 letters, digits or ! @ % ^ * _ + = . , : ? ~ -' : '';
  setError('password', $('password'), null, passwordError);
  $('password-msg').textContent = passwordError || (password ? (password === $('password').dataset.loaded ? 'This is the password from your file.' : `We made a strong one for you.${advancedView ? '' : ' You see it again in the last step.'}`)
    : keptPassword ? 'You keep the password you already use. Fill in a new one to change it.' : 'Without a password, the bot shows a temporary one in its log at every start.');
  $('password-msg').classList.toggle('error', Boolean(passwordError));

  const [youtube, spotifyId, spotifySecret] = ['youtube', 'spotify-id', 'spotify-secret'].map(id => $(id).value.trim());
  delete errors.keys;
  if ([youtube, spotifyId, spotifySecret].some(k => k && !/^[\w-]{10,200}$/.test(k))) errors.keys = 'An API key contains spaces or unexpected characters. Copy it again.';
  else if (Boolean(spotifyId) !== Boolean(spotifySecret)) errors.keys = 'Spotify needs both the client ID and the client secret.';
  $('keys-msg').textContent = errors.keys || '';

  renderExample();
  renderGuide();
  const problems = [...(tokenOk ? [] : ['Paste your bot token in step 1.']), ...activeErrors().map(key => errors[key])];
  $('problems').textContent = problems.join(' ');
  downloadButton.disabled = problems.length > 0;
  document.dispatchEvent(new Event('settingschange')); // for the advanced view
}

// Mistakes in a setting that is hidden do not matter: the last correct value is used.
// A field of the advanced view (extra-...) only counts while it is visible.
const activeErrors = () => Object.keys(errors).filter(key => key.startsWith('extra-') ? advancedView && !$(key).closest('[hidden]') : !ONLY_IF[key] || ONLY_IF[key]());
const fieldOf = key => ({ role: $('role'), password: $('password'), keys: $('youtube'), stations: document.querySelector('.station [aria-invalid=true]') })[key] || $(key) || $('set-' + key);

// === Wizard: one question at a time ===
const NEXT = ['Next: invite your bot', 'Next: settings', 'Next: start your bot'];
const screens = [...document.querySelectorAll('.step')], tabs = [...document.querySelectorAll('#progress button')];
let current = 0, furthest = 0, downloaded = false;

function show(index) {
  current = index;
  furthest = Math.max(furthest, index);
  screens.forEach((screen, i) => { screen.hidden = i !== index; });
  tabs.forEach((tab, i) => {
    tab.disabled = i > furthest;
    tab.classList.toggle('done', i < index);
    if (i === index) tab.setAttribute('aria-current', 'step'); else tab.removeAttribute('aria-current');
  });
  $('next').textContent = NEXT[index] || '';
  $('back').hidden = index === 0;
  $('next').hidden = index === screens.length - 1;
}

function go(index) {
  if (index > current && !stepIsComplete(index)) return;
  show(index);
  scrollTo(0, 0);
  screens[index].querySelector('h2').focus({ preventScroll: true });
}

// Before moving on, show the first mistake and put the cursor there.
function stepIsComplete(target) {
  if (!checkToken(true)) { show(0); $('token').focus(); return false; }
  if (target <= 2) return true;
  const [key] = activeErrors();
  if (!key) return true;
  show(2);
  const field = fieldOf(key);
  if (key === 'role') { $('role-msg').textContent = errors.role; field.setAttribute('aria-invalid', 'true'); }
  for (let box = field.closest('details'); box; box = box.parentElement.closest('details')) box.open = true;
  field.focus();
  return false;
}

function detectSystem() {
  const name = `${navigator.userAgentData?.platform || ''} ${navigator.userAgent}`;
  const os = /windows/i.test(name) ? 'windows' : /mac|iphone|ipad/i.test(name) ? 'mac' : /linux|x11/i.test(name) && !/android/i.test(name) ? 'linux' : 'windows';
  document.querySelector(`input[name=system][value=${os}]`).checked = true;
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

if (PREVIEW) {
  $('preview-banner').hidden = false;
  $('preview-banner').append('Test version of ', link(`https://github.com/${REPO}/pull/${PREVIEW}`, `pull request ${PREVIEW}`), '. It installs the bot from that pull request, next to a bot you already run.');
}
document.querySelectorAll('.folder').forEach(node => { node.textContent = FOLDER; });
document.querySelector('.repo-link').href = `https://github.com/${REPO}`;
document.querySelector('.readme-link').href = `https://github.com/${REPO}#youtube-cookies`;
detectSystem();
buildSettings();
for (const [id, station] of Object.entries(SCHEMA.radio_stations.default)) addStation(station, id);
generatePassword();
for (const id of ['token', 'role', 'password', 'access', 'youtube', 'spotify-id', 'spotify-secret']) $(id).addEventListener('input', update);
document.querySelectorAll('input[name=system], input[name=control], input[name=method]').forEach(input => input.addEventListener('change', update));
$('new-password').addEventListener('click', () => { generatePassword(); update(); });
$('add-station').addEventListener('click', () => { addStation().querySelector('.name').focus(); update(); });
document.querySelector('[data-show]').addEventListener('click', e => {
  const input = $(e.target.dataset.show), hidden = input.type === 'password';
  input.type = hidden ? 'text' : 'password';
  e.target.textContent = hidden ? 'Hide' : 'Show';
});
document.querySelectorAll('[data-copy]').forEach(button => button.addEventListener('click', () => copy($(button.dataset.copy).textContent, button)));
downloadButton.addEventListener('click', () => {
  downloadAll();
  downloadButton.textContent = 'Downloaded. Download again';
});
$('next').addEventListener('click', () => go(current + 1));
$('back').addEventListener('click', () => go(current - 1));
tabs.forEach((tab, i) => tab.addEventListener('click', () => go(i)));
$('token').addEventListener('keydown', e => { if (e.key === 'Enter') go(1); });
// Nothing is stored, so warn before closing the page loses the token.
addEventListener('beforeunload', e => { if (readToken() && !downloaded) e.preventDefault(); });
update();
show(0);
