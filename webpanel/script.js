const API = '/api';
let AUTH_TOKEN = '';
let currentConfig = {};
let currentMode = 'beginner';
let currentStations = {};
let currentImages = [];
let activeCategory = null;
let editingStationId = null;
let selectedImageForStation = '';
let guildRoles = [];
let guildRolesLoaded = false;
let guildRolesLoading = false;

// === AUTH ===
async function doLogin() {
  const pass = document.getElementById('login-pass').value;
  try {
    const r = await fetch(API + '/auth', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:pass})});
    const data = await r.json().catch(() => ({}));
    const error = document.getElementById('login-error');
    if (!r.ok) { error.textContent = data.detail || 'Wrong password'; error.style.display='block'; return; }
    error.style.display = 'none';
    document.getElementById('login-pass').value = '';
    AUTH_TOKEN = data.token;
    guildRolesLoaded = false;
    document.getElementById('login-screen').classList.remove('show');
    init();
  } catch(e) { showToast('Connection error','error'); }
}

function authHeaders() {
  return AUTH_TOKEN ? {'Authorization':'Bearer '+AUTH_TOKEN} : {};
}

function showLogin() {
  document.getElementById('login-screen').classList.add('show');
}

// Show the error message from the server; on an expired session, the login screen.
async function reportError(r, fallback) {
  if (r.status===401) { showLogin(); return; }
  const err = await r.json().catch(() => ({}));
  showToast('❌ ' + (typeof err.detail==='string' ? err.detail : fallback), 'error');
}

// === TOAST ===
function showToast(msg, type='info') {
  const t = document.getElementById('toast');
  t.textContent = msg; t.className = 'toast toast-'+type;
  t.classList.add('show');
  setTimeout(()=>t.classList.remove('show'), 3000);
}

// === MODE ===
function setMode(mode) {
  currentMode = mode;
  document.querySelectorAll('.mode-btn').forEach(b=>b.classList.toggle('active',b.dataset.mode===mode));
  document.getElementById('beginnerMode').classList.toggle('hidden', mode!=='beginner');
  document.getElementById('advancedMode').classList.toggle('hidden', mode!=='advanced');
  if (mode==='advanced') updateYamlEditor();
}

// === MAIN TAB SWITCHING ===
function switchMainTab(tab) {
  document.querySelectorAll('.main-tab').forEach(t => t.classList.toggle('active', t.dataset.tab===tab));
  document.querySelectorAll('.main-tab-content').forEach(t => t.classList.toggle('active', t.id==='tab-'+tab));
  if (tab==='radio') loadStations();
  if (tab==='images') loadImages();
}

// === LOAD CONFIG ===
async function loadConfig() {
  try {
    const r = await fetch(API + '/config', {headers:authHeaders()});
    if (!r.ok) { await reportError(r, 'Could not load the configuration'); return; }
    currentConfig = await r.json();
    renderBeginner();
    updateYamlEditor();
    updateStatus();
    document.getElementById('loader').classList.add('hidden');
    document.getElementById('mainContent').classList.remove('hidden');
  } catch(e) { showToast('Could not load the configuration','error'); }
}

// === RENDER BEGINNER SETTINGS ===
function renderBeginner() {
  const cats = {};
  const schema = currentConfig._schema || {};
  for (const [key, info] of Object.entries(schema)) {
    if (key==='radio_stations') continue;
    if (!info.beginner) continue;
    const cat = info.category || 'other';
    if (!cats[cat]) cats[cat] = [];
    cats[cat].push({key, ...info});
  }

  const tabContainer = document.getElementById('categoryTabs');
  const contentContainer = document.getElementById('categoryContent');
  const catOrder = ['bot','roles','autoleave','audio','features','downloads','cache','security','webpanel'];

  tabContainer.innerHTML = '';
  contentContainer.innerHTML = '';

  if (!cats[activeCategory]) activeCategory = catOrder.find(c => cats[c]);
  for (const c of catOrder) {
    if (!cats[c]) continue;
    const first = c===activeCategory;
    const tab = document.createElement('button');
    tab.className = 'sub-tab' + (first?' active':'');
    tab.textContent = (CATEGORY_ICONS[c]||'')+' '+ (CATEGORY_LABELS_SHORT[c]||c);
    tab.onclick = ()=>switchCategory(c);
    tab.dataset.cat = c;
    tabContainer.appendChild(tab);

    const div = document.createElement('div');
    div.className = 'sub-tab-content' + (first?' active':'');
    div.id = 'subtab-'+c;

    for (const field of cats[c]) {
      const val = currentConfig[field.key];
      const card = document.createElement('div');
      card.className = 'setting-card';
      card.innerHTML = `
        <div class="setting-card-header">
          <div class="setting-card-info">
            <div class="setting-card-label">${escapeHtml(field.label||field.key)}</div>
            <div class="setting-card-desc">${escapeHtml(field.description)}</div>
          </div>
          <div class="setting-card-control">${renderControl(field, val)}</div>
        </div>`;
      div.appendChild(card);
    }

    contentContainer.appendChild(div);
  }

  if (contentContainer.children.length===0) {
    contentContainer.innerHTML = '<div class="empty-state"><div class="big-icon">✅</div>All settings are configured.</div>';
  }
}

