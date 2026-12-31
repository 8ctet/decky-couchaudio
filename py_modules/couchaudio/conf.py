# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 8ctet
"""Génération de la configuration PipeWire de la sortie combinée.

On produit un fichier lu par `pipewire -c <fichier>`. Le binaire `pipewire`
tourne alors comme un simple *client* (pas comme un second serveur) : il se
connecte au PipeWire de la session et y publie notre sortie virtuelle. C'est
la même technique que `pipewire -c filter-chain.conf`.

Les casques sont ajoutés « à la demande » (combine.on-demand-streams) : la
sortie est créée vide, puis on écrit une clé par casque dans la metadata
`default` de PipeWire. Ajouter/retirer un casque ne touche donc jamais à la
sortie elle-même, et les applications qui jouent dessus ne sont pas coupées.

    metadata "default", sujet = id de decky_couchaudio
      combine.on-demand-stream.AC_BF_…  = { target.object = "bluez_output.AC_BF_….1" }
      combine.on-demand-stream.3C_31_…  = { target.object = "bluez_output.3C_31_….1" }

    Appli ──► [decky_couchaudio] ──┬──► flux AC_BF_… ──► 🎧 Bose
               (combine-stream)    └──► flux 3C_31_… ──► 🎧 Buds
"""

from __future__ import annotations

import json

COMBINE_NODE_NAME = "decky_couchaudio"
ON_DEMAND_PREFIX = "combine.on-demand-stream."

MODE_FILM = "film"
MODE_GAME = "game"

# Quantum = taille du bloc audio traité à chaque cycle par PipeWire.
# 256 échantillons à 48 kHz ≈ 5,3 ms ; 1024 ≈ 21 ms (plus sûr contre les craquements).
QUANTUM = {
    MODE_FILM: "1024/48000",
    MODE_GAME: "256/48000",
}

# Nom affiché dans les menus de sortie audio (Steam, KDE…) : en anglais, car
# il est vu par tous les utilisateurs et le backend ne connaît pas leur langue.
DESCRIPTION = {
    MODE_FILM: "CouchAudio (Movie)",
    MODE_GAME: "CouchAudio (Game)",
}


def stream_id(address: str) -> str:
    """Identifiant du flux d'un casque : son adresse MAC (AA_BB_CC_DD_EE_FF)."""
    return address.upper().replace(":", "_")


def default_sink_name(address: str) -> str:
    """Nom habituel de la sortie audio d'un casque, quand on ne la voit pas encore."""
    return f"bluez_output.{stream_id(address)}.1"


def stream_value(target_node_name: str) -> dict:
    """Propriétés du flux qui alimente un casque.

    node.dont-fallback : si le casque disparaît, le flux reste débranché.
    Sans ça, WirePlumber le rebrancherait sur la sortie par défaut… qui est
    CouchAudio elle-même : une boucle où le son tourne en rond.
    """
    return {"target.object": target_node_name, "node.dont-fallback": True}


def _s(value: str) -> str:
    """Chaîne SPA-JSON (le format de config de PipeWire accepte le JSON)."""
    return json.dumps(value, ensure_ascii=False)


def build_conf(mode: str) -> str:
    """Construit le texte de configuration pour MODE_FILM ou MODE_GAME."""
    if mode not in QUANTUM:
        raise ValueError(f"mode inconnu : {mode}")

    # Film : on retarde les casques rapides pour les caler sur le plus lent.
    # Jeu  : chacun joue dès que possible (petit décalage entre casques accepté).
    compensate = "true" if mode == MODE_FILM else "false"
    quantum = QUANTUM[mode]

    # stream.rules = [ ] est indispensable : SANS règle, le module crée un flux
    # vers TOUTES les sorties audio (haut-parleurs compris).
    return f"""# Généré par le plugin Decky CouchAudio (8ctet) — ne pas modifier à la main.
# log.level 3 (info) : le module y écrit la compensation appliquée à chaque
# casque (« latency compensation samples:N »), précieux pour le diagnostic.
context.properties = {{
    log.level = 3
}}
context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}}
context.modules = [
    {{ name = libpipewire-module-rt
        args = {{ }}
        flags = [ ifexists nofail ]
    }}
    {{ name = libpipewire-module-protocol-native }}
    {{ name = libpipewire-module-client-node }}
    {{ name = libpipewire-module-adapter }}
    # Indispensable pour lire la metadata (flux à la demande) : sans lui,
    # le client ne sait pas « parler » Metadata et combine-stream plante.
    {{ name = libpipewire-module-metadata }}
    {{ name = libpipewire-module-combine-stream
        args = {{
            combine.mode = sink
            node.name = {_s(COMBINE_NODE_NAME)}
            node.description = {_s(DESCRIPTION[mode])}
            combine.latency-compensate = {compensate}
            combine.on-demand-streams = true
            combine.props = {{
                audio.position = [ FL FR ]
                node.latency = {_s(quantum)}
            }}
            stream.props = {{
                node.latency = {_s(quantum)}
            }}
            stream.rules = [ ]
        }}
    }}
]
"""
