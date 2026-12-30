"""Tests without a Discord connection: python -m pytest

Uses the real ffmpeg and yt-dlp against a local web server.
"""
import asyncio
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main as vm  # noqa: E402

ROLE = 1393992381174517952


# --- helpers ---------------------------------------------------------------------

@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(vm, 'STATE_FILE', str(tmp_path / 'data' / 'state.json'))
    monkeypatch.setattr(vm, 'CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setattr(vm, 'ASSETS_DIR', str(tmp_path / 'assets'))
    (tmp_path / 'assets').mkdir()
    path = tmp_path / 'config.yml'
    path.write_text('message_delete_seconds: 0\nbot_rate_limit_sleep: 0\n')
    return vm.ConfigManager(str(path))


class FakeVoice:
    def __init__(self, channel):
        self.channel, self.source, self.after, self.paused, self.connected = channel, None, None, False, True

    def is_connected(self):
        return self.connected

    def is_playing(self):
        return self.source is not None and not self.paused

    def is_paused(self):
        return self.source is not None and self.paused

    def play(self, source, after):
        assert self.source is None, 'something was still playing'
        self.source, self.after, self.paused = source, after, False

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def stop(self):
        self.finish()

    def finish(self, error=None):
        if self.source:
            self.source.cleanup()
            self.source, after = None, self.after
            threading.Thread(target=after, args=(error,)).start()

    async def disconnect(self, force=False):
        self.connected = False
        self.stop()
        self.channel.guild.voice_client = None


async def _no_history(**_):
    return
    yield


def make_guild(gid):
    guild = SimpleNamespace(id=gid, name=f'guild{gid}', voice_client=None)
    channel = SimpleNamespace(id=gid + 1, guild=guild, members=[SimpleNamespace(bot=False)])

    async def connect(**_):
        guild.voice_client = FakeVoice(channel)
        return guild.voice_client
    channel.connect = connect
    guild.voice_channel = channel
    guild.get_channel = lambda cid: channel if cid == channel.id else None
    return guild


@pytest.fixture
def bot(config):
    guilds = {1: make_guild(1), 1000: make_guild(1000)}
    text = MagicMock(send=AsyncMock(side_effect=lambda **_: MagicMock(delete=AsyncMock(), edit=AsyncMock())))
    text.history = _no_history
    return SimpleNamespace(
        config=config, api_keys=vm.ApiKeys(), shutting_down=False, is_closed=lambda: False, is_ready=lambda: True, guilds=list(guilds.values()),
        get_guild=guilds.get, get_channel=lambda cid: text if cid else None, get_user=lambda uid: None,
        user=SimpleNamespace(id=99), text=text, loop=None)


def make_interaction(guild, roles=()):
    done = []
    response = SimpleNamespace(
        is_done=lambda: bool(done), defer=AsyncMock(side_effect=lambda **_: done.append(1)),
        send_message=AsyncMock(side_effect=lambda *a, **k: done.append(1)), send_modal=AsyncMock(), edit_message=AsyncMock())
    user = SimpleNamespace(id=7, roles=[SimpleNamespace(id=r) for r in roles], voice=SimpleNamespace(channel=guild.voice_channel) if guild else None)
    return SimpleNamespace(
        guild=guild, guild_id=guild and guild.id, channel_id=5, user=user, response=response,
        edit_original_response=AsyncMock(), delete_original_response=AsyncMock())


def tone(path, seconds=3):
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', f'sine=duration={seconds}',
                    '-metadata', 'title=Tone', '-metadata', 'artist=Test', str(path)], check=True)
    return str(path)


async def settle(check, timeout=5):
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, 'state not reached'
        await asyncio.sleep(0.01)


def run_cog(bot, scenario):
    async def go():
        bot.loop = asyncio.get_running_loop()
        await scenario(vm.MusicBot(bot))
        for task in asyncio.all_tasks() - {asyncio.current_task()}:
            task.cancel()
    asyncio.run(go())


# --- configuration -------------------------------------------------------------------

def test_shipped_config_is_valid_and_saves(tmp_path):
    """The old version saved nothing because of the unknown key 'silent'."""
    path = tmp_path / 'config.yml'
    path.write_text(open(os.path.join(vm.PROJECT_DIR, 'config.yml'), encoding='utf-8').read(), encoding='utf-8')
    config = vm.ConfigManager(str(path))
    assert len(config.get('radio_stations')) == 3
    assert config.update({**config.snapshot(), 'default_volume_percent': 0, 'unknown': 1}) == []
    assert vm.ConfigManager(str(path)).get('default_volume_percent') == 0


