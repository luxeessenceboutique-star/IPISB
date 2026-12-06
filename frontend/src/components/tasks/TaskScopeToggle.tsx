import { User, Users } from "lucide-react";

export type TaskScope = "mine" | "all";

/** Admin (V2) uniquement : « Mes tâches » par défaut, « Toutes » pour superviser.
 *  Les autres rôles ne voient de toute façon que leurs tâches (filtré côté API). */
export function TaskScopeToggle({ value, onChange }: { value: TaskScope; onChange: (v: TaskScope) => void }) {
  return (
    <div className="seg-rail" role="tablist" aria-label="Tâches affichées" style={{ marginBottom: 0 }}>
      <button type="button" role="tab" aria-selected={value === "mine"} className={value === "mine" ? "seg-tab on" : "seg-tab"} onClick={() => onChange("mine")}>
        <User size={14} strokeWidth={1.8} /> Mes tâches
      </button>
      <button type="button" role="tab" aria-selected={value === "all"} className={value === "all" ? "seg-tab on" : "seg-tab"} onClick={() => onChange("all")}>
        <Users size={14} strokeWidth={1.8} /> Toutes
      </button>
    </div>
  );
}
