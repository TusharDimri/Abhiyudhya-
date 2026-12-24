import { useLayoutEffect, useState } from "react";

/* On a tablet - or a window as narrow as one - a list too wide for the screen
   reads as cards (design.css .as-cards) instead of running off to the side;
   a list that fits stays a table. A phone always shows cards, its own
   (.cards-sm), and a wider screen keeps the table with Actions pinned at the
   right. `ready`: the rows are in (a loading skeleton is never measured);
   `deps`: what changes the table's width (its rows, its columns). */
const TABLET = "(min-width: 641px) and (max-width: 1024px), (min-width: 641px) and (max-width: 1366px) and (pointer: coarse)";
// cards become a table again only once it fits with this much to spare, so a
// list right at the edge doesn't flip between the two as a window is resized
const SPARE = 24;

export default function useCards(wrapRef, ready, deps = []) {
  const [cards, setCards] = useState(false);
  useLayoutEffect(() => {
    const wrap = wrapRef.current;
    const table = wrap?.querySelector("table");
    if (!ready || !wrap || !table) return undefined;
    const tablet = window.matchMedia(TABLET);
    const check = () => {
      if (!tablet.matches) { setCards(false); return; }
      // its width as a table - put straight back, so nothing is painted between
      const was = table.classList.contains("as-cards");
      if (was) table.classList.remove("as-cards");
      const over = wrap.scrollWidth - wrap.clientWidth;
      if (was) table.classList.add("as-cards");
      setCards(over > (was ? -SPARE : 1));
    };
    check();
    const ro = new ResizeObserver(check);
    ro.observe(wrap);
    ro.observe(table);
    tablet.addEventListener("change", check);
    return () => { ro.disconnect(); tablet.removeEventListener("change", check); };
  }, [ready, ...deps]);   // eslint-disable-line react-hooks/exhaustive-deps
  return cards;
}