const CATEGORY_ICONS = {'bot':'🤖','roles':'🛡️','autoleave':'🚪','audio':'🎵','features':'✨','downloads':'⬇️','cache':'💾','security':'🔒','webpanel':'🌐'};
const CATEGORY_LABELS_SHORT = {'bot':'Bot','roles':'Roles','autoleave':'Auto-Leave','audio':'Audio','features':'Features','downloads':'Downloads','cache':'Cache','security':'Security','webpanel':'Web panel'};

function renderControl(field, val) {
  if (field.type==='bool') {
    return `<input type="checkbox" data-key="${field.key}" ${val?'checked':''} data-change="bool">`;
  }
  if (field.type==='select') {
    const opts = (field.options||[]).map(o => `<option value="${o}" ${val==o?'selected':''}>${o}</option>`).join('');
    return `<select data-key="${field.key}" data-change="value">${opts}</select>`;
  }
  // Role picker: a dropdown with the roles from the Discord server
  if (field.type==='role') {
    return renderRolePicker(field.key, val);
  }
  if (field.type==='int') {
    const min = field.min!==undefined ? ' min="'+field.min+'"' : '';
    const max = field.max!==undefined ? ' max="'+field.max+'"' : '';
    return `<input type="number" data-key="${field.key}" value="${val??''}"${min}${max} data-change="value" style="width:100px">`;
  }
  if (field.type==='float') {
    return `<input type="number" data-key="${field.key}" value="${val??''}" step="0.1" min="0" data-change="value" style="width:100px">`;
  }
  if (field.type==='password') {
    return `<input type="password" data-key="${field.key}" value="" autocomplete="new-password" placeholder="Unchanged" data-change="value" style="min-width:180px">`;
  }
  return `<input type="text" data-key="${field.key}" value="${escapeHtml(val)}" data-change="value" style="min-width:180px">`;
}

function renderRolePicker(key, val) {
  // Load the roles if not loaded yet (avoid duplicate calls)
  if (!guildRolesLoaded && !guildRolesLoading) {
    loadGuildRoles();
  }
  
  if (String(val)==='0') val = null;
  let selectedRole = null;
  if (val && guildRoles.length > 0) {
    selectedRole = guildRoles.find(r => String(r.id) === String(val));
  }
  
  let html = `<div class="role-picker-visual" data-key="${key}">`;
  
  // Show the selected role at the top
  if (selectedRole) {
    const colorStr = selectedRole.color ? `#${Number(selectedRole.color).toString(16).padStart(6, '0')}` : null;
    html += `<div class="role-picker-current" data-action="toggle-roles" data-arg="${key}">`;
    html += `<span class="role-pill ${colorStr ? 'has-color' : ''}" style="${colorStr ? '--role-color:' + colorStr + ';background:' + colorStr + '22;border-color:' + colorStr : '--role-color:var(--text2)'}">`;
    if (colorStr) html += `<span class="role-pill-dot" style="background:${colorStr}"></span>`;
    html += `<span class="role-pill-name">${escapeHtml(selectedRole.name)}</span>`;
    html += `</span>`;
    html += `<span class="role-picker-change">Change</span>`;
    html += `</div>`;
  } else {
    html += `<div class="role-picker-current" data-action="toggle-roles" data-arg="${key}">`;
    html += `<span class="role-picker-placeholder">${val ? 'Unknown role ' + escapeHtml(val) : `Choose a role... (${guildRoles.length} available)`}</span>`;
    html += `</div>`;
  }
  
  // Clear button if a role is selected
  if (val) {
    html += `<button class="role-picker-clear" data-action="select-role" data-arg="${key}" data-role-id="0" title="Remove role">✕</button>`;
  }
  
  // Dropdown with roles (hidden by default)
  html += `<div class="role-picker-dropdown" id="roleDropdown-${key}">`;
  
  if (guildRolesLoading) {
    // Loading indicator while fetching
    html += `<div class="role-picker-loading"><div class="role-picker-spinner"></div><span>Loading roles...</span></div>`;
  } else if (guildRolesLoaded && guildRoles.length === 0) {
    // No roles available
    html += `<div class="role-picker-empty">No roles available</div>`;
  } else {
  html += `<div class="role-picker-search-wrap"><input type="text" class="role-picker-search" placeholder="🔍 Search role..." data-key="${key}" data-input="filter-roles"></div>`;
  html += `<div class="role-picker-list">`;
  
  // Group roles per guild
  const grouped = {};
  for (const role of guildRoles) {
    if (!grouped[role.guild_id]) grouped[role.guild_id] = { name: role.guild_name, roles: [] };
    grouped[role.guild_id].roles.push(role);
  }
  
  for (const [gid, guild] of Object.entries(grouped)) {
    html += `<div class="role-picker-guild" data-guild="${escapeHtml(guild.name)}">`;
    html += `<div class="role-picker-guild-header">🎮 ${escapeHtml(guild.name)}</div>`;
    html += `<div class="role-picker-guild-roles">`;
    for (const role of guild.roles) {
      const isSelected = String(role.id) === String(val);
      const colorStr = role.color ? `#${Number(role.color).toString(16).padStart(6, '0')}` : null;
      html += `<div class="role-picker-option ${isSelected ? 'selected' : ''}" data-action="select-role" data-arg="${key}" data-role-id="${escapeHtml(role.id)}" data-search="${escapeHtml((role.name + ' ' + guild.name).toLowerCase())}">`;
      html += `<span class="role-pill ${colorStr ? 'has-color' : ''}" style="${colorStr ? '--role-color:' + colorStr + ';background:' + colorStr + '22;border-color:' + colorStr : '--role-color:var(--text2)'}">`;
      if (colorStr) html += `<span class="role-pill-dot" style="background:${colorStr}"></span>`;
      html += `<span class="role-pill-name">${escapeHtml(role.name)}</span>`;
      html += `</span>`;
      if (isSelected) html += `<span class="role-picker-check">✓</span>`;
      html += `</div>`;
    }
    html += `</div></div>`;
  }
  
  html += `</div>`;  // close role-picker-list
  }
  html += `</div></div>`;  // close role-picker-dropdown and role-picker-visual
  return html;
}

