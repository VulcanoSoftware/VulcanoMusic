"""VulcanoMusic — Discord music bot with a built-in web panel.

Layout of this file:
  1. Paths, logging and configuration (schema + validation)
  2. Network security (SSRF protection)
  3. Downloading (YouTube, Spotify, SoundCloud, direct links)
  4. Playback (MusicBot cog, buttons, radio)
  5. Maintenance (yt-dlp update, weekly restart)
  6. Web panel (FastAPI)
  7. Entry point
"""

import asyncio
import contextlib
import datetime
import hashlib
import html.parser
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Optional

import aiohttp
import discord
import yaml
from aiohttp.abc import AbstractResolver
from discord import ButtonStyle, app_commands
from discord.ext import commands
from dotenv import load_dotenv

# FastAPI is optional: without the web panel the bot keeps working.
try:
    import uvicorn
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import FileResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles
    from PIL import Image
    FASTAPI_AVAILABLE = True
except ImportError:
    FASTAPI_AVAILABLE = False

# ============================================================================
# 1. Paths, logging and configuration
# ============================================================================

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(PROJECT_DIR, '.env'))

CONFIG_PATH = os.environ.get('CONFIG_FILE') or os.path.join(PROJECT_DIR, 'config.yml')
DATA_DIR = os.environ.get('DATA_DIR') or os.path.join(PROJECT_DIR, 'data')
STATE_FILE = os.environ.get('STATE_FILE') or os.path.join(DATA_DIR, 'state.json')
CACHE_DIR = os.path.join(DATA_DIR, 'cache')
ASSETS_DIR = os.path.join(PROJECT_DIR, 'assets')
WEBPANEL_DIR = os.path.join(PROJECT_DIR, 'webpanel')

log = logging.getLogger('vulcanomusic')

IMAGE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.gif', '.webp')

# A role ID that can never exist. Used when a role ID in config.yml is
# invalid, so that the role check fails closed instead of open.
INVALID_ROLE_ID = '1'

# Single source of truth: default, type, limits and help text per setting.
CONFIG_SCHEMA = {
    'presence_name': {
        'default': 'VulcanoCraft', 'type': 'str', 'category': 'bot', 'label': 'Status text',
        'description': 'The text shown under the bot name in Discord. Applies after a restart.'},
    'presence_type': {
        'default': 'playing', 'type': 'select', 'category': 'bot', 'label': 'Status style',
        'options': ['playing', 'listening', 'watching', 'streaming', 'competing'],
        'description': 'How Discord shows the status, e.g. "Listening to...". Applies after a restart.'},
    'presence_stream_url': {
        'default': None, 'type': 'url', 'category': 'bot', 'label': 'Twitch/Stream URL',
        'description': 'Only needed when the status style is "streaming". Applies after a restart.'},
    'enable_role_check': {
        'default': True, 'type': 'bool', 'category': 'roles', 'label': 'Role check',
        'description': 'Only members with the music or admin role may control the bot.'},
    'control_role_id': {
        'default': '0', 'type': 'role', 'category': 'roles', 'label': 'Music role',
        'description': 'Members with this role may control the bot. With no music and no admin role set, everyone may.'},
    'admin_role_id': {
        'default': '0', 'type': 'role', 'category': 'roles', 'label': 'Admin role',
        'description': 'May control the bot and use the fix_commands text command.'},
    'auto_leave_enabled': {
        'default': True, 'type': 'bool', 'category': 'autoleave', 'label': 'Auto-leave',
        'description': 'The bot leaves the voice channel automatically.'},
    'auto_leave_timeout_seconds': {
        'default': 300, 'type': 'int', 'min': 30, 'max': 3600, 'category': 'autoleave', 'label': 'Auto-leave timeout (sec)',
        'description': 'How long the bot waits before leaving (300 = 5 minutes).'},
    'auto_leave_only_when_idle': {
        'default': True, 'type': 'bool', 'category': 'autoleave', 'label': 'Only when idle',
        'description': 'Do not leave while something is playing.'},
    'auto_leave_only_when_empty': {
        'default': False, 'type': 'bool', 'category': 'autoleave', 'label': 'Only when the channel is empty',
        'description': 'Only leave when nobody is left in the channel.'},
    'default_volume_percent': {
        'default': 35, 'type': 'int', 'min': 0, 'max': 100, 'category': 'audio', 'label': 'Default volume (%)',
        'description': 'Volume for servers where no volume has been set yet.'},
    'max_queue_length': {
        'default': 50, 'type': 'int', 'min': 1, 'max': 500, 'category': 'audio', 'label': 'Max. queue length',
        'description': 'Maximum number of queued tracks per server.'},
    'enable_lofi_command': {
        'default': True, 'type': 'bool', 'category': 'features', 'label': '/lofi',
        'description': 'Turns the /lofi command on or off.'},
    'enable_ling_command': {
        'default': True, 'type': 'bool', 'category': 'features', 'label': '/linganguliguliguliracha',
        'description': 'Turns the /linganguliguliguliracha command on or off.'},
    'enable_radio_commands': {
        'default': True, 'type': 'bool', 'category': 'features', 'label': '/radio',
        'description': 'Turns the /radio command on or off.'},
    'radio_image': {
        'default': None, 'type': 'image', 'category': 'features', 'label': 'Radio menu image',
        'description': 'Optional picture above the /radio menu: a web address, or the name of an uploaded image.'},
    'lofi_url': {
        'default': 'http://usa9.fastcast4u.com/proxy/jamz?mp=/1', 'type': 'url', 'category': 'features', 'label': 'Lofi stream URL',
        'description': 'The internet radio stream for /lofi.'},
    'linganguli_url': {
        'default': 'https://vulcanoimage.pages.dev/linganguliguliguliracha.mp3', 'type': 'url', 'category': 'features', 'label': 'Linganguli URL',
        'description': 'Direct URL of the audio file for /linganguliguliguliracha.'},
    'cookiefile_path': {
        'default': 'cookies.txt', 'type': 'cookiefile', 'category': 'downloads', 'label': 'Cookies file',
        'description': 'Optional .txt file with YouTube cookies, inside the project folder.'},
    'enable_cookies_fallback': {
        'default': True, 'type': 'bool', 'category': 'downloads', 'label': 'Cookies as last resort',
        'description': 'Retry a failed YouTube download with cookies, if a cookies file exists.'},
    'enable_browser_cookies_fallback': {
        'default': False, 'type': 'bool', 'category': 'downloads', 'label': 'Browser cookies',
        'description': 'Use the cookies from Chrome when there is no cookies file (outside Docker only).'},
    'max_download_mb': {
        'default': 300, 'type': 'int', 'min': 10, 'max': 5000, 'category': 'downloads', 'label': 'Max. download (MB)',
        'description': 'Larger files are refused, so the disk cannot fill up.'},
    'cache_enabled': {
        'default': False, 'type': 'bool', 'category': 'cache', 'label': 'Cache',
        'description': 'Keep downloaded tracks so they start instantly next time.'},
    'cache_max_storage_gb': {
        'default': 5, 'type': 'float', 'min': 0.5, 'max': 100, 'category': 'cache', 'label': 'Max. cache (GB)',
        'description': 'The oldest tracks are removed above this limit.'},
    'block_local_ips': {
        'default': True, 'type': 'bool', 'category': 'security', 'label': 'Block local addresses',
        'description': 'Stops /play links from reaching your internal network (SSRF). Leave this on.'},
    'play_rate_limit_per_second': {
        'default': 2, 'type': 'int', 'min': 0, 'max': 20, 'category': 'security', 'label': 'Max. /play per second',
        'description': 'Per user. 0 = no limit.'},
    'webpanel_enabled': {
        'default': True, 'type': 'bool', 'category': 'webpanel', 'label': 'Web panel',
        'description': 'Applies after a restart. Turning it off can only be undone in config.yml.'},
    'webpanel_port': {
        'default': 8080, 'type': 'int', 'min': 1024, 'max': 65535, 'category': 'webpanel', 'label': 'Web panel port',
        'description': 'Applies after a restart. With Docker, keep 8080 and set WEBPANEL_PORT in .env instead.'},
    'webpanel_password': {
        'default': '', 'type': 'password', 'category': 'webpanel', 'label': 'New password',
        'description': 'Leave empty to keep it. At least 8 characters. WEBPANEL_PASSWORD in .env takes precedence.'},
    'radio_stations': {
        'default': {}, 'type': 'stations', 'category': 'radio', 'label': 'Radio stations', 'beginner': False,
        'description': 'Stations for the /radio command.'},
    'cleanup_interval_hours': {
        'default': 1, 'type': 'int', 'min': 0, 'max': 168, 'category': 'advanced', 'label': 'Cleanup interval (hours)', 'beginner': False,
        'description': 'How often leftover files are cleaned up (0 = off).'},
    'restart_hour': {
        'default': 3, 'type': 'int', 'min': 0, 'max': 23, 'category': 'advanced', 'label': 'Weekly restart hour', 'beginner': False,
        'description': 'Hour (0-23) of the weekly restart. Applies after a restart.'},
    'message_delete_seconds': {
        'default': 5, 'type': 'int', 'min': 0, 'max': 300, 'category': 'advanced', 'label': 'Remove notices after (sec)', 'beginner': False,
        'description': 'After how many seconds short notices disappear (0 = never).'},
    'bot_rate_limit_sleep': {
        'default': 0.5, 'type': 'float', 'min': 0, 'max': 10, 'category': 'advanced', 'label': 'Pause while cleaning up (sec)', 'beginner': False,
        'description': 'Pause between deleting old bot messages.'},
}
for _info in CONFIG_SCHEMA.values():
    _info.setdefault('beginner', True)


def is_http_url(value) -> bool:
    if not isinstance(value, str) or re.search(r'[\s\x00-\x1f]', value):
        return False
    try:
        parsed = urllib.parse.urlsplit(value)
        return parsed.scheme.lower() in ('http', 'https') and bool(parsed.hostname)
    except ValueError:
        return False


def validate_image(value) -> Optional[str]:
    """An image is a web address, which Discord loads itself, or the name of a file in assets/."""
    if value in (None, ''):
        return None
    text = str(value).strip()
    if is_http_url(text) and len(text) <= 2048:
        return text
    if re.search(r'[\\/:\x00]', text) or not text.lower().endswith(IMAGE_EXTENSIONS):
        raise ValueError('must be an http(s) address or the name of an uploaded image')
    return text


def _validate_stations(value) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError('must be a list of stations')
    clean = {}
    for sid, station in value.items():
        sid = str(sid)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', sid):
            raise ValueError(f"has an invalid station ID '{sid}' (only letters, digits, - and _)")
        if not isinstance(station, dict) or not is_http_url(station.get('url')):
            raise ValueError(f"station '{sid}' has no valid http(s) URL")
        try:
            image = validate_image(station.get('image'))
        except ValueError as e:
            raise ValueError(f"station '{sid}': the image {e}") from None
        clean[sid] = {
            'name': str(station.get('name') or sid)[:80],
            'url': station['url'],
            'emoji': str(station.get('emoji') or '🎵')[:64],
            'image': image,
        }
    return clean


def validate_setting(key: str, value):
    """Return the cleaned value or raise ValueError."""
    info = CONFIG_SCHEMA[key]
    kind = info['type']
    if kind == 'bool':
        if not isinstance(value, bool):
            raise ValueError('must be true or false')
        return value
    if kind in ('int', 'float'):
        if isinstance(value, bool):
            raise ValueError('must be a number')
        try:
            number = float(value)
            if kind == 'int':
                if not number.is_integer():
                    raise ValueError
                number = int(number)
        except (TypeError, ValueError, OverflowError):
            raise ValueError('must be a valid number') from None
        if not info['min'] <= number <= info['max']:
            raise ValueError(f"must be between {info['min']} and {info['max']}")
        return number
    if kind == 'role':
        text = str(value if value is not None else 0).strip() or '0'
        if isinstance(value, bool) or not re.fullmatch(r'\d{1,20}', text):
            raise ValueError('must be a Discord role ID')
        return text
    if kind == 'select':
        if value not in info['options']:
            raise ValueError(f"must be one of {', '.join(info['options'])}")
        return value
    if kind == 'url':
        if value in (None, ''):
            return None
        if not is_http_url(value):
            raise ValueError('must be an http(s) URL')
        return value
    if kind == 'image':
        return validate_image(value)
    if kind == 'stations':
        return _validate_stations(value)

    text = '' if value is None else str(value)
    if kind == 'cookiefile':
        parts = text.replace('\\', '/').split('/')
        if not text.endswith('.txt') or os.path.isabs(text) or '..' in parts:
            raise ValueError('must be a .txt file inside the project folder')
        return text
    if kind == 'password':
        if text and len(text) < 8:
            raise ValueError('must have at least 8 characters')
        return text
    if not info.get('min_length', 0) <= len(text) <= info.get('max_length', 128):
        raise ValueError('has an invalid length')
    return text


