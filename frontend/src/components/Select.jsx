/* Every dropdown in the portal. It opens and scrolls like the browser's own,
   and it can be typed in too: what's typed shows in the box, and the choices
   that match come first - the whole name, then its start, then the start of
   a word in it, then anywhere in it.

   A drop-in for <select>: the same `value`, `onChange(e)` (e.target.value;
   with `multiple`, e.target.selectedOptions too), `disabled`, `className`, and
   <option> children. The list opens over everything, so a window, a side
   form or a scrolling table never cuts it off. A value that is no longer
   one of the choices (one since retired, on an old record) still shows. */
import { Children, Fragment, isValidElement, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check } from "lucide-react";

// a record's id while its list is still loading - not worth showing as text
const ID_LIKE = /^[0-9a-f]{8}-[0-9a-f]{4}-/i;

// the text an <option> shows ("Class ", 9 -> "Class 9")
function textOf(node) {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (isValidElement(node)) return textOf(node.props.children);
  return "";
}

// the <option>s, however they were written (lists, fragments, conditions)
function readOptions(children, out = []) {
  Children.forEach(children, (c) => {
    if (!isValidElement(c)) return;
    if (c.type === Fragment) { readOptions(c.props.children, out); return; }
    if (c.type === "option") {
      const label = textOf(c.props.children);
      out.push({ value: String(c.props.value ?? label), label, disabled: !!c.props.disabled });
    }
  });
  return out;
}

const fold = (s) => String(s).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/\s+/g, " ").trim();

// how well a choice matches what's typed: lower is better, -1 not at all
function rank(label, q) {
  const l = fold(label);
  if (l === q) return 0;
  if (l.startsWith(q)) return 1;
  let i = l.indexOf(q);
  let inside = false;
  while (i > 0) {
    if (!/[a-z0-9]/.test(l[i - 1])) return 2;      // the start of a word
    inside = true;
    i = l.indexOf(q, i + 1);
  }
  if (inside) return 3;
  // every word typed, in any order ("lumti ghs" finds "GHS LUMTI")
  const words = q.split(" ");
  if (words.length > 1 && words.every((w) => l.includes(w))) return 4;
  return -1;
}

// what's typed, picked out in the choice
function marked(label, query) {
  const q = query.trim();
  const at = q ? label.toLowerCase().indexOf(q.toLowerCase()) : -1;
  if (at < 0) return label;
  return <>{label.slice(0, at)}<mark>{label.slice(at, at + q.length)}</mark>{label.slice(at + q.length)}</>;
}