async function loadGuildRoles() {
  guildRolesLoading = true;
  guildRolesLoaded = false;
  renderBeginner();
  try {
    const r = await fetch(API + '/guild-roles', {headers:authHeaders()});
    if (!r.ok) return;
    const data = await r.json();
    guildRoles = data.roles || [];
    // Retry twice if there are no roles (the bot may not have any guilds yet)
    if (guildRoles.length === 0) {
      for (const delay of [1500, 3000]) {
        await new Promise(r => setTimeout(r, delay));
        const r2 = await fetch(API + '/guild-roles', {headers:authHeaders()});
        if (!r2.ok) continue;
        const d2 = await r2.json();
        guildRoles = d2.roles || [];
        if (guildRoles.length > 0) break;
      }
    }
  } catch(e) {
    // ignore
  } finally {
    guildRolesLoading = false;
    guildRolesLoaded = true;
    renderBeginner();
  }
}

// === ROLE PICKER HELPERS ===
function toggleRoleDropdown(key) {
  const dd = document.getElementById('roleDropdown-' + key);
  if (!dd) return;
  const isOpen = dd.classList.toggle('open');
  // Close other open dropdowns
  document.querySelectorAll('.role-picker-dropdown.open').forEach(el => {
    if (el.id !== 'roleDropdown-' + key) el.classList.remove('open');
  });
  if (isOpen) {
    dd.querySelector('.role-picker-search')?.focus();
    dd.querySelector('.role-picker-search')?.select();
  }
}

function selectRole(key, roleId) {
  // Always close ALL open dropdowns, even on errors
  document.querySelectorAll('.role-picker-dropdown.open').forEach(el => el.classList.remove('open'));
  currentConfig[key] = roleId;
  
  // Re-render with error handling
  try {
    const container = document.querySelector(`[data-key="${key}"]`);
    if (container) {
      const parent = container.closest('.setting-card-control') || container.parentElement;
      if (parent) {
        parent.innerHTML = renderRolePicker(key, roleId);
      }
    } else {
      renderBeginner();
    }
  } catch(e) {
    console.error('Role picker error:', e);
    renderBeginner();
  }
}

function filterRolePicker(input) {
  const query = input.value.toLowerCase().trim();
  const key = input.dataset.key;
  const dd = document.getElementById('roleDropdown-' + key);
  if (!dd) return;
  const options = dd.querySelectorAll('.role-picker-option');
  const guilds = dd.querySelectorAll('.role-picker-guild');
  
  for (const opt of options) {
    const searchText = opt.dataset.search || '';
    opt.style.display = (!query || searchText.includes(query)) ? '' : 'none';
  }
  
  for (const guild of guilds) {
    const visible = guild.querySelectorAll('.role-picker-option[style*="display: none"]');
    const total = guild.querySelectorAll('.role-picker-option');
    if (total.length === visible.length && query) {
      guild.style.display = 'none';
    } else {
      guild.style.display = '';
    }
  }
}

// Close all role dropdowns when clicking outside
document.addEventListener('click', function(e) {
  if (!e.target.closest('.role-picker-visual')) {
    document.querySelectorAll('.role-picker-dropdown.open').forEach(el => el.classList.remove('open'));
  }
});

function onBoolChange(el) {
  const key = el.dataset.key;
  currentConfig[key] = el.checked;
}

function onChange(el) {
  const key = el.dataset.key;
  const schema = currentConfig._schema || {};
  const info = schema[key] || {};
  let val = el.value;
  if (info.type==='int' || info.type==='float') val = val==='' ? null : Number(val);
  currentConfig[key] = val;
}

function switchCategory(cat) {
  activeCategory = cat;
  document.querySelectorAll('.sub-tab').forEach(t => t.classList.toggle('active', t.dataset.cat===cat));
  document.querySelectorAll('.sub-tab-content').forEach(t => t.classList.toggle('active', t.id==='subtab-'+cat));
}

// === YAML EDITOR ===
function updateYamlEditor() {
  const cfg = {...currentConfig};
  delete cfg._schema;
  document.getElementById('yamlEditor').value = yamlStringify(cfg);
}