PASSWORD_HASH = re.compile(r'scrypt\$([0-9a-f]{32})\$([0-9a-f]{64})')


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    """Salted hash, so a config.yml that is shared or committed does not reveal the password."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode('utf-8', 'replace'), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f'scrypt${salt.hex()}${digest.hex()}'


def password_matches(password, stored: str) -> bool:
    """Compare with a hash, or with plain text from .env or a hand-written config.yml."""
    if not isinstance(password, str):
        return False
    match = PASSWORD_HASH.fullmatch(stored)
    if match:
        password = hash_password(password, bytes.fromhex(match.group(1)))
    return secrets.compare_digest(password.encode('utf-8', 'replace'), stored.encode('utf-8', 'replace'))


class ConfigError(Exception):
    """config.yml cannot be read."""


class ConfigManager:
    """Thread-safe configuration: read by the bot, changed by the web panel."""

    def __init__(self, path: str = CONFIG_PATH):
        self.path = path
        self._lock = threading.RLock()
        self._data = self._read()

    def _read(self) -> dict:
        data = {key: info['default'] for key, info in CONFIG_SCHEMA.items()}
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                loaded = yaml.safe_load(f) or {}
        except FileNotFoundError:
            log.warning('%s not found, using default settings', self.path)
            return data
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
            # Do not silently fall back to defaults: that would open the role check.
            raise ConfigError(f'{self.path} cannot be read: {e}') from e
        if not isinstance(loaded, dict):
            raise ConfigError(f'{self.path} does not contain valid settings')

        for key, value in loaded.items():
            if key not in CONFIG_SCHEMA:
                log.info('Setting %s does not exist (anymore) and is ignored', key)
                continue
            try:
                data[key] = validate_setting(key, value)
            except ValueError as e:
                if CONFIG_SCHEMA[key]['type'] == 'role':
                    data[key] = INVALID_ROLE_ID
                    log.error('%s %s; nobody gets access through this role', key, e)
                elif CONFIG_SCHEMA[key]['type'] == 'password':
                    data[key] = str(value)  # too short is better than no password
                    log.warning('%s %s', key, e)
                else:
                    log.error('%s %s; using the default', key, e)
        return data

    def get(self, key: str):
        with self._lock:
            return self._data[key]

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._data)

    def update(self, updates: dict) -> list:
        """Validate, save and activate settings. All or nothing.

        Returns a list of error messages; an empty list means success.
        """
        clean, errors = {}, []
        for key, value in updates.items():
            if key not in CONFIG_SCHEMA:
                continue
            if CONFIG_SCHEMA[key]['type'] == 'password' and not value:
                continue  # empty = keep
            try:
                clean[key] = validate_setting(key, value)
                if CONFIG_SCHEMA[key]['type'] == 'password' and not PASSWORD_HASH.fullmatch(clean[key]):
                    clean[key] = hash_password(clean[key])
            except ValueError as e:
                errors.append(f"{CONFIG_SCHEMA[key]['label']} {e}")
        if errors:
            return errors
        with self._lock:
            new = {**self._data, **clean}
            try:
                self._write(new)
            except OSError as e:
                log.error('Saving config.yml failed: %s', e)
                return ['config.yml could not be saved (check the file permissions)']
            self._data = new
        return []

    def _write(self, data: dict) -> None:
        text = yaml.safe_dump(data, default_flow_style=False, allow_unicode=True, sort_keys=False)
        # Deliberately not os.replace: that does not work on a Docker bind mount.
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write(text)

    def reload(self) -> list:
        """Read config.yml again. On a read error the current configuration stays active."""
        new = self._read()
        with self._lock:
            changed = [key for key in new if new[key] != self._data.get(key)]
            self._data = new
        return changed


# ============================================================================
# 2. Network security
# ============================================================================

USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
MAX_REDIRECTS = 10
# Transition addresses that can hide an internal IPv4 address.
_EMBEDDED_V4_NETWORKS = (ipaddress.ip_network('64:ff9b::/96'), ipaddress.ip_network('2002::/16'))


class UserError(Exception):
    """Error whose message is safe to show to the user."""


def is_public_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split('%')[0])
    except ValueError:
        return False
    if ip.version == 6:
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif any(ip in network for network in _EMBEDDED_V4_NETWORKS):
            return False
    return ip.is_global and not ip.is_multicast


def host_is_blocked_literal(host: str) -> bool:
    """True if host is a non-public IP, including notations like 2130706433 or 0x7f.1."""
    try:
        ipaddress.ip_address(host)
        return not is_public_ip(host)
    except ValueError:
        pass
    try:
        return not is_public_ip(socket.inet_ntoa(socket.inet_aton(host)))
    except (OSError, UnicodeError):
        return False  # a hostname: PublicResolver checks the DNS answer


class PublicResolver(AbstractResolver):
    """DNS resolver that only returns public addresses.

    The check runs on the address that is actually connected to, so a
    hostname pointing to an internal address (or DNS rebinding) does not work.
    """

    def __init__(self):
        self._resolver = aiohttp.ThreadedResolver()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        results = await self._resolver.resolve(host, port, family)
        public = [r for r in results if is_public_ip(r['host'])]
        if not public:
            raise OSError(f'{host} does not resolve to a public address')
        return public

    async def close(self):
        await self._resolver.close()


def new_http_session(block_local: bool, total_timeout: float) -> aiohttp.ClientSession:
    connector = aiohttp.TCPConnector(resolver=PublicResolver()) if block_local else None
    return aiohttp.ClientSession(
        connector=connector,
        headers={'User-Agent': USER_AGENT},
        timeout=aiohttp.ClientTimeout(total=total_timeout, connect=15, sock_read=30),
    )


@contextlib.asynccontextmanager
async def safe_get(session: aiohttp.ClientSession, url: str, block_local: bool):
    """GET that re-checks every redirect hop."""
    for _ in range(MAX_REDIRECTS + 1):
        if not is_http_url(url):
            raise UserError('This link points to an invalid address.')
        if block_local and host_is_blocked_literal(urllib.parse.urlsplit(url).hostname):
            raise UserError('Links to local addresses are not allowed.')
        async with session.get(url, allow_redirects=False) as response:
            location = response.headers.get('Location')
            if response.status in (301, 302, 303, 307, 308) and location:
                url = urllib.parse.urljoin(str(response.url), location)
                continue
            yield response
            return
    raise UserError('This link redirects too many times.')


# ============================================================================
# 3. Downloading
# ============================================================================

DOWNLOAD_TIMEOUT_SECONDS = 600
MAX_PARALLEL_DOWNLOADS = 3
MAX_HTML_BYTES = 1024 * 1024
AUDIO_EXTENSIONS = ('.mp3', '.wav', '.ogg', '.oga', '.flac', '.m4a', '.aac', '.opus', '.wma', '.aiff', '.webm', '.mp4')

YOUTUBE_HOSTS = {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be', 'www.youtube-nocookie.com'}
# on.soundcloud.com is a link shortener: _direct follows it with the address checks.
SOUNDCLOUD_HOSTS = {'soundcloud.com', 'www.soundcloud.com', 'm.soundcloud.com'}
SPOTIFY_HOSTS = {'open.spotify.com', 'play.spotify.com'}

YOUTUBE_API_URL = 'https://www.googleapis.com/youtube/v3/search'
SPOTIFY_TOKEN_URL = 'https://accounts.spotify.com/api/token'
SPOTIFY_API_URL = 'https://api.spotify.com/v1'
# Second try without a login: YouTube sometimes refuses one kind of player but not another.
ALTERNATIVE_YOUTUBE_CLIENTS = 'web_embedded,tv,web_safari'
# If the best match is refused (age limit, live, paid), the next result is played instead.
SEARCH_RESULTS = 3
YOUTUBE_SEARCH, SOUNDCLOUD_SEARCH = f'ytsearch{SEARCH_RESULTS}:', f'scsearch{SEARCH_RESULTS}:'
# Without the generic extractor yt-dlp only talks to known services, never to an address from a page.
YTDLP_EXTRACTORS = 'default,-generic'
# Downloaded files may not make ffmpeg open network addresses.
LOCAL_FILE_OPTIONS = ('-protocol_whitelist', 'file')


@dataclass(frozen=True)
class ApiKeys:
    """Optional API keys. They only improve lookups; everything works without them."""
    youtube: str = field(default='', repr=False)
    spotify_id: str = field(default='', repr=False)
    spotify_secret: str = field(default='', repr=False)

    @classmethod
    def from_env(cls) -> 'ApiKeys':
        names = ('YOUTUBE_API_KEY', 'SPOTIFY_CLIENT_ID', 'SPOTIFY_CLIENT_SECRET')
        return cls(*(os.environ.pop(name, '').strip() for name in names))


@dataclass
class Track:
    title: str
    url: str
    duration: int = 0
    file_path: Optional[str] = None
    requester_id: Optional[int] = None
    is_stream: bool = False
    repeat: bool = False           # repeat forever (/linganguliguliguliracha)
    image: Optional[str] = None    # web address or file name in assets/

    @classmethod
    def from_dict(cls, data: dict) -> 'Track':
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def _host_and_path(url: str):
    try:
        parsed = urllib.parse.urlsplit(url)
        return (parsed.hostname or '').lower(), parsed
    except ValueError:
        return '', None


def normalize_youtube_url(url: str) -> Optional[str]:
    """Build a clean YouTube URL, or None if this is not YouTube.

    Looks at the real hostname: 'http://10.0.0.1/youtube.com/watch' does not count.
    """
    host, parsed = _host_and_path(url)
    if host not in YOUTUBE_HOSTS:
        return None
    parts = [p for p in parsed.path.split('/') if p]
    video_id = None
    if host == 'youtu.be':
        video_id = parts[0] if parts else None
    elif parts and parts[0] == 'watch':
        video_id = urllib.parse.parse_qs(parsed.query).get('v', [None])[0]
    elif len(parts) >= 2 and parts[0] in ('shorts', 'live', 'embed', 'v'):
        video_id = parts[1]
    if video_id and re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        return f'https://www.youtube.com/watch?v={video_id}'
    raise UserError('This is not a link to a YouTube video.')


def normalize_soundcloud_url(url: str) -> Optional[str]:
    host, parsed = _host_and_path(url)
    if host not in SOUNDCLOUD_HOSTS:
        return None
    return urllib.parse.urlunsplit(('https', host, parsed.path, parsed.query, ''))


def spotify_track_id(url: str) -> Optional[str]:
    """Return the track ID, None if it is not Spotify, or UserError for an album/playlist."""
    match = re.fullmatch(r'spotify:track:([A-Za-z0-9]{22})', url.strip())
    if match:
        return match.group(1)
    host, parsed = _host_and_path(url)
    if host not in SPOTIFY_HOSTS:
        return None
    match = re.search(r'/track/([A-Za-z0-9]{22})(?:/|$)', parsed.path)
    if not match:
        raise UserError('From Spotify I can only play single tracks, not albums or playlists.')
    return match.group(1)


class PageTags(html.parser.HTMLParser):
    """Collects the tags and scripts of a page in one pass.

    Pages come from strangers. Regular expressions over a whole page can take
    minutes on a crafted one, which would freeze the bot for every server.
    """

    def __init__(self, page: str):
        super().__init__()
        self.tags: list = []  # (name, {attribute: value})
        self.scripts: list = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, {name: value or '' for name, value in attrs}))

    def handle_data(self, data):
        if self.lasttag == 'script':
            self.scripts.append(data)

    def attributes(self, *names):
        return [attrs for tag, attrs in self.tags if tag in names]


def parse_spotify_page(page: str) -> Optional[str]:
    """Get 'artist - title' from the Open Graph tags of a Spotify track page."""
    meta = {}
    for attrs in PageTags(page).attributes('meta'):
        meta.setdefault(attrs.get('property', attrs.get('name')), attrs.get('content', '').strip())
    title = meta.get('og:title')
    if not title:
        return None
    # og:description looks like "Artist · Album · Song · 2024".
    parts = [p.strip() for p in meta.get('og:description', '').split('·')]
    artist = parts[0] if len(parts) >= 3 else ''
    return f'{artist} - {title}' if artist else title


def find_link_in_html(page: str, base_url: str) -> Optional[str]:
    """Find the audio or redirect link in an HTML page."""
    parsed = PageTags(page)

    def candidates():
        for attrs in parsed.attributes('meta'):
            # content looks like "0; url=https://..."
            _, found, target = attrs.get('content', '').partition('=')
            if attrs.get('http-equiv', '').lower() == 'refresh' and found:
                yield target.strip(' \'"')
        for attrs in parsed.attributes('audio', 'source'):
            yield attrs.get('src', '')
        for script in parsed.scripts:
            match = re.search(r'window\.location(?:\.href)?\s*=\s*["\']([^"\']+)["\']', script)
            yield match.group(1) if match else ''
        for attrs in parsed.attributes('a'):
            href = attrs.get('href', '')
            yield href if href.split('#')[0].split('?')[0].lower().endswith(AUDIO_EXTENSIONS) else ''
        for attrs in parsed.attributes('iframe'):
            src = attrs.get('src', '')
            yield src if re.match(r'(?:https?:)?//(?:www\.)?youtube(?:-nocookie)?\.com/embed/', src, re.IGNORECASE) else ''

    link = next((c for c in map(str.strip, candidates()) if c), None)
    return urllib.parse.urljoin(base_url, link) if link else None


def looks_like_playlist_or_text(head: bytes) -> bool:
    """HTML, m3u8, DASH, SDP or ffconcat: such files make ffmpeg open other sources."""
    start = head.lstrip(b'\xef\xbb\xbf \t\r\n')[:16].lower()
    return start.startswith((b'<', b'#extm3u', b'ffconcat', b'v=0', b'[playlist]'))


async def probe_audio(path: str) -> dict:
    """Read duration and tags with ffprobe. Empty dict if it is not audio."""
    process = await asyncio.create_subprocess_exec(
        'ffprobe', '-v', 'quiet', *LOCAL_FILE_OPTIONS, '-of', 'json',
        '-show_entries', 'format=duration:format_tags=title,artist:stream=codec_type',
        path,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), 60)
        data = json.loads(stdout or b'{}')
    except (asyncio.TimeoutError, ValueError):
        return {}
    finally:
        if process.returncode is None:
            process.kill()
    if not any(s.get('codec_type') == 'audio' for s in data.get('streams', [])):
        return {}
    info = data.get('format', {})
    tags = {k.lower(): v for k, v in (info.get('tags') or {}).items()}
    try:
        duration = int(float(info.get('duration', 0)))
    except (TypeError, ValueError):
        duration = 0
    return {'duration': duration, 'title': tags.get('title', ''), 'artist': tags.get('artist', '')}


class Progress:
    """Shows the progress of one /play in the interaction response.

    Downloads only set the latest state; a single task updates the message
    at most every 1.5 seconds, so Discord does not start throttling.
    """

    INTERVAL = 1.5

    def __init__(self, interaction: discord.Interaction):
        self.interaction = interaction
        self.started = time.monotonic()
        self.text = '🔍 Processing your request...'
        self._task: Optional[asyncio.Task] = None

    def start(self):
        self._task = asyncio.create_task(self._run())

    def status(self, text: str):
        self.text = text

    def download(self, percent: Optional[float], total: str = '', speed: str = '', eta: str = ''):
        if percent is None:
            self.text = f'⬇️ Downloading... {total}'.rstrip()
            return
        percent = min(max(percent, 0.0), 100.0)
        filled = int(percent / 5)
        details = [f'{percent:.0f}%', total, speed, f'ETA: {eta}' if eta else '']
        self.text = f"⬇️ Downloading...\n[{'█' * filled}{'░' * (20 - filled)}] {' | '.join(d for d in details if d)}"

    async def _run(self):
        while True:
            elapsed = time.monotonic() - self.started
            with contextlib.suppress(discord.HTTPException):
                await self.interaction.edit_original_response(content=f'{self.text}  ({elapsed:.0f}s)')
            await asyncio.sleep(self.INTERVAL)

    async def stop(self):
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None


class Downloader:
    """Turns a search term or link into a Track with a local audio file."""

    def __init__(self, config: ConfigManager, cache_dir: str = CACHE_DIR, keys: Optional[ApiKeys] = None):
        self.config = config
        self.keys = keys or ApiKeys()
        self._spotify_token = ('', 0.0)  # (token, expiry)
        self.cache_dir = cache_dir
        self._cached: dict = {}  # {key: Track}
        self._slots = asyncio.Semaphore(MAX_PARALLEL_DOWNLOADS)
        os.makedirs(cache_dir, mode=0o700, exist_ok=True)

    async def fetch(self, query: str, progress: Progress) -> Track:
        query = query.strip()
        if not query:
            raise UserError('Give me a search term or a link.')
        if len(query) > 2000:
            raise UserError('This search term is too long.')
        key = query if '://' in query else query.lower()
        cached = self._cached.get(key)
        if cached and self.config.get('cache_enabled') and os.path.exists(cached.file_path):
            os.utime(cached.file_path)
            return Track(**asdict(cached))

        if self._slots.locked():
            progress.status('⏳ Waiting for other downloads...')
        async with self._slots:
            try:
                track = await asyncio.wait_for(self._dispatch(query, progress), DOWNLOAD_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                raise UserError('The download took too long.') from None
        if self.config.get('cache_enabled'):
            self._cached[key] = Track(**asdict(track))
        return track

    async def _dispatch(self, query: str, progress: Progress) -> Track:
        if not re.match(r'https?://', query, re.IGNORECASE) and not query.startswith('spotify:'):
            return await self._search(query, progress)
        return await self._from_url(query, progress, depth=0)

    async def _from_url(self, url: str, progress: Progress, depth: int) -> Track:
        if depth > 3:
            raise UserError('This link redirects too many times.')
        track_id = spotify_track_id(url)
        if track_id:
            return await self._spotify(track_id, progress)
        media_url = normalize_youtube_url(url) or normalize_soundcloud_url(url)
        if media_url:
            progress.status('🔍 Link recognised, preparing download...')
            return await self._ytdlp(media_url, progress)
        return await self._direct(url, progress, depth)

    # --- searching ----------------------------------------------------------

    async def _search(self, query: str, progress: Progress) -> Track:
        """Play the best match: YouTube first, SoundCloud when YouTube refuses."""
        progress.status('🔍 Searching YouTube...')
        api_match = await self._youtube_api_search(query)
        youtube_error = None
        for target in (api_match, YOUTUBE_SEARCH + query, SOUNDCLOUD_SEARCH + query):
            if not target:
                continue
            if target.startswith(SOUNDCLOUD_SEARCH):
                progress.status('🔍 YouTube refused, trying SoundCloud...')
            try:
                return await self._ytdlp(target, progress)
            except UserError as e:
                youtube_error = youtube_error or e
        raise youtube_error

    async def _youtube_api_search(self, query: str) -> Optional[str]:
        if not self.keys.youtube:
            return None
        params = {'part': 'snippet', 'type': 'video', 'maxResults': '1', 'q': query}
        # The key goes in a header, so it can never end up in a logged URL.
        data = await self._api_json('YouTube', 'GET', YOUTUBE_API_URL, params=params, headers={'X-Goog-Api-Key': self.keys.youtube})
        try:
            video_id = data['items'][0]['id']['videoId']
        except (KeyError, IndexError, TypeError):
            return None
        return normalize_youtube_url(f'https://www.youtube.com/watch?v={video_id}')

    async def _spotify_api_name(self, track_id: str) -> Optional[str]:
        if not (self.keys.spotify_id and self.keys.spotify_secret):
            return None
        token, expires = self._spotify_token
        if time.monotonic() >= expires:
            data = await self._api_json(
                'Spotify', 'POST', SPOTIFY_TOKEN_URL, data={'grant_type': 'client_credentials'},
                headers={'Authorization': aiohttp.encode_basic_auth(self.keys.spotify_id, self.keys.spotify_secret)})
            token = data.get('access_token')
            if not token:
                return None
            self._spotify_token = (token, time.monotonic() + data.get('expires_in', 3600) - 60)
        data = await self._api_json('Spotify', 'GET', f'{SPOTIFY_API_URL}/tracks/{track_id}', headers={'Authorization': f'Bearer {token}'})
        artists = ', '.join(a['name'] for a in data.get('artists', []))
        return f"{artists} - {data['name']}" if artists and data.get('name') else None

    @staticmethod
    async def _api_json(service: str, method: str, url: str, **kwargs) -> dict:
        """Call an official API. Any failure returns {}, so the keyless route takes over."""
        try:
            async with new_http_session(False, 15) as session, session.request(method, url, **kwargs) as response:
                if response.status == 200:
                    data = await response.json(content_type=None)
                    return data if isinstance(data, dict) else {}
                log.warning('%s API returned HTTP %d; continuing without it', service, response.status)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as e:
            log.warning('%s API failed (%s); continuing without it', service, type(e).__name__)
        return {}

    # --- direct links ----------------------------------------------------

    async def _direct(self, url: str, progress: Progress, depth: int) -> Track:
        block_local = self.config.get('block_local_ips')
        limit = self.config.get('max_download_mb') * 1024 * 1024
        host, parsed = _host_and_path(url)
        if host == 'dropbox.com' or host.endswith('.dropbox.com'):
            params = dict(urllib.parse.parse_qsl(parsed.query))
            params['dl'] = '1'
            url = urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(params)))

        path = None
        try:
            async with new_http_session(block_local, DOWNLOAD_TIMEOUT_SECONDS) as session:
                async with safe_get(session, url, block_local) as response:
                    final_url = str(response.url)
                    # A short link can lead to YouTube, Spotify or SoundCloud.
                    if _host_and_path(final_url)[0] in YOUTUBE_HOSTS | SPOTIFY_HOSTS | SOUNDCLOUD_HOSTS:
                        return await self._from_url(final_url, progress, depth + 1)
                    if response.status != 200:
                        raise UserError(f'The link returned an error (HTTP {response.status}).')
                    if any(name.lower().startswith('icy-') for name in response.headers):
                        raise UserError('This is a live stream. Add it as a radio station in the web panel.')
                    if 'text/html' in response.headers.get('Content-Type', '').lower():
                        body = await self._read_limited(response, MAX_HTML_BYTES)
                        target = await asyncio.to_thread(find_link_in_html, body.decode('utf-8', 'replace'), final_url)
                        if not target or target == final_url:
                            raise UserError('I cannot find any audio on this page.')
                        return await self._from_url(target, progress, depth + 1)

                    total = response.content_length or 0
                    if total > limit:
                        raise UserError(f"This file is larger than {self.config.get('max_download_mb')} MB.")
                    path = os.path.join(self.cache_dir, f'{uuid.uuid4().hex}.audio')
                    filename = self._response_filename(response, final_url)
                    await self._save(response, path, total, limit, progress)

            info = await probe_audio(path)
            if not info:
                raise UserError('This link does not contain playable audio.')
            title = f"{info['artist']} - {info['title']}" if info['artist'] and info['title'] else info['title'] or filename
            result = Track(title=title[:200], url=url, duration=info['duration'], file_path=path)
            path = None
            return result
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as e:
            log.warning('Direct download failed: %s: %s', type(e).__name__, e)
            raise UserError('The link could not be downloaded.') from e
        finally:
            if path:
                remove_file(path)

    @staticmethod
    async def _read_limited(response, limit: int) -> bytes:
        body = b''
        async for chunk in response.content.iter_chunked(65536):
            body += chunk
            if len(body) >= limit:
                break
        return body[:limit]

    @staticmethod
    def _response_filename(response, final_url: str) -> str:
        name = response.content_disposition.filename if response.content_disposition else None
        name = name or urllib.parse.unquote(os.path.basename(urllib.parse.urlsplit(final_url).path))
        stem, ext = os.path.splitext(name)
        return (stem if ext.lower() in AUDIO_EXTENSIONS else name).strip() or 'Audio file'

    @staticmethod
    async def _save(response, path: str, total: int, limit: int, progress: Progress):
        done, started, head = 0, time.monotonic(), b''
        with open(path, 'wb') as f:
            async for chunk in response.content.iter_chunked(65536):
                if len(head) < 64:
                    head += chunk[:64]
                    if len(head) >= 16 and looks_like_playlist_or_text(head):
                        raise UserError('This link does not contain an audio file.')
                done += len(chunk)
                if done > limit:
                    raise UserError(f'This file is larger than {limit // (1024 * 1024)} MB.')
                f.write(chunk)
                speed = done / max(time.monotonic() - started, 0.1)
                eta = f'{(total - done) / max(speed, 1):.0f}s' if total else ''
                progress.download(done / total * 100 if total else None, f'{(total or done) / 1048576:.1f} MB', f'{speed / 1048576:.1f} MB/s', eta)
        if looks_like_playlist_or_text(head):
            raise UserError('This link does not contain an audio file.')

    # --- Spotify -----------------------------------------------------------

    async def _spotify(self, track_id: str, progress: Progress) -> Track:
        """Spotify audio is protected: look up artist + title and play it from YouTube."""
        progress.status('🔍 Looking up Spotify track...')
        url = f'https://open.spotify.com/track/{track_id}'
        name = await self._spotify_api_name(track_id)
        try:
            async with new_http_session(True, 30) as session:
                if not name:
                    async with safe_get(session, url, True) as response:
                        if response.status == 200:
                            name = parse_spotify_page((await self._read_limited(response, MAX_HTML_BYTES)).decode('utf-8', 'replace'))
                if not name:
                    oembed = 'https://open.spotify.com/oembed?url=' + urllib.parse.quote(url, safe='')
                    async with safe_get(session, oembed, True) as response:
                        if response.status == 200:
                            name = (await response.json(content_type=None)).get('title')
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as e:
            log.warning('Spotify lookup failed: %s', e)
        if not name:
            raise UserError('I could not look up this Spotify track.')
        track = await self._search(f'{name} audio', progress)
        track.title, track.url = name[:200], url
        return track

    # --- yt-dlp ------------------------------------------------------------

    def _cookie_file(self) -> Optional[str]:
        # The cookies/ folder is what docker-compose.yml mounts.
        for folder in (PROJECT_DIR, os.path.join(PROJECT_DIR, 'cookies')):
            path = os.path.join(folder, self.config.get('cookiefile_path'))
            if os.path.isfile(path) and os.path.getsize(path):
                return path
        return None

    async def _ytdlp(self, target: str, progress: Progress) -> Track:
        youtube = target.startswith((YOUTUBE_SEARCH, 'https://www.youtube.com/'))
        attempts = ['none']
        if youtube:
            attempts.append('alternative')
            if self.config.get('enable_cookies_fallback') and self._cookie_file():
                attempts.append('file')
            elif self.config.get('enable_browser_cookies_fallback') and not os.path.exists('/.dockerenv'):
                attempts.append('browser')
        errors = []
        for attempt in attempts:
            track, error = await self._run_ytdlp(target, progress, attempt)
            if track:
                return track
            errors.append(error)
            log.warning('yt-dlp failed (attempt: %s): %s', attempt, error)
        text = ' '.join(errors).lower()
        if youtube and ('confirm you' in text or 'sign in' in text):
            raise UserError('YouTube refuses this video without a login. Try another version or link, or add cookies (optional, see the README).')
        raise UserError('Could not download this track. Live streams and files that are too large are skipped.')

    async def _run_ytdlp(self, target: str, progress: Progress, attempt: str):
        prefix = uuid.uuid4().hex
        cookie_copy = None
        cmd = [
            sys.executable, '-m', 'yt_dlp', '--ignore-config', '--ies', YTDLP_EXTRACTORS,
            '--no-playlist', '--playlist-items', f'1:{SEARCH_RESULTS}', '--max-downloads', '1', '--skip-playlist-after-errors', '2',
            '--match-filter', '!is_live', '--max-filesize', f"{self.config.get('max_download_mb')}M",
            # SoundCloud offers 30-second previews of paid tracks: skip those.
            '--format', 'bestaudio[format_id!*=preview]/best[format_id!*=preview]', '--no-mtime', '--no-simulate', '--newline', '--progress',
            '--progress-template', 'download:VMPROG|%(progress._percent_str)s|%(progress._total_bytes_str)s|%(progress._speed_str)s|%(progress._eta_str)s',
            '--print', 'before_dl:VMMETA|%(.{title,duration,webpage_url})j',
            '--print', 'after_move:VMFILE|%(filepath)s',
            '--output', os.path.join(self.cache_dir, f'{prefix}.%(ext)s'),
        ]
        if attempt == 'alternative':
            cmd += ['--extractor-args', f'youtube:player_client={ALTERNATIVE_YOUTUBE_CLIENTS}']
        elif attempt == 'file':
            # yt-dlp writes the cookies file back, so work on a copy.
            fd, cookie_copy = tempfile.mkstemp(suffix='.txt')
            with os.fdopen(fd, 'wb') as dst, open(self._cookie_file(), 'rb') as src:
                shutil.copyfileobj(src, dst)
            cmd += ['--cookies', cookie_copy]
        elif attempt == 'browser':
            cmd += ['--cookies-from-browser', 'chrome']
        cmd += ['--', target]

        meta, path, track = {}, None, None
        errors: deque = deque(maxlen=5)
        process = await asyncio.create_subprocess_exec(
            *cmd, cwd=self.cache_dir, env={**os.environ, 'PYTHONSAFEPATH': '1', 'PYTHONIOENCODING': 'utf-8'},
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=os.name == 'posix', limit=1024 * 1024)

        async def read_stdout():
            nonlocal meta, path
            async for raw in process.stdout:
                kind, _, rest = raw.decode('utf-8', 'replace').strip().partition('|')
                if kind == 'VMPROG':
                    percent, total, speed, eta = (part.strip() for part in (rest.split('|') + [''] * 4)[:4])
                    try:
                        progress.download(float(percent.rstrip('%')), *('' if v in ('N/A', 'NA', 'Unknown') else v for v in (total, speed, eta)))
                    except ValueError:
                        pass
                elif kind == 'VMMETA':
                    with contextlib.suppress(ValueError):
                        meta = json.loads(rest)
                elif kind == 'VMFILE':
                    path = rest

        async def read_stderr():
            async for raw in process.stderr:
                errors.append(raw.decode('utf-8', 'replace').strip())

        try:
            await asyncio.gather(read_stdout(), read_stderr())
            await process.wait()
            if path and os.path.isfile(path):
                info = await probe_audio(path)
                if info:
                    track = Track(
                        title=str(meta.get('title') or 'Unknown title')[:200],
                        url=str(meta.get('webpage_url') or ''),
                        duration=info['duration'] or int(meta.get('duration') or 0),
                        file_path=path)
            return track, ' / '.join(errors) or 'no file received'
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    if os.name == 'posix':
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                await process.wait()
            if cookie_copy:
                remove_file(cookie_copy)
            if not track:
                for name in os.listdir(self.cache_dir):
                    if name.startswith(prefix):
                        remove_file(os.path.join(self.cache_dir, name))

    # --- cleanup -------------------------------------------------------------

    def sweep(self, active: set, max_age_seconds: int = 3600):
        """Remove leftover files and keep the cache under its limit."""
        entries = []
        for name in os.listdir(self.cache_dir):
            path = os.path.join(self.cache_dir, name)
            with contextlib.suppress(OSError):
                stat = os.stat(path)
                entries.append((stat.st_mtime, stat.st_size, path))
        cutoff = time.time() - max_age_seconds
        cache_on = self.config.get('cache_enabled')
        limit = self.config.get('cache_max_storage_gb') * 1024 ** 3
        total = sum(size for _, size, _ in entries)
        # Tracks from before a restart are no longer in the index and would only waste space.
        indexed = {t.file_path for t in list(self._cached.values())}
        for mtime, size, path in sorted(entries):
            if path in active or mtime > cutoff:
                continue
            if cache_on and total <= limit and path in indexed:
                continue
            remove_file(path)
            total -= size
        self._cached = {key: t for key, t in list(self._cached.items()) if os.path.exists(t.file_path)}


def remove_file(path: Optional[str]):
    if not path:
        return
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning('Could not remove %s: %s', path, e)


# ============================================================================
# 4. Playback
# ============================================================================

LOOP_NONE, LOOP_SONG, LOOP_QUEUE = 0, 1, 2
STREAM_BEFORE_OPTIONS = '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5'
DEMO_URL = 'https://vulcanoimage.pages.dev/VulcanoGroove.mp3'
STALE_STATE_HOURS = 6


def is_authorized(config: ConfigManager, member) -> bool:
    """Role check for slash commands as well as buttons."""
    if not config.get('enable_role_check'):
        return True
    wanted = {int(config.get(key)) for key in ('control_role_id', 'admin_role_id')} - {0}
    if not wanted:
        return True
    return any(role.id in wanted for role in getattr(member, 'roles', []))


async def check_interaction(config: ConfigManager, interaction: discord.Interaction) -> bool:
    if interaction.guild is None:
        message = 'This bot can only be used in servers.'
    elif not is_authorized(config, interaction.user):
        message = 'You do not have permission to control this bot.'
    else:
        return True
    await interaction.response.send_message(message, ephemeral=True)
    return False


def format_duration(seconds: int) -> str:
    minutes, seconds = divmod(int(seconds or 0), 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes:02d}:{seconds:02d}'


@dataclass
class GuildPlayer:
    """All playback state of one server."""
    guild_id: int
    volume: float
    queue: list = field(default_factory=list)
    current: Optional[Track] = None
    loop_mode: int = LOOP_NONE
    text_channel_id: Optional[int] = None
    voice_channel_id: Optional[int] = None
    now_message: Optional[Any] = None
    # Incremented on every start and stop. Callbacks with an old number are
    # ignored, so the end of track A never interrupts track B.
    token: int = 0
    started_at: float = 0.0
    skip_requested: bool = False
    idle_task: Optional[asyncio.Task] = None
    empty_task: Optional[asyncio.Task] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class MusicBot(commands.Cog):
    def __init__(self, bot: 'VulcanoBot'):
        self.bot = bot
        self.config = bot.config
        self.downloader = Downloader(bot.config, keys=bot.api_keys)
        self.players: dict = {}
        self.play_times: dict = {}
        self._resumed = False
        self._tasks: set = set()
        self._cleanup_task: Optional[asyncio.Task] = None

    async def cog_load(self):
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def cog_unload(self):
        self._cleanup_task.cancel()
        for player in self.players.values():
            self._cancel_timers(player)

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        log.error('Error in /%s', interaction.command.name if interaction.command else '?', exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await self.reply(interaction, '❌ Something went wrong.')

    # --- helpers --------------------------------------------------------------

    def player(self, guild_id: int) -> GuildPlayer:
        if guild_id not in self.players:
            self.players[guild_id] = GuildPlayer(guild_id, self.config.get('default_volume_percent') / 100)
        return self.players[guild_id]

    def spawn(self, coro):
        """Background task with a reference, otherwise Python may collect it early."""
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task):
        self._tasks.discard(task)
        if not task.cancelled() and task.exception():
            log.error('Background task failed', exc_info=task.exception())

    async def reply(self, interaction: discord.Interaction, text: str, *, temporary: bool = True, ephemeral: bool = False):
        """Reply to a command or button; temporary notices remove themselves."""
        delay = self.config.get('message_delete_seconds') if temporary and not ephemeral else 0
        if not interaction.response.is_done():
            await interaction.response.send_message(text, ephemeral=ephemeral, delete_after=delay or None)
            return
        await interaction.edit_original_response(content=text, embed=None, view=None)
        if delay:
            await interaction.delete_original_response(delay=delay)

    @staticmethod
    def voice_client(guild_id: int, bot) -> Optional[discord.VoiceClient]:
        guild = bot.get_guild(guild_id)
        return guild.voice_client if guild else None

    @staticmethod
    def is_busy(vc) -> bool:
        return bool(vc and (vc.is_playing() or vc.is_paused()))

    async def require_voice(self, interaction: discord.Interaction) -> bool:
        if interaction.user.voice and interaction.user.voice.channel:
            return True
        await self.reply(interaction, '❌ You need to be in a voice channel!', ephemeral=True)
        return False

    async def connect(self, interaction: discord.Interaction):
        """Return a working voice client for this server."""
        vc = interaction.guild.voice_client
        if vc:
            if await self._wait_connected(vc):
                return vc
            with contextlib.suppress(Exception):
                await vc.disconnect(force=True)
        voice = interaction.user.voice
        if not voice or not voice.channel:
            raise UserError('You need to be in a voice channel!')
        return await self._connect_channel(voice.channel)

    async def _connect_channel(self, channel):
        try:
            vc = await channel.connect(self_deaf=True)
        except (discord.DiscordException, asyncio.TimeoutError) as e:
            log.warning('Connecting to the voice channel failed: %s: %s', type(e).__name__, e)
            raise UserError('Could not connect to the voice channel!') from e
        self.player(channel.guild.id).voice_channel_id = channel.id
        return vc

    @staticmethod
    async def _wait_connected(vc, timeout: float = 15.0) -> bool:
        """Discord sometimes drops the voice connection briefly; wait until it is back."""
        deadline = time.monotonic() + timeout
        while not vc.is_connected():
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.25)
        return True

    # --- files --------------------------------------------------------------------

    def active_files(self) -> set:
        return {t.file_path for p in self.players.values() for t in [*p.queue, p.current] if t and t.file_path}

    def discard(self, track: Optional[Track]):
        """Delete the file of a track that was removed from the player."""
        if track and track.file_path and not self.config.get('cache_enabled') and track.file_path not in self.active_files():
            remove_file(track.file_path)

    async def _cleanup_loop(self):
        while True:
            hours = self.config.get('cleanup_interval_hours')
            await asyncio.sleep((hours or 1) * 3600)
            if hours:
                try:
                    await asyncio.to_thread(self.downloader.sweep, self.active_files())
                except Exception:
                    log.exception('Cleanup failed')

    # --- saving and resuming state -----------------------------------------------

    def save_state(self):
        if self.bot.is_closed() or self.bot.shutting_down:
            return  # otherwise shutting down overwrites the state we want to resume
        guilds = {}
        for gid, p in self.players.items():
            guilds[str(gid)] = {
                'current': asdict(p.current) if p.current else None,
                'queue': [asdict(t) for t in p.queue],
                'volume': p.volume,
                'loop_mode': p.loop_mode,
                'text_channel_id': p.text_channel_id,
                'voice_channel_id': p.voice_channel_id,
            }
        try:
            os.makedirs(os.path.dirname(os.path.abspath(STATE_FILE)), exist_ok=True)
            tmp = STATE_FILE + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({'version': 2, 'saved_at': int(time.time()), 'guilds': guilds}, f, ensure_ascii=False)
            os.replace(tmp, STATE_FILE)
        except OSError as e:
            log.error('Saving the state failed: %s', e)

    @commands.Cog.listener()
    async def on_ready(self):
        if self._resumed:  # on_ready also fires after every reconnect
            return
        self._resumed = True
        try:
            with open(STATE_FILE, 'r', encoding='utf-8') as f:
                state = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning('Reading the state failed: %s', e)
            return
        if not isinstance(state, dict) or state.get('version') != 2:
            return
        fresh = time.time() - state.get('saved_at', 0) < STALE_STATE_HOURS * 3600
        for gid, saved in state.get('guilds', {}).items():
            try:
                await self._resume_guild(int(gid), saved, fresh)
            except Exception:
                log.exception('Resuming failed for server %s', gid)
        self.save_state()

    async def _resume_guild(self, guild_id: int, saved: dict, fresh: bool):
        guild = self.bot.get_guild(guild_id)
        if not guild or guild_id in self.players and self.players[guild_id].current:
            return
        p = self.player(guild_id)
        p.volume = min(max(float(saved['volume']), 0.0), 1.0)
        if not fresh:
            return

        def usable(track: Track) -> bool:
            return track.is_stream or bool(track.file_path and os.path.exists(track.file_path))

        queue = [t for t in map(Track.from_dict, saved['queue']) if usable(t)]
        current = Track.from_dict(saved['current']) if saved['current'] else None
        channel = guild.get_channel(saved['voice_channel_id'] or 0)
        if not current or not usable(current) or not channel or not any(not m.bot for m in channel.members):
            return
        async with p.lock:
            p.queue = queue + p.queue
            p.loop_mode = saved['loop_mode']
            p.text_channel_id = saved['text_channel_id']
            await self._connect_channel(channel)
            await self._start(p, current)
        log.info('Resumed playback in %s: %s', guild.name, current.title)

    # --- playback -------------------------------------------------------------------

    async def _start(self, p: GuildPlayer, track: Track):
        """Start a track now. The caller holds p.lock."""
        vc = self.voice_client(p.guild_id, self.bot)
        if not vc or not await self._wait_connected(vc):
            raise UserError('I am not connected to a voice channel!')
        if track.is_stream:
            audio = discord.FFmpegPCMAudio(track.url, before_options=STREAM_BEFORE_OPTIONS, options='-vn')
        else:
            audio = discord.FFmpegPCMAudio(track.file_path, before_options=' '.join(LOCAL_FILE_OPTIONS), options='-vn')
        source = discord.PCMVolumeTransformer(audio, volume=p.volume)

        p.token += 1
        token = p.token
        vc.stop()

        def after(error):  # runs in the audio thread
            asyncio.run_coroutine_threadsafe(self._on_track_end(p.guild_id, token, error), self.bot.loop)

        try:
            vc.play(source, after=after)
        except discord.DiscordException:
            source.cleanup()
            raise
        p.current, p.started_at, p.skip_requested = track, time.monotonic(), False
        if p.idle_task:
            p.idle_task.cancel()
            p.idle_task = None
        await self._announce(p)
        self.save_state()

    async def _on_track_end(self, guild_id: int, token: int, error):
        p = self.player(guild_id)
        async with p.lock:
            if token != p.token:
                return
            if error:
                log.error('Playback error: %s', error)
            skipped, p.skip_requested = p.skip_requested, False
            # If something stops within a second the source is broken: do not repeat forever.
            failed = bool(error) or (not skipped and time.monotonic() - p.started_at < 1)
            finished, p.current = p.current, None
            if finished and not skipped and not failed and (finished.repeat or p.loop_mode == LOOP_SONG):
                p.queue.insert(0, finished)
            elif finished and not failed and p.loop_mode == LOOP_QUEUE and not finished.is_stream:
                p.queue.append(finished)
            else:
                self.discard(finished)
            await self._play_next(p)

    async def _play_next(self, p: GuildPlayer):
        while p.queue:
            track = p.queue.pop(0)
            try:
                await self._start(p, track)
                return
            except UserError as e:
                # No connection: the rest of the queue would fail too.
                log.warning('Cannot continue playing: %s', e)
                p.queue.insert(0, track)
                break
            except Exception:
                log.exception('Could not play %s', track.title)
                self.discard(track)
        await self._clear_announcement(p)
        self._schedule_idle_leave(p)
        self.spawn(self.purge_messages(p.text_channel_id))
        self.save_state()

    async def play_or_queue(self, interaction: discord.Interaction, track: Track) -> Optional[int]:
        """Play now or add to the queue. Returns the queue position or None."""
        p = self.player(interaction.guild_id)
        try:
            async with p.lock:
                vc = await self.connect(interaction)
                if p.current and self.is_busy(vc):
                    if len(p.queue) >= self.config.get('max_queue_length'):
                        raise UserError('The queue is full!')
                    p.queue.append(track)
                    self.save_state()
                    return len(p.queue)
                p.text_channel_id = interaction.channel_id
                await self._start(p, track)
                return None
        except BaseException:
            self.discard(track)
            raise

    async def play_stream(self, interaction: discord.Interaction, track: Track):
        """Replace what is playing with a live stream; the queue is kept."""
        if not await self.require_voice(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        p = self.player(interaction.guild_id)
        track.requester_id = interaction.user.id
        try:
            async with p.lock:
                await self.connect(interaction)
                previous = p.current
                p.text_channel_id = interaction.channel_id
                await self._start(p, track)
                self.discard(previous)
            await interaction.delete_original_response()
        except UserError as e:
            await self.reply(interaction, f'❌ {e}')
        except discord.NotFound:
            pass
        except Exception:
            log.exception('Starting the stream failed')
            await self.reply(interaction, '❌ Could not play the stream.')

    async def stop_playback(self, p: GuildPlayer, *, disconnect: bool = False):
        """Stop, clear the queue and clean up files."""
        async with p.lock:
            p.token += 1  # the end signal of the current track no longer counts
            vc = self.voice_client(p.guild_id, self.bot)
            if vc:
                vc.stop()
            tracks = [t for t in [p.current, *p.queue] if t]
            p.current, p.queue, p.loop_mode, p.skip_requested = None, [], LOOP_NONE, False
            if disconnect:
                self._cancel_timers(p)
                p.voice_channel_id = None
                if vc:
                    await vc.disconnect(force=True)
            else:
                self._schedule_idle_leave(p)
            for track in tracks:
                self.discard(track)
            await self._clear_announcement(p)
            self.save_state()

    # --- messages ---------------------------------------------------------------------

    def build_embed(self, p: GuildPlayer):
        track = p.current
        embed = discord.Embed(
            title='🎵 Now playing',
            description=f'**{discord.utils.escape_markdown(track.title)}**',
            color=discord.Color.green())
        requester = f'<@{track.requester_id}>' if track.requester_id else 'Unknown'
        if track.is_stream:
            embed.add_field(name='Type', value='🔄 Endless repeat' if track.repeat else '🔴 Live stream')
        else:
            embed.add_field(name='Duration', value=format_duration(track.duration))
        embed.add_field(name='Requested by', value=requester)
        url, file = resolve_image(track.image)
        embed.set_thumbnail(url=url)
        return embed, file

    async def _announce(self, p: GuildPlayer):
        await self._clear_announcement(p)
        channel = self.bot.get_channel(p.text_channel_id or 0)
        if not channel:
            return
        embed, file = self.build_embed(p)
        extra = {'file': file} if file else {}
        view = MusicControlView(self, p.current.is_stream, p.loop_mode)
        try:
            # A regular channel message: an interaction response cannot be edited after 15 minutes.
            try:
                p.now_message = await channel.send(embed=embed, view=view, **extra)
            except discord.HTTPException as e:
                if e.status != 400 or not embed.thumbnail.url:
                    raise
                log.warning('Discord refused the image %s; showing the message without it', p.current.image)
                p.now_message = await channel.send(embed=embed.set_thumbnail(url=None), view=view)
        except discord.HTTPException as e:
            log.warning('Could not post "Now playing" in channel %s: %s', p.text_channel_id, e)

    async def _clear_announcement(self, p: GuildPlayer):
        message, p.now_message = p.now_message, None
        if message:
            with contextlib.suppress(discord.HTTPException):
                await message.delete()

    async def purge_messages(self, channel_id: Optional[int]):
        """Delete old bot messages, but not the ones that come after this."""
        channel = self.bot.get_channel(channel_id or 0)
        if not channel:
            return
        try:
            async for message in channel.history(limit=200, before=discord.utils.utcnow()):
                if message.author == self.bot.user and not any(
                        p.now_message and p.now_message.id == message.id for p in self.players.values()):
                    with contextlib.suppress(discord.NotFound):
                        await message.delete()
                    await asyncio.sleep(self.config.get('bot_rate_limit_sleep'))
        except discord.HTTPException as e:
            log.info('Cannot clean up messages: %s', e)

    # --- leaving automatically -----------------------------------------------------------

    @staticmethod
    def _cancel_timers(p: GuildPlayer):
        current = asyncio.current_task()
        for name in ('idle_task', 'empty_task'):
            task = getattr(p, name)
            if task and task is not current:
                task.cancel()
            setattr(p, name, None)

    @staticmethod
    def _channel_empty(vc) -> bool:
        return not any(not m.bot for m in vc.channel.members)

    def _schedule_idle_leave(self, p: GuildPlayer):
        if p.idle_task:
            p.idle_task.cancel()
            p.idle_task = None
        if self.config.get('auto_leave_enabled') and self.voice_client(p.guild_id, self.bot):
            p.idle_task = self.spawn(self._leave_later(p, need_idle=True))

    async def _leave_later(self, p: GuildPlayer, need_idle: bool):
        await asyncio.sleep(self.config.get('auto_leave_timeout_seconds'))
        vc = self.voice_client(p.guild_id, self.bot)
        if not vc or not self.config.get('auto_leave_enabled'):
            return
        if need_idle and self.is_busy(vc):
            return
        if self.config.get('auto_leave_only_when_empty') and not self._channel_empty(vc):
            return
        log.info('Automatically left server %s', p.guild_id)
        await self.stop_playback(p, disconnect=True)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if member.id == self.bot.user.id:
            if after.channel:
                self.player(member.guild.id).voice_channel_id = after.channel.id
            elif before.channel:
                self.spawn(self._cleanup_if_kicked(member.guild.id))
            return
        vc = member.guild.voice_client
        if member.bot or not vc or not vc.channel or vc.channel not in (before.channel, after.channel):
            return
        p = self.player(member.guild.id)
        if not self._channel_empty(vc):
            if p.empty_task:
                p.empty_task.cancel()
                p.empty_task = None
            if not self.is_busy(vc) and not p.idle_task:
                self._schedule_idle_leave(p)
        elif not p.empty_task and self.config.get('auto_leave_enabled') and self.config.get('auto_leave_only_when_empty'):
            # "Only when idle" applies here too, unless it is off.
            p.empty_task = self.spawn(self._leave_later(p, need_idle=self.config.get('auto_leave_only_when_idle')))

    async def _cleanup_if_kicked(self, guild_id: int):
        # During a reconnect the bot is gone briefly; only clean up if it stays gone.
        await asyncio.sleep(10)
        vc = self.voice_client(guild_id, self.bot)
        p = self.player(guild_id)
        if (not vc or not vc.is_connected()) and (p.current or p.queue):
            await self.stop_playback(p, disconnect=True)

    # --- actions shared by slash commands and buttons --------------------------------------

    async def do_pause(self, interaction: discord.Interaction):
        vc = interaction.guild.voice_client
        if vc and vc.is_paused():
            await self.reply(interaction, '❌ The music is already paused!')
        elif vc and vc.is_playing():
            vc.pause()
            await self.reply(interaction, '⏸️ Music paused!')
        else:
            await self.reply(interaction, '❌ Nothing is playing right now!')

    async def do_resume(self, interaction: discord.Interaction):
        vc = interaction.guild.voice_client
        if vc and vc.is_paused():
            vc.resume()
            await self.reply(interaction, '▶️ Music resumed!')
        else:
            await self.reply(interaction, '❌ The music is not paused!')

    async def do_skip(self, interaction: discord.Interaction):
        p = self.player(interaction.guild_id)
        vc = interaction.guild.voice_client
        if not p.current or not self.is_busy(vc):
            await self.reply(interaction, '❌ Nothing is playing right now!')
            return
        p.skip_requested = True
        vc.stop()  # triggers _on_track_end, which starts the next track
        await self.reply(interaction, '⏭️ Track skipped!')

    async def do_stop(self, interaction: discord.Interaction):
        p = self.player(interaction.guild_id)
        if not p.current and not p.queue:
            await self.reply(interaction, '❌ Nothing is playing right now!')
            return
        await self.reply(interaction, '⏹️ Music stopped and queue cleared!')
        await self.stop_playback(p)
        await self._purge_after_reply(interaction)

    async def do_leave(self, interaction: discord.Interaction):
        if not interaction.guild.voice_client:
            await self.reply(interaction, '❌ I am not in a voice channel!')
            return
        await self.reply(interaction, '👋 Goodbye! Thanks for listening!')
        await self.stop_playback(self.player(interaction.guild_id), disconnect=True)
        await self._purge_after_reply(interaction)

    async def _purge_after_reply(self, interaction: discord.Interaction):
        async def later():
            await asyncio.sleep(self.config.get('message_delete_seconds') + 1)
            await self.purge_messages(interaction.channel_id)
        self.spawn(later())

    async def do_queue(self, interaction: discord.Interaction):
        p = self.player(interaction.guild_id)
        if not p.current and not p.queue:
            await self.reply(interaction, '📝 The queue is empty!')
            return

        def line(track: Track) -> str:
            requester = f'<@{track.requester_id}>' if track.requester_id else 'Unknown'
            length = 'live' if track.is_stream else format_duration(track.duration)
            return f'**{discord.utils.escape_markdown(track.title[:150])}**\nDuration: {length} | Requested by: {requester}'

        embed = discord.Embed(title='📝 Queue', color=discord.Color.blue())
        if p.current:
            embed.add_field(name='🎵 Now playing', value=line(p.current), inline=False)
        for i, track in enumerate(p.queue[:10], 1):
            embed.add_field(name=f'#{i}', value=line(track), inline=False)
        if len(p.queue) > 10:
            embed.set_footer(text=f'And {len(p.queue) - 10} more')
        elif not p.queue:
            embed.set_footer(text='There are no tracks in the queue')
        await interaction.response.send_message(embed=embed)

    async def set_volume(self, interaction: discord.Interaction, percent: int):
        p = self.player(interaction.guild_id)
        p.volume = max(0, min(100, percent)) / 100
        vc = interaction.guild.voice_client
        if vc and vc.source:
            vc.source.volume = p.volume
        self.save_state()
        await self.reply(interaction, f'🔊 Volume set to {round(p.volume * 100)}%')

    async def do_loop(self, interaction: discord.Interaction):
        p = self.player(interaction.guild_id)
        if not p.current:
            await self.reply(interaction, '❌ Nothing is playing right now!', ephemeral=True)
            return
        await interaction.response.send_message('🔄 Choose a loop mode:', view=LoopModeView(self, p.loop_mode))

    async def set_loop(self, guild_id: int, mode: int):
        p = self.player(guild_id)
        p.loop_mode = mode
        self.save_state()
        if p.now_message and p.current:
            with contextlib.suppress(discord.HTTPException):
                await p.now_message.edit(view=MusicControlView(self, p.current.is_stream, mode))

    # --- slash commands -----------------------------------------------------------------------

    @app_commands.command(name='play', description='Play music from a search term or link (YouTube, Spotify, SoundCloud, direct)')
    @app_commands.describe(query='Search term or link')
    async def play(self, interaction: discord.Interaction, query: str):
        if not await self.require_voice(interaction):
            return
        limit = self.config.get('play_rate_limit_per_second')
        if limit:
            now = time.monotonic()
            self.play_times = {uid: ts for uid, ts in self.play_times.items() if now - ts[-1] <= 1}
            recent = [t for t in self.play_times.get(interaction.user.id, []) if now - t <= 1]
            if len(recent) >= limit:
                await self.reply(interaction, 'You are using /play too quickly. Wait a moment and try again.', ephemeral=True)
                return
            self.play_times[interaction.user.id] = [*recent, now]
        await self.download_and_play(interaction, query)

    async def download_and_play(self, interaction: discord.Interaction, query: str, title: Optional[str] = None):
        await interaction.response.defer()
        progress = Progress(interaction)
        progress.start()
        try:
            if len(self.player(interaction.guild_id).queue) >= self.config.get('max_queue_length'):
                raise UserError('The queue is full!')
            track = await self.downloader.fetch(query, progress)
            track.requester_id = interaction.user.id
            track.title = title or track.title
            position = await self.play_or_queue(interaction, track)
            await progress.stop()
            if position is None:
                await interaction.delete_original_response()
            else:
                name = discord.utils.escape_markdown(track.title)
                await self.reply(interaction, f'🎵 **{name}** was added to the queue at position #{position}', temporary=False)
        except UserError as e:
            await progress.stop()
            await self.reply(interaction, f'❌ {e}', temporary=False)
        except discord.NotFound:
            pass  # someone already deleted the response
        except Exception:
            log.exception('Error in /play')
            await progress.stop()
            await self.reply(interaction, '❌ Something went wrong during playback.', temporary=False)
        finally:
            await progress.stop()

    @app_commands.command(name='skip', description='Skips the current track')
    async def skip(self, interaction: discord.Interaction):
        await self.do_skip(interaction)

    @app_commands.command(name='stop', description='Stops playback and clears the queue')
    async def stop(self, interaction: discord.Interaction):
        await self.do_stop(interaction)

    @app_commands.command(name='queue', description='Shows the current queue')
    async def queue(self, interaction: discord.Interaction):
        await self.do_queue(interaction)

    @app_commands.command(name='leave', description='Leaves the voice channel')
    async def leave(self, interaction: discord.Interaction):
        await self.do_leave(interaction)

    @app_commands.command(name='pause', description='Pauses the current music')
    async def pause(self, interaction: discord.Interaction):
        await self.do_pause(interaction)

    @app_commands.command(name='resume', description='Resumes paused music')
    async def resume(self, interaction: discord.Interaction):
        await self.do_resume(interaction)

    @app_commands.command(name='volume', description='Shows or changes the volume (0-100)')
    @app_commands.describe(value='New volume, empty = show the current volume')
    async def volume(self, interaction: discord.Interaction, value: Optional[app_commands.Range[int, 0, 100]] = None):
        if value is None:
            await self.reply(interaction, f'🔊 Current volume: {round(self.player(interaction.guild_id).volume * 100)}%')
        else:
            await self.set_volume(interaction, value)

    @app_commands.command(name='loop', description='Repeat the current track or the queue')
    async def loop_command(self, interaction: discord.Interaction):
        await self.do_loop(interaction)

    @app_commands.command(name='demo', description='Test the sound quality of VulcanoMusic')
    async def demo(self, interaction: discord.Interaction):
        if await self.require_voice(interaction):
            await self.download_and_play(interaction, DEMO_URL, title='VulcanoMusic Demo')

    async def _configured_stream(self, interaction: discord.Interaction, enabled_key: str, url_key: str, title: str, repeat: bool = False):
        url = self.config.get(url_key)
        if not self.config.get(enabled_key) or not url:
            await self.reply(interaction, 'This command is disabled.', ephemeral=True)
            return
        await self.play_stream(interaction, Track(title=title, url=url, is_stream=True, repeat=repeat))

    @app_commands.command(name='lofi', description='Plays lofi music from an internet radio stream')
    async def lofi(self, interaction: discord.Interaction):
        await self._configured_stream(interaction, 'enable_lofi_command', 'lofi_url', 'Lofi Hip Hop Radio')

    @app_commands.command(name='linganguliguliguliracha', description='Plays linganguliguliguliracha in an endless loop')
    async def linganguliguliguliracha(self, interaction: discord.Interaction):
        await self._configured_stream(interaction, 'enable_ling_command', 'linganguli_url', 'LINGANGULIGULIGULIRACHA', repeat=True)

    @app_commands.command(name='radio', description='Choose a radio station to listen to')
    async def radio(self, interaction: discord.Interaction):
        stations = self.config.get('radio_stations')
        if not self.config.get('enable_radio_commands'):
            await self.reply(interaction, 'This command is disabled.', ephemeral=True)
            return
        if not stations:
            await self.reply(interaction, '📻 No radio stations have been set up yet. Add them in the web panel.', ephemeral=True)
            return
        embed = discord.Embed(
            title='📻 Radio stations', description='Click a button to listen to a radio station:', color=discord.Color.blue())
        if len(stations) > MAX_STATION_BUTTONS:
            embed.set_footer(text=f'Only the first {MAX_STATION_BUTTONS} of {len(stations)} stations are shown.')
        url, file = resolve_image(self.config.get('radio_image'))
        extra = {'file': file} if file else {}
        embed.set_image(url=url)
        try:
            try:
                await interaction.response.send_message(embed=embed, view=RadioStationView(self, stations), **extra)
            except discord.HTTPException as e:
                if e.status != 400 or not url:
                    raise
                log.warning('Discord refused the radio menu image; showing the menu without it')
                await interaction.response.send_message(embed=embed.set_image(url=None), view=RadioStationView(self, stations))
        except discord.HTTPException as e:
            log.error('Radio menu refused by Discord (invalid emoji?): %s', e)
            await self.reply(interaction, '❌ The radio menu could not be shown. Check the emoji of the stations.', ephemeral=True)


def asset_file(name: Optional[str]) -> Optional[discord.File]:
    if not name or name != os.path.basename(name):
        return None
    path = os.path.join(ASSETS_DIR, name)
    if not os.path.isfile(path):
        return None
    # Discord only accepts simple names in attachment://.
    return discord.File(path, filename='image' + os.path.splitext(name)[1].lower())


def resolve_image(image: Optional[str]) -> tuple:
    """Return (address for the embed, file to send along). Both None without a usable image."""
    if is_http_url(image):
        return image, None
    file = asset_file(image)
    return (f'attachment://{file.filename}', file) if file else (None, None)


class AuthorizedView(discord.ui.View):
    """View whose buttons get the same role check as the commands."""

    def __init__(self, cog: MusicBot, timeout: Optional[float] = None):
        super().__init__(timeout=timeout)
        self.cog = cog

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await check_interaction(self.cog.config, interaction)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        log.error('Error in button', exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await self.cog.reply(interaction, '❌ Something went wrong.')

    def add_button(self, callback, **kwargs):
        button = discord.ui.Button(**kwargs)
        button.callback = callback
        self.add_item(button)


class MusicControlView(AuthorizedView):
    def __init__(self, cog: MusicBot, is_stream: bool = False, loop_mode: int = LOOP_NONE):
        super().__init__(cog)
        self.add_button(cog.do_pause, emoji='⏸️', custom_id='pause', style=ButtonStyle.secondary)
        self.add_button(cog.do_resume, emoji='▶️', custom_id='resume', style=ButtonStyle.primary)
        self.add_button(cog.do_stop, emoji='⏹️', custom_id='stop', style=ButtonStyle.danger)
        if not is_stream:
            self.add_button(cog.do_skip, emoji='⏭️', custom_id='skip', style=ButtonStyle.secondary)
            self.add_button(cog.do_queue, emoji='📝', custom_id='queue', style=ButtonStyle.success)
            self.add_button(cog.do_loop, emoji='🔄', custom_id='loop', style=ButtonStyle.danger if loop_mode == LOOP_NONE else ButtonStyle.success)
        self.add_button(cog.do_leave, emoji='👋', custom_id='leave', style=ButtonStyle.danger)
        self.add_button(self.ask_volume, emoji='🔊', custom_id='volume', style=ButtonStyle.secondary)

    async def ask_volume(self, interaction: discord.Interaction):
        await interaction.response.send_modal(VolumeModal(self.cog, round(self.cog.player(interaction.guild_id).volume * 100)))


class LoopModeView(AuthorizedView):
    MODES = (
        (LOOP_NONE, 'No loop', '❌', '🔄 Loop mode: **Off**'),
        (LOOP_SONG, 'Repeat current track', '🔂', '🔂 Loop mode: **Current track**'),
        (LOOP_QUEUE, 'Repeat queue', '🔁', '🔁 Loop mode: **Entire queue**'),
    )

    def __init__(self, cog: MusicBot, current: int):
        super().__init__(cog, timeout=60)
        for mode, label, emoji, message in self.MODES:
            style = ButtonStyle.success if mode == current else ButtonStyle.secondary
            self.add_button(self._callback(mode, message), label=label, emoji=emoji, style=style)

    def _callback(self, mode: int, message: str):
        async def callback(interaction: discord.Interaction):
            await interaction.response.edit_message(content=message, view=None, delete_after=self.cog.config.get('message_delete_seconds') or None)
            await self.cog.set_loop(interaction.guild_id, mode)
        return callback


class VolumeModal(discord.ui.Modal):
    def __init__(self, cog: MusicBot, current: int):
        super().__init__(title=f'Change volume (current: {current}%)')
        self.cog = cog
        self.value = discord.ui.TextInput(label='New volume (0-100)', default=str(current), min_length=1, max_length=3)
        self.add_item(self.value)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            percent = int(self.value.value)
        except ValueError:
            await self.cog.reply(interaction, '❌ Invalid value. Enter a number between 0 and 100.', ephemeral=True)
            return
        await self.cog.set_volume(interaction, percent)


MAX_STATION_BUTTONS = 25  # Discord's limit


class RadioStationView(AuthorizedView):
    def __init__(self, cog: MusicBot, stations: dict):
        super().__init__(cog)
        for station_id, station in list(stations.items())[:MAX_STATION_BUTTONS]:
            self.add_button(
                self._callback(station_id), label=station['name'], emoji=station['emoji'],
                custom_id=f'radio_{station_id}', style=ButtonStyle.primary)

    def _callback(self, station_id: str):
        async def callback(interaction: discord.Interaction):
            station = self.cog.config.get('radio_stations').get(station_id)
            if not station or not self.cog.config.get('enable_radio_commands'):
                await self.cog.reply(interaction, '❌ This station no longer exists.', ephemeral=True)
                return
            await self.cog.play_stream(interaction, Track(
                title=f"📻 {station['name']}", url=station['url'], is_stream=True, image=station['image']))
        return callback


class MusicCommandTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await check_interaction(self.client.config, interaction)


class VulcanoBot(commands.Bot):
    def __init__(self, config: ConfigManager, api_keys: Optional[ApiKeys] = None):
        super().__init__(
            # Mentioning the bot is the only prefix that works without the privileged
            # message content intent, so a bot token really is all that is needed.
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.default(),
            tree_cls=MusicCommandTree,
            # Track titles are outside input: they must never ping @everyone.
            allowed_mentions=discord.AllowedMentions.none(),
            activity=build_activity(config))
        self.config = config
        self.api_keys = api_keys or ApiKeys()
        self.shutting_down = False
        self.restart_requested = False
        self._background: list = []

    async def setup_hook(self):
        self.add_command(fix_commands)
        cog = MusicBot(self)
        await self.add_cog(cog)
        # This keeps buttons on messages from before a restart working.
        self.add_view(MusicControlView(cog))
        if self.config.get('radio_stations'):
            self.add_view(RadioStationView(cog, self.config.get('radio_stations')))
        try:
            synced = await self.tree.sync()
            log.info('%d slash commands synced', len(synced))
        except discord.HTTPException as e:
            log.error('Syncing slash commands failed: %s', e)
        if env_flag('VULCANOMUSIC_AUTO_UPDATE', True):
            self._background.append(asyncio.create_task(update_ytdlp()))
        if env_flag('VULCANOMUSIC_AUTO_RESTART', True):
            self._background.append(asyncio.create_task(weekly_restart_loop(self)))

    async def on_ready(self):
        log.info('Logged in as %s in %d server(s)', self.user, len(self.guilds))

    async def on_command_error(self, ctx, error):
        if not isinstance(error, (commands.CommandNotFound, commands.CheckFailure)):
            log.error('Error in text command', exc_info=error)


def build_activity(config: ConfigManager) -> discord.BaseActivity:
    name, kind = config.get('presence_name'), config.get('presence_type')
    if kind == 'streaming':
        return discord.Streaming(name=name, url=config.get('presence_stream_url') or 'https://twitch.tv/')
    return discord.Activity(type=getattr(discord.ActivityType, kind), name=name)


@commands.command(name='fix_commands', help='Register all slash commands again')
@commands.guild_only()
async def fix_commands(ctx: commands.Context):
    """Admin role only: removes duplicate server commands and syncs again."""
    admin_role = int(ctx.bot.config.get('admin_role_id'))
    if not admin_role or not any(role.id == admin_role for role in ctx.author.roles):
        await ctx.send('You do not have permission to use this command.')
        return
    try:
        ctx.bot.tree.clear_commands(guild=ctx.guild)
        await ctx.bot.tree.sync(guild=ctx.guild)
        synced = await ctx.bot.tree.sync()
        await ctx.send(f'✅ {len(synced)} slash commands registered again.')
    except discord.HTTPException as e:
        log.error('fix_commands failed: %s', e)
        await ctx.send('❌ Registering failed, see the logs.')


# ============================================================================
# 5. Maintenance
# ============================================================================
# Can be turned off with environment variables:
#   VULCANOMUSIC_AUTO_UPDATE=0      do not update yt-dlp at startup
#   VULCANOMUSIC_AUTO_RESTART=0     no weekly restart
#   VULCANOMUSIC_RESTART_WEEKDAY=6  0 = Monday .. 6 = Sunday

RESTART_MAX_DEFER_SECONDS = 3600


def env_flag(name: str, default: bool) -> bool:
    value = os.environ.get(name, '').strip().lower()
    return default if not value else value in ('1', 'true', 'yes', 'on')


async def update_ytdlp():
    """Only update yt-dlp: YouTube changes too often to wait for a new image."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--quiet', '--upgrade', 'yt-dlp[default]',
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), 180)
        if process.returncode == 0:
            log.info('yt-dlp is up to date')
        else:
            log.warning('Updating yt-dlp failed: %s', stderr.decode('utf-8', 'replace').strip()[-300:])
    except asyncio.TimeoutError:
        process.kill()
        log.warning('Updating yt-dlp took too long')