def test_update_is_all_or_nothing(config):
    errors = config.update({'max_queue_length': 10, 'default_volume_percent': 900})
    assert len(errors) == 1
    assert config.get('max_queue_length') == 50


@pytest.mark.parametrize('key, value', [
    ('cookiefile_path', '/etc/passwd'), ('cookiefile_path', '../x.txt'), ('lofi_url', 'file:///etc/passwd'),
    ('control_role_id', 'abc'), ('auto_leave_enabled', 'yes'), ('presence_type', 'x'), ('webpanel_password', 'short'),
    ('radio_stations', {'x': {'url': 'concat:/etc/passwd'}}), ('radio_stations', {"a'b": {'url': 'http://x.example'}}),
    ('radio_stations', {'x': {'url': 'http://x.example', 'image': '../../.env'}}), ('default_volume_percent', None),
    ('bot_rate_limit_sleep', float('nan')), ('max_queue_length', float('inf')),
])
def test_invalid_settings_rejected(config, key, value):
    assert config.update({key: value})


def test_broken_config_fails_closed(tmp_path):
    path = tmp_path / 'config.yml'
    path.write_text('control_role_id: broken\n')
    member = SimpleNamespace(roles=[SimpleNamespace(id=5)])
    assert not vm.is_authorized(vm.ConfigManager(str(path)), member)
    path.write_text('a: [')
    with pytest.raises(vm.ConfigError):
        vm.ConfigManager(str(path))


# --- network and links ------------------------------------------------------------------

@pytest.mark.parametrize('host, blocked', [
    ('127.0.0.1', True), ('10.0.0.1', True), ('169.254.169.254', True), ('2130706433', True), ('0x7f.1', True), ('0', True),
    ('::1', True), ('::ffff:127.0.0.1', True), ('64:ff9b::7f00:1', True), ('100.64.0.1', True), ('224.0.0.1', True),
    ('8.8.8.8', False), ('2001:4860:4860::8888', False), ('example.com', False),
])
def test_blocked_literals(host, blocked):
    assert vm.host_is_blocked_literal(host) is blocked


def test_resolver_refuses_internal_dns():
    async def go():
        with pytest.raises(OSError):
            await vm.PublicResolver().resolve('localhost', 80, socket.AF_INET)
    asyncio.run(go())


def test_link_recognition():
    want = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
    for url in ('https://youtu.be/dQw4w9WgXcQ?si=x', 'https://www.youtube.com/shorts/dQw4w9WgXcQ', want + '&list=PL1&index=2',
                'https://music.youtube.com/watch?v=dQw4w9WgXcQ', 'https://www.youtube.com/embed/dQw4w9WgXcQ'):
        assert vm.normalize_youtube_url(url) == want
    # Hosts that only resemble a known service do not go to yt-dlp.
    for url in ('http://127.0.0.1/youtube.com/watch?v=dQw4w9WgXcQ', 'http://evil.example/?u=https://open.spotify.com/track/' + 'a' * 22,
                'http://youtube.com.evil.example/watch?v=dQw4w9WgXcQ', 'http://youtube.com@127.0.0.1/watch?v=dQw4w9WgXcQ'):
        assert vm.normalize_youtube_url(url) is None
        assert vm.normalize_soundcloud_url(url) is None
        assert vm.spotify_track_id(url) is None
    assert vm.spotify_track_id('https://open.spotify.com/intl-nl/track/' + 'a' * 22 + '?si=1') == 'a' * 22
    with pytest.raises(vm.UserError):
        vm.spotify_track_id('https://open.spotify.com/playlist/' + 'a' * 22)


def test_spotify_page():
    page = '<meta property="og:title" content="Don&#x27;t Stop"/><meta property="og:description" content="Queen · Jazz · Song · 1978"/>'
    assert vm.parse_spotify_page(page) == "Queen - Don't Stop"
    assert vm.parse_spotify_page('<html></html>') is None


@pytest.mark.parametrize('page, link', [
    ('<META HTTP-EQUIV="Refresh" CONTENT="0; URL=/a.mp3?x=1&amp;y=2">', 'http://x.example/a.mp3?x=1&y=2'),
    ('<video></video><audio><source src="b.ogg"></audio>', 'http://x.example/b.ogg'),
    ('<script>window.location.href = "https://y.example/c"</script>', 'https://y.example/c'),
    ('<a href="/page">x</a><a class=k href="d.MP3?dl=1">y</a>', 'http://x.example/d.MP3?dl=1'),
    ('<iframe src="//www.youtube.com/embed/dQw4w9WgXcQ"></iframe>', 'http://www.youtube.com/embed/dQw4w9WgXcQ'),
    ('<meta http-equiv="refresh" content="30"><a href="/page">x</a>', None),
])
def test_link_in_page(page, link):
    assert vm.find_link_in_html(page, 'http://x.example/') == link