function yamlStringify(obj, indent=0) {
  let out = '';
  const pad = '  '.repeat(indent);
  for (const [k,v] of Object.entries(obj)) {
    if (v===null || v===undefined) { out += pad + k + ': null\n'; continue; }
    if (typeof v==='boolean') { out += pad + k + ': ' + (v?'true':'false') + '\n'; continue; }
    if (typeof v==='number') { out += pad + k + ': ' + v + '\n'; continue; }
    if (typeof v==='string') { out += pad + k + ': ' + escapeYamlValue(v) + '\n'; continue; }
    if (Array.isArray(v)) {
      out += pad + k + ':\n';
      for (const item of v) {
        out += pad + '  - ' + escapeYamlValue(item) + '\n';
      }
      continue;
    }
    if (typeof v==='object' && Object.keys(v).length===0) { out += pad + k + ': {}\n'; continue; }
    if (typeof v==='object') {
      out += pad + k + ':\n';
      out += yamlStringify(v, indent+1);
      continue;
    }
    out += pad + k + ': ' + v + '\n';
  }
  return out;
}

function escapeYamlValue(v) {
  // A JSON string is always valid YAML; this keeps IDs, emoji and URLs intact.
  return typeof v==='string' ? JSON.stringify(v) : String(v);
}

// === SAVE ===
async function saveConfig() {
  const btn = document.getElementById('saveBtn');
  btn.disabled = true; btn.textContent = '⏳ Saving...';

  let updates;
  if (currentMode==='beginner') {
    updates = {};
    for (const [k,v] of Object.entries(currentConfig)) {
      if (k==='_schema') continue;
      updates[k] = v;
    }
  } else {
    try {
      const response = await fetch(API + '/parse-yaml', {
        method:'POST', headers:{...authHeaders(),'Content-Type':'application/json'},
        body:JSON.stringify({yaml: document.getElementById('yamlEditor').value})
      });
      if (!response.ok) { await reportError(response, 'Invalid YAML'); btn.disabled=false; btn.textContent='💾 Save'; return; }
      updates = await response.json();
    } catch(e) { showToast('Could not process the YAML','error'); btn.disabled=false; btn.textContent='💾 Save'; return; }
  }

  try {
    const r = await fetch(API + '/config', {
      method:'PUT',
      headers:{...authHeaders(),'Content-Type':'application/json'},
      body:JSON.stringify({config: updates})
    });
    if (!r.ok) { await reportError(r, 'Could not save'); return; }
    showToast('✅ Configuration saved!','success');
    await loadConfig();
  } catch(e) { showToast('Error: '+e.message,'error'); }
  finally { btn.disabled=false; btn.textContent='💾 Save'; }
}

// === STATUS ===
async function updateStatus() {
  try {
    const r = await fetch(API + '/status', {headers:authHeaders()});
    if (r.status===401) { showLogin(); return; }
    const data = await r.json();
    const dot = document.getElementById('statusDot');
    const txt = document.getElementById('statusText');
    if (data.bot_online) {
      dot.className = 'status-dot online';
      txt.textContent = 'Online · ' + (data.guilds||0) + ' servers';
    } else {
      dot.className = 'status-dot offline';
      txt.textContent = 'Offline';
    }
    // Update now-playing bar
    updateNowPlaying(data);
  } catch(e) { document.getElementById('statusText').textContent = 'Offline'; }
}

function updateNowPlaying(data) {
  const el = document.getElementById('nowPlaying');
  if (!el) return;
  const tracks = data.active_tracks || [];
  const queues = data.queues || {};
  currentQueues = queues;

  if (tracks.length === 0 && Object.keys(queues).length === 0) {
    el.classList.add('hidden');
    return;
  }
  el.classList.remove('hidden');

  // Show the first active track
  if (tracks.length > 0) {
    const track = tracks[0];
    document.getElementById('nowPlayingTitle').textContent = track.title;
    const metaParts = [];
    metaParts.push('🎮 ' + track.guild_name);
    if (track.is_livestream) {
      metaParts.push('🔴 Live stream');
    } else if (track.duration) {
      const mins = Math.floor(track.duration / 60);
      const secs = track.duration % 60;
      metaParts.push('⏱ ' + mins + ':' + String(secs).padStart(2, '0'));
    }
    if (track.requester_name) {
      metaParts.push('👤 ' + track.requester_name);
    }
    document.getElementById('nowPlayingMeta').textContent = metaParts.join(' · ');
    document.getElementById('nowPlayingIcon').textContent = track.is_livestream ? '📻' : '🎵';
    document.getElementById('nowPlayingStatus').textContent = track.is_playing ? '🔴 Live' : '⏸️ Paused';
    if (tracks.length > 1) {
      document.getElementById('nowPlayingMeta').textContent += ' (+' + (tracks.length - 1) + ' more)';
    }
  } else {
    // No active track, but there are queues: show placeholders
    document.getElementById('nowPlayingTitle').textContent = 'Nothing playing';
    document.getElementById('nowPlayingMeta').textContent = '';
    document.getElementById('nowPlayingIcon').textContent = '⏸️';
    document.getElementById('nowPlayingStatus').textContent = '💤 Idle';
  }

  // Render queue(s)
  renderQueues(queues);
}

// Queue state
let _queueVisible = false;
let _selectedQueueGuild = null; // null = 'All servers'
let currentQueues = {};