def next_restart(now: datetime.datetime, weekday: int, hour: int) -> datetime.datetime:
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0) + datetime.timedelta(days=(weekday - now.weekday()) % 7)
    return target if target > now else target + datetime.timedelta(days=7)


async def weekly_restart_loop(bot: VulcanoBot):
    """Restart weekly, but never while someone is listening."""
    try:
        weekday = int(os.environ.get('VULCANOMUSIC_RESTART_WEEKDAY') or 6) % 7
        hour = int(os.environ.get('VULCANOMUSIC_RESTART_HOUR') or bot.config.get('restart_hour')) % 24
    except ValueError:
        log.error('Invalid restart setting; the weekly restart is off')
        return
    while True:
        now = datetime.datetime.now()
        target = next_restart(now, weekday, hour)
        log.info('Next weekly restart: %s', target.isoformat(timespec='minutes'))
        await asyncio.sleep((target - now).total_seconds())
        waited = 0
        while any(vc.is_playing() for vc in bot.voice_clients) and waited < RESTART_MAX_DEFER_SECONDS:
            await asyncio.sleep(120)
            waited += 120
        if waited < RESTART_MAX_DEFER_SECONDS:
            log.info('Weekly restart')
            bot.shutting_down = bot.restart_requested = True
            await bot.close()
            return
        log.info('Someone is still listening; restart skipped until next week')


