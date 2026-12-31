// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026 8ctet
//
// Traductions de l'interface. Anglais par défaut, français si Steam est en
// français. Pour ajouter une langue : un nouveau bloc dans STRINGS, et sa
// détection dans detectLang().

type Lang = "en" | "fr";

// L'anglais est la référence : il définit la liste des clés.
const EN = {
  loading: "Loading…",
  "status.disabled": "Disabled",
  "status.auto_off": "Turned off: {name} disconnected",
  "status.starting": "Starting…",
  "status.no_headset": "Tick at least one headset below",
  "status.active": "“CouchAudio” output active",
  enable: "Enable CouchAudio",
  mode: "Mode",
  "mode.film": "🎬 Movie (synced)",
  "mode.game": "🎮 Game (low latency)",
  "mode.film.help": "Headsets are aligned on the slowest one, and video is delayed to match (compatible players).",
  "mode.game.help": "Each headset plays as early as possible. Headsets may be slightly out of sync.",
  headsets: "Headsets",
  "headsets.none": "No headset",
  "headsets.none.help": "Pair and connect your headsets in Settings → Bluetooth.",
  "headset.absent": "Disconnected",
  "headset.hfp": "Call mode (HFP): only one headset at a time in this mode",
  "headset.streaming": "🔊 Receiving sound · {codec}",
  "headset.connected": "Connected · {codec}",
  "headset.profile": "↳ Profile / codec",
  "offset.label": "↳ Latency correction",
  "offset.help": "+ if this headset lags behind the video, − if it is ahead.",
  "synctest.start": "▶ Sync test (clicks, 15 s)",
  "synctest.stop": "■ Stop the test",
  "synctest.help": "Listen to two headsets at once (one earbud + one ear cup): adjust the sliders until you hear one click instead of two.",
  "synctest.unavailable": "Enable CouchAudio and tick a headset to run the test.",
  advanced: "Advanced view",
  "codec.in_use": "used by {name}",
  "codec.swap": "⇄ swap with {name}",
  "codec.in_use.toast": "{codec} is not available: {name} uses it and can't take this headset's codec in exchange.",
  "headset.latency": "{ms} ms reported",
  tips: "Tips",
  "tips.body": "Use 5 GHz Wi-Fi: Bluetooth shares its antenna with 2.4 GHz Wi-Fi. For stable audio, CouchAudio is limited to two headsets. Two headsets can't share the same codec.",
  "auto_off.toast": "{name} disconnected: CouchAudio turned off",
  "note.hfp_fix": "Call mode detected: switching back to music mode…",
  "note.codec_fix": "Unstable codec: switching to SBC or AAC…",
  "note.codec_swap": "Swapping codecs…",
  "note.a2dp_reconnect": "Music channel closed: A2DP reconnection requested…",
  "error.pipewire_unreachable": "PipeWire unreachable: {detail}",
  "error.profile_failed": "Could not change the profile of {detail}",
  "error.start_failed": "The combined output did not start (see pipewire.log).",
  "error.crash_loop": "The combined output keeps crashing (see pipewire.log).",
  "error.swap_failed": "Codec swap failed for {detail}",
};

export type Key = keyof typeof EN;

// Record<Key, string> : TypeScript refuse de compiler si une clé manque ou
// est en trop. Impossible d'oublier une traduction.
const FR: Record<Key, string> = {
  loading: "Chargement…",
  "status.disabled": "Désactivé",
  "status.auto_off": "Désactivé : {name} s'est déconnecté",
  "status.starting": "Démarrage…",
  "status.no_headset": "Coche au moins un casque ci-dessous",
  "status.active": "Sortie « CouchAudio » active",
  enable: "Activer CouchAudio",
  mode: "Mode",
  "mode.film": "🎬 Film (synchro)",
  "mode.game": "🎮 Jeu (latence min.)",
  "mode.film.help": "Les casques sont calés sur le plus lent, et l'image est retardée d'autant (lecteurs compatibles).",
  "mode.game.help": "Chaque casque joue le plus tôt possible. Petit décalage possible entre les casques.",
  headsets: "Casques",
  "headsets.none": "Aucun casque",
  "headsets.none.help": "Appaire et connecte tes casques dans Paramètres → Bluetooth.",
  "headset.absent": "Déconnecté",
  "headset.hfp": "Mode appel (HFP) : un seul casque à la fois dans ce mode",
  "headset.streaming": "🔊 Reçoit le son · {codec}",
  "headset.connected": "Connecté · {codec}",
  "headset.profile": "↳ Profil / codec",
  "offset.label": "↳ Correction de latence",
  "offset.help": "+ si ce casque est en retard sur l'image, − s'il est en avance.",
  "synctest.start": "▶ Test de synchro (clics, 15 s)",
  "synctest.stop": "■ Arrêter le test",
  "synctest.help": "Écoute deux casques à la fois (un écouteur + un côté du casque) : règle les curseurs jusqu'à n'entendre qu'un clic au lieu de deux.",
  "synctest.unavailable": "Active CouchAudio et coche un casque pour lancer le test.",
  advanced: "Vue avancée",
  "codec.in_use": "utilisé par {name}",
  "codec.swap": "⇄ échanger avec {name}",
  "codec.in_use.toast": "{codec} n'est pas disponible : {name} l'utilise et ne peut pas prendre le codec de ce casque en échange.",
  "headset.latency": "{ms} ms annoncés",
  tips: "Conseils",
  "tips.body": "Mets le Wi-Fi en 5 GHz : le Bluetooth partage l'antenne avec le Wi-Fi 2,4 GHz. Pour un son stable, CouchAudio se limite à deux casques. Deux casques ne peuvent partager un même codec.",
  "auto_off.toast": "{name} s'est déconnecté : CouchAudio est désactivé",
  "note.hfp_fix": "Mode appel détecté : retour en mode musique…",
  "note.codec_fix": "Codec instable : passage en SBC ou AAC…",
  "note.codec_swap": "Échange de codecs en cours…",
  "note.a2dp_reconnect": "Canal musique fermé : reconnexion A2DP demandée…",
  "error.pipewire_unreachable": "PipeWire inaccessible : {detail}",
  "error.profile_failed": "Impossible de changer le profil de {detail}",
  "error.start_failed": "La sortie combinée n'a pas démarré (voir pipewire.log).",
  "error.crash_loop": "La sortie combinée plante en boucle (voir pipewire.log).",
  "error.swap_failed": "L'échange de codecs a échoué ({detail})",
};

const STRINGS: Record<Lang, Record<Key, string>> = { en: EN, fr: FR };

function detectLang(): Lang {
  // Steam range ses langues dans LocalizationManager (« french », « english »…).
  // navigator.language (« fr-FR ») sert de secours.
  const candidates = [window.LocalizationManager?.m_rgLocalesToUse?.[0], navigator.language];
  return candidates.some((c) => typeof c === "string" && c.toLowerCase().startsWith("fr")) ? "fr" : "en";
}

const lang = detectLang();

/** Texte traduit ; {nom} est remplacé par vars.nom. Clé inconnue : la clé elle-même. */
export function t(key: Key | string, vars: Record<string, string> = {}): string {
  const text = (STRINGS[lang] as Record<string, string>)[key] ?? (EN as Record<string, string>)[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name: string) => vars[name] ?? "");
}
