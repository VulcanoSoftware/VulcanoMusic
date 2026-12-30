# VulcanoMusic

A Discord music bot that you run yourself, with a web panel to manage it.

- **Plays** YouTube, Spotify and SoundCloud links, direct audio links and internet radio
- **Searches** by name: `/play never gonna give you up`
- **Needs only a Discord bot token.** API keys and cookies are optional
- **Web panel** for settings, radio stations and the queue

## Contents

- [Installation](#installation)
- [Commands](#commands)
- [Configuration](#configuration)
- [Updating](#updating)
- [Troubleshooting](#troubleshooting)
- [Security](#security)
- [Development](#development)
- [License](#license)

## Installation

### Option 1: Setup page (recommended)

Open the **[VulcanoMusic setup page](https://vulcanosoftware.github.io/VulcanoMusic/)**. It guides you through
four steps and gives you a download with your settings and a start file. No technical knowledge needed.

Already have a bot? Choose **I already have a VulcanoMusic bot** in the first step to load your `config.yml`, `.env`
and images, and change them there. The files stay on your computer.

Do you prefer all settings on one page? Choose **Advanced** at the top, or open the
[advanced view](https://vulcanosoftware.github.io/VulcanoMusic/#advanced). It shows the files while you type, and also
gives you the setup for Docker Compose, a single `docker run` command, Podman or Python.

### Option 2: Docker

You need [Docker](https://docs.docker.com/get-docker/) and Git.

1. **Create a bot** in the [Discord Developer Portal](https://discord.com/developers/applications) and copy its
   token from the **Bot** page. All privileged intents can stay off.

2. **Invite the bot** with the link from **OAuth2 > URL Generator**. Select:
   - Scopes: `bot`, `applications.commands`
   - Permissions: View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Connect, Speak

3. **Download the bot:**

   ```bash
   git clone https://github.com/VulcanoSoftware/VulcanoMusic.git
   cd VulcanoMusic
   cp .env.example .env
   ```

4. **Add your token** to the `.env` file, after `DISCORD_TOKEN=`.

5. **Start the bot:**

   ```bash
   docker compose up -d
   ```

   This downloads the ready-made image `ghcr.io/vulcanosoftware/vulcanomusic`, for PCs, Macs and 64-bit ARM
   such as a Raspberry Pi 4 or 5. To build it from the code instead, add `--build`.

Join a voice channel and type `/play` with the name of a song.

> **Linux:** the bot runs as user 1000. If `id -u` shows another number, give user 1000 write access to
> `config.yml` and `assets/`. Otherwise the web panel cannot save changes.

### Option 3: Without Docker

You need Python 3.11, 3.12 or 3.13, [FFmpeg](https://ffmpeg.org/download.html) and [Deno](https://deno.com).
Follow steps 1 to 4 above, then run:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

On Windows, use `.venv\Scripts\` instead of `.venv/bin/`.

## Commands

| Command | What it does |
|---|---|
| `/play <name or link>` | Plays a track or adds it to the queue |
| `/pause`, `/resume` | Pauses or resumes the music |
| `/skip` | Skips the current track |
| `/stop` | Stops the music and clears the queue |
| `/queue` | Shows the queue |
| `/loop` | Repeats the track or the queue |
| `/volume [0-100]` | Shows or changes the volume |
| `/radio` | Lets you choose a radio station |
| `/lofi` | Plays a lofi stream |
| `/demo` | Tests the sound quality |
| `/linganguliguliguliracha` | You know the one |
| `/leave` | Leaves the voice channel |

Spotify links work for single tracks. The bot finds the same song on YouTube and plays that.

## Configuration

### Web panel

Open **http://localhost:8080** on the computer that runs the bot. Every setting is explained there. Most changes
apply right away; the panel tells you when a restart is needed. Settings are stored in `config.yml`.

Log in with the `WEBPANEL_PASSWORD` from your `.env` file. If you left it empty, the bot writes a temporary
password to its log at every start:

```bash
docker compose logs
```

### Who can control the bot

Everyone in your server, by default. To limit this, choose a music role and an admin role in the web panel.

### Radio stations and logos

Add or change stations in the web panel under **Radio stations**. For a logo, paste the address of an image or
upload one. The **Radio menu image** setting adds a picture above the `/radio` menu.

No logos are included, because they belong to the stations. Only use images you are allowed to use.

### Environment variables

These go in the `.env` file. Only `DISCORD_TOKEN` is required.

| Variable | Meaning | Default |
|---|---|---|
| `DISCORD_TOKEN` | Your bot's token | |
| `WEBPANEL_PASSWORD` | Password for the web panel, at least 8 characters | Temporary password |
| `WEBPANEL_BIND` | Docker: address the panel listens on | `127.0.0.1` |
| `WEBPANEL_PORT` | Docker: port of the panel | `8080` |
| `WEBPANEL_HOST` | Without Docker: address the panel listens on | `127.0.0.1` |
| `WEBPANEL_ALLOW_NO_PASSWORD` | `1` turns the password off. Only use this behind your own login proxy | Off |
| `VULCANOMUSIC_IMAGE` | Docker: image to run, for example a fixed version | Newest release |
| `YOUTUBE_API_KEY` | Search through the official YouTube API | |
| `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET` | Look up tracks through the official Spotify API | |
| `VULCANOMUSIC_AUTO_UPDATE` | `0` stops the yt-dlp update at startup | On |
| `VULCANOMUSIC_AUTO_RESTART` | `0` stops the weekly restart | On |
| `VULCANOMUSIC_RESTART_WEEKDAY` | Day of the weekly restart, `0` = Monday to `6` = Sunday | `6` |

API keys make searching more reliable, but the bot also works without them. If a key stops working, the bot
carries on without it.

### YouTube cookies

You normally do not need cookies. YouTube refuses some videos without a login, for example age-restricted ones.
If that happens often, cookies can help:

1. Log in to YouTube with a **separate** Google account, not your own.
2. Export `cookies.txt` in Netscape format with a browser extension.
3. Put the file in the `cookies/` folder.

`cookies.txt` gives full access to that Google account. Never share it.

## Updating

**Setup page:** open the start file in the bot's folder again. Your settings are kept.

**Docker with Git:**

```bash
git pull
docker compose pull
docker compose up -d
```

If Git says that your changes to `config.yml` would be overwritten, run `git stash`, then `git pull`, then
`git stash pop`.

## Troubleshooting

| Problem | Solution |
|---|---|
| `DISCORD_TOKEN is EMPTY` | Add your token to `.env` and start the bot again |
| Slash commands do not show up | Restart Discord. Still missing? Invite the bot again with the `applications.commands` scope. An admin can also send `@YourBot fix_commands` |
| `You do not have permission` | You need the music or admin role. Clear both roles in the web panel to let everyone in |
| The bot plays, but you hear nothing | [Update the bot](#updating). Older versions had a problem with voice encryption |
| YouTube suddenly stops working | Restart the bot. It updates yt-dlp at startup |
| YouTube refuses a video | Try another version of the song, or see [YouTube cookies](#youtube-cookies) |
| The web panel does not open on another computer | Add `WEBPANEL_BIND=0.0.0.0` to `.env` and run `docker compose up -d`. Read [Security](#security) first |
| The web panel cannot save | Give user 1000 write access to `config.yml` and `assets/` |

Something else? The log usually shows the cause: `docker compose logs --tail 100`.

## Security

- **Keep your token secret.** If it leaks, choose **Bot > Reset Token** in the Developer Portal right away.
- **The web panel is only reachable from your own computer** by default. If you open it to others, put it behind
  an HTTPS reverse proxy. Over plain HTTP, others can read your password.
- **Passwords** set in the web panel are stored as a salted hash.
- **Links to your home network** are refused by `/play`.
- **The Docker container** runs without administrator rights.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest
```

| Path | Contents |
|---|---|
| `main.py` | The bot and the web panel's server |
| `config.yml` | Settings |
| `webpanel/` | Web panel |
| `docs/` | Setup page |
| `.github/` | Automatic tests, images, previews and releases |
| `assets/` | Uploaded images |
| `cookies/` | Optional `cookies.txt` |
| `tests/` | Tests |
| `tools/` | Scripts for development |
| `requirements.in` | Packages the bot needs |
| `requirements.txt` | Exact package versions, generated |
| `VERSION` | Version number |

- **Changed a setting in `main.py` or `config.yml`?** Run `python tools/build_schema.py`.
- **Changed `requirements.in`?** Run `tools/lock.sh`. It needs [uv](https://docs.astral.sh/uv/).
- **New release?** Change the number in `VERSION`. Once that is on `main`, GitHub runs the tests and publishes it.

### Automatic builds

| When | What GitHub does |
|---|---|
| Every commit on a pull request | Runs the tests on Python 3.11, 3.12 and 3.13. Publishes a preview image and a preview of the setup page, and puts the links for testers in a comment |
| A pull request closes | Removes its previews |
| Every commit on `main` | Runs the tests, then publishes the image and the setup page |
| A new number in `VERSION` on `main` | Also publishes a release |

| Image tag | Contents |
|---|---|
| `latest`, `1.0.0` | Newest release, or a fixed version |
| `main` | Newest code on `main` |
| `preview-pr-4` | Newest commit of pull request 4 |
| `preview-pr-4-1a2b3c4` | One commit of pull request 4 |

Pull requests from forks and from Dependabot are tested, but get no previews: GitHub does not let them publish.

GitHub Actions publishes the setup page together with the previews of all open pull requests. This needs one
setting: **Settings > Pages > Source > GitHub Actions**.

## License

[MIT](LICENSE). The license covers the code, not the music, streams or logos you use with it. You are responsible
for following copyright law and the terms of YouTube, Spotify, SoundCloud and the radio stations.
