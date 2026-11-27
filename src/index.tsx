import {
  ButtonItem,
  Router,
  DialogButton,
  DropdownItem,
  Field,
  Focusable,
  PanelSection,
  PanelSectionRow,
  SliderField,
  ToggleField,
  staticClasses,
} from "@decky/ui";
import { callable, definePlugin } from "@decky/api";
import { useEffect, useRef, useState } from "react";
import { MdOutlineSpaceBar } from "react-icons/md";

type Settings = {
  enabled: boolean;
  opacity: number;
  radius: number;
  scale: number;
  offset_y: number;
  position: "left" | "center" | "right";
  bg_color: string;
  text_color: string;
  accent_color: string;
  multicolor: boolean;
  show_fps: boolean;
  show_fg: boolean;
  fg_multiplier: number;
  show_tdp: boolean;
  show_tdp_cap: boolean;
  show_battery: boolean;
  show_battery_time: boolean;
  show_clock: boolean;
  clock_24h: boolean;
  show_in_system: boolean;
};

const getSettings = callable<[], Settings>("get_settings");
const setSettings = callable<[patch: Partial<Settings>], Settings>("set_settings");
const resetSettings = callable<[], Settings>("reset_settings");
const setInGame = callable<[inGame: boolean], void>("set_in_game");
const getStatus = callable<[], { running: boolean; python: string | null }>("get_status");

const BG_COLORS = ["#0b0f17", "#000000", "#23262e", "#1b2838", "#2a1f3d", "#10261c"];
const ACCENT_COLORS = ["#1a9fff", "#3ddc84", "#ffb84d", "#ff5c8a", "#c38bff", "#ffffff"];
const TEXT_COLORS = ["#ffffff", "#dcdedf", "#b8bcbf", "#ffe9b0"];
const SECTION_COLORS = { fps: "#3ddc84", fg: "#c38bff", tdp: "#1a9fff", bat: "#ffd25a", clock: "#9fb3c8" };

// ---------------------------------------------------------------- Steam-style colour swatches

function Swatches(props: { label: string; colors: string[]; value: string; onChange: (c: string) => void }) {
  return (
    <Field label={props.label} childrenLayout="below" bottomSeparator="standard">
      <Focusable style={{ display: "flex", gap: "8px", flexWrap: "wrap" }} flow-children="horizontal">
        {props.colors.map((c) => {
          const selected = c.toLowerCase() === props.value.toLowerCase();
          return (
            <DialogButton
              key={c}
              onClick={() => props.onChange(c)}
              style={{
                minWidth: 0,
                width: "36px",
                height: "36px",
                padding: 0,
                borderRadius: "50%",
                background: c,
                boxShadow: selected ? "0 0 0 3px #1a9fff, inset 0 0 0 2px #0e141b" : "inset 0 0 0 1px rgba(255,255,255,0.25)",
              }}
            />
          );
        })}
      </Focusable>
    </Field>
  );
}

// ---------------------------------------------------------------- live preview (mirrors the overlay drawing)

function hexA(hex: string, alpha: number) {
  const h = hex.replace("#", "");
  const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}