@pytest.mark.parametrize('part', ['<a ', '<a href="', '<meta http-equiv=refresh ', '<meta content="', '<script>window.location', '<!--', '<', '</a', '&'])
def test_hostile_page_cannot_freeze_the_bot(part):
    page = (part * vm.MAX_HTML_BYTES)[:vm.MAX_HTML_BYTES]
    for text in (page, '<a href="' + '.mp3?' * (vm.MAX_HTML_BYTES // 5)):
        started = time.monotonic()
        vm.find_link_in_html(text, 'http://x.example/')
        vm.parse_spotify_page(text)
        assert time.monotonic() - started < 10


# --- downloading --------------------------------------------------------------------------

@pytest.fixture
def server(tmp_path):
    files = {'/tone.mp3': ('audio/mpeg', open(tone(tmp_path / 'tone.mp3'), 'rb').read()),
             '/page': ('text/html', b'<audio controls src="tone.mp3"></audio>'),
             '/feed': ('application/rss+xml', b'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>' + b''.join(
                 b'<item><title>' + name + b'</title><link>http://%s/' + name + b'</link></item>' for name in (b'gone.mp3', b'tone.mp3', b'tone.mp3?2')) + b'</channel></rss>'),
             '/list.m3u8': ('audio/mpeg', b'#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n'),
             '/broken.mp3': ('audio/mpeg', b'\x01' * 5000)}

    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if self.path == '/redirect':
                self.send_response(302)
                self.send_header('Location', '/tone.mp3')
                self.end_headers()
                return
            kind, body = files.get(self.path, ('text/plain', None))
            if self.path == '/feed':
                body = body.replace(b'%s', self.headers['Host'].encode())
            self.send_response(200 if body else 404)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body or b'')))
            self.end_headers()
            if self.command == 'GET':
                self.wfile.write(body or b'')

        def log_message(self, *_):
            pass

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{httpd.server_port}'
    httpd.shutdown()


def fetch(config, url):
    async def go():
        return await vm.Downloader(config, vm.CACHE_DIR).fetch(url, vm.Progress(None))
    return asyncio.run(go())


def test_direct_download(config, server):
    with pytest.raises(vm.UserError, match='local addresses'):
        fetch(config, server + '/tone.mp3')
    config.update({'block_local_ips': False})
    for path in ('/tone.mp3', '/redirect', '/page'):
        track = fetch(config, server + path)
        assert (track.title, track.duration) == ('Test - Tone', 3)
        os.remove(track.file_path)
    for path in ('/list.m3u8', '/broken.mp3', '/gone.mp3'):
        with pytest.raises(vm.UserError):
            fetch(config, server + path)
    assert os.listdir(vm.CACHE_DIR) == []


def test_ytdlp_pipeline(config, server, monkeypatch):
    """Real yt-dlp call: title, progress, file and cleanup after an error."""
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    monkeypatch.setenv('no_proxy', '127.0.0.1')
    refused, _ = asyncio.run(vm.Downloader(config, vm.CACHE_DIR)._run_ytdlp(server + '/tone.mp3', vm.Progress(None), 'none'))
    assert refused is None  # yt-dlp does not open arbitrary addresses
    monkeypatch.setattr(vm, 'YTDLP_EXTRACTORS', 'default')

    async def go():
        downloader, progress = vm.Downloader(config, vm.CACHE_DIR), vm.Progress(None)
        track, error = await downloader._run_ytdlp(server + '/tone.mp3', progress, 'none')
        assert track, error
        assert (track.title, track.duration) == ('tone', 3)
        assert '100%' in progress.text
        os.remove(track.file_path)
        track, error = await downloader._run_ytdlp(server + '/gone.mp3', progress, 'none')
        assert track is None and '404' in error
        # Like a search whose best match is refused: play the next result, and only that one.
        track, error = await downloader._run_ytdlp(server + '/feed', progress, 'none')
        assert track, error
        assert track.title == 'tone.mp3' and len(os.listdir(vm.CACHE_DIR)) == 1
        os.remove(track.file_path)
        assert os.listdir(vm.CACHE_DIR) == []
    asyncio.run(go())


