/* One search box over districts, schools, labs, vocational trainers and
   principals - for an org admin and a district manager, above the Master Data
   tabs. Typing waits for a pause (debounced) before asking the server
   (api/search.py); each result shows its name on the left and what it is - an
   icon and a word - on the right. Picking one opens it on its own list, its
   district / school already picked, the row highlighted. */
import { useEffect, useId, useRef, useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { Search, X } from "lucide-react";
import api from "../lib/api";
import Icon from "./Icon";
import { ALL } from "../lib/orgScope";
import { useOpenList } from "./PlaceAnalytics";

const DEBOUNCE_MS = 300;
const MIN_LENGTH = 2;

// what each kind is called, its icon, and the list it opens on
const KINDS = {
  district: { word: "District", icon: "districts", path: "/app/districts", key: "districts",
    scope: (r) => ({ state_id: r.state_id || ALL }) },
  school: { word: "School", icon: "schools", path: "/app/schools", key: "schools",
    scope: (r) => ({ district_id: r.district_id || ALL }) },
  lab: { word: "Lab", icon: "labs", path: "/app/labs", key: "labs", scope: (r) => placeOf(r) },
  trainer: { word: "VT", icon: "trainers", path: "/app/trainers", key: "trainers", scope: (r) => placeOf(r) },
  principal: { word: "Principal", icon: "principals", path: "/app/principals", key: "principals", scope: (r) => placeOf(r) },
};
const placeOf = (r) => (r.school_id ? { district_id: r.district_id, school_id: r.school_id } : { district_id: ALL, school_id: "" });

function useDebounced(value, ms) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export default function MasterSearch() {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const boxRef = useRef(null);
  const listId = useId();
  const openList = useOpenList();

  const term = useDebounced(text.trim(), DEBOUNCE_MS);
  const ready = term.length >= MIN_LENGTH;
  const q = useQuery({
    queryKey: ["search", term],
    queryFn: async () => (await api.get(`/search?q=${encodeURIComponent(term)}`)).data.results,
    enabled: ready,
    placeholderData: keepPreviousData,
    staleTime: 30000,
  });
  const results = ready ? q.data || [] : [];
  const waiting = text.trim().length >= MIN_LENGTH && (text.trim() !== term || q.isFetching);

  useEffect(() => { setActive(0); }, [term]);
  // a click anywhere else closes the list
  useEffect(() => {
    const away = (e) => { if (!boxRef.current?.contains(e.target)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, []);

  const pick = (r) => {
    const k = KINDS[r.kind];
    if (!k) return;
    setOpen(false);
    openList({ path: k.path, key: k.key, scope: k.scope(r), params: { focus: r.id, deleted: "active" } });
  };

  const onKey = (e) => {
    if (e.key === "Escape") { setOpen(false); return; }
    if (!results.length) return;
    if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); setActive((i) => (i + 1) % results.length); }
    if (e.key === "ArrowUp") { e.preventDefault(); setOpen(true); setActive((i) => (i - 1 + results.length) % results.length); }
    if (e.key === "Enter" && open) { e.preventDefault(); pick(results[active]); }
  };

  const showList = open && text.trim().length >= MIN_LENGTH;

  return (
    <div className="master-search" ref={boxRef}>
      <div className="search-wrap">
        <span className="search-ico"><Search size={15} /></span>
        <input
          className="input search"
          placeholder="Search districts, schools, labs, VTs, principals…"
          value={text}
          onChange={(e) => { setText(e.target.value); setOpen(true); }}
          onFocus={() => setOpen(true)}
          onKeyDown={onKey}
          role="combobox"
          aria-expanded={showList}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={showList && results[active] ? `${listId}-${active}` : undefined}
          aria-label="Search master data"
        />
        {text && <button type="button" className="search-clear" onClick={() => { setText(""); setOpen(false); }} aria-label="Clear search"><X size={14} /></button>}
      </div>

      {showList && (
        <ul className="master-results" id={listId} role="listbox" aria-label="Search results">
          {waiting && !results.length && <li className="master-note muted">Searching…</li>}
          {!waiting && !results.length && <li className="master-note muted">Nothing matches “{text.trim()}”.</li>}
          {results.map((r, i) => {
            const k = KINDS[r.kind];
            return (
              <li key={`${r.kind}-${r.id}`} id={`${listId}-${i}`} role="option" aria-selected={i === active}
                className={`master-result ${i === active ? "on" : ""}`}
                onMouseEnter={() => setActive(i)} onMouseDown={(e) => { e.preventDefault(); pick(r); }}>
                <span className="master-text">
                  <b>{r.label}</b>
                  {(r.detail || r.exited) && (
                    <span className="muted">{[r.detail, r.exited ? "Exited" : null].filter(Boolean).join(" · ")}</span>
                  )}
                </span>
                <span className={`master-kind kind-${r.kind}`}>
                  <Icon name={k?.icon} size={15} /> {k?.word || r.kind}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
