# CATDOG Wiki

A self-hosted, SQLite-backed community wiki designed for Termux/Android. CATDOG includes accounts and roles, article revisions/restoration, Markdown and a basic visual editor, categories, search, uploads, talk pages, watchlists, reports, notifications, contributions, admin tools, database backup, responsive light/dark styling, and a public wiki directory. Users can create standalone-looking public wikis at `/w/<wiki-name>`, with their own pages, thumbnail, and image/character gallery. Wiki edit/delete routes enforce ownership server-side.

## Termux install

```sh
pkg update && pkg install python -y
# Put/extract this project in your home directory, then:
cd CATDOG
chmod +x install.sh start.sh
./install.sh
./start.sh
```

Open **http://127.0.0.1:5000** in the Android browser. To access it from another device on the same Wi-Fi, use the phone's LAN IP and port 5000. Do not expose the development server directly to the public internet; use a production WSGI server and HTTPS/reverse proxy first.

The account named **test** is reserved as the CATDOG platform owner and is promoted to the top-level owner role when it exists. Register `test` first if you want that account to own the installation. Other accounts are regular users. Each public wiki is independently owned: only its creator can edit its pages, change its settings, upload its artwork, or delete it.

## Security notes

- Set `CATDOG_SECRET_KEY` to a long random secret before running persistently.
- SQLite data is stored in `data/catdog.sqlite3`; uploads and backups stay in the project directory.
- CSRF protection is enabled on forms. Passwords use Werkzeug's secure password hashing.
- Markdown is rendered with raw HTML disabled and sanitized with Bleach.
- Uploads are extension/MIME checked, size-limited, and stored under random names.
- This is a strong local starter, not a hardened public hosting stack. Before public deployment, configure HTTPS, secure cookies, rate limiting, regular off-device backups, and a production WSGI server.

## Useful paths

- `data/catdog.sqlite3` — persistent database
- `uploads/` — uploaded files
- `backups/` — admin-created database snapshots
- `CATDOG_SECRET_KEY` — optional environment secret


## Public wiki hosting

The `/wikis` directory lists public wikis. Each wiki has its own CATDOG URL such as `https://your-domain.example/w/my-wiki` and a site-like layout. It remains part of CATDOG; it is not a separate domain by default. Wiki owners manage pages, thumbnails, and images from the wiki settings page. Other users receive HTTP 403 if they try to edit or delete a wiki they do not own.

To make CATDOG reachable on the public internet, it must run on an always-on server or hosting provider with a public IP/domain, HTTPS, firewall rules, backups, and a production WSGI server. Cloudflare is optional; it is not required. A Termux server on a phone is not a reliable public host because mobile networks often block inbound connections and the phone may sleep or disconnect. Do not expose Flask's development server directly to the internet.