def test_works_without_cookies_and_falls_back(config, monkeypatch, tmp_path):
    """YouTube refuses -> other players -> SoundCloud; cookies are only used when present."""
    monkeypatch.setattr(vm, 'PROJECT_DIR', str(tmp_path))
    calls = []

    async def fake(self, target, progress, attempt):
        calls.append((target, attempt))
        if target.startswith(vm.SOUNDCLOUD_SEARCH):
            return vm.Track(title='found', url=''), ''
        return None, 'Sign in to confirm you are not a bot'
    monkeypatch.setattr(vm.Downloader, '_run_ytdlp', fake)
    assert fetch(config, 'some song').title == 'found'
    assert calls == [('ytsearch3:some song', 'none'), ('ytsearch3:some song', 'alternative'), ('scsearch3:some song', 'none')]
    with pytest.raises(vm.UserError, match='without a login'):
        fetch(config, 'https://youtu.be/dQw4w9WgXcQ')
    (tmp_path / 'cookies').mkdir()
    (tmp_path / 'cookies' / 'cookies.txt').write_text('x')
    calls.clear()
    with pytest.raises(vm.UserError):
        fetch(config, 'https://youtu.be/dQw4w9WgXcQ')
    assert [attempt for _, attempt in calls] == ['none', 'alternative', 'file']


def test_api_keys(config, monkeypatch):
    """Keys are used when set, kept out of the environment, and never required."""
    for name in ('YOUTUBE_API_KEY', 'SPOTIFY_CLIENT_ID', 'SPOTIFY_CLIENT_SECRET'):
        monkeypatch.setenv(name, 'key-' + name[:3])
    keys = vm.ApiKeys.from_env()
    assert 'YOUTUBE_API_KEY' not in os.environ and 'key-' not in repr(keys)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.command, self.path.split('?')[0]))
            ok, body = True, {}
            if self.path.startswith('/yt?'):
                ok = self.headers['X-Goog-Api-Key'] == 'key-YOU' and 'broken' not in self.path
                body = {'items': [{'id': {'videoId': 'dQw4w9WgXcQ'}}]}
            elif self.path == '/token':
                ok = self.headers['Authorization'].startswith('Basic ')
                body = {'access_token': 'T', 'expires_in': 3600}
            elif self.path.startswith('/tracks/'):
                ok = self.headers['Authorization'] == 'Bearer T'
                body = {'name': 'Song', 'artists': [{'name': 'A'}, {'name': 'B'}]}
            data = json.dumps(body).encode()
            self.send_response(200 if ok else 403)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_POST = do_GET

        def log_message(self, *_):
            pass

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{httpd.server_port}'
    monkeypatch.setattr(vm, 'YOUTUBE_API_URL', base + '/yt')
    monkeypatch.setattr(vm, 'SPOTIFY_TOKEN_URL', base + '/token')
    monkeypatch.setattr(vm, 'SPOTIFY_API_URL', base)

    async def go():
        downloader = vm.Downloader(config, vm.CACHE_DIR, keys)
        assert await downloader._youtube_api_search('x') == 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
        assert await downloader._youtube_api_search('broken') is None
        assert await downloader._spotify_api_name('a' * 22) == 'A, B - Song'
        await downloader._spotify_api_name('a' * 22)
        assert seen.count(('POST', '/token')) == 1  # token is reused
        seen.clear()
        plain = vm.Downloader(config, vm.CACHE_DIR)
        assert await plain._youtube_api_search('x') is None and await plain._spotify_api_name('a' * 22) is None
        assert seen == []
    asyncio.run(go())
    httpd.shutdown()


def test_cache_reuse_and_sweep(config, server):
    config.update({'block_local_ips': False, 'cache_enabled': True})

    async def go():
        downloader = vm.Downloader(config, vm.CACHE_DIR)
        first = await downloader.fetch(server + '/tone.mp3', vm.Progress(None))
        assert (await downloader.fetch(server + '/tone.mp3', vm.Progress(None))).file_path == first.file_path
        os.utime(first.file_path, (0, 0))
        orphan = os.path.join(vm.CACHE_DIR, 'from-before-a-restart.webm')
        open(orphan, 'w').close()
        os.utime(orphan, (0, 0))
        downloader.sweep(set())
        assert os.path.exists(first.file_path) and not os.path.exists(orphan)
        config.update({'cache_enabled': False})
        downloader.sweep({first.file_path})
        assert os.path.exists(first.file_path)
        downloader.sweep(set())
        assert not os.path.exists(first.file_path)
    asyncio.run(go())


# --- playback ------------------------------------------------------------------------------

def track(tmp_path, name, **kwargs):
    return vm.Track(title=name, url='', duration=3, file_path=tone(tmp_path / f'{name}.mp3'), **kwargs)


def end_song(cog, guild):
    """Let the current track end normally."""
    cog.player(guild.id).started_at -= 10
    guild.voice_client.finish()