# ============================================================================
# 6. Web panel
# ============================================================================

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
SESSION_SECONDS = 24 * 3600
LOGIN_ATTEMPTS_PER_MINUTE = 5
IMAGE_FORMATS = {'PNG': '.png', 'JPEG': '.jpg', 'GIF': '.gif', 'WEBP': '.webp'}
SECURITY_HEADERS = {
    'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: http:; "
                               "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'no-referrer',
}


class PanelAuth:
    """Password, sessions and a brake on password guessing."""

    def __init__(self, config: ConfigManager):
        self.config = config
        self.env_password = os.environ.pop('WEBPANEL_PASSWORD', '') or ''
        self.open_access = env_flag('WEBPANEL_ALLOW_NO_PASSWORD', False)
        self.generated = secrets.token_urlsafe(12)
        self._sessions: dict = {}  # {token: (expiry, stored password)}
        self._failures: dict = {}  # {ip: [timestamps]}

    @property
    def password(self) -> str:
        configured = self.env_password or self.config.get('webpanel_password')
        if configured:
            return configured
        return '' if self.open_access else self.generated

    @property
    def uses_generated(self) -> bool:
        return self.password == self.generated

    def login(self, client: str, password) -> str:
        now = time.monotonic()
        self._failures = {ip: ts for ip, ts in self._failures.items() if now - ts[-1] < 60}
        recent = [t for t in self._failures.get(client, []) if now - t < 60]
        if len(recent) >= LOGIN_ATTEMPTS_PER_MINUTE:
            raise HTTPException(429, 'Too many attempts. Wait a minute.')
        current = self.password
        if current and not password_matches(password, current):
            self._failures[client] = [*recent, now]
            raise HTTPException(403, 'Wrong password')
        self._failures.pop(client, None)
        self._sessions = {t: s for t, s in self._sessions.items() if s[0] > now}
        token = secrets.token_urlsafe(32)
        self._sessions[token] = (now + SESSION_SECONDS, current)
        return token

    def verify(self, header: Optional[str]):
        if not self.password:
            return
        scheme, _, token = (header or '').partition(' ')
        expires, password = self._sessions.get(token.strip(), (0, None))
        # A session also ends as soon as the password changes.
        if scheme.lower() != 'bearer' or time.monotonic() > expires or password != self.password:
            raise HTTPException(401, 'Please log in again')