async function deleteQueueItem(guildId, index) {
  if (!confirm('Remove item #' + (index + 1) + ' from the queue?')) return;
  try {
    const r = await fetch(API + '/queue/' + guildId + '/' + index, {
      method: 'DELETE',
      headers: authHeaders()
    });
    if (!r.ok) { await reportError(r, 'Could not delete'); return; }
    const data = await r.json();
    showToast('✅ Removed: ' + data.removed, 'success');
    // Fetch again right away to refresh the queue
    updateStatus();
  } catch(e) {
    showToast('Error: ' + e.message, 'error');
  }
}

async function clearQueue(guildId) {
  if (!confirm('Clear the entire queue?')) return;
  try {
    const r = await fetch(API + '/queue/' + guildId, {
      method: 'DELETE',
      headers: authHeaders()
    });
    if (!r.ok) {
      if (r.status === 404) showToast('The queue is already empty', 'info');
      else await reportError(r, 'Could not clear the queue');
      return;
    }
    const data = await r.json();
    showToast('🧹 ' + data.cleared + ' items removed!', 'success');
    updateStatus();
  } catch(e) {
    showToast('Error: ' + e.message, 'error');
  }
}

function renderQueues(queues) {
  const queueSection = document.getElementById('queueSection');
  const queueList = document.getElementById('queueList');
  const queueCountBadge = document.getElementById('queueCountBadge');
  const queueFilter = document.getElementById('queueFilter');
  if (!queueSection) return;

  const entries = Object.values(queues);
  const totalItems = entries.reduce((sum, q) => sum + (q.total || q.items.length), 0);

  if (totalItems === 0) {
    queueSection.classList.add('hidden');
    return;
  }

  queueSection.classList.remove('hidden');
  queueCountBadge.textContent = totalItems;

  // Reset _selectedQueueGuild if the selected guild no longer has a queue
  if (_selectedQueueGuild && !entries.some(gq => gq.guild_id === _selectedQueueGuild)) {
    _selectedQueueGuild = null;
  }

  // Build guild filter tabs: only shown with multiple servers AND an open queue
  if (queueFilter) {
    if (entries.length > 1 && _queueVisible) {
      queueFilter.classList.remove('hidden');
      let filterHtml = `<button class="queue-filter-btn${!_selectedQueueGuild ? ' active' : ''}" data-action="queue-guild" data-arg="">All servers</button>`;
      for (const gq of entries) {
        const isActive = _selectedQueueGuild === gq.guild_id;
        filterHtml += `<button class="queue-filter-btn${isActive ? ' active' : ''}" data-action="queue-guild" data-arg="${escapeHtml(gq.guild_id)}">🎮 ${escapeHtml(gq.guild_name)} (${gq.total})</button>`;
      }
      queueFilter.innerHTML = filterHtml;
    } else {
      queueFilter.classList.add('hidden');
    }
  }

  // Filter entries by the selected guild
  const filteredEntries = _selectedQueueGuild
    ? entries.filter(gq => gq.guild_id === _selectedQueueGuild)
    : entries;

  let html = '';
  for (const guildQueue of filteredEntries) {
    html += `<div class="queue-guild">
      <div class="queue-guild-header">🎮 ${escapeHtml(guildQueue.guild_name)} (${guildQueue.total} tracks)
        <button class="queue-clear-btn" data-action="clear-queue" data-arg="${escapeHtml(guildQueue.guild_id)}" title="Clear the entire queue">🧹</button>
      </div>`;
    for (let i = 0; i < guildQueue.items.length; i++) {
      const item = guildQueue.items[i];
      const num = i + 1;
      let durationStr = '';
      if (item.duration) {
        const mins = Math.floor(item.duration / 60);
        const secs = item.duration % 60;
        durationStr = '⏱ ' + mins + ':' + String(secs).padStart(2, '0');
      }
      html += `<div class="queue-item">
        <span class="queue-item-num">${num}.</span>
        <span class="queue-item-title" title="${escapeHtml(item.title)}">${escapeHtml(item.title)}</span>
        ${item.requester_name ? `<span class="queue-item-requester">👤 ${escapeHtml(item.requester_name)}</span>` : ''}
        ${durationStr ? `<span class="queue-item-duration">${durationStr}</span>` : ''}
        <button class="queue-item-delete" data-action="delete-queue-item" data-arg="${escapeHtml(guildQueue.guild_id)}" data-index="${i}" title="Remove from queue">🗑️</button>
      </div>`;
    }
    if (guildQueue.total > guildQueue.items.length) {
      html += `<div class="queue-item queue-item-more">... and ${guildQueue.total - guildQueue.items.length} more</div>`;
    }
    html += '</div>';
  }
  queueList.innerHTML = html;
}

function selectQueueGuild(guildId) {
  _selectedQueueGuild = guildId;
  // Re-render from cached data: no API call needed
  renderQueues(currentQueues);
}

// Queue toggle
function toggleQueue() {
  _queueVisible = !_queueVisible;
  const list = document.getElementById('queueList');
  const filter = document.getElementById('queueFilter');
  const icon = document.getElementById('queueToggleIcon');
  if (!list || !icon) return;
  list.classList.toggle('hidden', !_queueVisible);
  filter?.classList.toggle('hidden', !_queueVisible || Object.keys(currentQueues || {}).length <= 1);
  icon.textContent = _queueVisible ? '▼' : '▶';
}