def test_queue_flow_and_files(bot, tmp_path):
    async def scenario(cog):
        guild, p = bot.get_guild(1), cog.player(1)
        a, b, c = (track(tmp_path, n) for n in 'abc')
        assert await cog.play_or_queue(make_interaction(guild), a) is None
        guild.voice_client.pause()  # a new track belongs in the queue during a pause too
        assert await cog.play_or_queue(make_interaction(guild), b) == 1
        assert await cog.play_or_queue(make_interaction(guild), c) == 2
        guild.voice_client.resume()
        end_song(cog, guild)
        await settle(lambda: p.current is b)
        assert not os.path.exists(a.file_path) and os.path.exists(b.file_path)
        await cog.do_skip(make_interaction(guild))
        await settle(lambda: p.current is c)
        end_song(cog, guild)
        await settle(lambda: p.current is None and p.idle_task)
        assert not os.path.exists(c.file_path)
    run_cog(bot, scenario)


def test_stop_only_affects_own_guild_and_beats_loop(bot, tmp_path):
    async def scenario(cog):
        one, two = bot.get_guild(1), bot.get_guild(1000)
        a, b = track(tmp_path, 'a'), track(tmp_path, 'b')
        await cog.play_or_queue(make_interaction(one), a)
        await cog.play_or_queue(make_interaction(two), b)
        cog.player(1).loop_mode = vm.LOOP_SONG
        await cog.do_stop(make_interaction(one))
        await asyncio.sleep(0.2)
        assert cog.player(1).current is None and not one.voice_client.is_playing()
        assert cog.player(1000).current is b and os.path.exists(b.file_path)
        assert not os.path.exists(a.file_path)
    run_cog(bot, scenario)


def test_loop_modes(bot, tmp_path):
    async def scenario(cog):
        guild, p = bot.get_guild(1), cog.player(1)
        a, b = track(tmp_path, 'a'), track(tmp_path, 'b')
        await cog.play_or_queue(make_interaction(guild), a)
        p.loop_mode = vm.LOOP_QUEUE
        for _ in range(3):  # the old version added a copy here every time
            token = p.token
            end_song(cog, guild)
            await settle(lambda: p.token > token and p.current is a)
            assert p.queue == []
        await cog.play_or_queue(make_interaction(guild), b)
        end_song(cog, guild)
        await settle(lambda: p.current is b)
        assert p.queue == [a]
        p.loop_mode = vm.LOOP_SONG
        end_song(cog, guild)
        await settle(lambda: p.current is b and guild.voice_client.is_playing())
        await cog.do_skip(make_interaction(guild))  # skip moves on even when repeating
        await settle(lambda: p.current is a)
        token = p.token
        guild.voice_client.finish()  # stops immediately: do not repeat forever
        await settle(lambda: p.current is None)
        assert p.token == token
    run_cog(bot, scenario)


def test_stream_replaces_track_without_touching_queue(bot, tmp_path):
    async def scenario(cog):
        guild, p = bot.get_guild(1), cog.player(1)
        a, b = track(tmp_path, 'a'), track(tmp_path, 'b')
        await cog.play_or_queue(make_interaction(guild), a)
        await cog.play_or_queue(make_interaction(guild), b)
        await cog.play_stream(make_interaction(guild), vm.Track(title='radio', url='http://127.0.0.1:1/x', is_stream=True))
        await asyncio.sleep(0.2)  # the end of a must not start b
        assert p.current.title == 'radio' and p.queue == [b]
        assert not os.path.exists(a.file_path)
    run_cog(bot, scenario)


def test_queue_limit(bot, tmp_path):
    async def scenario(cog):
        bot.config.update({'max_queue_length': 1})
        guild = bot.get_guild(1)
        for name in 'ab':
            await cog.play_or_queue(make_interaction(guild), track(tmp_path, name))
        extra = track(tmp_path, 'c')
        with pytest.raises(vm.UserError, match='full'):
            await cog.play_or_queue(make_interaction(guild), extra)
        assert not os.path.exists(extra.file_path)
    run_cog(bot, scenario)


def test_queue_embed_within_discord_limits(bot):
    async def scenario(cog):
        p = cog.player(1)
        p.current = vm.Track(title='x' * 200, url='')
        p.queue = [vm.Track(title='y' * 200, url='', requester_id=ROLE)] * 50
        interaction = make_interaction(bot.get_guild(1))
        await cog.do_queue(interaction)
        embed = interaction.response.send_message.call_args.kwargs['embed']
        assert len(embed.fields) == 11 and len(embed) < 6000
    run_cog(bot, scenario)


