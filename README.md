# audiobookshelf-readwise

Send your [Audiobookshelf](https://www.audiobookshelf.org) listening to
[Readwise Books](https://readwise.io/books). It runs next to your Audiobookshelf server, checks
your listening every 15 minutes, and records each sitting as an audiobook reading session in
Readwise. On the first run it sends your whole listening history. Books that aren't in your
Readwise library yet are added to Currently reading. A book on Want to read moves to Currently
reading the first time you listen, and a book you finish in Audiobookshelf moves to Finished.
Shelves you set yourself, like Paused, are left alone.

## What counts as a session

One Readwise session is one sitting: from when you pressed play until you stopped for good.

- Players sometimes split a sitting in two. Pieces of the same book less than 5 minutes apart are
  joined into one session.
- A session is sent once you've been quiet for 30 minutes, so a sitting that's still going isn't
  cut in half.
- Sittings with less than a minute of listening are skipped.
- Time spent paused in the middle is sent as paused time.
- After a jump or a rewind, the session covers the time you actually listened, ending where you
  stopped.
- A listen that overlaps a session already in Readwise (an audiobook session, or one from the
  Readwise app's timer or Kindle) is skipped, so nothing is counted twice. A session under a
  minute, like an accidental tap on the app's timer, doesn't count.

## What you need

- **An Audiobookshelf API key.** In Audiobookshelf, open Settings → API Keys → Add API Key. Give it
  a name, pick your own user under "Act as user", and copy the key.
- **A Readwise token.** Get it from https://readwise.io/access_token.

## Run it with Docker Compose

```yaml
services:
  audiobookshelf-readwise:
    image: ghcr.io/dpashutskii/audiobookshelf-readwise:0.1.1
    restart: unless-stopped
    environment:
      ABS_URL: http://audiobookshelf:80
      ABS_API_KEY: your-audiobookshelf-api-key
      READWISE_TOKEN: your-readwise-token
    volumes:
      - ./data:/data
```

`ABS_URL` is how this container reaches Audiobookshelf. If both run in the same Compose project,
use the Audiobookshelf service name and its container port (80 for the official image), as above.
Otherwise use the address you'd open in a browser, like `https://audiobookshelf.example.com`.

The container runs as user 1000, so `./data` must be writable by uid 1000:

```bash
mkdir -p data && sudo chown 1000:1000 data
```

### Do a dry run first

```bash
docker compose run --rm audiobookshelf-readwise once --dry-run
```

It reads everything and logs what it would send, add or move, without writing anything to
Readwise. When the list looks right, start it:

```bash
docker compose up -d
```

`docker compose logs audiobookshelf-readwise` shows one summary line per check, plus any problem
the first time it appears.

## Settings

| Variable | Default | What it does |
|---|---|---|
| `ABS_URL` | (required) | Your Audiobookshelf address, as this container sees it |
| `ABS_API_KEY` | (required) | Audiobookshelf API key, acting as your user |
| `READWISE_TOKEN` | (required) | Readwise access token |
| `POLL_MINUTES` | `15` | How often to check |
| `QUIET_MINUTES` | `30` | How long a sitting must be quiet before it's sent |
| `IMPORT_SINCE` | (none) | Only send listening from this date on, like `2026-10-01`. Empty sends your whole history |
| `POST_TO_FEED` | `false` | `true` posts each new session to your Readwise feed, like the app's timer does. Only sessions that ended in the last 24 hours are posted, so your history and catch-ups go in without posts |

## When a book isn't matched

Books are matched by ISBN, then ASIN, then title and author. A book that isn't in your Readwise
library is added. When more than one Readwise book matches, nothing is sent for it, and the log
names the candidates with their Readwise ids.

To pick one, create `data/links.json` that maps the Audiobookshelf item id (the last part of the
book's address in Audiobookshelf, after `/item/`) to the Readwise book id:

```json
{
  "0f4c2d4e-5d3b-4c1a-9e8b-2a6f1c3d9b7e": 4815162
}
```

The file is read on every check, so no restart is needed.

## Known limits

- **Speed.** Readwise counts audio covered, not time spent: an hour at 1.5× shows as 1.5 hours.
- **The Readwise Books API is experimental** and may change.
- **One person per copy.** The API key acts as one Audiobookshelf user. For a second person, run a
  second copy with their own key, token and data folder.
- **Podcasts are skipped.** Only books are sent.
- **It only reads Audiobookshelf.** It never changes anything there.
- **Posts only with `POST_TO_FEED=true`, and only new sessions.** Readwise posts a session only
  when it's created, so sessions sent earlier can't be posted later.
- **Sent sessions can't be edited through the API.** If one is wrong, delete it in the Readwise
  app; it won't be sent again.

## Updating

The image is rebuilt every week when its Python base image gets security fixes, under the same
version tags. `0.1.1` is one release; `0.1` follows patch releases; `latest` follows everything.
Pull and restart to update:

```bash
docker compose pull && docker compose up -d
```

## License

MIT
