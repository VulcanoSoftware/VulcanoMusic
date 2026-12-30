'use strict';
// The advanced view: every setting on one page, with the files next to it. It moves the fields of the simple view
// instead of copying them, so both views always have the same values. Uses the functions of app.js.
const rows = category => Object.keys(SCHEMA).filter(key => SCHEMA[key].category === category && $('row-' + key)).map(key => 'row-' + key);
const SECTIONS = {
  'Bot account': ['token-block', 'invite-block'],
  'Status': rows('bot'),
  'Permissions': ['control', ...rows('roles')],
  'Audio and queue': rows('audio'),
  'Commands': rows('features'),
  'Radio stations': ['stations-block'],
  'Leaving the voice channel': rows('autoleave'),
  'Downloads and cache': [...rows('downloads'), ...rows('cache')],
  'Security': rows('security'),
  'Control panel': [...rows('webpanel'), 'panel-block'],
  'API keys': ['keys-block'],
  'Maintenance': [...rows('advanced'), 'maintenance-block'],
  'Other environment variables': ['lines-block'],
};
// These have their own field, so they do not belong in the box with other lines.
const OWN_ENV = ['DISCORD_TOKEN', 'WEBPANEL_PASSWORD', 'WEBPANEL_BIND', 'WEBPANEL_HOST', 'WEBPANEL_PORT', 'YOUTUBE_API_KEY', 'SPOTIFY_CLIENT_ID', 'SPOTIFY_CLIENT_SECRET',
  'VULCANOMUSIC_IMAGE', 'VULCANOMUSIC_AUTO_UPDATE', 'VULCANOMUSIC_AUTO_RESTART', 'VULCANOMUSIC_RESTART_WEEKDAY', 'TZ'];
const IMAGE_NAME = /^[\w.-]+(:\d+)?(\/[\w.-]+)*(:[\w.-]+)?(@sha256:[0-9a-f]{64})?$/;
const isTimezone = name => { try { return !name || Boolean(new Intl.DateTimeFormat('en', { timeZone: name })); } catch { return false; } };

// === Fields that only exist here ===
const CHECKS = {
  image: text => IMAGE_NAME.test(text) ? '' : 'This is not the name of a Docker image.',
  memory: text => /^([1-9]\d*(\.\d+)?[kmg])?$/i.test(text) ? '' : 'Use a number with k, m or g, for example 512m or 1g.',
  timezone: text => isTimezone(text) ? '' : 'Choose a time zone from the list, for example Europe/Brussels.',
};
const TICKS = { 'extra-auto-update': 'autoUpdate', 'extra-auto-restart': 'autoRestart', 'extra-only-changed': 'onlyChanged' };

// Puts the values in the fields, at the start and after loading an existing bot.
function fillExtra() {
  for (const name of Object.keys(CHECKS)) { $('extra-' + name).value = extra[name]; setError('extra-' + name, $('extra-' + name), $(`extra-${name}-msg`), ''); }
  for (const [id, name] of Object.entries(TICKS)) $(id).checked = extra[name];
  $('extra-weekday').value = extra.weekday;
  $('extra-lines').value = extra.lines.join('\n');
  setError('extra-lines', $('extra-lines'), $('extra-lines-msg'), '');
}

function readLines() {
  const lines = $('extra-lines').value.split('\n').map(line => line.trim()).filter(Boolean);
  let problem = '';
  for (const line of lines) {
    if (line.startsWith('#')) continue;
    const name = line.match(/^([A-Za-z_]\w*)=/)?.[1];
    if (!name) problem ||= `"${line.slice(0, 40)}" is not in the form NAME=value.`;
    else if (OWN_ENV.includes(name)) problem ||= `${name} has its own field on this page.`;
  }
  if (!problem) extra.lines = lines;
  setError('extra-lines', $('extra-lines'), $('extra-lines-msg'), problem);
}

// === Files ===
const SECRET = '<redacted>';
const PUBLIC_ENV = /^(WEBPANEL_(BIND|HOST|PORT|ALLOW_NO_PASSWORD)|VULCANOMUSIC_\w+|TZ)=|^\w+=$/;