def test_resume_after_restart(bot, tmp_path):
    a, b = track(tmp_path, 'a'), track(tmp_path, 'b')

    async def before(cog):
        await cog.play_or_queue(make_interaction(bot.get_guild(1)), a)
        await cog.play_or_queue(make_interaction(bot.get_guild(1)), b)
        cog.player(1).volume = 0.2
        cog.save_state()
    run_cog(bot, before)
    bot.get_guild(1).voice_client = None

    async def after(cog):
        await cog.on_ready()
        p = cog.player(1)
        assert (p.current.title, [t.title for t in p.queue], p.volume) == ('a', ['b'], 0.2)
        assert bot.get_guild(1).voice_client.is_playing()
    run_cog(bot, after)


def test_leaves_empty_channel(bot, tmp_path, monkeypatch):
    async def scenario(cog):
        bot.config.update({'auto_leave_only_when_empty': True, 'auto_leave_only_when_idle': False})
        monkeypatch.setattr(vm.MusicBot, '_leave_later', _fast_leave(vm.MusicBot._leave_later))
        guild = bot.get_guild(1)
        await cog.play_or_queue(make_interaction(guild), track(tmp_path, 'a'))
        guild.voice_channel.members.clear()
        member = SimpleNamespace(id=7, bot=False, guild=guild)
        await cog.on_voice_state_update(member, SimpleNamespace(channel=guild.voice_channel), SimpleNamespace(channel=None))
        await settle(lambda: guild.voice_client is None and cog.player(1).current is None)
        assert not os.path.exists(tmp_path / 'a.mp3')
    run_cog(bot, scenario)


def _fast_leave(original):
    async def leave(self, p, need_idle):
        real, vm.asyncio = vm.asyncio, SimpleNamespace(**{**vars(asyncio), 'sleep': AsyncMock()})
        try:
            await original(self, p, need_idle)
        finally:
            vm.asyncio = real
    return leave


def test_buttons_follow_role_check(bot):
    async def scenario(cog):
        bot.config.update({'control_role_id': str(ROLE)})
        for view in (vm.MusicControlView(cog), vm.LoopModeView(cog, 0), vm.RadioStationView(cog, {'x': {'name': 'X', 'emoji': '🎵'}})):
            stranger = make_interaction(bot.get_guild(1), roles=[5])
            assert not await view.interaction_check(stranger)
            assert stranger.response.send_message.call_args.kwargs['ephemeral']
            assert await view.interaction_check(make_interaction(bot.get_guild(1), roles=[ROLE]))
        assert not await view.interaction_check(make_interaction(None))
    run_cog(bot, scenario)


def test_real_bot_registers_commands(config):
    async def go():
        bot = vm.VulcanoBot(config)
        cog = vm.MusicBot(bot)
        await bot.add_cog(cog)
        bot.add_view(vm.MusicControlView(cog))
        names = {c.name for c in bot.tree.get_commands()}
        [c.to_dict(bot.tree) for c in bot.tree.get_commands()]
        await bot.close()
        return names
    assert asyncio.run(go()) == {'play', 'skip', 'stop', 'queue', 'leave', 'pause', 'resume', 'volume', 'loop', 'demo', 'lofi',
                                 'radio', 'linganguliguliguliracha'}


def test_needs_no_privileged_intents(config):
    intents = vm.VulcanoBot(config).intents
    assert not (intents.message_content or intents.members or intents.presences)


def test_config_generator_schema_is_current():
    """docs/schema.js is generated: python tools/build_schema.py"""
    sys.path.insert(0, os.path.join(vm.PROJECT_DIR, 'tools'))
    import build_schema
    with open(os.path.join(vm.PROJECT_DIR, 'docs', 'schema.js'), encoding='utf-8') as f:
        assert f.read() == build_schema.render()


def test_next_restart():
    dt = vm.datetime.datetime
    assert vm.next_restart(dt(2026, 12, 27, 2), 6, 3) == dt(2026, 12, 27, 3)  # Sunday
    assert vm.next_restart(dt(2026, 12, 27, 3), 6, 3) == dt(2027, 1, 3, 3)


# --- web panel ---------------------------------------------------------------------------------

PASSWORD = 'secret-password'


@pytest.fixture
def panel(config):
    config.update({'webpanel_password': PASSWORD})
    client = TestClient(vm.create_webapp(config, None, vm.PanelAuth(config)))
    token = client.post('/api/auth', json={'password': PASSWORD}).json()['token']
    client.auth_headers = {'Authorization': f'Bearer {token}'}
    return client


