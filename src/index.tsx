// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026 8ctet
//
// Interface du plugin CouchAudio, affichée dans le menu d'accès rapide (« … »).
// Elle ne fait aucun travail audio : elle lit l'état du backend Python et lui
// envoie les choix de l'utilisateur.

import {
  ButtonItem,
  DropdownItem,
  Field,
  PanelSection,
  PanelSectionRow,
  SliderField,
  ToggleField,
  staticClasses,
  useQuickAccessVisible,
} from "@decky/ui";
import { addEventListener, callable, definePlugin, removeEventListener, toaster } from "@decky/api";
import { useCallback, useEffect, useRef, useState } from "react";
import { FaHeadphones } from "react-icons/fa";
import { t } from "./i18n";

// ---------------------------------------------------------------------------
// Types : miroir de ce que renvoie Plugin.get_state() côté Python
// ---------------------------------------------------------------------------

type Mode = "film" | "game";

interface Profile {
  index: number;
  name: string;
  description: string;
  codec: string | null;
  in_use_by: string | null; // autre casque qui occupe déjà ce codec
  swappable: boolean;       // occupé, mais les deux casques peuvent échanger
}

interface Headset {
  address: string;
  name: string;
  device_id: number;
  profiles: Profile[];
  active_profile: number | null;
  node_id: number | null; // null = pas de sortie audio active
  codec: string | null;
  latency_ms: number | null; // latence annoncée par le casque, sans notre correction
  present: boolean;   // false = casque coché mais déconnecté
  music: boolean;     // true = profil musique (A2DP / LE Audio), false = appel (HFP)
  streaming: boolean; // true = CouchAudio lui envoie le son
  note: string | null; // code d'état (hfp_fix, codec_swap…), traduit ici
}

// Le backend envoie un code d'erreur, l'interface le traduit (voir i18n.ts).
interface BackendError {
  code: string;
  detail: string | null;
}

interface State {
  enabled: boolean;
  mode: Mode;
  selected: string[];
  offsets_ms: Record<string, number>;
  headsets: Headset[];
  running: boolean;
  sync_test: boolean;
  error: BackendError | null;
  max_headsets: number;
  auto_off: string | null; // casque dont la déconnexion a désactivé CouchAudio
}

// callable<[arguments], retour>("nom_de_la_méthode_python")
const getState = callable<[], State>("get_state");
const setEnabled = callable<[enabled: boolean], State>("set_enabled");
const setMode = callable<[mode: Mode], State>("set_mode");
const setSelected = callable<[address: string, selected: boolean], State>("set_selected");
const setOffset = callable<[address: string, offsetMs: number], State>("set_offset");
const setProfile = callable<[address: string, profileIndex: number], State>("set_profile");
const startSyncTest = callable<[], State>("start_sync_test");
const stopSyncTest = callable<[], State>("stop_sync_test");

// « sbc » → « SBC », « aac_eld » → « AAC-ELD »
const codecLabel = (codec: string | null) => codec?.toUpperCase().replace("_", "-") ?? "?";

// Ligne d'état sous le nom d'un casque.
function describe(h: Headset): string {
  if (!h.present) return t("headset.absent");
  if (h.note) return `⏳ ${t(`note.${h.note}`)}`;
  if (!h.music) return t("headset.hfp");
  const base = t(h.streaming ? "headset.streaming" : "headset.connected", { codec: codecLabel(h.codec) });
  return h.latency_ms ? `${base} · ${t("headset.latency", { ms: String(h.latency_ms) })}` : base;
}

// ---------------------------------------------------------------------------
// Curseur de correction : on n'envoie la valeur qu'une fois le curseur lâché
// (400 ms sans mouvement), sinon on bombarderait le backend à chaque cran.
// ---------------------------------------------------------------------------

function OffsetSlider({ headset, initial, onDone }: {
  headset: Headset;
  initial: number;
  onDone: (s: State) => void;
}) {
  const [value, setValue] = useState(initial);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  return (
    <SliderField
      label={t("offset.label")}
      description={t("offset.help")}
      value={value}
      min={-200}
      max={500}
      step={10}
      resetValue={0}
      showValue
      valueSuffix=" ms"
      onChange={(v) => {
        setValue(v);
        window.clearTimeout(timer.current);
        timer.current = window.setTimeout(async () => {
          onDone(await setOffset(headset.address, v));
        }, 400);
      }}
    />
  );
}

// Libellé d'un codec dans le menu déroulant d'un casque.
function profileLabel(p: Profile): string {
  if (!p.in_use_by) return p.description;
  return `${p.description} — ${t(p.swappable ? "codec.swap" : "codec.in_use", { name: p.in_use_by })}`;
}

// Vue avancée ouverte ou non : gardé ici (hors du composant) pour survivre
// à la fermeture du menu, jusqu'au redémarrage de Steam.
let advancedOpen = false;

// ---------------------------------------------------------------------------
// Panneau principal
// ---------------------------------------------------------------------------