def list_images() -> list:
    images = []
    if not os.path.isdir(ASSETS_DIR):
        return images
    for name in sorted(os.listdir(ASSETS_DIR)):
        path = os.path.join(ASSETS_DIR, name)
        if name.startswith('.') or not name.lower().endswith(IMAGE_EXTENSIONS) or not os.path.isfile(path):
            continue
        width = height = 0
        with contextlib.suppress(Exception), Image.open(path) as image:
            width, height = image.size
        images.append({'filename': name, 'size': os.path.getsize(path), 'width': width, 'height': height})
    return images


def store_image(filename: str, content: bytes) -> dict:
    """Check the content (not the extension) and store it under a safe name.

    Returns the result for the web panel, with fixed error texts only.
    """
    import io

    def refused(error: str) -> dict:
        return {'filename': filename, 'success': False, 'error': error}

    if len(content) > MAX_UPLOAD_BYTES:
        return refused('File is too large (max. 20 MB)')
    try:
        with Image.open(io.BytesIO(content), formats=list(IMAGE_FORMATS)) as image:
            extension = IMAGE_FORMATS[image.format]
            if max(image.size) > 8192:
                return refused('Image is too large (max. 8192 pixels)')
            image.verify()
    except Exception:
        return refused('Not a valid PNG, JPG, GIF or WEBP')
    stem = re.sub(r'[^A-Za-z0-9_-]+', '_', os.path.splitext(os.path.basename(filename))[0]).strip('_')[:80] or 'image'
    try:
        os.makedirs(ASSETS_DIR, exist_ok=True)
        counter = 0
        while True:
            name = f'{stem}_{counter}{extension}' if counter else f'{stem}{extension}'
            try:
                with open(os.path.join(ASSETS_DIR, name), 'xb') as f:
                    f.write(content)
                return {'filename': name, 'success': True}
            except FileExistsError:
                counter += 1
    except OSError as e:
        log.error('Saving the image failed: %s', e)
        return refused('Saving failed')