def test_panel_requires_login(panel):
    for method, path in (('GET', '/api/config'), ('PUT', '/api/config'), ('GET', '/api/status'), ('GET', '/api/images'),
                         ('GET', '/api/guild-roles'), ('POST', '/api/images/upload'), ('DELETE', '/api/images/a.png'),
                         ('DELETE', '/api/queue/1'), ('DELETE', '/api/queue/1/0'), ('POST', '/api/parse-yaml'),
                         ('POST', '/api/config/reload'), ('PUT', '/api/radio-stations')):
        for headers in ({}, {'Authorization': 'Bearer None'}, {'Authorization': 'Bearer x'}):
            assert panel.request(method, path, headers=headers).status_code == 401, path


def test_no_password_generates_one(config):
    auth = vm.PanelAuth(config)
    client = TestClient(vm.create_webapp(config, None, auth))
    assert client.get('/api/config').status_code == 401
    assert client.post('/api/auth', json={'password': ''}).status_code == 403
    assert client.post('/api/auth', json={'password': auth.generated}).status_code == 200


def test_plain_password_in_config_still_works(tmp_path):
    path = tmp_path / 'config.yml'
    path.write_text(f'webpanel_password: {PASSWORD}\n')
    config = vm.ConfigManager(str(path))
    client = TestClient(vm.create_webapp(config, None, vm.PanelAuth(config)))
    assert client.post('/api/auth', json={'password': 'wrong'}).status_code == 403
    assert client.post('/api/auth', json={'password': PASSWORD}).status_code == 200
    config.update({'webpanel_password': PASSWORD})
    stored = config.get('webpanel_password')
    assert client.post('/api/auth', json={'password': stored}).status_code == 403  # the hash is not a password
    config.update({'webpanel_password': stored})  # pasting config.yml back does not lock you out
    assert client.post('/api/auth', json={'password': PASSWORD}).status_code == 200


def test_login_rate_limit(panel):
    codes = [panel.post('/api/auth', json={'password': 'wrong'}).status_code for _ in range(6)]
    assert codes == [403] * 5 + [429]


def test_config_roundtrip_hides_password(panel, config):
    data = panel.get('/api/config', headers=panel.auth_headers).json()
    assert PASSWORD not in json.dumps(data)
    data.pop('_schema')
    data['max_queue_length'] = 12
    assert panel.put('/api/config', json={'config': data}, headers=panel.auth_headers).status_code == 200
    saved = vm.ConfigManager(config.path)
    assert saved.get('max_queue_length') == 12 and vm.password_matches(PASSWORD, saved.get('webpanel_password'))
    assert PASSWORD not in open(config.path, encoding='utf-8').read()
    # A new password ends existing sessions.
    panel.put('/api/config', json={'config': {'webpanel_password': 'something-else'}}, headers=panel.auth_headers)
    assert panel.get('/api/config', headers=panel.auth_headers).status_code == 401


