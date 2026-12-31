#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 8ctet
#
# Construit le plugin et produit out/CouchAudio.zip, installable depuis
# Decky (Paramètres → Développeur → « Installer un plugin depuis un ZIP »).
#
# Structure attendue par Decky dans le ZIP :
#   CouchAudio/
#   ├── plugin.json   package.json   main.py   LICENSE   README.md
#   ├── dist/index.js   tools/diagnostic.sh
#   └── py_modules/couchaudio/*.py
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

pnpm run build
python3 -I tests/test_backend.py

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
dest="$stage/CouchAudio"
mkdir -p "$dest/dist" "$dest/py_modules" "$dest/tools"
cp plugin.json package.json main.py LICENSE README.md README.fr.md "$dest/"
cp dist/index.js "$dest/dist/"
cp -r py_modules/couchaudio "$dest/py_modules/"
cp tools/diagnostic.sh "$dest/tools/"
find "$dest" -name '__pycache__' -prune -exec rm -rf {} +

mkdir -p out
rm -f out/CouchAudio.zip
(cd "$stage" && zip -qr "$root/out/CouchAudio.zip" CouchAudio)
echo "→ $root/out/CouchAudio.zip"