def remove_image(filename: str) -> bool:
    """Delete an image. The path comes from the folder listing, never from the request."""
    if not filename.lower().endswith(IMAGE_EXTENSIONS) or not os.path.isdir(ASSETS_DIR):
        return False
    with os.scandir(ASSETS_DIR) as entries:
        path = next((entry.path for entry in entries if entry.name == filename and entry.is_file()), None)
    if path is None:
        return False
    os.remove(path)
    return True


def create_webapp(config: ConfigManager, bot: Optional[VulcanoBot], auth: PanelAuth):
    app = FastAPI(title='VulcanoMusic Web Panel', docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware('http')
    async def protect(request: Request, call_next):
        response = None
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            limit = MAX_UPLOAD_BYTES * 5 if request.url.path == '/api/images/upload' else MAX_JSON_BYTES
            length = request.headers.get('content-length', '')
            if request.headers.get('sec-fetch-site') in ('cross-site', 'same-site'):
                response = JSONResponse({'detail': 'Request from another site refused'}, 403)
            elif 'transfer-encoding' in request.headers or (length and not length.isdigit()):
                response = JSONResponse({'detail': 'Content-Length required'}, 411)
            elif length and int(length) > limit:
                response = JSONResponse({'detail': 'Request is too large'}, 413)
            elif request.url.path != '/api/auth':
                # Check here already, so a visitor who is not logged in cannot upload anything.
                try:
                    auth.verify(request.headers.get('authorization'))
                except HTTPException as e:
                    response = JSONResponse({'detail': e.detail}, e.status_code)
        if response is None:
            response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    def verify(request: Request):
        auth.verify(request.headers.get('authorization'))

    async def read_json(request: Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, 'Invalid JSON') from None
        if not isinstance(data, dict):
            raise HTTPException(400, 'Invalid JSON')
        return data

    def music() -> Optional[MusicBot]:
        return bot.get_cog('MusicBot') if bot else None

    async def on_bot_loop(coro_factory):
        """The bot runs in another thread; only change its state in its own loop."""
        if not music() or not bot.is_ready():
            raise HTTPException(503, 'The bot is not available')
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro_factory(music()), bot.loop))

    # --- panel files ---

    static_files = {'/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'), '/script.js': ('script.js', 'text/javascript')}
    for route, (filename, media_type) in static_files.items():
        def serve(filename=filename, media_type=media_type):
            return lambda: FileResponse(os.path.join(WEBPANEL_DIR, filename), media_type=media_type, headers={'Cache-Control': 'no-cache'})
        app.get(route)(serve())
    if os.path.isdir(ASSETS_DIR):
        app.mount('/assets', StaticFiles(directory=ASSETS_DIR), name='assets')

    # --- API ---

    @app.get('/api/health')
    async def health():
        online = bool(bot and bot.is_ready())
        return {'status': 'ok' if online else 'degraded', 'bot_online': online}

    @app.post('/api/auth')
    async def login(request: Request):
        data = await read_json(request)
        return {'token': auth.login(request.client.host if request.client else '?', data.get('password'))}

    @app.get('/api/config')
    async def get_config(request: Request):
        verify(request)
        data = config.snapshot()
        data['webpanel_password'] = ''  # the password never leaves the server
        data['_schema'] = CONFIG_SCHEMA
        return data

    def apply(updates: dict):
        errors = config.update(updates)
        if errors:
            raise HTTPException(400, '; '.join(errors))

    @app.put('/api/config')
    async def put_config(request: Request):
        verify(request)
        updates = (await read_json(request)).get('config')
        if not isinstance(updates, dict) or not updates:
            raise HTTPException(400, 'No configuration received')
        apply(updates)
        return {'status': 'ok'}

    @app.post('/api/config/reload')
    async def reload_config(request: Request):
        verify(request)
        try:
            return {'status': 'ok', 'changed': config.reload()}
        except ConfigError as e:
            log.error('%s', e)
            raise HTTPException(400, 'config.yml is invalid; the current settings stay active') from None

    @app.post('/api/parse-yaml')
    async def parse_yaml(request: Request):
        verify(request)
        try:
            parsed = yaml.safe_load(str((await read_json(request)).get('yaml', '')))
            json.dumps(parsed)
        except (yaml.YAMLError, ValueError, TypeError, RecursionError) as e:
            mark = getattr(e, 'problem_mark', None)
            raise HTTPException(400, f'Invalid YAML on line {mark.line + 1}' if mark else 'Invalid YAML') from None
        if not isinstance(parsed, dict):
            raise HTTPException(400, 'The text contains no settings')
        return parsed

    @app.put('/api/radio-stations')
    async def put_stations(request: Request):
        verify(request)
        stations = (await read_json(request)).get('stations')
        if not isinstance(stations, dict):
            raise HTTPException(400, 'Stations are missing')
        apply({'radio_stations': stations})
        return {'status': 'ok'}

    @app.get('/api/status')
    async def status(request: Request):
        verify(request)
        result = {'bot_online': False, 'guilds': 0, 'active_tracks': [], 'queues': {}}
        if not music() or not bot.is_ready():
            return result

        async def collect(cog: MusicBot):
            def user_name(user_id):
                user = bot.get_user(user_id) if user_id else None
                return user.display_name if user else None

            result.update(bot_online=True, guilds=len(bot.guilds))
            for gid, p in cog.players.items():
                guild = bot.get_guild(gid)
                if not guild:
                    continue
                # IDs as text: JavaScript rounds numbers this large.
                base = {'guild_id': str(gid), 'guild_name': guild.name}
                if p.current:
                    vc = guild.voice_client
                    result['active_tracks'].append({
                        **base, 'title': p.current.title, 'is_livestream': p.current.is_stream, 'duration': p.current.duration,
                        'requester_name': user_name(p.current.requester_id), 'is_playing': bool(vc and vc.is_playing())})
                if p.queue:
                    result['queues'][str(gid)] = {**base, 'total': len(p.queue), 'items': [
                        {'title': t.title, 'duration': t.duration, 'requester_name': user_name(t.requester_id)} for t in p.queue[:20]]}
            return result
        return await on_bot_loop(collect)

    @app.get('/api/guild-roles')
    async def guild_roles(request: Request):
        verify(request)
        roles = []
        for guild in list(bot.guilds) if bot else []:
            for role in guild.roles:
                if not role.is_default():
                    roles.append({'id': str(role.id), 'name': role.name, 'guild_id': str(guild.id), 'guild_name': guild.name,
                                  'color': role.color.value or None})
        roles.sort(key=lambda r: (r['guild_name'].lower(), r['name'].lower()))
        return {'roles': roles}

    async def remove_from_queue(guild_id: str, index: Optional[int]):
        async def remove(cog: MusicBot):
            p = cog.players.get(int(guild_id)) if guild_id.isascii() and guild_id.isdigit() else None
            if not p or not p.queue or index is not None and not 0 <= index < len(p.queue):
                raise HTTPException(404, 'Not found in the queue')
            async with p.lock:
                removed = p.queue[:] if index is None else p.queue[index:index + 1]
                p.queue = [] if index is None else p.queue[:index] + p.queue[index + 1:]
                for track in removed:
                    cog.discard(track)
                cog.save_state()
            return removed
        return await on_bot_loop(remove)

    @app.delete('/api/queue/{guild_id}')
    async def clear_queue(guild_id: str, request: Request):
        verify(request)
        return {'cleared': len(await remove_from_queue(guild_id, None))}

    @app.delete('/api/queue/{guild_id}/{index}')
    async def delete_queue_item(guild_id: str, index: int, request: Request):
        verify(request)
        removed = await remove_from_queue(guild_id, index)
        return {'removed': removed[0].title if removed else ''}

    @app.get('/api/images')
    async def get_images(request: Request):
        verify(request)
        return {'images': await asyncio.to_thread(list_images)}

    @app.post('/api/images/upload')
    async def upload_images(request: Request):
        verify(request)
        results = []
        async with request.form(max_files=20, max_fields=20) as form:
            for upload in form.getlist('files'):
                if not getattr(upload, 'filename', None):
                    continue
                content = await upload.read(MAX_UPLOAD_BYTES + 1)
                results.append(await asyncio.to_thread(store_image, upload.filename, content))
        return {'files': results}

    @app.delete('/api/images/{filename}')
    async def delete_image(filename: str, request: Request):
        verify(request)
        try:
            if not await asyncio.to_thread(remove_image, filename):
                raise HTTPException(404, 'Image not found')
        except OSError as e:
            log.error('Deleting the image failed: %s', e)
            raise HTTPException(500, 'Deleting failed') from None
        return {'status': 'ok'}

    return app


