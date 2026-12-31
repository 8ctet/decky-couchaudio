#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 8ctet
#
# Diagnostic CouchAudio : à lancer sur le Steam Deck (mode Bureau → Konsole),
# avec les casques CONNECTÉS. Ne modifie rien : il ne fait que lire.
#
#   bash diagnostic.sh > diag.txt
#
# La section « Veille et batterie » sert aussi après une console vidée en
# veille : lance-le alors juste après l'avoir rallumée, casques ou non.
#
# (Le rapport contient les adresses MAC Bluetooth des appareils.)

section() { printf '\n===== %s =====\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1; }
# Chaque commande : 5 s maximum (certaines attendent indéfiniment sans root),
# et stdin coupé (sinon bluetoothctl « mange » la liste lue par `while read`).
t() { timeout 5 "$@" </dev/null 2>/dev/null; }

section "Système"
grep -E '^(PRETTY_NAME|VERSION_ID|BUILD_ID)=' /etc/os-release
uname -r
cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null   # Jupiter = LCD, Galileo = OLED
cat "$HOME/homebrew/services/.loader.version" 2>/dev/null && echo " (Decky)"

section "Outils"
for t in pipewire wireplumber pw-dump pw-cli pw-metadata pw-play wpctl pactl bluetoothctl btmgmt; do
  printf '%-13s %s\n' "$t" "$(have "$t" && echo oui || echo NON)"
done
t pipewire --version | tail -1
t wireplumber --version | tail -1
echo "module combine-stream : $(find /usr/lib -name 'libpipewire-module-combine-stream.so' 2>/dev/null | head -1 || true)"

section "Contrôleur Bluetooth"
t bluetoothctl show | grep -vE '^\s+UUID'
echo "--- options BlueZ (LE Audio demande souvent Experimental/KernelExperimental)"
grep -hE '^\s*(Experimental|KernelExperimental|ControllerMode)' /etc/bluetooth/main.conf 2>/dev/null || echo "(valeurs par défaut)"
echo "--- capacités LE Audio du contrôleur (ISO / CIS / BIS)"
t btmgmt info | grep -iE 'supported settings|current settings' | head -4 || echo "(btmgmt indisponible sans root : normal)"

section "Appareils Bluetooth appairés"
t bluetoothctl devices Paired | while read -r _ mac name; do
  echo "--- $name ($mac)"
  t bluetoothctl info "$mac" | grep -E 'Connected|WakeAllowed|Icon|UUID: (Audio Sink|Advanced Audio|Headset|Handsfree|Published Audio|Audio Stream|Common Audio|Broadcast|Coordinated)'
done

section "PipeWire : casques, profils, sorties"
dump="$(mktemp)"; trap 'rm -f "$dump"' EXIT
t pw-dump > "$dump"
# <<'PY' : le code Python est transmis tel quel, sans interprétation par bash.
python3 -I - "$dump" <<'PY'
import json, sys
for o in json.load(open(sys.argv[1])):
    i = o.get("info") or {}; p = i.get("props") or {}; pr = i.get("params") or {}
    if o["type"].endswith(":Device") and p.get("device.api") == "bluez5":
        cur = (pr.get("Profile") or [{}])[0].get("name")
        print(f'DEVICE {o["id"]} {p.get("device.description")} [{p.get("api.bluez5.address")}] profil actif={cur}')
        for e in pr.get("EnumProfile") or []:
            print(f'    profil {e.get("index"):>2} {e.get("name"):<28} dispo={e.get("available")} {e.get("description")}')
    if o["type"].endswith(":Node") and str(p.get("node.name", "")).startswith("bluez_"):
        lat = [x["latencyOffsetNsec"] for x in pr.get("Props") or [] if isinstance(x, dict) and "latencyOffsetNsec" in x]
        print(f'NODE   {o["id"]} {p.get("node.name")} class={p.get("media.class")} codec={p.get("api.bluez5.codec")} '
              f'device.id={p.get("device.id")} latencyOffsetNsec={lat or "ABSENT"}')
PY

section "Latences (paramètre Latency des ports)"
# Pour chaque casque et chaque flux CouchAudio : la latence que PipeWire
# connaît, dans les deux sens. C'est elle que la compensation du mode Film
# utilise. Quantum = taille de bloc courante (clock.quantum ci-dessous).
t pw-metadata -n settings 0 clock.quantum | grep -o "value:'[^']*'" | sed 's/^/clock.quantum /'
python3 -I - "$dump" <<'PY'
import json, sys
objs = json.load(open(sys.argv[1]))
nodes = {o["id"]: (o.get("info") or {}).get("props") or {} for o in objs if o["type"].endswith(":Node")}
for o in objs:
    if not o["type"].endswith(":Port"):
        continue
    i = o.get("info") or {}
    node = nodes.get((i.get("props") or {}).get("node.id"), {})
    name = str(node.get("node.name", ""))
    keep = (name.startswith("bluez_output") and i.get("direction") == "input") or \
           (name.startswith("output.decky_couchaudio") and i.get("direction") == "output")
    port = (i.get("props") or {}).get("port.name", "")
    if not keep or not port.endswith("FL"):
        continue
    for lat in i.get("params", {}).get("Latency") or []:
        print(f"  {name:<48} {lat.get('direction'):<6} quantum={lat.get('minQuantum')}..{lat.get('maxQuantum')} "
              f"rate={lat.get('minRate')}..{lat.get('maxRate')} ns={lat.get('minNs')}..{lat.get('maxNs')}")
PY

section "Journal CouchAudio (compensation appliquée, 30 dernières lignes utiles)"
log="$HOME/homebrew/logs/CouchAudio/pipewire.log"
if [ -r "$log" ]; then
  grep -hE 'compensation|on demand|error|warn' "$log" | tail -30
else
  echo "(pas de journal : CouchAudio n'a jamais été activé ?)"
fi

section "WirePlumber / BlueZ : changements de codec (30 dernières minutes)"
t journalctl --user -u wireplumber -u pipewire --since "-30min" --no-pager | grep -iE 'codec|endpoint|a2dp' | tail -20
t journalctl -u bluetooth --since "-30min" --no-pager | grep -iE 'a2dp|avdtp|codec|configur' | tail -10

section "Micros : qui enregistre ? (déclenche le mode appel HFP)"
echo "bascule auto vers HFP : $(t wpctl settings bluetooth.autoswitch-to-headset-profile | tr -d '\n')"
python3 -I - "$dump" <<'PY'
import json, sys
objs = json.load(open(sys.argv[1]))
nodes = {o["id"]: (o.get("info") or {}).get("props") or {} for o in objs if o["type"].endswith(":Node")}
for o in objs:
    if o["type"].endswith(":Link"):
        i = o["info"]; src = nodes.get(i["output-node-id"], {}); dst = nodes.get(i["input-node-id"], {})
        if str(dst.get("media.class", "")).startswith("Stream/Input/Audio") and not str(dst.get("media.class")).endswith("Internal"):
            app = dst.get("application.name") or dst.get("node.name")
            print(f"  {app} ← {src.get('node.name')}")
PY

section "Sortie CouchAudio"
python3 -I - "$dump" <<'PY'
import json, sys
for o in json.load(open(sys.argv[1])):
    p = (o.get("info") or {}).get("props") or {}
    if "decky_couchaudio" in str(p.get("node.name", "")):
        print(f"  {o['id']} {p.get('node.name')} ({p.get('media.class')})")
PY

section "Sortie par défaut"
t pw-metadata -n default 0 default.configured.audio.sink | grep update

section "Veille et batterie"
# Une console qui se vide en veille est en général restée éveillée écran
# noir : réveillée par un appareil (souvent Bluetooth), ou veille refusée.
# Si elle s'est éteinte batterie vide, la trace est dans le journal du
# démarrage PRÉCÉDENT : on lit donc aussi les deux d'avant.
for b in /sys/class/power_supply/BAT*; do
  [ -d "$b" ] || continue
  echo "--- batterie $(basename "$b")"
  for f in status capacity energy_now energy_full energy_full_design charge_now charge_full charge_full_design cycle_count; do
    [ -r "$b/$f" ] && printf '  %-19s %s\n' "$f" "$(cat "$b/$f" 2>/dev/null)"
  done
done
echo "--- type de veille (entre crochets : celui utilisé) : $(cat /sys/power/mem_sleep 2>/dev/null)"
echo "--- bilan des mises en veille depuis le démarrage actuel"
for f in success fail failed_freeze failed_suspend last_failed_dev last_failed_step; do
  [ -r "/sys/power/suspend_stats/$f" ] && printf '  %-17s %s\n' "$f" "$(cat "/sys/power/suspend_stats/$f")"
done
echo "--- appareils qui ont réveillé la console depuis le démarrage actuel"
for w in /sys/class/wakeup/wakeup*; do
  n="$(cat "$w/wakeup_count" 2>/dev/null)" || continue
  [ "${n:-0}" -gt 0 ] 2>/dev/null || continue
  printf '  %5s réveil(s)  %s (%s)\n' "$n" "$(cat "$w/name")" "$(basename "$(readlink -f "$w/device")")"
done | sort -rn | head -15
for h in /sys/class/bluetooth/hci*; do
  [ -r "$h/device/power/wakeup" ] && echo "  réveil par le Bluetooth ($(basename "$h")) : $(cat "$h/device/power/wakeup")"
done
echo "--- programmes qui bloquent ou retardent la veille"
t systemd-inhibit --list --no-pager
echo "--- démarrages récents"
timeout 10 journalctl --list-boots --no-pager </dev/null 2>/dev/null | tail -4
if [ -z "$(timeout 10 journalctl -k -b 0 -n 1 -q --no-pager </dev/null 2>/dev/null)" ]; then
  echo "(journal système illisible pour cet utilisateur : sections suivantes vides)"
fi
for b in -2 -1 0; do
  echo "--- veilles, réveils, extinction : démarrage $b (0 = l'actuel)"
  timeout 20 journalctl -b "$b" -q --no-pager -o short-iso </dev/null 2>/dev/null \
    | grep -E 'PM: suspend (entry|exit)|sleep operation|Freezing .*(fail|abort)|PM: .*[Ww]akeup|amd_pmc|[Bb]attery.*(low|critical)|Power key pressed|System is (powering|rebooting)|Reached target .*(Sleep|Suspend|System Shutdown)' \
    | tail -n 40
  echo "  … dernières lignes de ce démarrage :"
  timeout 20 journalctl -b "$b" -q --no-pager -o short-iso -n 3 </dev/null 2>/dev/null | cut -c1-160 | sed 's/^/  /'
done
echo "--- historique de charge enregistré par upower (dernières mesures)"
python3 -I - <<'PY'
import glob, os, time
files = sorted(glob.glob("/var/lib/upower/history-charge-*.dat"), key=os.path.getmtime)
# upower tient aussi un historique par appareil Bluetooth (casques, manettes) :
# on cherche celui de la batterie de la console grâce à son nom de modèle.
models = []
for f in glob.glob("/sys/class/power_supply/BAT*/model_name"):
    try:
        models.append(open(f).read().strip().replace(" ", "_"))
    except OSError:
        pass
console = [f for f in files if any(m and m in os.path.basename(f) for m in models)]
if not files:
    print("  (pas d'historique upower)")
for path in console or files[-3:]:
    try:
        lines = open(path).read().split("\n")
    except OSError:
        continue
    print(f"  {os.path.basename(path)}")
    for line in [x for x in lines if x.strip()][-25:]:
        ts, value, state = (line.split("\t") + ["", ""])[:3]
        try:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts)))
        except ValueError:
            continue
        print(f"    {when}  {value:>5} %  {state}")
PY

echo
echo "Fin du diagnostic."