// === RADIO STATIONS ===
async function loadStations() {
  try {
    const r = await fetch(API + '/config', {headers:authHeaders()});
    if (!r.ok) return;
    const data = await r.json();
    currentStations = data.radio_stations || {};
    renderStations();
  } catch(e) { showToast('Could not load the stations','error'); }
}

function renderStations() {
  const container = document.getElementById('stationList');
  const entries = Object.entries(currentStations);
  if (entries.length===0) {
    container.innerHTML = '<div class="empty-state"><div class="big-icon">📻</div>No radio stations found.<br>Click "New station" to add one.</div>';
    return;
  }
  let html = '<div class="station-grid">';
  for (const [id, station] of entries) {
    const name = station.name || id;
    const url = station.url || '';
    const emoji = station.emoji || '🎵';
    const image = station.image || '';
    const imageUrl = imageSource(image);
    html += `
      <div class="station-card">
        <div class="station-card-header">
          <div class="station-card-emoji">${imageUrl ? '<img src="'+escapeHtml(imageUrl)+'" class="station-card-icon" alt="">' : escapeHtml(emoji)}</div>
          <div class="station-card-name">${escapeHtml(name)}</div>
          <span class="station-id-badge">${escapeHtml(id)}</span>
        </div>
        <div class="station-card-url">${escapeHtml(url.substring(0,80))}${url.length>80?'...':''}</div>
        <div class="station-card-actions">
          <button class="btn btn-primary btn-sm" data-action="edit-station" data-arg="${escapeHtml(id)}">✏️ Edit</button>
          <button class="btn btn-danger btn-sm" data-action="delete-station" data-arg="${escapeHtml(id)}">🗑️ Delete</button>
        </div>
      </div>`;
  }
  html += '</div>';
  container.innerHTML = html;
}