function Preview({ s }: { s: Settings }) {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 10000);
    return () => clearInterval(t);
  }, []);
  const lab = (key: keyof typeof SECTION_COLORS) => ({
    color: s.multicolor ? SECTION_COLORS[key] : s.accent_color,
    fontWeight: 700,
    fontSize: "11px",
  });
  const val = { color: s.text_color, fontWeight: 700, fontSize: "13px" };
  const unit = { color: hexA(s.text_color, 0.75), fontSize: "9px", verticalAlign: "super" as const, fontWeight: 700 };
  const fg = s.fg_multiplier > 1 && s.show_fg;
  const hh = now.getHours(), mm = String(now.getMinutes()).padStart(2, "0");
  const clock = s.clock_24h ? `${String(hh).padStart(2, "0")}:${mm}` : `${hh % 12 || 12}:${mm}`;

  return (
    <div style={{ display: "flex", justifyContent: "center", padding: "6px 0" }}>
      <div
        style={{
          display: s.enabled ? "flex" : "none",
          alignItems: "center",
          gap: "12px",
          padding: "6px 12px",
          background: hexA(s.bg_color, s.opacity / 100),
          borderRadius: `${Math.min(s.radius, 15)}px`,
          whiteSpace: "nowrap",
          border: "1px solid rgba(255,255,255,0.06)",
        }}
      >
        {s.show_fps && (
          <span>
            <span style={lab("fps")}>FPS </span>
            <span style={val}>{fg ? 48 : 96}</span>
            {fg && (
              <>
                <span style={lab("fg")}> FG </span>
                <span style={val}>96</span>
                <span style={unit}>{s.fg_multiplier}x</span>
              </>
            )}
          </span>
        )}
        {s.show_tdp && (
          <span>
            <span style={lab("tdp")}>TDP </span>
            <span style={val}>11.4</span>
            <span style={unit}>{s.show_tdp_cap ? "/15W" : "W"}</span>
          </span>
        )}
        {s.show_battery && (
          <span>
            <span style={{ ...lab("bat"), fontSize: "12px" }}>▮ </span>
            <span style={val}>78</span>
            <span style={unit}>%</span>
            {s.show_battery_time && <> <span style={val}>2:14</span><span style={unit}>h</span></>}
          </span>
        )}
        {s.show_clock && <span style={val}>{clock}</span>}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- panel

function Content() {
  const [s, setS] = useState<Settings | null>(null);
  const [running, setRunning] = useState<boolean | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const pending = useRef<Partial<Settings>>({});
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    getSettings().then(setS).catch((e) => setErr(String(e)));
    getStatus().then((st) => setRunning(st.running));
  }, []);

  // Sliders fire many onChange events; update UI instantly, send to backend debounced.
  const update = (patch: Partial<Settings>) => {
    setS((prev) => (prev ? { ...prev, ...patch } : prev));
    pending.current = { ...pending.current, ...patch };
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      const p = pending.current;
      pending.current = {};
      setSettings(p);
    }, 120);
  };

  if (!s) return <PanelSection>{err ? `Backend nie odpowiada: ${err}` : "Ładowanie…"}</PanelSection>;

  return (
    <>
      <PanelSection>
        <PanelSectionRow>
          <ToggleField
            label="Pokaż notch"
            description={running === false ? "Proces nakładki nie działa – sprawdź logi Decky" : undefined}
            checked={s.enabled}
            onChange={(v) => update({ enabled: v })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Pokaż poza grą"
            description="Wyłączone: pasek widoczny tylko w trakcie gry"
            checked={s.show_in_system}
            onChange={(v) => update({ show_in_system: v })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <Preview s={s} />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Wygląd">
        <PanelSectionRow>
          <SliderField label="Przezroczystość tła" value={s.opacity} min={0} max={100} step={5}
            showValue valueSuffix="%" onChange={(v) => update({ opacity: v })} />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField label="Zaokrąglenie" value={s.radius} min={0} max={20} step={1}
            showValue valueSuffix=" px" onChange={(v) => update({ radius: v })} />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField label="Rozmiar" value={s.scale} min={60} max={160} step={5}
            showValue valueSuffix="%" onChange={(v) => update({ scale: v })} />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField label="Odstęp od góry" value={s.offset_y} min={0} max={60} step={1}
            showValue valueSuffix=" px" onChange={(v) => update({ offset_y: v })} />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="Pozycja"
            rgOptions={[
              { data: "left", label: "Lewo" },
              { data: "center", label: "Środek" },
              { data: "right", label: "Prawo" },
            ]}
            selectedOption={s.position}
            onChange={(o) => update({ position: o.data })}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Kolory">
        <PanelSectionRow>
          <Swatches label="Tło" colors={BG_COLORS} value={s.bg_color} onChange={(c) => update({ bg_color: c })} />
        </PanelSectionRow>
        <PanelSectionRow>
          <Swatches label="Tekst" colors={TEXT_COLORS} value={s.text_color} onChange={(c) => update({ text_color: c })} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField label="Kolorowe etykiety sekcji" description="Każda sekcja ma własny kolor, jak w MangoHud"
            checked={s.multicolor} onChange={(v) => update({ multicolor: v })} />
        </PanelSectionRow>
        {!s.multicolor && (
          <PanelSectionRow>
            <Swatches label="Akcent (etykiety)" colors={ACCENT_COLORS} value={s.accent_color}
              onChange={(c) => update({ accent_color: c })} />
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="Dane">
        <PanelSectionRow>
          <ToggleField label="FPS" checked={s.show_fps} onChange={(v) => update({ show_fps: v })} />
        </PanelSectionRow>
        {s.show_fps && (
          <>
            <PanelSectionRow>
              <DropdownItem
                label="Generowanie klatek"
                description="Auto: odczyt z decky-lsfg-vk. FSR 3 / DLSS FG: ustaw mnożnik ręcznie"
                rgOptions={[
                  { data: 0, label: "Auto (lsfg-vk)" },
                  { data: 1, label: "Wyłączone" },
                  { data: 2, label: "2x" },
                  { data: 3, label: "3x" },
                  { data: 4, label: "4x" },
                ]}
                selectedOption={s.fg_multiplier}
                onChange={(o) => update({ fg_multiplier: o.data })}
              />
            </PanelSectionRow>
            {s.fg_multiplier !== 1 && (
              <PanelSectionRow>
                <ToggleField label="Pokaż FPS bazowy i FG osobno" checked={s.show_fg}
                  onChange={(v) => update({ show_fg: v })} />
              </PanelSectionRow>
            )}
          </>
        )}
        <PanelSectionRow>
          <ToggleField label="TDP (pobór mocy APU)" checked={s.show_tdp} onChange={(v) => update({ show_tdp: v })} />
        </PanelSectionRow>
        {s.show_tdp && (
          <PanelSectionRow>
            <ToggleField label="Pokaż limit TDP" checked={s.show_tdp_cap} onChange={(v) => update({ show_tdp_cap: v })} />
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <ToggleField label="Bateria" checked={s.show_battery} onChange={(v) => update({ show_battery: v })} />
        </PanelSectionRow>
        {s.show_battery && (
          <PanelSectionRow>
            <ToggleField label="Pozostały czas" description="Do rozładowania lub do pełnego naładowania"
              checked={s.show_battery_time} onChange={(v) => update({ show_battery_time: v })} />
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <ToggleField label="Zegar" checked={s.show_clock} onChange={(v) => update({ show_clock: v })} />
        </PanelSectionRow>
        {s.show_clock && (
          <PanelSectionRow>
            <ToggleField label="Format 24h" checked={s.clock_24h} onChange={(v) => update({ clock_24h: v })} />
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => resetSettings().then(setS)}>
            Przywróć domyślne
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

export default definePlugin(() => {
  setInGame(!!Router.MainRunningApp);
  const lifetime = SteamClient.GameSessions.RegisterForAppLifetimeNotifications(() => {
    // Router updates slightly after the notification fires.
    setTimeout(() => setInGame(!!Router.MainRunningApp), 1000);
  });
  return {
  name: "Deck Notch",
  titleView: <div className={staticClasses.Title}>Deck Notch</div>,
  content: <Content />,
  icon: <MdOutlineSpaceBar />,
  onDismount() {
    lifetime.unregister();
  },
  };
});