function Content() {
  const [state, setState] = useState<State | null>(null);
  const [busy, setBusy] = useState(false);
  const [advanced, setAdvanced] = useState(advancedOpen);
  // Le menu « … » fermé, Steam ne détruit pas ce panneau : sans ce test, il
  // interrogerait le backend toutes les 2 s tant que la console est allumée.
  const visible = useQuickAccessVisible();

  const refresh = useCallback(async () => {
    try {
      setState(await getState());
    } catch (e) {
      console.error("CouchAudio: get_state", e);
    }
  }, []);

  // Rafraîchissement toutes les 2 s tant que le panneau est visible, pour voir
  // les casques se connecter / se déconnecter.
  useEffect(() => {
    if (!visible) return;
    refresh();
    const id = window.setInterval(refresh, 2000);
    return () => window.clearInterval(id);
  }, [refresh, visible]);

  // Exécute une action du backend en bloquant les contrôles pendant ce temps
  // (relancer la sortie combinée prend environ une seconde).
  const act = async (fn: () => Promise<State>) => {
    setBusy(true);
    try {
      setState(await fn());
    } catch (e) {
      toaster.toast({ title: "CouchAudio", body: String(e) });
    } finally {
      setBusy(false);
    }
  };

  if (!state) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label={t("loading")} />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const status = state.error
    ? `⚠️ ${t(`error.${state.error.code}`, { detail: state.error.detail ?? "" })}`
    : !state.enabled
      ? state.auto_off ? t("status.auto_off", { name: state.auto_off }) : t("status.disabled")
      : !state.running
        ? t("status.starting")
        : state.selected.length === 0
          ? t("status.no_headset")
          : t("status.active");

  // Le test de synchro joue dans la sortie CouchAudio : il faut qu'elle tourne.
  const testReady = state.enabled && state.running && state.selected.length > 0;

  return (
    <>
      <PanelSection>
        <PanelSectionRow>
          <ToggleField
            label={t("enable")}
            description={status}
            checked={state.enabled}
            disabled={busy}
            onChange={(v) => act(() => setEnabled(v))}
          />
        </PanelSectionRow>
        {/* Titre, menu, puis description : deux lignes séparées. Dans un même
            Field, Steam range la description dans la colonne du titre, à côté
            du menu, et la tasse en colonne étroite. */}
        <PanelSectionRow>
          <DropdownItem
            label={t("mode")}
            layout="below"
            bottomSeparator="none"
            disabled={busy}
            selectedOption={state.mode}
            rgOptions={[
              { data: "film", label: t("mode.film") },
              { data: "game", label: t("mode.game") },
            ]}
            onChange={(opt) => act(() => setMode(opt.data as Mode))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <Field description={t(state.mode === "film" ? "mode.film.help" : "mode.game.help")} />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title={t("headsets")}>
        {state.headsets.length === 0 && (
          <PanelSectionRow>
            <Field
              label={t("headsets.none")}
              description={t("headsets.none.help")}
            />
          </PanelSectionRow>
        )}

        {state.headsets.map((h) => {
          const selected = state.selected.includes(h.address);
          const connected = h.present && h.node_id !== null;
          const full = !selected && state.selected.length >= state.max_headsets;
          return (
            <div key={h.address}>
              <PanelSectionRow>
                <ToggleField
                  label={h.name}
                  description={describe(h)}
                  checked={selected}
                  disabled={busy || full}
                  onChange={(v) => act(() => setSelected(h.address, v))}
                />
              </PanelSectionRow>

              {selected && h.profiles.length > 1 && (
                <PanelSectionRow>
                  <DropdownItem
                    label={t("headset.profile")}
                    disabled={busy}
                    selectedOption={h.active_profile}
                    rgOptions={h.profiles.map((p) => ({ data: p.index, label: profileLabel(p) }))}
                    onChange={(opt) => {
                      const p = h.profiles.find((x) => x.index === opt.data);
                      if (p?.in_use_by && !p.swappable) {
                        // Ni libre, ni échangeable : on explique au lieu d'échouer en silence.
                        toaster.toast({
                          title: "CouchAudio",
                          body: t("codec.in_use.toast", { codec: codecLabel(p.codec), name: p.in_use_by }),
                        });
                        return;
                      }
                      // Codec pris mais échangeable : le backend échange les deux casques.
                      act(() => setProfile(h.address, opt.data as number));
                    }}
                  />
                </PanelSectionRow>
              )}

              {selected && connected && h.music && state.mode === "film" && (
                <PanelSectionRow>
                  <OffsetSlider
                    headset={h}
                    initial={state.offsets_ms[h.address] ?? 0}
                    onDone={setState}
                  />
                </PanelSectionRow>
              )}
            </div>
          );
        })}
      </PanelSection>

      <PanelSection>
        <PanelSectionRow>
          <ToggleField
            label={t("advanced")}
            checked={advanced}
            onChange={(v) => {
              advancedOpen = v;
              setAdvanced(v);
            }}
          />
        </PanelSectionRow>
        {advanced && (
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              description={t(testReady ? "synctest.help" : "synctest.unavailable")}
              disabled={!testReady}
              onClick={() => act(() => (state.sync_test ? stopSyncTest() : startSyncTest()))}
            >
              {t(state.sync_test ? "synctest.stop" : "synctest.start")}
            </ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title={t("tips")}>
        <PanelSectionRow>
          <Field description={t("tips.body")} />
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

// Un casque coché s'est déconnecté et le backend a désactivé CouchAudio :
// on prévient, même si le menu « … » est fermé.
function onAutoOff(name: string) {
  toaster.toast({ title: "CouchAudio", body: t("auto_off.toast", { name }) });
}

export default definePlugin(() => {
  addEventListener<[string]>("auto_off", onAutoOff);
  return {
    name: "CouchAudio",
    titleView: <div className={staticClasses.Title}>CouchAudio</div>,
    content: <Content />,
    icon: <FaHeadphones />,
    onDismount() {
      removeEventListener("auto_off", onAutoOff);
    },
  };
});
