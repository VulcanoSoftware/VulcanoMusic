'use strict';
// Loads the settings of a bot that already exists: config.yml, .env, images, the downloaded zip or the whole folder.
// Everything is read in the browser; nothing is sent anywhere. Uses the functions of app.js.
const IMAGE_FILE = /^[^\\/:\0]+\.(png|jpe?g|gif|webp)$/i;
const MAX_IMPORT_BYTES = 50 * 1024 * 1024;
// These have their own field or are written by this page itself. Any other line of .env is kept as it is.
const ENV_FIELDS = { YOUTUBE_API_KEY: 'youtube', SPOTIFY_CLIENT_ID: 'spotify-id', SPOTIFY_CLIENT_SECRET: 'spotify-secret' };
let envPort = null, envPassword = false;

// === Finding out what a file is ===
function kindOf(name) {
  if (/^config[^/]*\.ya?ml$/i.test(name)) return 'config';
  if (/^\.?env(\.txt)?$/i.test(name)) return 'env'; // Some browsers and Windows change the name ".env".
  if (IMAGE_FILE.test(name)) return 'image';
  if (/\.zip$/i.test(name)) return 'zip';
  return null;
}

// In a folder only config.yml, .env and assets/ of the bot itself count, not everything below it.
function fromFolder(files) {
  return files.filter(({ path }) => {
    const parts = path.split('/').slice(1);
    return parts.length === 1 ? ['config.yml', '.env'].includes(parts[0]) : parts.length === 2 && parts[0] === 'assets' && IMAGE_FILE.test(parts[1]);
  });
}

