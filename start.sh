#!/data/data/com.termux/files/usr/bin/bash
set -e
cd "$(dirname "$0")"
mkdir -p data uploads backups
export FLASK_ENV=production
python app.py