function escapeHtml(s) {
  if (s===null || s===undefined) return '';
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

// === STATION MODAL ===
const isWebAddress = image => /^https?:\/\//i.test(image || '');
const imageSource = image => !image ? '' : isWebAddress(image) ? image : '/assets/' + encodeURIComponent(image);

function openStationModal(stationId) {
  editingStationId = stationId || null;
  document.getElementById('stationModalTitle').textContent = stationId ? '✏️ Edit station: '+stationId : '➕ New radio station';
  document.getElementById('saveStationBtn').textContent = stationId ? '💾 Update' : '💾 Save';
  selectedImageForStation = '';

  if (stationId && currentStations[stationId]) {
    const s = currentStations[stationId];
    document.getElementById('stationId').value = stationId;
    document.getElementById('stationId').readOnly = true;
    document.getElementById('stationName').value = s.name || '';
    document.getElementById('stationUrl').value = s.url || '';
    document.getElementById('stationEmoji').value = s.emoji || '🎵';
    selectedImageForStation = s.image || '';
    loadModalImages();
  } else {
    document.getElementById('stationId').value = '';
    document.getElementById('stationId').readOnly = false;
    document.getElementById('stationName').value = '';
    document.getElementById('stationUrl').value = '';
    document.getElementById('stationEmoji').value = '🎵';
    selectedImageForStation = '';
    loadModalImages();
  }

  document.getElementById('stationImageUrl').value = isWebAddress(selectedImageForStation) ? selectedImageForStation : '';
  document.getElementById('stationModal').classList.add('show');
}

function closeStationModal() {
  document.getElementById('stationModal').classList.remove('show');
}

async function loadModalImages() {
  const container = document.getElementById('modalImageSelect');
  container.innerHTML = '<div class="modal-image-option '+(selectedImageForStation===''?'selected':'')+'" data-action="no-image"><div class="no-img">❌</div><div class="modal-img-label">No image</div></div>';

  try {
    const r = await fetch(API + '/images', {headers:authHeaders()});
    if (!r.ok) return;
    const data = await r.json();
    currentImages = data.images || [];
    for (const img of currentImages) {
      const sel = img.filename===selectedImageForStation ? ' selected' : '';
      const div = document.createElement('div');
      div.className = 'modal-image-option'+sel;
      div.dataset.filename = img.filename;
      div.innerHTML = '<img src="/assets/'+encodeURIComponent(img.filename)+'" alt="" loading="lazy"><div class="modal-img-label">'+escapeHtml(img.filename)+'</div>';
      div.onclick = function() {
        selectModalImage(this.dataset.filename, this);
      };
      container.appendChild(div);
    }
  } catch(e) {}
}

function selectModalImage(filename, el) {
  selectedImageForStation = filename;
  document.getElementById('stationImageUrl').value = '';
  document.querySelectorAll('#modalImageSelect .modal-image-option').forEach(e => e.classList.remove('selected'));
  if (el) el.classList.add('selected');
  else document.querySelector('#modalImageSelect .modal-image-option:first-child')?.classList.add('selected');
}

// Typing an address replaces the chosen image.
function setImageAddress(value) {
  selectedImageForStation = value.trim();
  document.querySelectorAll('#modalImageSelect .modal-image-option').forEach(e => e.classList.remove('selected'));
  if (!selectedImageForStation) document.querySelector('#modalImageSelect .modal-image-option')?.classList.add('selected');
}

async function uploadLogo(file) {
  if (!file) return;
  const formData = new FormData();
  formData.append('files', file);
  try {
    const r = await fetch(API + '/images/upload', {method:'POST', headers:authHeaders(), body:formData});
    if (!r.ok) { await reportError(r, 'Upload failed'); return; }
    const [result] = (await r.json()).files;
    if (!result?.success) { showToast('❌ ' + (result?.error || 'Upload failed'), 'error'); return; }
    selectModalImage(result.filename);
    await loadModalImages();
    showToast('✅ Logo uploaded', 'success');
  } catch(e) { showToast('Error: '+e.message,'error'); }
}

function autoGenerateId() {
  if (editingStationId) return;
  const name = document.getElementById('stationName').value.toLowerCase().trim();
  if (name) {
    const id = name.replace(/[^a-z0-9]/g, '-').replace(/-+/g, '-').replace(/^-|-$/g, '');
    if (id) document.getElementById('stationId').value = id;
  }
}

async function saveStation() {
  const id = document.getElementById('stationId').value.trim();
  const name = document.getElementById('stationName').value.trim();
  const url = document.getElementById('stationUrl').value.trim();
  const emoji = document.getElementById('stationEmoji').value.trim() || '🎵';

  if (!id) { showToast('Enter a station ID','error'); return; }
  if (!url) { showToast('Enter a stream URL','error'); return; }

  const stations = {...currentStations};
  if (editingStationId && editingStationId !== id) {
    delete stations[editingStationId];
  }

  stations[id] = {
    name: name || id,
    url: url,
    emoji: emoji,
    image: selectedImageForStation || null
  };

  try {
    const r = await fetch(API + '/radio-stations', {
      method: 'PUT',
      headers: {...authHeaders(), 'Content-Type': 'application/json'},
      body: JSON.stringify({stations: stations})
    });
    if (!r.ok) { await reportError(r, 'Could not save'); return; }
    showToast('✅ Radio station saved!','success');
    closeStationModal();
    // Force refresh: reload stations AND config
    await Promise.all([loadStations(), loadConfig()]);
  } catch(e) { showToast('Error: '+e.message,'error'); }
}

async function deleteStation(id) {
  if (!confirm('Delete "'+id+'"?')) return;
  const stations = {...currentStations};
  delete stations[id];

  try {
    const r = await fetch(API + '/radio-stations', {
      method: 'PUT',
      headers: {...authHeaders(), 'Content-Type': 'application/json'},
      body: JSON.stringify({stations: stations})
    });
    if (!r.ok) { await reportError(r, 'Could not delete'); return; }
    showToast('🗑️ Station deleted','success');
    await Promise.all([loadStations(), loadConfig()]);
  } catch(e) { showToast('Error: '+e.message,'error'); }
}

// === IMAGES ===
async function loadImages() {
  try {
    const r = await fetch(API + '/images', {headers:authHeaders()});
    if (!r.ok) return;
    const data = await r.json();
    currentImages = data.images || [];
    renderImages();
  } catch(e) { showToast('Could not load the images','error'); }
}

function renderImages() {
  const container = document.getElementById('imageGallery');
  document.getElementById('imageCount').textContent = currentImages.length + ' files';

  if (currentImages.length===0) {
    container.innerHTML = '<div class="empty-state"><div class="big-icon">🖼️</div>No images found. Drag one into the upload box!</div>';
    return;
  }

  let html = '<div class="image-grid">';
  for (const img of currentImages) {
    const url = '/assets/' + encodeURIComponent(img.filename);
    const dims = (img.width && img.height) ? img.width+'×'+img.height+'px' : '';
    const sizeStr = formatSize(img.size);
    html += `
      <div class="image-card">
        <img src="${url}?_=${img.size}" alt="${escapeHtml(img.filename)}" loading="lazy">
        <div class="image-card-info">
          <div class="image-card-name" title="${escapeHtml(img.filename)}">${escapeHtml(img.filename)}</div>
          <div class="image-card-meta">${sizeStr}${dims ? ' · '+dims : ''}</div>
        </div>
        <div class="image-card-actions">
          <button class="btn btn-primary btn-sm" data-action="copy-image" data-arg="${escapeHtml(img.filename)}" title="Copy file name">📋 Copy</button>
          <button class="btn btn-outline btn-sm" data-action="image-snippet" data-arg="${escapeHtml(img.filename)}" title="Copy config snippet">📝 Config</button>
          <button class="btn btn-danger btn-sm" data-action="delete-image" data-arg="${escapeHtml(img.filename)}" title="Delete">🗑️</button>
        </div>
      </div>`;
  }
  html += '</div>';
  container.innerHTML = html;

}

async function copyText(text, message) {
  try {
    await navigator.clipboard.writeText(text);  // only exists on HTTPS and localhost
  } catch(e) {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
  }
  showToast(message, 'success');
}

function formatSize(bytes) {
  if (!bytes) return '?';
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024*1024) return (bytes/1024).toFixed(1) + ' KB';
  return (bytes/(1024*1024)).toFixed(1) + ' MB';
}

