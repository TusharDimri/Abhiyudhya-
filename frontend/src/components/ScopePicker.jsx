/* An admin's way to narrow a list down:
     org admin     District -> School (a state, for the districts list)
     super admin   Organisation first, then the same
   `needs` is how far a list goes: "org" (set-up lists), "state", "district"
   or "school". A list shows everything in reach until something is picked:
   each level starts at "All ..." (all districts, all schools of a district).
   (`allOrgs`: a super admin's list may show every organisation, too.) */
import { useQuery } from "@tanstack/react-query";
import { Compass } from "lucide-react";
import api from "../lib/api";
import { ALL, pickedId } from "../lib/orgScope";
import Select from "./Select";

// with `all`, nothing picked reads as "All ..." - there's no empty choice
function Pick({ label, value, options, onChange, placeholder, disabled, all }) {
  const shown = all ? value || ALL : value || "";
  return (
    <label className="scope-pick">
      <span>{label}</span>
      <Select className={`select ${pickedId(shown) ? "on" : ""}`} value={shown} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        {!all && <option value="">{placeholder}</option>}
        {all && <option value={ALL}>{all}</option>}
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </Select>
    </label>
  );
}

// a super admin's lists come from the organisation they picked
function useOrgList(resource, orgId, extra = "", enabled = true) {
  return useQuery({
    queryKey: ["scope-options", resource, orgId, extra],
    queryFn: async () => (await api.get(`/${resource}?page_size=200&organisation_id=${orgId}${extra}`)).data.data
      .map((r) => ({ value: r.id, label: r.name, district_id: r.district_id })),
    enabled: !!orgId && enabled,
    staleTime: 60000,
  });
}

// `aside`: shown at the right end of the row (an org admin's search box)
export default function ScopePicker({ needs, scope, setScope, boot, isSA, allOrgs, aside }) {
  const opts = boot?.options || {};
  const org = pickedId(scope.organisation_id);
  const wantsPlace = needs !== "org";
  const saStates = useOrgList("states", org, "", isSA && needs === "state");
  const saDistricts = useOrgList("districts", org, "", isSA && ["district", "school"].includes(needs));
  const districtId = pickedId(scope.district_id);
  const allDistricts = !districtId;
  const saSchools = useOrgList("schools", org, districtId ? `&district_id=${districtId}` : "",
    isSA && needs === "school" && !!districtId);

  const states = isSA ? saStates.data || [] : opts.states || [];
  const districts = isSA ? saDistricts.data || [] : opts.districts || [];
  const schools = isSA ? saSchools.data || []
    : (opts.schools || []).filter((s) => !districtId || String(s.district_id) === String(districtId));
  const orgFirst = isSA && !org;

  return (
    <div className="scope-bar">
      {isSA && (
        <Pick label="Organisation" value={scope.organisation_id} options={opts.organisations || []} placeholder="Select an organisation"
          all={allOrgs ? "All organisations" : undefined}
          onChange={(v) => setScope({ organisation_id: v, state_id: "", district_id: "", school_id: "" })} />
      )}
      {wantsPlace && needs === "state" && (
        <Pick label="State" value={scope.state_id} options={states} disabled={orgFirst} all="All states"
          placeholder={orgFirst ? "Select an organisation first" : "Select a state"}
          onChange={(v) => setScope({ ...scope, state_id: v })} />
      )}
      {wantsPlace && ["district", "school"].includes(needs) && (
        <Pick label="District" value={scope.district_id} options={districts} disabled={orgFirst} all="All districts"
          placeholder={orgFirst ? "Select an organisation first" : "Select a district"}
          onChange={(v) => setScope({ ...scope, district_id: v, school_id: "" })} />
      )}
      {wantsPlace && needs === "school" && (
        <Pick label="School" value={allDistricts ? ALL : scope.school_id} options={schools}
          disabled={allDistricts} all={allDistricts ? "All schools" : "All schools in this district"}
          placeholder={scope.district_id ? "Select a school" : "Select a district first"}
          onChange={(v) => setScope({ ...scope, school_id: v })} />
      )}
      {aside && <div className="scope-aside">{aside}</div>}
    </div>
  );
}

export function ScopeEmpty({ needs, label, isSA }) {
  const place = needs === "state" ? "a state" : needs === "district" ? "a district" : needs === "school" ? "a district, then a school" : "";
  const what = isSA ? (place ? `an organisation, then ${place}` : "an organisation") : place;
  return (
    <div className="card scope-empty">
      <div className="scope-empty-ico"><Compass size={30} strokeWidth={1.5} /></div>
      <b>Choose {what} to see its {label.toLowerCase()}.</b>
      <span className="muted">Nothing is shown until you pick - then you can filter further.</span>
    </div>
  );
}
