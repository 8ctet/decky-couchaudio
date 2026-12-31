# CouchAudio

![CouchAudio](assets/couchaudio.jpg)

[English](README.md) · **Français**

Un plugin [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) pour
le Steam Deck qui envoie le son à **deux casques Bluetooth en même temps** :
regarder un film à deux, ou jouer côte à côte sur le canapé.

- **🎬 Mode Film** : les casques sont alignés sur le plus lent, et la latence
  totale est annoncée aux lecteurs vidéo pour qu'ils retardent l'image d'autant.
- **🎮 Mode Jeu** : chaque casque joue le plus tôt possible, pour une latence minimale.

## Fonctionnalités

- Ajouter ou retirer un casque à tout moment **sans couper la lecture**.
- Un curseur de **correction de latence** par casque (mode Film).
- Un **test de synchro** (dans la *Vue avancée*) : un clic toutes les
  demi-secondes dans tous les casques. On écoute deux casques à la fois et on
  règle les curseurs jusqu'à n'entendre qu'un clic au lieu de deux.
- Le choix du **codec** par casque (SBC, AAC…). Choisir le codec de l'autre
  casque **échange** leurs codecs.
- **Désactivation automatique** quand un casque coché se déconnecte : le son
  revient sur la sortie d'avant.
- Les casques restent en mode musique : le « mode appel » du Bluetooth (HFP)
  ne permet qu'un seul casque à la fois, donc CouchAudio l'empêche tant qu'il est actif.
- Rien n'est écrit dans les fichiers système : on désactive le plugin, et le
  Deck retrouve sa configuration audio d'origine.
- Interface en anglais et en français (suit la langue de Steam).

## Installation

CouchAudio n'est pas encore dans le store Decky. Pour l'installer depuis un ZIP :

1. Decky → ⚙️ Paramètres → Général → activer le **Mode développeur**.
2. Copier `CouchAudio.zip` sur le Deck (clé USB, téléchargement en mode Bureau…).
3. Decky → ⚙️ → Développeur → **Installer un plugin depuis un ZIP**.

## Utilisation

1. Appairer et connecter les casques dans **Paramètres → Bluetooth** de Steam.
2. Ouvrir le menu d'accès rapide (`…`) → CouchAudio, l'activer et cocher les casques.
3. CouchAudio devient la sortie audio par défaut : tout le son part dans tous les casques.

### Obtenir la meilleure synchro

- **Calibrer avec le test de synchro** (mode Film) : les casques annoncent souvent
  une latence fausse de quelques dizaines de millisecondes, ce qui trompe
  l'alignement automatique. Lancer le test (*Vue avancée*), puis monter le curseur (`+`) du casque
  en retard jusqu'à ce que les clics se confondent. Chaque casque affiche la
  latence qu'il annonce, et la correction est mémorisée par casque.
- **Passer le Wi-Fi en 5 GHz** : le Bluetooth partage son antenne avec le Wi-Fi 2,4 GHz.

## Fonctionnement

```
 Jeu / Film ──► [ sortie « CouchAudio » ] ──┬──► 🎧 casque A
                 PipeWire combine-stream    └──► 🎧 casque B
```

- Le backend Python lance `pipewire -c couchaudio.conf` : un *client* PipeWire
  qui publie une sortie virtuelle grâce au module `combine-stream`.
- Les casques sont branchés **à la demande** (`combine.on-demand-streams`) : une
  clé par casque dans la metadata `default` de PipeWire. Cocher ou décocher un
  casque ajoute ou retire son flux, sans recréer la sortie.
- Le mode Film active `combine.latency-compensate` : les casques rapides sont
  retardés pour se caler sur le plus lent. Le curseur ajuste la latence annoncée
  par chaque casque (`latencyOffsetNsec`), ce qui décale cet alignement.
- Toutes les 3 secondes, le backend compare l'état voulu (les réglages) à l'état
  réel (`pw-dump`), et corrige uniquement la différence.

## Limites connues

- **Un codec par casque** : PipeWire a un point d'entrée A2DP par codec, et un
  point d'entrée ne sert qu'à un casque à la fois. Avec deux casques SBC/AAC,
  l'un est en SBC et l'autre en AAC. Choisir le codec de l'autre casque les
  échange : le canal musique du premier se ferme quelques secondes pour libérer
  son point d'entrée.
- **Pas de SBC-XQ** : il partage le point d'entrée de SBC (il n'ajoute donc aucun
  codec), et son débit plus élevé rendait le son instable avec deux casques.
- **Latence** : le Bluetooth classique (A2DP) ajoute environ 100 à 250 ms selon
  le casque. Le mode Jeu la garde aussi basse que les casques le permettent.
- **Deux casques maximum** : la plupart des casques ne connaissent que SBC et
  AAC, un troisième n'aurait donc plus de codec libre. Et tous les casques se
  partagent l'unique radio du Deck.
- **Synchro image/son en mode Film** : elle dépend du lecteur, qui doit tenir
  compte de la latence annoncée par PipeWire (c'est le cas de mpv, Kodi et des
  navigateurs).
- **Changer de mode** recrée la sortie : la lecture peut se mettre en pause une seconde.

## Dépannage

Lancer le script de diagnostic en mode Bureau (Konsole), casques connectés :

```bash
bash ~/homebrew/plugins/CouchAudio/tools/diagnostic.sh > ~/diag.txt
```

Il ne fait que lire l'état du système et ne modifie rien. Le rapport contient
les adresses Bluetooth de tes appareils.

**Batterie vide après une mise en veille ?** Lancer le même script juste après
avoir rallumé le Deck. Sa section « Veille et batterie » lit le journal du
démarrage précédent : quand le Deck s'est mis en veille, ce qui l'a réveillé,
et quand il s'est éteint.

## Développement

```bash
pnpm install
pnpm run build          # → dist/index.js
pnpm test               # tests du backend
bash tools/package.sh   # build + tests + out/CouchAudio.zip
```

| Fichier                              | Rôle                                               |
|--------------------------------------|----------------------------------------------------|
| `src/index.tsx`                      | Interface (menu d'accès rapide)                    |
| `src/i18n.ts`                        | Traductions (anglais, français)                    |
| `main.py`                            | Backend : réglages, réconciliation, cycle de vie   |
| `py_modules/couchaudio/conf.py`      | Génération de la config PipeWire                   |
| `py_modules/couchaudio/pipewire.py`  | Lecture de l'état de PipeWire et actions           |
| `py_modules/couchaudio/synctest.py`  | Son de clics pour le test de synchro               |
| `tools/diagnostic.sh`                | Diagnostic à lancer sur le Deck                    |
| `tools/package.sh`                   | Build + tests + ZIP installable                    |

## Licence

BSD 3-Clause © 2026 8ctet
