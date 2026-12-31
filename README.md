# CouchAudio

![CouchAudio](assets/couchaudio.jpg)

**English** · [Français](README.fr.md)

A [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin for the
Steam Deck that plays sound on **two Bluetooth headphones at once**: watch a
movie together, or play side by side on the couch.

- **🎬 Movie mode**: every headset is aligned on the slowest one, and the total
  latency is reported to video players so they delay the picture to match.
- **🎮 Game mode**: each headset plays as early as possible, for the lowest latency.

## Features

- Add or remove a headset at any time **without interrupting playback**.
- Per-headset **latency correction** slider (Movie mode).
- **Sync test** (in *Advanced view*): plays a click every half second in all
  headsets. Listen to two headsets at once and adjust the sliders until you hear
  one click instead of two.
- Per-headset **codec** choice (SBC, AAC…). Picking the codec the other headset
  uses **swaps** their codecs.
- **Turns itself off** when a ticked headset disconnects, and the sound goes back
  to the previous output.
- Keeps headsets in music mode: Bluetooth "call mode" (HFP) only allows one
  headset at a time, so CouchAudio prevents it while active.
- Nothing is written to system files: disable the plugin and the Deck is back
  to its original audio setup.
- English and French interface (follows the Steam language).

## Installation

CouchAudio is not on the Decky store yet. To install it from a ZIP file:

1. Decky → ⚙️ Settings → General → enable **Developer mode**.
2. Copy `CouchAudio.zip` to the Deck (USB stick, download in Desktop mode…).
3. Decky → ⚙️ → Developer → **Install plugin from ZIP file**.

## Usage

1. Pair and connect your headsets in Steam's **Settings → Bluetooth**.
2. Open the Quick Access menu (`…`) → CouchAudio, enable it and tick your headsets.
3. CouchAudio becomes the default audio output: everything plays in all headsets.

### Getting the best sync

- **Calibrate with the sync test** (Movie mode): headsets often report a latency
  that is off by a few tens of milliseconds, which misleads the automatic
  alignment. Start the test (*Advanced view*), then move the slider of the headset that lags (`+`)
  until the clicks merge. Each headset shows the latency it reports, and the
  correction is remembered per headset.
- **Switch Wi-Fi to 5 GHz**: Bluetooth shares its antenna with 2.4 GHz Wi-Fi.

## How it works

```
 Game / Movie ──► [ "CouchAudio" output ] ──┬──► 🎧 headset A
                   PipeWire combine-stream  └──► 🎧 headset B
```

- The Python backend starts `pipewire -c couchaudio.conf`: a PipeWire *client*
  that publishes a virtual output using the `combine-stream` module.
- Headsets are attached **on demand** (`combine.on-demand-streams`): one key per
  headset in PipeWire's `default` metadata. Ticking or unticking a headset adds or
  removes its stream without recreating the output.
- Movie mode enables `combine.latency-compensate`: faster headsets are delayed to
  match the slowest one. The slider adjusts the latency each headset reports
  (`latencyOffsetNsec`), which shifts that alignment.
- Every 3 seconds, the backend reconciles the wanted state (settings) with the
  real one (`pw-dump`), and fixes only the difference.

## Known limitations

- **One codec per headset**: PipeWire has one A2DP endpoint per codec, and an
  endpoint serves one headset at a time. With two SBC/AAC headsets, one uses SBC
  and the other AAC. Picking the other headset's codec swaps them: the music
  channel of the first headset closes for a few seconds to free its endpoint.
- **No SBC-XQ**: it shares SBC's endpoint (so it adds no codec), and its higher
  bitrate made the sound unstable with two headsets.
- **Latency**: classic Bluetooth (A2DP) adds roughly 100 to 250 ms, depending on
  the headset. Game mode keeps it as low as the headsets allow.
- **Two headsets max**: most headsets only know SBC and AAC, so a third one
  would have no free codec. And all headsets share the Deck's single radio.
- **Movie mode A/V sync** depends on the player: it must honour the latency
  reported by PipeWire (mpv, Kodi and web browsers do).
- **Switching mode** recreates the output: playback may pause for a second.

## Troubleshooting

Run the diagnostic script in Desktop mode (Konsole), with your headsets connected:

```bash
bash ~/homebrew/plugins/CouchAudio/tools/diagnostic.sh > ~/diag.txt
```

It only reads the system state, and it does not modify anything. The report
contains the Bluetooth addresses of your devices.

**Battery empty after sleep?** Run the same script right after turning the Deck
back on. Its "Veille et batterie" (sleep and battery) section reads the journal
of the previous boot: when the Deck went to sleep, what woke it up, and when it
shut down.

## Development

```bash
pnpm install
pnpm run build          # → dist/index.js
pnpm test               # backend tests
bash tools/package.sh   # build + tests + out/CouchAudio.zip
```

| File                                 | Role                                             |
|--------------------------------------|--------------------------------------------------|
| `src/index.tsx`                      | User interface (Quick Access menu)               |
| `src/i18n.ts`                        | Translations (English, French)                   |
| `main.py`                            | Backend: settings, reconciliation, life cycle    |
| `py_modules/couchaudio/conf.py`      | PipeWire configuration generator                 |
| `py_modules/couchaudio/pipewire.py`  | Reads PipeWire state and acts on it              |
| `py_modules/couchaudio/synctest.py`  | Click sound for the sync test                    |
| `tools/diagnostic.sh`                | Diagnostic script to run on the Deck             |
| `tools/package.sh`                   | Build + tests + installable ZIP                  |

Code comments are written in French.

## License

BSD 3-Clause © 2026 8ctet
