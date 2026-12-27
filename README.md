# <img src="package/contents/icons/codexbar.svg" width="28" alt=""/> CodexBar-KDE

[![KDE Store](https://img.shields.io/badge/KDE%20Store-CodexBar--KDE-1d99f3)](https://store.kde.org/p/2365355)
[![Latest release](https://img.shields.io/github/v/release/EvilFreelancer/CodexBar-KDE)](https://github.com/EvilFreelancer/CodexBar-KDE/releases/latest)

KDE Plasma 6 widget (plasmoid) that shows AI coding-provider limits from the
[CodexBar](https://github.com/steipete/CodexBar) CLI as two-ring radial gauges
(outer ring = session, inner ring = weekly, percent used), with reset
countdowns, pace summaries, credits, and provider errors.

Available on the [KDE Store](https://store.kde.org/p/2365355).

Works both on the desktop and in a panel:

| Panel (compact) | Popup dark | Popup light |
| --- | --- | --- |
| ![panel](docs/panel.png) | ![popup](docs/popup.png) | ![popup light](docs/popup-light.png) |

Settings — pick which coding agents to display:

![settings](docs/settings-providers.png)

## Requirements

- KDE Plasma 6 (`kpackagetool6`)
- [CodexBar CLI](https://github.com/steipete/CodexBar/releases) for Linux on
  `PATH` (or anywhere — the path is configurable). Quick install:

  ```bash
  curl -sL -o /tmp/codexbar.tar.gz \
    "$(curl -sL https://api.github.com/repos/steipete/CodexBar/releases/latest \
       | grep -o '"browser_download_url": *"[^"]*linux-x86_64.tar.gz"' | cut -d'"' -f4)"
  mkdir -p ~/.local/bin && tar -xzf /tmp/codexbar.tar.gz -C ~/.local/bin CodexBarCLI \
    && ln -sf ~/.local/bin/CodexBarCLI ~/.local/bin/codexbar
  codexbar --version
  ```

- At least one provider signed in (Codex/Claude CLI credentials are picked up
  automatically; see `codexbar config providers` for the full list).

## Install

### From the KDE Store (recommended)

Right-click a panel or the desktop → *Add Widgets…* → *Get New Widgets…* →
*Download New Plasma Widgets* → search for **CodexBar**, or grab the
`.plasmoid` from the [store page](https://store.kde.org/p/2365355) /
[GitHub releases](https://github.com/EvilFreelancer/CodexBar-KDE/releases)
and install it with `kpackagetool6 --type Plasma/Applet -i <file>.plasmoid`.

### From source

```bash
make install     # kpackagetool6 --type Plasma/Applet -i package
# or later:
make upgrade     # push code changes to the installed copy
```

Then add the **CodexBar** widget to a panel or the desktop
(right-click panel/desktop → *Add Widgets…* → search "CodexBar").

## Settings

- **General** — path to the `codexbar` binary, refresh interval, pace lines
  on/off.
- **Providers** — checkbox list of all 58 CodexBar providers (Codex and
  Claude are pre-selected by default). With nothing
  selected the widget follows the providers enabled in the CodexBar CLI config
  (`~/.config/codexbar/config.json`, managed via
  `codexbar config enable --provider <id>`). In this mode, running
  `codexbar config disable --provider claude` removes Claude from the panel
  and usage cache on the next full refresh. Disabling the last provider
  leaves the widget empty. A failed command or malformed response does not
  clear the cache. Selecting providers here fetches
  each one explicitly (`codexbar usage --provider <id>`), independent of the
  CLI config.

## How it works

The widget shells out to `codexbar usage --format json --no-color` through the
Plasma "executable" data engine on a timer, parses the JSON payloads in
[parser.js](package/contents/code/parser.js), and renders:

- **Compact (panel)**: a two-ring radial gauge per provider, styled after the
  System Monitor sensor widget. Outer ring = session window, inner ring =
  weekly window; both show percent **used** (the ring fills up as quota is
  consumed). The center number is the session percent used (weekly when there
  is no session lane); `!` marks a provider error. Ring colors are
  theme-aware: blue session and orange weekly, adjusted for light and dark
  color schemes.
- **Full (popup/desktop)**: one card per provider with the full provider name,
  the same radial gauge, and a legend with ring-colored dots per rate window
  (Session/Weekly/Monthly plus named lanes such as Codex Spark or Code
  review) — percent used, reset countdowns, pace summaries, account, plan,
  credits, status incidents, and error messages.
- **Cache + background refresh**: the last known numbers stay on screen while
  a refresh runs in the background and survive plasmashell restarts; the
  tooltip and popup header show when data was last updated. If a provider
  fetch fails, its cached card stays visible with a "showing data from …"
  note instead of blanking out.
- **Local token costs**: provider cards show today's and last-30-days spend
  in USD with token counts (from `codexbar cost`, Codex and Claude) plus a
  daily spend history chart. Both can be toggled off in the settings.
- **Proxy support**: an optional proxy URL (http/socks5) is exported as
  `http_proxy`/`https_proxy`/`ALL_PROXY` for every CLI call — handy when
  provider APIs are blocked in your region.

## Packaging for the KDE Store

```bash
make dist    # builds org.rpa.codexbar-v<version>.plasmoid (zip of package/)
```

GitHub Releases hosts the package. Keep exactly one external download on the
[store listing](https://store.kde.org/p/2365355/), pointing to the
[stable asset](https://github.com/EvilFreelancer/CodexBar-KDE/releases/latest/download/org.rpa.codexbar.plasmoid).
Do not upload a second copy. Keep `"X-Plasma-API-Minimum-Version": "6.0"`
in `metadata.json` for Plasma 6's *Get New Widgets* dialog.

### Updating the store listing (maintainers)

`scripts/kde_store.py` checks the latest GitHub release against `metadata.json`
and requires both published assets to have the same size and SHA-256 digest.
Before and after saving, it checks that the release hasn't changed and
verifies the public version, Homepage, logo, gallery, tags and single active
Discover link. It never uploads, replaces or archives downloads.

OpenDesktop saves the entire form. The script fills the often blank Homepage
with the repository URL, refuses downgrades and reads the form again before
writing. Avoid editing the listing during a run: this check is not an atomic
lock. If the editor or public data format changes, check the site manually.
Both public and authenticated requests ignore `.netrc` and proxy environment
variables and require direct HTTPS access.

1. Create a GitHub environment `kde-store` restricted to `main`. Require
   reviewer approval. Put `OPENDESKTOP_USERNAME` and `OPENDESKTOP_PASSWORD`
   in **environment secrets**, not repository variables. These credentials
   grant account access, not just permission to edit this product.
2. Run **Actions → KDE Store** on `main` with **apply** unchecked first.
   This signs in and checks the current listing but does not save. The offline
   tests use a synthetic editor. Check the real form before the first write,
   especially the description, tags, logo, gallery and external download.
3. Rerun with **apply** checked to publish. Verify the public listing manually
   on the first run. If verification fails after submission, inspect the page
   before retrying: the write may have succeeded before public caches refreshed.
4. Optionally set the **repository variable** `KDE_STORE_AUTO=true` to run
   after a successful Release workflow. Environment approval still applies.
   Leave it unset for manual runs only.

For local use install `python3-lxml` and `python3-requests` and supply the
same two environment variables through a secret manager. Run
`/usr/bin/python3 -I scripts/kde_store.py` to preview; add `--apply` to save.
Offline tests need no credentials:

```bash
python3 -B -m unittest discover -s tests -p test_kde_store.py
```

## Development

```bash
node --test           # unit tests for parser.js (no Qt required)
make install          # install the plasmoid
plasmawindowed org.rpa.codexbar   # run windowed for a quick look
```

`package/contents/code/parser.js` is engine-neutral: QML imports it directly
and Node tests `require()` it, so all parsing/formatting logic is unit-tested.

## License

MIT