async function unzip(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength), files = [];
  let end = bytes.length - 22;
  while (end >= 0 && view.getUint32(end, true) !== 0x06054b50) end--;
  if (end < 0) throw new Error('This zip file is damaged.');
  let at = view.getUint32(end + 16, true);
  for (let left = view.getUint16(end + 10, true); left > 0; left--) {
    const method = view.getUint16(at + 10, true), size = view.getUint32(at + 20, true), nameLength = view.getUint16(at + 28, true);
    const path = new TextDecoder().decode(bytes.subarray(at + 46, at + 46 + nameLength)), local = view.getUint32(at + 42, true);
    const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true), data = bytes.subarray(start, start + size);
    at += 46 + nameLength + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
    if (!path.endsWith('/') && (method === 0 || method === 8)) {
      files.push({ path, read: async () => method === 0 ? data
        : new Uint8Array(await new Response(new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw'))).arrayBuffer()) });
    }
  }
  return files;
}

// === config.yml ===
const isEmpty = text => text === '' || text === '~' || /^null$/i.test(text);

// Everything arrives as text: a role ID is too long for a JavaScript number.
function readSetting(info, raw) {
  if (typeof raw !== 'string') return { error: true };
  if (info.type === 'bool') return /^(true|yes|on)$/i.test(raw) ? { value: true } : /^(false|no|off)$/i.test(raw) ? { value: false } : { error: true };
  if (info.type === 'select') return info.options.includes(raw) ? { value: raw } : { error: true };
  const text = isEmpty(raw) ? '' : raw;
  if (info.type === 'image' && IMAGE_FILE.test(text)) knownImages.add(text);
  return parseSetting(info, text);
}

function fillSetting(key, info, value) {
  const input = $('set-' + key);
  if (info.type === 'bool') input.checked = value; else input.value = info.type === 'role' && value === '0' ? '' : value ?? '';
  input.dispatchEvent(new Event('input'));
}

function loadConfig(text, report) {
  let data;
  try {
    // json: true means that a setting that is in the file twice is no problem: the last one counts, as in the bot.
    data = jsyaml.load(text, { schema: jsyaml.FAILSAFE_SCHEMA, json: true });
  } catch (error) {
    throw new Error(`config.yml has a mistake${error.mark ? ` on line ${error.mark.line + 1}` : ''}, so it could not be read.`);
  }
  if (!data || typeof data !== 'object' || !Object.keys(data).some(key => Object.hasOwn(SCHEMA, key))) throw new Error('This config.yml is not from VulcanoMusic.');

  let count = 0;
  for (const [key, info] of Object.entries(SCHEMA)) {
    if (!Object.hasOwn(data, key) || ['webpanel_password', 'radio_stations', 'control_role_id'].includes(key)) continue;
    // A preview runs next to the real bot, so it keeps its own port.
    if (key === 'webpanel_port' && (PREVIEW || envPort)) continue;
    const { value, error } = readSetting(info, data[key]);
    if (error) report.skipped.push(info.label); else { fillSetting(key, info, value); count++; }
  }
  if (Object.hasOwn(data, 'control_role_id')) { loadControlRole(data.control_role_id, report); count++; }
  if (Object.hasOwn(data, 'radio_stations')) { loadStations(data.radio_stations, report); count++; }
  if (typeof data.webpanel_password === 'string' && !isEmpty(data.webpanel_password) && !envPassword) {
    // Usually a hash, which nobody can turn back into the password, so it goes back into the file unchanged.
    keptPassword = data.webpanel_password;
    $('password').value = '';
  }
  report.loaded.push(count === 1 ? '1 setting' : `${count} settings`);
}

function loadControlRole(raw, report) {
  const id = typeof raw === 'string' && !isEmpty(raw) ? raw.trim() : '0', limited = !/^0+$/.test(id);
  document.querySelector(`input[name=control][value=${limited ? 'role' : 'everyone'}]`).checked = true;
  $('role').value = limited ? id : '';
  // Never fall back to "Everyone": that would open the bot to people who may not use it.
  if (limited && !/^\d{15,22}$/.test(id)) report.skipped.push('Music role (fill it in again)');
}

function loadStations(raw, report) {
  const stations = raw && typeof raw === 'object' && !Array.isArray(raw) ? Object.entries(raw) : [];
  $('stations').replaceChildren();
  for (const [id, station] of stations) {
    const text = key => typeof station?.[key] === 'string' && !isEmpty(station[key]) ? station[key] : '';
    if (!isUrl(text('url'))) { report.skipped.push(`Radio station ${text('name') || id}`); continue; }
    let image = text('image');
    if (IMAGE_FILE.test(image)) knownImages.add(image);
    else if (image && !isUrl(image)) { report.skipped.push(`Logo of ${text('name') || id}`); image = ''; }
    addStation({ emoji: text('emoji') || '🎵', name: text('name') || id, url: text('url'), image }, /^[\w-]{1,64}$/.test(id) ? id : null);
  }
}

// === .env ===
function parseEnv(text) {
  const values = new Map();
  for (const line of text.split(/\r?\n/)) {
    const [, name, raw] = line.match(/^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*)$/) || [];
    if (!name) continue;
    const quoted = raw.match(/^(["'])(.*?)\1\s*(?:#.*)?$/);
    values.set(name, { value: quoted ? quoted[2] : raw.replace(/(^|\s+)#.*$/, '').trim(), line: line.trim() });
  }
  return values;
}

function loadEnv(text, report) {
  const values = parseEnv(text), get = name => values.get(name)?.value || '';
  if (!values.size) throw new Error('This .env file is empty.');
  if (get('DISCORD_TOKEN')) { $('token').value = get('DISCORD_TOKEN'); report.loaded.push('bot token'); }
  if (get('WEBPANEL_PASSWORD')) {
    if (PASSWORD.test(get('WEBPANEL_PASSWORD'))) {
      $('password').value = get('WEBPANEL_PASSWORD');
      Object.assign($('password').dataset, { loaded: get('WEBPANEL_PASSWORD') });
      envPassword = true;
      report.loaded.push('control panel password');
    } else {
      generatePassword();
      envPassword = true;
      report.skipped.push('Control panel password (too short or with special characters, so you get a new one in the last step)');
    }
  }
  const keys = Object.entries(ENV_FIELDS).filter(([name]) => get(name));
  for (const [name, id] of keys) $(id).value = get(name);
  if (keys.length) report.loaded.push('API keys');

  const access = get('WEBPANEL_BIND') || get('WEBPANEL_HOST');
  if (/^[\w.:-]+$/.test(access)) {
    const options = [...$('access').options].map(option => option.value);
    if (!options.includes(access)) $('access').append(el('option', { value: access, textContent: `Address ${access}` }));
    $('access').value = access;
  }
  const port = parseSetting(SCHEMA.webpanel_port, get('WEBPANEL_PORT'));
  if (!PREVIEW && !port.error) { envPort = port.value; fillSetting('webpanel_port', SCHEMA.webpanel_port, port.value); }

  // The fields of the advanced view. What is not in the file goes back to its default.
  const image = get('VULCANOMUSIC_IMAGE');
  // Do not stay on the test version of a pull request.
  extra.image = !PREVIEW && IMAGE_NAME.test(image) && !image.includes(':preview-') ? image : IMAGE;
  const isOn = name => !get(name) || /^(1|true|yes|on)$/i.test(get(name)); // the same as in the bot
  extra.autoUpdate = isOn('VULCANOMUSIC_AUTO_UPDATE');
  extra.autoRestart = isOn('VULCANOMUSIC_AUTO_RESTART');
  extra.weekday = /^[0-6]$/.test(get('VULCANOMUSIC_RESTART_WEEKDAY')) ? get('VULCANOMUSIC_RESTART_WEEKDAY') : '6';
  extra.timezone = isTimezone(get('TZ')) ? get('TZ') : '';
  if (get('TZ') !== extra.timezone) report.skipped.push('Time zone');
  // Only the version without Docker has WEBPANEL_HOST.
  if (get('WEBPANEL_HOST') && !get('WEBPANEL_BIND')) document.querySelector('input[name=method][value=python]').checked = true;
  extra.lines = [...values].filter(([name, { value }]) => value && !OWN_ENV.includes(name)).map(([, { line }]) => line.replace(/^export\s+/, ''));
  fillExtra();
}

// === Loading ===
async function loadFiles(files) {
  const report = { loaded: [], skipped: [], problems: [] };
  const found = { config: [], env: [], image: [] };
  for (const file of files) {
    const kind = kindOf(file.path.split('/').pop());
    if (kind !== 'zip') { found[kind]?.push(file); continue; }
    try {
      for (const inner of fromFolder(await unzip(await file.read()))) found[kindOf(inner.path.split('/').pop())]?.push(inner);
    } catch (error) { report.problems.push(error instanceof RangeError ? 'This zip file is damaged.' : error.message); }
  }

  let images = 0;
  for (const file of found.image) {
    const name = file.path.split('/').pop(), bytes = await file.read().catch(() => null);
    if (!bytes || !imageExtension(bytes) || bytes.length > MAX_IMAGE_BYTES) { report.skipped.push(name); continue; }
    uploads[name] = bytes; // Under its own name, because config.yml refers to that.
    images++;
  }
  if (images) report.loaded.push(images === 1 ? '1 image' : `${images} images`);
  for (const [kind, load] of [['config', loadConfig], ['env', loadEnv]]) {
    if (!found[kind].length) continue;
    try { load(new TextDecoder().decode(await found[kind][0].read()).replace(/^\uFEFF/, ''), report); } catch (error) { report.problems.push(error.message); }
  }
  if (!report.loaded.length && !report.problems.length) report.problems.push('No settings found here. Choose the folder of your bot, or the files config.yml and .env in it.');
  if (report.loaded.length) imported = true;
  // Logos that were loaded after config.yml still need their preview.
  document.querySelectorAll('.image input[type=text]').forEach(input => input.dispatchEvent(new Event('input')));
  update();
  showReport(report);
}

function showReport({ loaded, skipped, problems }) {
  const lines = [];
  const add = (className, text) => lines.push(el('p', { className, textContent: text }));
  if (loaded.length) add('msg ok', `Loaded: ${loaded.join(', ')}.`);
  for (const problem of problems) add('msg error', problem);
  if (skipped.length) add('msg', `Not loaded, because it is not valid: ${skipped.join('; ')}.`);
  const missing = missingImages();
  if (missing.length) add('msg', `Your bot also uses these images: ${missing.join(', ')}. Load them from its assets folder too, or keep them there.`);
  const ready = !tokenProblem();
  if (loaded.length && !ready) add('msg', 'Your bot token is not loaded. Load the .env file too, or paste the token below.');
  if (loaded.length && ready) {
    const button = el('button', { type: 'button', className: 'button simple-only', textContent: 'Go to my settings' });
    button.addEventListener('click', () => go(2));
    lines.push(button);
  }
  $('import-result').replaceChildren(...lines);
  $('import').open = true;
}

const wrap = (file, path = file.webkitRelativePath || file.name) => ({ path, read: async () => new Uint8Array(await file.arrayBuffer()) });

// Reads what was dropped. Of a folder only the top level and assets/, because a bot folder can hold much more.
async function dropped(transfer) {
  const entries = [...transfer.items].map(item => item.webkitGetAsEntry?.()).filter(Boolean);
  if (!entries.some(entry => entry.isDirectory)) return [...transfer.files].map(file => wrap(file));
  const files = [];
  const children = async folder => {
    const reader = folder.createReader(), all = [];
    for (let part; (part = await new Promise((ok, no) => reader.readEntries(ok, no))).length;) all.push(...part);
    return all;
  };
  const open = async (entry, path) => files.push(wrap(await new Promise((ok, no) => entry.file(ok, no)), path));
  for (const entry of entries) {
    if (entry.isFile) { await open(entry, entry.name); continue; }
    const inside = [];
    for (const child of await children(entry)) {
      if (child.isFile) inside.push([child, `${entry.name}/${child.name}`]);
      else if (child.name === 'assets') for (const image of await children(child)) if (image.isFile) inside.push([image, `${entry.name}/assets/${image.name}`]);
    }
    for (const [child, path] of inside) if (fromFolder([{ path }]).length) await open(child, path);
  }
  return files;
}

async function start(getFiles) {
  try { await loadFiles(await getFiles()); } catch (error) {
    console.error(error);
    showReport({ loaded: [], skipped: [], problems: ['These files could not be read. Try again.'] });
  }
}

const tooBig = file => file.size > MAX_IMPORT_BYTES;
$('import-files').addEventListener('change', e => {
  const files = [...e.target.files].filter(file => !tooBig(file)).map(file => wrap(file));
  e.target.value = '';
  if (files.length) start(() => files);
});
$('import-folder').addEventListener('change', e => {
  const files = fromFolder([...e.target.files].filter(file => !tooBig(file)).map(file => wrap(file)));
  e.target.value = '';
  start(() => files);
});
for (const id of ['import-files', 'import-folder']) document.querySelector(`[data-pick=${id}]`).addEventListener('click', () => $(id).click());

// Dropping works anywhere on the page. Without this, the browser would leave the page and open the file.
const hasFiles = e => e.dataTransfer?.types.includes('Files');
addEventListener('dragover', e => { if (hasFiles(e)) { e.preventDefault(); document.body.classList.add('dragging'); } });
addEventListener('dragleave', e => { if (!e.relatedTarget) document.body.classList.remove('dragging'); });
addEventListener('drop', e => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  document.body.classList.remove('dragging');
  const files = dropped(e.dataTransfer);
  show(0);
  start(() => files);
});
