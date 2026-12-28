# VulcanoMusic — Discord music bot + web panel

A Discord music bot for **YouTube**, **Spotify**, **SoundCloud**, direct links and internet
radio, with a **web panel** for settings, radio stations and the queue.

**All you need is a Discord bot token.** API keys and cookies are optional.

## Quick start

The easiest way is the **[config generator](https://vulcanosoftware.github.io/VulcanoMusic/)**: it takes
you through four short steps and gives you a download with everything filled in and a start file.

By hand, with Docker:

1. Create an application at <https://discord.com/developers/applications> and copy the token under
   **Bot**. You can leave all privileged intents off.
2. Invite the bot with **OAuth2 > URL Generator**, scopes `bot` and `applications.commands`, and the
   permissions *View Channels*, *Send Messages*, *Embed Links*, *Attach Files*,
   *Read Message History*, *Connect* and *Speak*.
3. Download the bot and create your `.env`:

   ```bash
   git clone https://github.com/VulcanoSoftware/VulcanoMusic.git
   cd VulcanoMusic
   cp .env.example .env
   chmod 600 .env
   ```

4. Put your token after `DISCORD_TOKEN=` in `.env` and start the bot:

   ```bash
   docker compose up -d --build
   ```

The web panel is at **http://localhost:8080**. If you did not set `WEBPANEL_PASSWORD`, the log shows a
temporary password: `docker compose logs`.

In the container the bot runs as user 1000. If your own user has a different number (`id -u`), give
user 1000 write access to `config.yml` and `assets/`.

### Without Docker

You need Python 3.11 or 3.12, FFmpeg and [Deno](https://deno.com) (for YouTube).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

## Commands

- `/play <search term or link>` — play music or add it to the queue
- `/queue`, `/skip`, `/pause`, `/resume`, `/stop`, `/leave`
- `/loop` — repeat the track or the queue
- `/volume [0-100]` — show or change the volume
- `/radio` — choose a radio station (see [Logos](#logos))
- `/lofi` — lofi stream
- `/demo` — test the sound quality
- `/linganguliguliguliracha` — you know the one
- `@YourBot fix_commands` (admin role only) — register the slash commands again

From Spotify only single tracks work: the bot looks up artist and title and plays the YouTube version.
If the best match on YouTube is refused, the bot plays the next result; if YouTube fails altogether, it
tries SoundCloud.

## Who can control the bot

By default everyone in your server can. To limit that, choose a music role and an admin role in the web
panel under **Roles**, or put the role IDs in `config.yml`.

## Logos

No station logos are included, because they belong to the radio stations. Add your own in the config generator
or in the web panel under **Radio stations**: paste the address of an image, or upload one. The setting
**Radio menu image** does the same for the picture above the `/radio` menu. Only use images you may use.

## Settings

All settings are explained in the web panel and stored in `config.yml`. Most apply right away; the panel
says so when a restart is needed. Environment variables go in `.env`:

| Variable | Meaning |
|---|---|
| `DISCORD_TOKEN` | **Required.** Your bot's token |
| `WEBPANEL_PASSWORD` | Web panel password; takes precedence over `config.yml` |
| `WEBPANEL_BIND` | Docker: address the panel listens on (default `127.0.0.1`) |
| `WEBPANEL_PORT` | Docker: port of the panel (default `8080`) |
| `WEBPANEL_HOST` | Without Docker: address the panel listens on (default `127.0.0.1`) |
| `WEBPANEL_ALLOW_NO_PASSWORD=1` | Panel without a password. Only behind your own login proxy |
| `YOUTUBE_API_KEY` | Optional: search with the YouTube Data API |
| `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET` | Optional: look up tracks with the Spotify API |
| `VULCANOMUSIC_AUTO_UPDATE=0` | Do not update yt-dlp at startup |
| `VULCANOMUSIC_AUTO_RESTART=0` | No weekly restart |
| `VULCANOMUSIC_RESTART_WEEKDAY` | 0 = Monday .. 6 = Sunday (default) |

### API keys

API keys make searching YouTube and looking up Spotify tracks more reliable. If a key fails or runs out
of quota, the bot carries on without it. The audio itself never comes from these APIs, because YouTube
and Spotify do not offer it there.

### YouTube cookies

The bot works without cookies. YouTube sometimes refuses a video without a login, mostly age-restricted
videos or bots at a hosting provider. The bot then tries other YouTube players, and SoundCloud for
searches. If that is not enough, cookies are the only fix:

1. Log in to YouTube with a **separate** Google account.
2. Export `cookies.txt` (Netscape format) with a browser extension.
3. Put the file in the `cookies/` folder.

`cookies.txt` gives full access to that Google account. Never share or commit it.

## Troubleshooting

| Problem | Fix |
|---|---|
| `DISCORD_TOKEN is EMPTY` | Put your token in `.env` and start again |
| Slash commands do not show up | Restart Discord; otherwise invite the bot again with the scope `applications.commands` |
| `You do not have permission` | You do not have the music or admin role. Clear the role IDs in the web panel to let everyone in |
| The bot says it is playing, but you hear nothing | Update the bot and rebuild it: older versions installed an encryption package that made it silent |
| YouTube suddenly stops working | Restart the bot: it updates yt-dlp at startup |
| YouTube refuses a video without a login | Try another version, or see [YouTube cookies](#youtube-cookies) |
| Cannot open the web panel from another computer | Put `WEBPANEL_BIND=0.0.0.0` in `.env` and run `docker compose up -d` |
| Saving in the web panel fails | Give user 1000 write access to `config.yml` |

## Security

- The web panel always asks for a password and only listens locally by default. If you open it up, use
  an HTTPS reverse proxy: over plain HTTP your password can be intercepted.
- A password you set in the web panel is stored in `config.yml` as a salted hash, not as plain text.
- Slash commands and buttons both follow the role check.
- `/play` links to internal addresses are refused, also through redirects or DNS (`block_local_ips`).
- The container runs as a non-root user without extra privileges.
- Token leaked? Renew it right away with **Bot > Reset Token** in the Developer Portal.

## Development

```
main.py             The bot
config.yml          Settings
webpanel/           Web panel
assets/             Your uploaded images
cookies/            Optional: cookies.txt
docs/               Config generator (GitHub Pages)
tests/              Tests
tools/              build_schema.py: run after changing a setting
                    lock.sh: run after changing requirements.in
requirements.in     The packages the bot needs
requirements.txt    The exact versions that get installed (generated)
VERSION             Version number; a new number on main becomes a release
```

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Every pull request runs the tests and builds the Docker image. When `VERSION` holds a new number on `main`,
GitHub tests it once more and publishes the release that the config generator installs.

To publish the config generator: **Settings > Pages > Deploy from a branch**, branch `main`, folder `/docs`.

## Credits

Content from YouTube, SoundCloud and Spotify remains protected by copyright. This bot only downloads for
personal use; you are responsible for following the terms of each service.

## License

[MIT](LICENSE). This covers the code, not the music, streams or logos you use with it.