// Everything that is not known to be harmless is hidden, comments included.
const hideEnv = text => text.split('\n').map((line, i) => i === 0 || !line || PUBLIC_ENV.test(line) ? line
  : line.startsWith('#') ? '# ' + SECRET : line.replace(/=.*/, '=' + SECRET)).join('\n');

function hideAddress(value) {
  if (typeof value !== 'string' || !isUrl(value)) return value;
  const url = new URL(value);
  if (!url.username && !url.password && !url.search && !url.hash) return value;
  return `${url.protocol}//${url.host}${url.pathname} ${SECRET}`;
}

const hidePassword = data => data.webpanel_password ? { ...data, webpanel_password: SECRET } : data;
// Addresses can contain a login or a key too.
const hideAll = data => hidePassword(JSON.parse(JSON.stringify(data), (key, value) => hideAddress(value)));

function buildReport() {
  return `Method: ${method()}, ${system()}\n\n--- config.yml ---\n${buildConfig(hideAll)}\n--- .env ---\n${hideEnv(buildEnv())}`;
}

const engine = () => $('engine').value;
// Podman runs without root. This makes you and user 1000 in the container the same user.
const PODMAN_USER = 'keep-id:uid=1000,gid=1000';

// The same as docker-compose.yml of the bot, but it needs no other files.
function buildCompose() {
  return `# Made with the VulcanoMusic config generator.
services:
  vulcanomusic:
    image: \${VULCANOMUSIC_IMAGE:-${DEFAULT_IMAGE}}
    restart: always
    env_file:
      - .env
${config.webpanel_enabled ? `    ports:
      - "\${WEBPANEL_BIND:-127.0.0.1}:\${WEBPANEL_PORT:-8080}:8080"
` : ''}    volumes:
      - ./config.yml:/app/config.yml
      - ./cookies:/app/cookies:ro
      - ./assets:/app/assets
      - vulcanomusic-data:/app/data
    security_opt:
      - no-new-privileges:true
${engine() === 'podman' ? `      - label=disable
    userns_mode: "${PODMAN_USER}"
` : ''}    cap_drop:
      - ALL
${extra.memory ? `    mem_limit: ${extra.memory}\n` : ''}${config.webpanel_enabled ? `    healthcheck:
      test: ["CMD", "curl", "-sf", "http://localhost:8080/api/health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 60s
` : ''}
volumes:
  vulcanomusic-data:
`;
}

// === Commands ===
function buildCommands() {
  const os = system(), windows = os === 'windows', go = unpackCommand(os);
  const folders = windows ? 'mkdir assets, cookies -Force' : 'mkdir -p assets cookies';
  // In the container the bot is user 1000, which must be able to save settings.
  const owner = os === 'linux' && engine() === 'docker' ? '\n[ "$(id -u)" = 1000 ] || sudo chown -R 1000 config.yml assets' : '';
  if (method() === 'script') return `${go}\n${windows ? '.\\start.bat' : 'bash start.sh'}`;
  if (method() === 'compose') return `${go}\n${folders}${owner}\n${engine()} compose up -d\n${engine()} compose logs -f`;
  if (method() === 'run') {
    const address = $('access').value, bind = address.includes(':') ? `[${address}]` : address;
    const run = [
      `${engine()} run -d`, `--name ${FOLDER}`, '--restart always', '--env-file .env',
      ...(config.webpanel_enabled ? [`-p ${bind}:${config.webpanel_port}:8080`] : []),
      '-v "${PWD}/config.yml:/app/config.yml"', '-v "${PWD}/cookies:/app/cookies:ro"', '-v "${PWD}/assets:/app/assets"', `-v ${FOLDER}-data:/app/data`,
      '--security-opt no-new-privileges:true', '--cap-drop ALL',
      ...(engine() === 'podman' ? ['--security-opt label=disable', `--userns ${PODMAN_USER}`] : []),
      ...(extra.memory ? [`--memory ${extra.memory}`] : []), extra.image,
    ].join(windows ? ' `\n  ' : ' \\\n  ');
    return `${go}\n${folders}${owner}\n${run}\n${engine()} logs -f ${FOLDER}`;
  }
  return windows
    ? `winget install Python.Python.3.12\nwinget install Gyan.FFmpeg\nwinget install DenoLand.Deno\n# Now open a new PowerShell window, so it finds these programs.\n${go}
curl.exe -fL -o bot.tar.gz ${RELEASE}\ntar.exe -xzf bot.tar.gz --strip-components=1 --exclude=*/config.yml\npy -3.12 -m venv .venv\n.venv\\Scripts\\pip install -r requirements.txt\n.venv\\Scripts\\python main.py`
    : `${os === 'mac' ? 'brew install python@3.12 ffmpeg deno' : '# Debian or Ubuntu. Install Deno too: https://docs.deno.com/runtime/\nsudo apt install -y python3-venv ffmpeg curl unzip'}\n${go}
(curl -fL ${RELEASE} || curl -fL ${ARCHIVE}) | tar -xz --strip-components=1 --exclude='*/config.yml'
${os === 'mac' ? 'python3.12' : 'python3'} -m venv .venv\n.venv/bin/pip install -r requirements.txt\n.venv/bin/python main.py`;
}

const NOTES = () => ({
  script: 'The start file gets the bot, starts it and tells you how it went.',
  compose: `To update: ${engine()} compose pull, then ${engine()} compose up -d.`,
  run: `To update: ${engine()} pull ${extra.image}, then ${engine()} rm -f ${FOLDER}, and run it again. After a change in .env, only the last two.`,
  python: 'Needs Python 3.11, 3.12 or 3.13. The bot stops when you close the terminal.',
});

// === Drawing ===
let shownFile = 'config.yml';

// Colours for YAML and .env. Only spans with text, never HTML from a setting.
function highlight(text) {
  return text.split('\n').flatMap(line => {
    const [, space, key, sign, value] = line.match(/^(\s*(?:- )?)([\w.-]+)(:(?= |$)|=)(.*)$/) || [];
    if (/^\s*#/.test(line)) return [el('i', { textContent: line }), '\n'];
    if (!key) return [line + '\n'];
    const plain = /^\s*(true|false|null|-?[\d.]+)$/.test(value);
    return [space, el('b', { textContent: key }), sign, el('span', { className: plain ? 'plain' : 'text', textContent: value }), '\n'];
  });
}

const textFiles = () => Object.fromEntries(Object.entries(buildFiles()).filter(([, content]) => typeof content === 'string').sort(([a], [b]) => (b === 'config.yml') - (a === 'config.yml')));

function renderAdvanced() {
  if (!advancedView) return;
  const files = textFiles(), docker = usesDocker();
  if (!files[shownFile]) shownFile = 'config.yml';
  $('files').replaceChildren(...Object.keys(files).map(name => {
    const button = el('button', { type: 'button', textContent: name });
    button.setAttribute('aria-pressed', String(name === shownFile));
    button.addEventListener('click', () => { shownFile = name; renderAdvanced(); [...$('files').children].find(b => b.textContent === name).focus(); });
    return button;
  }));
  const hidden = !$('show-secrets').checked;
  const text = !hidden ? files[shownFile] : shownFile === '.env' ? hideEnv(files[shownFile]) : shownFile === 'config.yml' ? buildConfig(hidePassword) : files[shownFile];
  $('file').replaceChildren(...(/^start\./.test(shownFile) ? [text] : highlight(text)));
  $('file-note').textContent = shownFile === '.env' ? 'Copy and Download always include the real secrets. Some browsers save this file as "env": rename it to ".env".' : '';

  $('image-block').hidden = $('timezone-row').hidden = !docker;
  $('memory-block').hidden = $('engine-block').hidden = !['compose', 'run'].includes(method());
  $('weekday-row').hidden = !extra.autoRestart;
  $('commands').textContent = buildCommands();
  $('commands-note').textContent = NOTES()[method()];

  const problems = [...(tokenProblem() ? [['token', tokenProblem()]] : []), ...activeErrors().map(key => [key, errors[key]])];
  $('fix').replaceChildren(...problems.map(([key, text]) => {
    const name = SCHEMA[key]?.label ?? { 'extra-memory': 'Memory limit', 'extra-image': 'Docker image', 'extra-timezone': 'Time zone' }[key];
    const button = el('button', { type: 'button', textContent: name ? `${name}: ${text}` : text });
    button.addEventListener('click', () => { fieldOf(key).scrollIntoView({ block: 'center' }); fieldOf(key).focus({ preventScroll: true }); });
    return button;
  }));
  $('download-all').disabled = problems.length > 0;
}

// === Switching ===
const places = new Map(); // moved field -> a mark on its place in the simple view

function setView(advanced) {
  if (advanced === advancedView) return;
  advancedView = advanced;
  if (advanced) {
    const move = (id, target) => {
      const node = $(id), mark = document.createComment(id);
      node.before(mark);
      places.set(node, mark);
      target.append(node);
    };
    move('import', $('form'));
    $('form').prepend($('import'));
    for (const panel of $('form').querySelectorAll('.panel')) for (const id of SECTIONS[panel.dataset.title]) move(id, panel);
    move('system', $('system-slot'));
  } else {
    for (const [node, mark] of places) mark.replaceWith(node);
    places.clear();
  }
  $('simple').hidden = advanced;
  $('advanced').hidden = !advanced;
  document.body.classList.toggle('advanced', advanced);
  $('view-simple').setAttribute('aria-pressed', String(!advanced));
  $('view-advanced').setAttribute('aria-pressed', String(advanced));
  document.title = advanced ? 'VulcanoMusic advanced configuration' : 'VulcanoMusic setup';
  // In the address, so the advanced view can be bookmarked. Settings never go into the address.
  history.replaceState(null, '', advanced ? '#advanced' : location.href.split('#')[0]);
  update();
  scrollTo(0, 0);
}

for (const title of Object.keys(SECTIONS)) {
  const heading = el('h2', { textContent: title, tabIndex: -1 }), panel = el('div', { className: 'panel' }, heading);
  panel.dataset.title = title;
  $('form').append(panel);
  const jump = el('button', { type: 'button', textContent: title });
  jump.addEventListener('click', () => { heading.scrollIntoView(); heading.focus({ preventScroll: true }); });
  $('sections').append(jump);
}
for (const [name, check] of Object.entries(CHECKS)) {
  $('extra-' + name).addEventListener('input', e => {
    const text = e.target.value.trim(), problem = check(text);
    if (!problem) extra[name] = text;
    setError('extra-' + name, e.target, $(`extra-${name}-msg`), problem);
    update();
  });
}
for (const [id, name] of Object.entries(TICKS)) $(id).addEventListener('change', e => { extra[name] = e.target.checked; update(); });
$('extra-weekday').addEventListener('change', e => { extra.weekday = e.target.value; update(); });
$('extra-lines').addEventListener('input', () => { readLines(); update(); });
$('timezones').append(...(Intl.supportedValuesOf?.('timeZone') ?? []).map(value => el('option', { value })));
document.querySelector('.variables-link').href = `https://github.com/${REPO}#environment-variables`;

$('engine').addEventListener('change', renderAdvanced);
$('show-secrets').addEventListener('change', renderAdvanced);
$('copy-file').addEventListener('click', e => { copy(textFiles()[shownFile], e.target); downloaded = true; });
$('save-file').addEventListener('click', () => { save(shownFile, textFiles()[shownFile]); downloaded = true; });
$('copy-report').addEventListener('click', e => copy(buildReport(), e.target));
$('download-all').addEventListener('click', downloadAll);
$('view-simple').addEventListener('click', () => setView(false));
$('view-advanced').addEventListener('click', () => setView(true));
$('open-advanced').addEventListener('click', () => setView(true));
addEventListener('hashchange', () => setView(location.hash === '#advanced'));
document.addEventListener('settingschange', renderAdvanced);
fillExtra();
setView(location.hash === '#advanced');
