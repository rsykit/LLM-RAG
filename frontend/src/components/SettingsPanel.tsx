import type { Settings } from "../api";

type Props = { settings: Settings; onChange: (s: Settings) => void };

const TOGGLES: { key: "use_filters" | "translate" | "grounded"; label: string }[] = [
  { key: "translate", label: "Translate query to Portuguese" },
  { key: "use_filters", label: "Metadata filters" },
  { key: "grounded", label: "Grounded prompt (cite / refuse)" },
];

export default function SettingsPanel({ settings, onChange }: Props) {
  return (
    <details className="settings">
      <summary>Retrieval settings</summary>
      <label className="row">
        <span>Reviews retrieved (k): {settings.k}</span>
        <input
          type="range"
          min={2}
          max={12}
          value={settings.k}
          onChange={(e) => onChange({ ...settings, k: Number(e.target.value) })}
        />
      </label>
      <label className="row check">
        <input
          type="checkbox"
          checked={settings.search_type === "mmr"}
          onChange={(e) => onChange({ ...settings, search_type: e.target.checked ? "mmr" : "similarity" })}
        />
        MMR (diverse results)
      </label>
      {TOGGLES.map(({ key, label }) => (
        <label key={key} className="row check">
          <input
            type="checkbox"
            checked={settings[key]}
            onChange={(e) => onChange({ ...settings, [key]: e.target.checked })}
          />
          {label}
        </label>
      ))}
    </details>
  );
}
