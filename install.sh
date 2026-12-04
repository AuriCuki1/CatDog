#!/data/data/com.termux/files/usr/bin/bash
set -e
pkg update -y
pkg install python python-pillow -y
python -m pip install -r requirements.txt
mkdir -p data uploads backups
chmod 700 data backups
echo "CATDOG installed. Run: ./start.sh"