def start_webpanel(config: ConfigManager, bot: VulcanoBot):
    if not config.get('webpanel_enabled'):
        log.info('Web panel is off')
        return
    if not FASTAPI_AVAILABLE:
        log.warning('Web panel not available: install requirements.txt')
        return
    auth = PanelAuth(config)
    port = config.get('webpanel_port')
    host = os.environ.get('WEBPANEL_HOST') or '127.0.0.1'
    if auth.uses_generated:
        log.warning('No web panel password set. Temporary password until the next restart: %s', auth.generated)
    elif not auth.password:
        log.warning('Web panel is OPEN without a password (WEBPANEL_ALLOW_NO_PASSWORD)')
    server = uvicorn.Server(uvicorn.Config(create_webapp(config, bot, auth), host=host, port=port, log_level='warning', server_header=False))
    threading.Thread(target=server.run, daemon=True, name='webpanel').start()
    log.info('Web panel started on http://%s:%d', host, port)


# ============================================================================
# 7. Entry point
# ============================================================================

def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)-7s %(name)s: %(message)s')
    with contextlib.suppress(OSError), open(os.path.join(PROJECT_DIR, 'VERSION'), encoding='utf-8') as f:
        log.info('VulcanoMusic %s', f.read().strip())
    # Take secrets out of the environment, so ffmpeg, yt-dlp and pip do not inherit them.
    original_env = dict(os.environ)
    token = os.environ.pop('DISCORD_TOKEN', '').strip()
    if not token:
        sys.exit('DISCORD_TOKEN is EMPTY. Put DISCORD_TOKEN=... in .env and start again.')
    for tool in ('ffmpeg', 'ffprobe'):
        if not shutil.which(tool):
            sys.exit(f'{tool} is not installed (e.g. sudo apt install ffmpeg).')
    try:
        config = ConfigManager()
    except ConfigError as e:
        sys.exit(str(e))

    bot = VulcanoBot(config, ApiKeys.from_env())
    start_webpanel(config, bot)
    try:
        bot.run(token, log_handler=None)
    except discord.LoginFailure:
        sys.exit('Discord refused the token. Check DISCORD_TOKEN in .env.')
    if bot.restart_requested:
        os.execve(sys.executable, [sys.executable, *sys.argv], original_env)


if __name__ == '__main__':
    main()