export default function Select({
  value, onChange, children, multiple = false, disabled = false, className = "", placeholder,
  style, id, name, title, autoFocus, "aria-label": ariaLabel,
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [pos, setPos] = useState(null);
  const boxRef = useRef(null);
  const listRef = useRef(null);
  const listId = useId();

  const options = readOptions(children);
  const picked = multiple ? (Array.isArray(value) ? value : []).map(String) : [String(value ?? "")];
  const current = multiple ? null : options.find((o) => o.value === picked[0]);
  const kept = !multiple && picked[0] !== "" && !current && !ID_LIKE.test(picked[0])
    ? [{ value: picked[0], label: picked[0] }] : [];
  const all = [...kept, ...options];

  const q = fold(query);
  const shown = !q ? all : all
    .map((o, i) => ({ o, i, r: o.value === "" ? -1 : rank(o.label, q) }))   // (not "— Select —" / "All ...")
    .filter((x) => x.r >= 0)
    .sort((a, b) => a.r - b.r || a.i - b.i)
    .map((x) => x.o);
  const at = Math.min(active, shown.length - 1);

  const display = multiple
    ? options.filter((o) => picked.includes(o.value)).map((o) => o.label).join(", ")
    : (current || kept[0])?.label ?? "";

  const fire = (v) => {
    const values = multiple ? v : [v];
    const target = { value: multiple ? values[0] ?? "" : v, name, selectedOptions: values.map((x) => ({ value: x })) };
    onChange?.({ target, currentTarget: target, preventDefault() {}, stopPropagation() {} });
  };

  const openList = (typed = "") => {
    setQuery(typed);
    setActive(typed ? 0 : Math.max(0, all.findIndex((o) => picked.includes(o.value))));
    setOpen(true);
  };
  const close = () => { setOpen(false); setQuery(""); };

  const choose = (o) => {
    if (!o || o.disabled) return;
    if (multiple) {
      const next = picked.includes(o.value) ? picked.filter((v) => v !== o.value) : [...picked, o.value];
      fire(options.map((x) => x.value).filter((v) => next.includes(v)));   // in the list's order
      return;                                                            // stays open for the next one
    }
    if (o.value !== picked[0]) fire(o.value);
    close();
  };

  const step = (by) => {
    if (!shown.length) return;
    let i = at;
    for (let n = 0; n < shown.length; n += 1) {
      i = (i + by + shown.length) % shown.length;
      if (!shown[i].disabled) break;
    }
    setActive(i);
  };

  const onKeyDown = (e) => {
    if (disabled) return;
    if (!open) {
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) { e.preventDefault(); openList(); }
      return;
    }
    if (e.key === "ArrowDown") { e.preventDefault(); step(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); step(-1); }
    else if (e.key === "Enter") { e.preventDefault(); choose(shown[at]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }   // the list, not the window it's in
    else if (e.key === "Tab") close();
  };

  // the list sits under the box (over it, when there's more room above)
  const place = () => {
    const r = boxRef.current?.getBoundingClientRect();
    if (!r) return;
    const below = window.innerHeight - r.bottom - 8;
    const above = r.top - 8;
    const up = below < 220 && above > below;
    const width = Math.min(Math.max(r.width, 220), window.innerWidth - 16);
    setPos({
      left: Math.max(8, Math.min(r.left, window.innerWidth - width - 8)), width,
      maxHeight: Math.min(300, Math.max(120, up ? above : below)),
      ...(up ? { bottom: window.innerHeight - r.top + 4 } : { top: r.bottom + 4 }),
    });
  };
  useLayoutEffect(() => {
    if (!open) return undefined;
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open]);

  // the highlighted choice stays in view
  useEffect(() => {
    if (open) listRef.current?.querySelector(`[data-i="${at}"]`)?.scrollIntoView({ block: "nearest" });
  }, [open, at, pos]);

  // a box as wide as its longest choice, where nothing else sets its width
  const longest = options.reduce((n, o) => Math.max(n, o.label.length), (placeholder || "").length);

  return (
    <>
      <input
        ref={boxRef} id={id} name={name} style={style} autoFocus={autoFocus}
        className={`${className} ss-input ${open ? "open" : ""}`.trim()}
        role="combobox" aria-label={ariaLabel} aria-expanded={open} aria-controls={listId}
        aria-autocomplete="list" aria-activedescendant={open && shown[at] ? `${listId}-${at}` : undefined}
        title={title ?? (display || undefined)}
        value={open ? query : display}
        placeholder={open ? (display || "Type to search") : placeholder ?? (multiple ? "Select…" : "")}
        size={Math.min(40, Math.max(6, longest + 2))}
        disabled={disabled} autoComplete="off" spellCheck={false}
        onMouseDown={() => {
          if (disabled) return;
          if (!open) openList();
          else if (!query) close();          // a second click closes it, as a dropdown does
        }}
        onChange={(e) => {
          if (!open) openList(e.target.value);
          else { setQuery(e.target.value); setActive(0); }
        }}
        onKeyDown={onKeyDown}
        onBlur={close}
      />
      {open && pos && createPortal(
        <div
          ref={listRef} id={listId} role="listbox" aria-multiselectable={multiple || undefined}
          className="ss-pop" style={pos}
          onMouseDown={(e) => e.preventDefault()}      // keeps the typing box focused
        >
          {shown.length === 0 && <div className="ss-empty">Nothing matches “{query.trim()}”</div>}
          {shown.map((o, i) => {
            const on = picked.includes(o.value);
            return (
              <div
                key={`${o.value}-${i}`} id={`${listId}-${i}`} data-i={i} role="option"
                aria-selected={on} aria-disabled={o.disabled || undefined}
                className={`ss-opt ${i === at ? "active" : ""} ${on ? "selected" : ""} ${o.disabled ? "disabled" : ""}`}
                onMouseEnter={() => setActive(i)}
                onClick={(e) => { e.stopPropagation(); choose(o); }}
              >
                {multiple && <span className={`ss-box ${on ? "on" : ""}`}>{on && <Check size={12} strokeWidth={3} />}</span>}
                <span className="ss-text">{marked(o.label, query)}</span>
                {!multiple && on && <Check size={15} className="ss-tick" aria-hidden="true" />}
              </div>
            );
          })}
        </div>,
        document.body,
      )}
    </>
  );
}