function uploadFiles(files) {
  if (!files || files.length===0) return;
  const formData = new FormData();
  for (const file of files) {
    formData.append('files', file);
  }

  fetch(API + '/images/upload', {
    method: 'POST',
    headers: authHeaders(),
    body: formData
  }).then(r => r.json()).then(data => {
    if (data.files) {
      const count = data.files.filter(f => f.success).length;
      const errors = data.files.filter(f => !f.success);
      if (errors.length > 0) {
        showToast(count+' uploaded, '+errors.length+' failed: '+errors[0].error,'info');
      } else {
        showToast('✅ '+count+' files uploaded!','success');
      }
    } else {
      showToast(data.detail || 'Upload failed','error');
    }
    loadImages();
  }).catch(e => showToast('Error: '+e.message,'error'));
}

// Drag & drop support
document.addEventListener('DOMContentLoaded', function() {
  const zone = document.getElementById('uploadZone');
  if (!zone) return;
  zone.addEventListener('dragover', function(e) {
    e.preventDefault();
    zone.classList.add('dragover');
  });
  zone.addEventListener('dragleave', function() {
    zone.classList.remove('dragover');
  });
  zone.addEventListener('drop', function(e) {
    e.preventDefault();
    zone.classList.remove('dragover');
    if (e.dataTransfer.files) uploadFiles(e.dataTransfer.files);
  });
});

async function deleteImage(filename) {
  if (!confirm('Delete "'+filename+'"?')) return;
  try {
    const r = await fetch(API + '/images/'+encodeURIComponent(filename), {
      method: 'DELETE',
      headers: authHeaders()
    });
    if (!r.ok) { await reportError(r, 'Could not delete'); return; }
    showToast('🗑️ Image deleted','success');
    await loadImages();
  } catch(e) { showToast('Error: '+e.message,'error'); }
}

// === ACTIONS ===
// No inline onclick attributes: that lets the Content-Security-Policy block all
// inline scripts, so a station name can never become code.
const ACTIONS = {
  'login': () => doLogin(),
  'mode': el => setMode(el.dataset.mode),
  'main-tab': el => switchMainTab(el.dataset.tab),
  'reload-config': () => loadConfig(),
  'save-config': () => saveConfig(),
  'toggle-queue': () => toggleQueue(),
  'queue-guild': el => selectQueueGuild(el.dataset.arg || null),
  'clear-queue': el => clearQueue(el.dataset.arg),
  'delete-queue-item': el => deleteQueueItem(el.dataset.arg, Number(el.dataset.index)),
  'toggle-roles': el => toggleRoleDropdown(el.dataset.arg),
  'select-role': el => selectRole(el.dataset.arg, el.dataset.roleId),
  'new-station': () => openStationModal(),
  'edit-station': el => openStationModal(el.dataset.arg),
  'delete-station': el => deleteStation(el.dataset.arg),
  'save-station': () => saveStation(),
  'close-station': () => closeStationModal(),
  'no-image': () => selectModalImage(''),
  'pick-logo': () => document.getElementById('logoInput').click(),
  'pick-files': () => document.getElementById('fileInput').click(),
  'copy-image': el => copyText(el.dataset.arg, '📋 File name copied: ' + el.dataset.arg),
  'image-snippet': el => copyText('image: ' + el.dataset.arg, '📝 Config snippet copied! Paste it into a radio station.'),
  'delete-image': el => deleteImage(el.dataset.arg),
};

document.addEventListener('click', e => {
  const el = e.target.closest('[data-action]');
  if (el) ACTIONS[el.dataset.action](el);
});
document.addEventListener('change', e => {
  if (e.target.dataset.change==='bool') onBoolChange(e.target);
  else if (e.target.dataset.change==='value') onChange(e.target);
  else if (e.target.id==='logoInput') { uploadLogo(e.target.files[0]); e.target.value = ''; }
  else if (e.target.id==='fileInput') { uploadFiles(e.target.files); e.target.value = ''; }
});
document.addEventListener('input', e => {
  if (e.target.dataset.input==='filter-roles') filterRolePicker(e.target);
  else if (e.target.id==='stationName') autoGenerateId();
  else if (e.target.id==='stationImageUrl') setImageAddress(e.target.value);
});
document.getElementById('login-pass').addEventListener('keydown', e => { if (e.key==='Enter') doLogin(); });

// === INIT ===
async function init() {
  await loadConfig();
  startStatusPolling();
}

// Status polling: start once, to avoid duplicate intervals
let _statusInterval = null;
function startStatusPolling() {
  if (_statusInterval) return;
  _statusInterval = setInterval(() => { if (!document.getElementById('login-screen').classList.contains('show')) updateStatus(); }, 10000);
}

// Is a password needed?
fetch(API + '/config').then(r => {
  if (r.status===401) showLogin();
  else init();
}).catch(() => {
  document.getElementById('loader').innerHTML = '<div class="big-icon" style="font-size:32px">❌</div>Cannot connect to the web panel server.';
  // Reload the page as soon as the server is back online
  setInterval(() => { fetch(API + '/health').then(r => { if (r.ok) location.reload(); }).catch(() => {}); }, 30000);
});