def test_cross_site_and_large_requests_refused(panel):
    assert panel.post('/api/parse-yaml', json={'yaml': 'a: 1'}, headers={**panel.auth_headers, 'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    assert panel.put('/api/config', content=b'x' * (vm.MAX_JSON_BYTES + 1), headers=panel.auth_headers).status_code == 413
    response = panel.get('/', headers={'Origin': 'https://evil.example'})
    assert 'access-control-allow-origin' not in response.headers
    assert "script-src 'self'" in response.headers['content-security-policy']


def test_image_setting(config):
    for value in ('https://example.com/logo.png?x=1', 'http://example.com/logo', 'logo.PNG', None):
        assert config.update({'radio_image': value}) == []
        assert config.get('radio_image') == value
    assert config.update({'radio_image': ''}) == [] and config.get('radio_image') is None
    for value in ('../logo.png', 'a\\b.png', 'C:x.png', 'file:///etc/x.png', 'javascript:x.png', 'logo.svg', '/etc/passwd', 'https://', 'a\0.png'):
        assert config.update({'radio_image': value}), value
        assert config.update({'radio_stations': {'x': {'url': 'http://x.example', 'image': value}}}), value


def refuse_images(status):
    """Discord that refuses messages with a picture."""
    async def send(embed, **_):
        if embed.thumbnail.url or embed.image.url:
            raise discord.HTTPException(SimpleNamespace(status=status, reason='x'), 'refused')
        return MagicMock(delete=AsyncMock(), edit=AsyncMock())
    return send


def test_station_logo_from_address_or_upload(bot):
    async def scenario(cog):
        p = cog.player(1)
        p.text_channel_id = 5
        Image.new('RGB', (4, 4)).save(os.path.join(vm.ASSETS_DIR, 'logo.png'))
        for image, url, sends_file in (('https://example.com/a.png', 'https://example.com/a.png', False),
                                       ('logo.png', 'attachment://image.png', True), ('gone.png', None, False), (None, None, False)):
            p.current = vm.Track(title='radio', url='', is_stream=True, image=image)
            bot.text.send.reset_mock()
            await cog._announce(p)
            sent = bot.text.send.call_args.kwargs
            assert (sent['embed'].thumbnail.url, 'file' in sent) == (url, sends_file)

        # A logo that Discord refuses must not cost the message with the buttons.
        p.current.image = 'https://example.com/a.png'
        bot.text.send = AsyncMock(side_effect=refuse_images(400))
        await cog._announce(p)
        assert p.now_message and bot.text.send.call_count == 2

        bot.config.update({'radio_image': 'https://example.com/menu.png', 'radio_stations': {'x': {'url': 'http://x.example'}}})
        interaction = make_interaction(bot.get_guild(1))
        await vm.MusicBot.radio.callback(cog, interaction)
        assert interaction.response.send_message.call_args.kwargs['embed'].image.url == 'https://example.com/menu.png'
        interaction = make_interaction(bot.get_guild(1))
        interaction.response.send_message = AsyncMock(side_effect=refuse_images(400))
        await vm.MusicBot.radio.callback(cog, interaction)
        assert interaction.response.send_message.call_count == 2
    run_cog(bot, scenario)


def test_images(panel):
    def png():
        buffer = io.BytesIO()
        Image.new('RGB', (4, 4)).save(buffer, 'PNG')
        return buffer.getvalue()

    files = [('files', ('../../a b\'.png', png())), ('files', ('b.svg', b'<svg onload="alert(1)"/>')),
             ('files', ('c.html', png())), ('files', ('fake.png', b'not an image'))]
    results = panel.post('/api/images/upload', files=files, headers=panel.auth_headers).json()['files']
    assert [r['success'] for r in results] == [True, False, True, False]
    assert sorted(os.listdir(vm.ASSETS_DIR)) == ['a_b.png', 'c.png']
    assert len(panel.get('/api/images', headers=panel.auth_headers).json()['images']) == 2
    assert panel.get('/assets/c.png').status_code == 200
    assert panel.delete('/api/images/..%2Fconfig.yml', headers=panel.auth_headers).status_code == 404
    outside = os.path.join(os.path.dirname(vm.ASSETS_DIR), 'outside.png')
    open(outside, 'w').close()
    for name in ('..%2Foutside.png', '..%5Coutside.png', '%2Fetc%2Fx.png', 'missing.png', 'c.png%00'):
        assert panel.delete(f'/api/images/{name}', headers=panel.auth_headers).status_code == 404
    assert not vm.remove_image('../outside.png') and not vm.remove_image(outside) and os.path.exists(outside)
    assert panel.delete('/api/images/c.png', headers=panel.auth_headers).status_code == 200
    assert os.listdir(vm.ASSETS_DIR) == ['a_b.png']


def test_yaml_errors_name_the_line(panel):
    def parse(text):
        response = panel.post('/api/parse-yaml', json={'yaml': text}, headers=panel.auth_headers)
        return response.status_code, response.json()
    assert parse('a: 1') == (200, {'a': 1})
    assert parse('a: 1\nb: [') == (400, {'detail': 'Invalid YAML on line 2'})
    assert parse('just text') == (400, {'detail': 'The text contains no settings'})


def test_queue_endpoints(config, bot, tmp_path):
    config.update({'webpanel_password': PASSWORD})
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    bot.loop = loop

    async def build():
        return vm.MusicBot(bot)
    cog = asyncio.run_coroutine_threadsafe(build(), loop).result()
    bot.get_cog = lambda name: cog
    tracks = [track(tmp_path, n) for n in 'abc']
    cog.player(1000).queue = list(tracks)
    client = TestClient(vm.create_webapp(config, bot, vm.PanelAuth(config)))
    headers = {'Authorization': 'Bearer ' + client.post('/api/auth', json={'password': PASSWORD}).json()['token']}
    status = client.get('/api/status', headers=headers).json()
    assert status['queues']['1000']['guild_id'] == '1000' and status['queues']['1000']['total'] == 3
    assert client.delete('/api/queue/1000/1', headers=headers).json() == {'removed': 'b'}
    assert not os.path.exists(tracks[1].file_path)
    assert client.delete('/api/queue/1000/9', headers=headers).status_code == 404
    assert client.delete('/api/queue/1000', headers=headers).json() == {'cleared': 2}
    loop.call_soon_threadsafe(loop.stop)
