/* Config-driven module catalog. Every screen (list columns + create/edit form)
   is described here, mirroring the backend registry. Adding a module = adding
   an entry, no new component.

   A field says where its answer comes from:
     optionsKey     a scoped reference list from /meta/bootstrap
     enumKey        a fixed list the backend also validates against (enums.py)
     dynamicOptions computed from the answers so far
     derive         the answer itself, when it is already implied - the field
                    is then shown as filled in rather than asked for
     autoFor        roles whose own profile already answers it
     onlyFor/hideFor  roles the field exists / does not exist for
     group          which titled section of the form it belongs in
     quiet          once filled in (autoFor/derive), saved but not shown
     readOnlyFor    roles that see the value but never change it
     remember       a new form starts with the last answer this user gave
     lookup         { fill: [...] } - typing a name used before fills those fields

   A module can also say:
     rowOpensView   a click on a row opens its View window (for the roles its
                    "view" row action names)
     showRecordedAt that window shows when the entry was recorded
*/
import {
  labById, jobRoleForClass, labJobRoleIds, labSections,
} from "./fieldOptions";
import { todayISO } from "./dates";
import { ISSUE_STATUS_LABELS, PUNCH_LABELS, VERIFICATION_LABELS } from "./roleUi";
import { trainerProfileFields } from "../components/ProfileFields";

// shared option-key shortcuts
const SECTOR = { optionsKey: "sectors" };
const JOBROLE = { optionsKey: "job_roles" };
const SCHOOL = { optionsKey: "schools" };
const LAB = { optionsKey: "labs" };
const DISTRICT = { optionsKey: "districts" };
const AY = { optionsKey: "academic_years", labelKey: "label" };
const SOCIAL = { optionsKey: "social_categories" };

const YESNO = [
  { value: "true", label: "Yes" },
  { value: "false", label: "No" },
];

const today = todayISO;
// the user's local time, "HH:MM"
const nowTime = () => {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
};
// for "when did this happen" dates: prefilled with today, never in the future
const PAST_DATE = {
  type: "date", defaultValue: today, max: today,
  validate: (v) => (v > today() ? "Date can't be in the future." : null),
};

// --- conditional visibility -------------------------------------------
const WORKING = (v) => !v.day_type || v.day_type === "Working day";
// one branch of the daily-attendance activity list (spec 3.11 a-o)
const ACT = (...names) => (v) => WORKING(v) && names.includes(v.activity_type);
const TEACHING = ACT("Teaching Vocational Education");

// --- cascading reference selects ---------------------------------------
// Picking the parent narrows the child list. Lab list filtered to the chosen
// school; job-role slots filtered to the chosen sector + the correct band.
const LAB_BY_SCHOOL = { optionsKey: "labs", async: true, dependsOn: { field: "school_id", param: "school_id" } };
const JOBROLE_9_10 = { optionsKey: "job_roles", async: true, dependsOn: { field: "sector_id", param: "sector_id" }, staticParams: { class_band: "9-10" } };
const JOBROLE_11_12 = { optionsKey: "job_roles", async: true, dependsOn: { field: "sector_id", param: "sector_id" }, staticParams: { class_band: "11-12" } };

// Classes this lab actually runs: a lab with only a 9-10 job-role slot never
// teaches Class 11. Narrowed further to a trainer's own band (the server
// enforces the same rule; this keeps the dropdown honest).
const CLASS_BY_LAB = (values, c) => {
  const lab = labById(c.boot, values.lab_id);
  let grades = ["9", "10", "11", "12"];
  if (lab) {
    const fromLab = [];
    if (lab.job_role_9_10_id) fromLab.push("9", "10");
    if (lab.job_role_11_12_id) fromLab.push("11", "12");
    if (fromLab.length) grades = fromLab;
  }
  const mine = c.myScope?.class_grades_by_job_role;
  if (mine && Object.keys(mine).length) {
    const allowed = new Set(Object.values(mine).flat());
    if (allowed.size) grades = grades.filter((g) => allowed.has(g));
  }
  return grades.map((g) => ({ value: g, label: `Class ${g}` }));
};

// The job role is not a free choice: a lab holds one role for 9-10 and one
// for 11-12 (spec 1.3), so lab + class already decides it.
const DERIVE_JOB_ROLE = (classField) => (values, c) => {
  const lab = labById(c.boot, values.lab_id);
  if (!lab) return undefined;
  const cls = values[classField];
  if (cls) return jobRoleForClass(lab, cls) || undefined;
  const ids = labJobRoleIds(lab);
  return ids.length === 1 ? ids[0] : undefined;   // same role in both slots
};
const JOB_ROLE_NOTE = "Taken from this lab's job-role slot for that class";

// When the lab does teach two different roles and no class is chosen yet, at
// least keep the list to the two this lab offers.
const JOBROLE_BY_LAB = (values, c) => {
  const all = c.boot?.options?.job_roles || [];
  const lab = labById(c.boot, values.lab_id);
  if (!lab) return all;
  const ids = labJobRoleIds(lab).map(String);
  const narrowed = all.filter((o) => ids.includes(String(o.value)));
  return narrowed.length ? narrowed : all;
};

// a new form's lab: the trainer's first (with one lab it is filled in anyway)
const FIRST_LAB = ({ options }) => options?.labs?.[0]?.value;

const LEVEL_OF_CLASS = { 9: 1, 10: 2, 11: 3, 12: 4 };

// a class with exactly one section configured: that section
const ONLY_SECTION = (values, c) => {
  const list = labSections(labById(c.boot, values.lab_id), values.class_grade);
  return list.length === 1 ? list[0] : undefined;
};

// Sections come from the lab's own per-class configuration (spec 1.3), so a
// trainer picks "B" rather than typing it and creating a second "b".
const SECTIONS_FOR = (classField) => (values, c) => {
  const configured = labSections(labById(c.boot, values.lab_id), values[classField]);
  // Before a lab has been set up there is nothing to offer, and an empty
  // dropdown is a dead end - fall back to plain letters in that case only.
  const list = configured.length ? configured : ["A", "B", "C", "D"];
  return list.map((s) => ({ value: s, label: s }));
};

const SECTION_HINT = "Sections come from this lab's setup. Add more in Master Data → Labs.";

// Curriculum cascade: Job role (+ Employability/Vocational) -> Module -> Unit
// -> Session. `module_type` is a filter on the module list, not a stored
// column - it is how the spec asks the question.
const MODULE_TYPE_F = (showIf, group) => ({
  name: "module_type", label: "Module covered", type: "select", enumKey: "module_types",
  showIf, group, hint: "Narrows the module list below.",
});
const MODULE_F = (showIf, group) => ({
  name: "module_id", label: "Module", type: "select", optionsKey: "modules", async: true,
  dependsOn: [
    { field: "job_role_id", param: "job_role_id" },
    { field: "module_type", param: "module_type" },
  ],
  dependsLabel: "job role", showIf, group,
});
const UNIT_F = (showIf, group) => ({
  name: "unit_id", label: "Unit covered", type: "select", optionsKey: "units", async: true,
  dependsOn: { field: "module_id", param: "module_id" }, showIf, group,
});
const SESSION_F = (showIf, group) => ({
  name: "session_id", label: "Session covered", type: "select", optionsKey: "sessions", async: true,
  dependsOn: { field: "unit_id", param: "unit_id" }, showIf, group,
});
// Visits and lectures cover several units/sessions at once; those columns hold
// the chosen names so a report reads without a join.
const UNITS_MULTI = (name, group) => ({
  name, label: "Units covered", type: "multiselect", optionsKey: "units", async: true,
  valueKey: "name", dependsOn: { field: "module_id", param: "module_id" }, group,
  emptyHint: "Pick a module first.",
});
const SESSIONS_MULTI = (name, group) => ({
  name, label: "Sessions covered", type: "multiselect", optionsKey: "sessions", async: true,
  valueKey: "name", dependsOn: { field: "module_id", param: "module_id" }, group,
  emptyHint: "Pick a module first.",
});

// Reference lists that are stored by name rather than by id (the columns are
// plain text), so the dropdown offers the org's real states/districts.
const NAME_OPTS = (key) => (values, c) =>
  (c.boot?.options?.[key] || []).map((o) => ({ value: o.label, label: o.label }));

// Once a student is chosen, the record already knows their school, lab, class,
// section, job role and year - so the form stops asking. `rows` holds the
// student list the select above has already fetched.
const FROM_STUDENT = (attr, from = "student_id") => (values, c) => {
  const row = (c.rows?.[from] || []).find((r) => String(r.id) === String(values[from]));
  const v = row?.[attr];
  return v === null || v === undefined || v === "" ? undefined : String(v);
};
const STUDENT_NOTE = "From the student's record";

// the months of an academic year, in its order (April to March)
const ACADEMIC_MONTHS = ["April", "May", "June", "July", "August", "September", "October", "November",
  "December", "January", "February", "March"].map((label, i) => ({ value: String(((i + 3) % 12) + 1), label }));

// ... and the ones that have begun so far this academic year (April up to now)
const MONTHS_SO_FAR = () => ACADEMIC_MONTHS.slice(0, ((new Date().getMonth() + 1 + 8) % 12) + 1);

// Photo 1..n, each taken with the camera (or from the gallery), all required
// (in their own "Photos & Report" section of the form)
const MEDIA = "Photos & Report";
const photoSet = (names) => names.map((name, i) => ({ name, label: `Photo ${i + 1}`, type: "photo", required: true, group: MEDIA }));
// (a trainer can also add it after saving - "Add report" on their entry)
const reportField = { name: "report_url", label: "Report", type: "report", hint: "A PDF, a Word file or a photo of the report", group: MEDIA };

export const MODULES = {
  // ---------------- MASTER DATA ----------------
  organisations: {
    label: "Organisations", singular: "Organisation", icon: "🏢", group: "Administration",
    roles: ["SA"],
    columns: [
      { key: "name", label: "Name" },
      { key: "org_code", label: "Code" },
      { key: "primary_contact_email", label: "Contact" },
      { key: "status", label: "Status", badge: true },
    ],
    formHint: "A new organisation comes with its Org Admin's login - you'll see the username and password after saving.",
    fields: [
      { name: "name", label: "Organisation name", required: true, group: "Identity" },
      { name: "legal_name", label: "Legal name", group: "Identity" },
      { name: "org_code", label: "Org code", required: true, group: "Identity" },
      { name: "logo_url", label: "Logo", type: "file", accept: "image/*", group: "Identity" },
      { name: "primary_contact_name", label: "Contact name", group: "Contact" },
      { name: "primary_contact_email", label: "Contact email", type: "email", group: "Contact" },
      { name: "primary_contact_phone", label: "Contact phone", type: "tel", group: "Contact" },
      { name: "registered_address", label: "Registered address", type: "textarea", group: "Contact" },
      { name: "affiliation_cert_number", label: "Affiliation cert #", group: "Affiliation" },
      { name: "affiliation_valid_till", label: "Affiliation valid till", type: "date", group: "Affiliation" },
      // the organisation's first org admin: their login is made when it's saved
      { name: "admin_full_name", label: "Org Admin's name", required: true, createOnly: true, group: "Org Admin" },
      { name: "admin_email", label: "Org Admin's email", type: "email", required: true, createOnly: true, group: "Org Admin",
        hint: "Their username for logging in - the login is made when you save." },
      { name: "admin_phone", label: "Org Admin's mobile", type: "tel", placeholder: "10 digits", createOnly: true, group: "Org Admin" },
    ],
  },
  states: {
    label: "States", singular: "State", icon: "🗺️", group: "Master Data",
    columns: [{ key: "name", label: "Name" }, { key: "code", label: "Code" }],
    fields: [
      { name: "name", label: "State name", required: true },
      { name: "code", label: "Code", required: true, placeholder: "e.g. MH" },
    ],
  },
  districts: {
    label: "Districts", singular: "District", icon: "📍", group: "Master Data",
    searchHint: "Search by name or code",
    columns: [{ key: "name", label: "Name" }, { key: "code", label: "Code" }],
    fields: [
      { name: "name", label: "District name", required: true },
      { name: "state_id", label: "State", type: "select", optionsKey: "states", required: true },
      { name: "code", label: "Code" },
    ],
  },
  schools: {
    label: "Schools", singular: "School", icon: "🏫", group: "Master Data",
    searchHint: "Search by name, UDISE code or block",
    columns: [
      { key: "name", label: "School" },
      { key: "udise_code", label: "UDISE" },
      { key: "district_name", label: "District" },
      { key: "block", label: "Block" },
      { key: "board", label: "Board", enumKey: "school_boards" },
      { key: "status", label: "Status", badge: true },
    ],
    formHint: "Labs are attached to a school from Master Data → Labs.",
    fields: [
      { name: "name", label: "School name", required: true, group: "School" },
      { name: "udise_code", label: "UDISE code", required: true, group: "School" },
      { name: "district_id", label: "District", type: "select", ...DISTRICT, required: true, autoFor: ["DM"], group: "School" },
      { name: "block", label: "Block", group: "School" },
      { name: "school_type", label: "School type", type: "select", enumKey: "school_types", group: "School" },   // optional for now
      { name: "board", label: "Board of school", type: "select", enumKey: "school_boards", required: true, group: "School" },
      { name: "address", label: "Full address", type: "textarea", required: true, group: "Contact" },
      { name: "email", label: "Email", type: "email", required: true, group: "Contact" },
      { name: "phone", label: "Phone", type: "tel", required: true, placeholder: "10 digits (11 with the STD code's 0)", group: "Contact" },
      {
        name: "location_lat", label: "Location", type: "geopoint", lngField: "location_lng", required: true, group: "Location",
        hint: "Each trainer's attendance shows how far from this point it was marked. Stand at the school and use your current location, or copy the coordinates from Google Maps (right-click the school).",
      },
      { name: "location_lng", label: "Longitude", hidden: true },
    ],
  },
  principals: {
    label: "Principals", singular: "Principal", icon: "🎓", group: "Master Data",
    searchHint: "Search by name, email or mobile",
    columns: [
      { key: "full_name", label: "Name" },
      { key: "email", label: "Email" },
      { key: "mobile", label: "Mobile" },
      { key: "status", label: "Status", badge: true },
    ],
    // the edit form needs the whole record (profile, tables), not the list row
    fetchOnEdit: true,
    formHint: "Just who they are and their school - the principal fills in the rest on their own profile page.",
    fields: [
      { name: "full_name", label: "Name", required: true, group: "Principal" },
      { name: "mobile", label: "Mobile number", type: "tel", placeholder: "10 digits", required: true, group: "Principal" },
      { name: "gender", label: "Gender", type: "select", enumKey: "genders", required: true, group: "Principal" },
      { name: "email", label: "Email ID", type: "email", required: true, group: "Principal",
        hint: "Their username for logging in - the login is made when you save." },
      // their school, picked by its UDISE code (the school chosen above, to start with)
      { name: "linked_school_id", label: "UDISE code", type: "select", required: true, group: "Principal",
        dynamicOptions: (_, c) => (c.boot?.options?.schools || []).map((s) => (
          { value: s.value, label: s.udise_code ? `${s.udise_code} - ${s.label}` : s.label })) },
      // the school's Vocational Prabhari - optional; the principal can add it later too
      { name: "vocational_prabhari_name", label: "Vocational Prabhari name", group: "Vocational Prabhari (optional)" },
      { name: "vocational_prabhari_mobile", label: "Mobile number", type: "tel", placeholder: "10 digits", group: "Vocational Prabhari (optional)" },
      { name: "vocational_prabhari_email", label: "Email", type: "email", group: "Vocational Prabhari (optional)" },
    ],
  },
  labs: {
    label: "Labs", singular: "Lab", icon: "🧪", group: "Master Data",
    searchHint: "Search labs by name",
    columns: [
      { key: "name", label: "Lab" },
      { key: "school_name", label: "School" },
      { key: "curriculum_level", label: "Level" },
      { key: "status", label: "Status", badge: true },
    ],
    formHint: "What you set here drives the job-role dropdowns everywhere else. Each class starts with Section A; "
      + "trainers add more sections themselves.",
    fields: [
      { name: "name", label: "Lab name", required: true, placeholder: "e.g. Computer Lab 1", group: "Lab" },
      { name: "school_id", label: "School", type: "select", ...SCHOOL, required: true, group: "Lab" },
      { name: "sector_id", label: "Trade / Sector", type: "select", ...SECTOR, required: true, group: "Lab", hint: "The industry taught here, e.g. IT/ITeS." },
      { name: "academic_year_of_setup", label: "AY of setup", type: "select", ...AY, valueKey: "label", required: true, group: "Lab" },
      { name: "job_role_9_10_id", label: "Job Role (Class 9-10)", type: "select", ...JOBROLE_9_10, group: "Job roles", hint: "Entry-level title, e.g. Data Entry Operator. Pick a sector first. Leave empty if the lab has no 9-10 role." },
      { name: "job_role_11_12_id", label: "Job Role (Class 11-12)", type: "select", ...JOBROLE_11_12, group: "Job roles", hint: "Advanced title, e.g. Junior Software Developer. Use the same role in both slots if the lab runs one role across all four years. A lab needs at least one of the two." },
      { name: "curriculum_level", label: "Curriculum levels", placeholder: "e.g. 1-4", group: "Job roles", hint: "Level 1 in Class 9 through Level 4 in Class 12." },
    ],
  },
  trainers: {
    label: "Trainers", singular: "Vocational Trainer", icon: "👨‍🏫", group: "People & Students",
    groupFor: { OA: "Master Data" },   // added from Master Data, beside Labs
    searchHint: "Search by name, email or phone",
    columns: [
      { key: "full_name", label: "Name" },
      { key: "school_name", label: "School" },
      { key: "email", label: "Email" },
      { key: "trainer_status", label: "Status", badge: true },
    ],
    formHint: "A trainer usually teaches both of their lab's job roles; each job role in a lab has one trainer. "
      + "Everything on the trainer's profile page is here too: start a section and fill its main fields; the rest can wait.",
    fetchOnEdit: true,
    fields: [
      { name: "full_name", label: "Full name", required: true, group: "Personal details" },
      { name: "gender", label: "Gender", type: "select", enumKey: "genders", required: true, group: "Personal details" },
      { name: "email", label: "Email", type: "email", required: true, group: "Personal details",
        hint: "Their username for logging in - the login is made when you save." },
      { name: "phone", label: "Mobile no.", type: "tel", placeholder: "10 digits", required: true, group: "Personal details" },
      { name: "qualification", label: "Qualification", group: "Personal details" },
      { name: "school_id", label: "School", type: "select", ...SCHOOL, required: true, group: "Posting" },
      { name: "lab_id", label: "Lab", type: "select", ...LAB_BY_SCHOOL, required: true, group: "Posting" },
      // both of the lab's roles to start with - most trainers teach both
      { name: "job_role_ids", label: "Job role(s)", type: "multiselect", dynamicOptions: JOBROLE_BY_LAB, required: true, group: "Posting",
        fillOnChange: { field: "lab_id", value: (v, c) => { const lab = labById(c.boot, v.lab_id); return lab ? labJobRoleIds(lab).join(",") : ""; } },
        emptyHint: "Pick a lab first.", hint: "The roles this lab teaches - untick one this trainer doesn't." },
      { name: "date_of_joining", label: "Date of joining", type: "date", required: true, group: "Posting" },
      { name: "date_of_exit", label: "Date of exit", type: "date", group: "Posting" },
      { name: "trainer_status", label: "Status", type: "select", enumKey: "trainer_status", defaultValue: "active", group: "Posting",
        hint: "Exited switches their login off; their lab's classes and students stay for the next VT." },
      // the organisation, by its initials - set by the server, never typed in
      { name: "vtp_name", label: "VTP (training provider)", group: "Posting", readOnlyFor: ["SA", "OA", "DM"],
        defaultValue: ({ boot }) => boot?.organisation?.initials },
      { name: "appointment_nature", label: "Nature of appointment", type: "select", enumKey: "trainer_appointment_nature", group: "Posting" },
      // ... and the rest of the trainer's profile
      ...trainerProfileFields(["full_name", "gender", "email", "phone", "vtp_name"]),
    ],
    // an org admin's remark on the VT's performance: it reaches them as a
    // notification (components/RemarkForm.jsx, api/registry.py "trainer-remarks");
    // a coordinator resets the password of a VT who can't sign in
    // (components/TrainerPasswordReset.jsx)
    rowActions: [{ action: "remark", roles: ["OA"] }, { action: "resetpw", roles: ["DM"] }],
  },
  "academic-years": {
    label: "Academic Years", singular: "Academic Year", icon: "📅", group: "Master Data",
    searchable: false,
    columns: [
      { key: "label", label: "Label" },
      { key: "start_date", label: "Start" },
      { key: "end_date", label: "End" },
      { key: "is_current", label: "Current", badge: true },
    ],
    fields: [
      { name: "label", label: "Label", required: true, placeholder: "2025-26" },
      { name: "start_date", label: "Start date", type: "date", required: true },
      { name: "end_date", label: "End date", type: "date", required: true },
      { name: "is_current", label: "Current", type: "checkbox", hint: "Tick for the school year running now." },
    ],
  },
  sectors: {
    label: "Sectors / Trades", singular: "Sector", icon: "🏭", group: "Master Data",
    columns: [{ key: "name", label: "Sector" }, { key: "code", label: "Code" }],
    fields: [
      { name: "name", label: "Sector name", required: true, placeholder: "e.g. IT/ITeS" },
      { name: "code", label: "Code" },
    ],
  },
  "job-roles": {
    label: "Job Roles", singular: "Job Role", icon: "💼", group: "Master Data",
    searchHint: "Search by name or QP code",
    columns: [
      { key: "name", label: "Job Role" },
      { key: "sector_name", label: "Sector" },
      { key: "qp_code", label: "QP Code" },
      { key: "nsqf_level", label: "NSQF" },
      { key: "class_band", label: "Band" },
    ],
    fields: [
      { name: "name", label: "Job role name", required: true },
      { name: "sector_id", label: "Sector", type: "select", ...SECTOR, required: true },
      { name: "qp_code", label: "QP Code" },
      { name: "nsqf_level", label: "NSQF level (1-4)", type: "number", min: 1, max: 4 },
      { name: "class_band", label: "Class band", type: "select", options: ["9-10", "11-12"], required: true, hint: "9-10 carries Levels 1-2; 11-12 carries Levels 3-4." },
    ],
  },
  "social-categories": {
    label: "Social Categories", singular: "Social Category", icon: "🏷️", group: "Master Data",
    columns: [{ key: "name", label: "Category" }],
    fields: [{ name: "name", label: "Category name", required: true }],
  },
  modules: {
    label: "Curriculum Modules", singular: "Module", icon: "📚", group: "Master Data",
    columns: [
      { key: "name", label: "Module" },
      { key: "module_type", label: "Type" },
      { key: "nsqf_level", label: "NSQF" },
      { key: "sort_order", label: "Order" },
    ],
    formHint: "Sector → Job Role → Level → Module → Unit → Session. Curriculum and Syllabus are two views of this one tree.",
    fields: [
      { name: "name", label: "Module name", required: true },
      { name: "job_role_id", label: "Job role", type: "select", ...JOBROLE, required: true },
      { name: "nsqf_level", label: "NSQF level (grade)", type: "number", min: 1, max: 4, hint: "Level 1 ≈ Class 9 … Level 4 ≈ Class 12." },
      { name: "module_type", label: "Module type", type: "select", enumKey: "module_types" },
      { name: "sort_order", label: "Sort order", type: "number" },
    ],
  },
  units: {
    label: "Curriculum Units", singular: "Unit", icon: "📖", group: "Master Data",
    columns: [{ key: "name", label: "Unit" }, { key: "sort_order", label: "Order" }],
    fields: [
      { name: "name", label: "Unit name", required: true },
      { name: "module_id", label: "Module", type: "select", optionsKey: "modules", async: true, required: true },
      { name: "sort_order", label: "Sort order", type: "number" },
    ],
  },
  sessions: {
    label: "Curriculum Sessions", singular: "Session", icon: "📝", group: "Master Data",
    columns: [{ key: "name", label: "Session" }, { key: "sort_order", label: "Order" }],
    fields: [
      { name: "name", label: "Session name", required: true },
      { name: "unit_id", label: "Unit", type: "select", optionsKey: "units", async: true, required: true },
      { name: "sort_order", label: "Sort order", type: "number" },
    ],
  },

  // ---------------- STUDENTS ----------------
  students: {
    label: "Students", singular: "Student", icon: "🧑‍🎓", group: "People & Students",
    searchHint: "Search by name, roll no. or admission no.",
    columns: [
      { key: "admission_number", label: "Admission No." },
      { key: "full_name", label: "Student Name" },
      { key: "class_grade", label: "Class" },
      { key: "section", label: "Sec" },
      { key: "level", label: "Level" },
      { key: "skill_name", label: "Skill" },
      { key: "academic_year", label: "Year" },
      { key: "aadhaar_number", label: "Aadhaar No." },
      { key: "dob", label: "DOB" },
      { key: "mobile_primary", label: "Contact No." },
      { key: "father_name", label: "Father's Name" },
      { key: "gender", label: "Gender" },
      { key: "category_name", label: "Category" },
      { key: "roll_number", label: "Roll" },
      { key: "district_name", label: "District" },
      { key: "school_name", label: "School" },
      { key: "verification_status", label: "Verification", badge: true },
      // Status (studying / completed / left): switched off for trainers for now -
      // remove "VT" from hideFor to bring it back
      { key: "status_label", label: "Status", badge: true, hideFor: ["VT"] },
    ],
    formHint: "Students can be added in any class the lab runs; at the end of the year they move up through Promote Students.",
    // a trainer promotes from the Manage Students tab (StudentsHub) instead
    pageActions: [{ key: "promote", label: "⬆ Promote Students", roles: ["OA"] }],   // (not district managers)
    // the filters a trainer actually uses, all dropdowns
    // (a "enrolment_status" filter goes back in here with the Status column)
    filtersFor: { VT: ["class_grade", "section", "academic_year", "verification_status"] },
    fields: [
      { name: "school_id", label: "School", type: "select", ...SCHOOL, autoFor: ["VT", "PR"], required: true, group: "Placement" },
      { name: "lab_id", label: "Lab", type: "select", ...LAB_BY_SCHOOL, autoFor: ["VT"], group: "Placement" },
      {
        name: "class_grade", label: "Class", type: "select", required: true,
        dynamicOptions: CLASS_BY_LAB, group: "Placement",
        readOnlyFor: ["VT"],   // changes only through Promote Students
      },
      {
        name: "section", label: "Section", type: "select", allowCustom: false,
        dynamicOptions: SECTIONS_FOR("class_grade"),
        derive: ONLY_SECTION, deriveNote: "The only section this class has",
        dependsOn: { field: "class_grade" }, group: "Placement", hint: SECTION_HINT,
      },
      {
        name: "job_role_id", label: "Job role", type: "select",
        derive: DERIVE_JOB_ROLE("class_grade"), deriveNote: JOB_ROLE_NOTE,
        dynamicOptions: JOBROLE_BY_LAB, group: "Placement",
        disabledWhen: (v) => !v.class_grade, dependsLabel: "class",
      },
      { name: "academic_year", label: "Academic year", type: "select", ...AY, valueKey: "label", autoFor: ["VT", "PR", "DM"], readOnlyFor: ["VT"], group: "Placement" },
      { name: "roll_number", label: "Roll number", group: "Placement" },
      { name: "stream", label: "Stream", group: "Placement", hint: "e.g. Science, Commerce, Arts (Class 11-12)." },

      // given automatically when the student is added - shown, never typed in
      { name: "admission_number", label: "Admission No.", group: "Student", readOnlyFor: ["VT"],
        showIf: (v) => !!v.admission_number },
      { name: "first_name", label: "First name", required: true, group: "Student" },
      { name: "middle_name", label: "Middle name", group: "Student" },
      { name: "last_name", label: "Last name", group: "Student" },
      { name: "gender", label: "Gender", type: "select", enumKey: "genders", required: true, group: "Student" },
      { name: "dob", label: "Date of birth", type: "date", required: true, group: "Student" },
      { name: "aadhaar_number", label: "Aadhaar number", required: true, group: "Student", inputMode: "numeric",
        hint: "Shown masked. Leave it as it is to keep it, or type the full 12 digits to change it." },
      { name: "email", label: "Email ID", type: "email", group: "Student" },
      { name: "photo_url", label: "Student photo (optional)", type: "file", accept: "image/*", group: "Student" },

      { name: "father_name", label: "Father's name", required: true, group: "Family & contact" },
      { name: "mother_name", label: "Mother's name", group: "Family & contact" },
      { name: "guardian_name", label: "Guardian's name", group: "Family & contact" },
      { name: "mobile_primary", label: "Contact number", type: "tel", required: true, group: "Family & contact" },
      { name: "mobile_secondary", label: "Second mobile number", type: "tel", group: "Family & contact" },
      { name: "whatsapp_number", label: "WhatsApp number", type: "tel", group: "Family & contact" },

      { name: "social_category_id", label: "Category", type: "select", ...SOCIAL, required: true, group: "Category & enrolment" },
      { name: "cwsn", label: "CWSN (Child With Special Needs)?", type: "checkbox", group: "Category & enrolment" },
      { name: "date_of_enrolment", label: "Date of enrolment", type: "date", defaultValue: today, group: "Category & enrolment" },
      {
        name: "had_vocational_9_10", label: "Had a vocational stream in Class 9/10?",
        type: "checkbox", showIf: (v) => String(v.class_grade) === "11",
        group: "Category & enrolment",
      },
      {
        name: "continuing_same_trade", label: "Continuing the same trade?",
        type: "checkbox",
        showIf: (v) => String(v.class_grade) === "11" && !!v.had_vocational_9_10,
        group: "Category & enrolment",
      },

      // verification isn't edited in this form - an admin's Verify sets it
    ],
    rowActions: [
      // trainers add students; the org admin or the coordinator (district manager) verifies them
      { action: "verify", roles: ["OA", "DM"] },
      { action: "view", roles: ["DEPT"] },   // a department login reads every detail
      { action: "history", roles: ["VT", "PR", "DM", "DEPT", "OA", "SA"] },
      // leaving the school: the trainer marks -> the principal records the TC -> the org admin confirms
      { action: "status", roles: ["VT"] },
      { action: "tc", roles: ["PR"] },
      { action: "leftverify", roles: ["OA"] },
      // a student who has left: View (their record and history) is all anyone gets
      { action: "record", roles: ["VT", "PR", "DM", "DEPT", "OA", "SA"] },
    ],
  },
  assessments: {
    label: "Assessments", singular: "Assessment", icon: "🎯", group: "People & Students",
    rowActions: [{ action: "view", roles: ["DEPT"] }],   // a department login reads every detail
    columns: [
      { key: "student_name", label: "Student" },
      { key: "name", label: "Assessment" },
      { key: "assessment_type", label: "Type" },
      { key: "marks_obtained", label: "Marks" },
      { key: "result", label: "Result", badge: true },
    ],
    fields: [
      { name: "student_id", label: "Student", type: "select", optionsKey: "students", async: true, required: true, group: "Who" },
      { name: "academic_year", label: "Academic year", type: "select", ...AY, valueKey: "label", derive: FROM_STUDENT("academic_year"), deriveNote: STUDENT_NOTE, autoFor: ["VT", "PR", "DM"], group: "Who" },
      { name: "class_grade", label: "Class", type: "select", enumKey: "class_grades", derive: FROM_STUDENT("class_grade"), deriveNote: STUDENT_NOTE, group: "Who" },
      { name: "job_role_id", label: "Job role", type: "select", ...JOBROLE, derive: FROM_STUDENT("job_role_id"), deriveNote: STUDENT_NOTE, autoFor: ["VT"], group: "Who" },
      { name: "nsqf_level", label: "NSQF level", type: "number", min: 1, max: 4, group: "Who",
        derive: (v) => LEVEL_OF_CLASS[String(v.class_grade)], deriveNote: "Level follows the class (Class 9 is Level 1)" },
      { name: "assessment_type", label: "Type", type: "select", enumKey: "assessment_types", group: "Result", remember: true },
      { name: "name", label: "Assessment name", group: "Result", remember: true },
      { name: "date", label: "Date", type: "date", defaultValue: today, group: "Result" },
      { name: "max_marks", label: "Max marks", type: "number", min: 0, group: "Result", remember: true },
      { name: "marks_obtained", label: "Marks obtained", type: "number", min: 0, group: "Result" },
      { name: "result", label: "Result", type: "select", options: ["pass", "fail"], group: "Result" },
      { name: "level_certification_status", label: "Level certification", type: "select", options: ["L1", "L2", "L3", "L4"], group: "Certification" },
      { name: "certificate_number", label: "Certificate number", group: "Certification" },
      { name: "evidence_url", label: "Evidence", type: "file", group: "Certification" },
      { name: "remarks", label: "Remarks", type: "textarea", group: "Certification" },
    ],
  },

  // ---------------- DAILY OPERATIONS ----------------
  attendance: {
    label: "Daily Attendance", singular: "Attendance", icon: "🗓️", group: "Daily Operations",
    // the trainer's own attendance for the day, with how far from the school
    // it was marked (measured by the server; never refused for distance)
    captureLocation: true,
    filtersFor: { PR: ["trainer_id", "lab_id", "date", "endorsement_status"] },
    // marked twice a day - the first is Punch In, the second Punch Out (the
    // server decides which). The list shows each trainer's day as its two
    // rows, the date (and trainer) written once beside them.
    punch: { key: "punch", labels: PUNCH_LABELS, by: ["date", "trainer_id"], span: ["date", "trainer_name"] },
    pageNoun: "days",
    columns: [
      { key: "date", label: "Date" },
      { key: "trainer_name", label: "Trainer" },
      { key: "punch", label: "Punch", sortable: false, tag: PUNCH_LABELS },
      { key: "attendance_time", label: "Time" },
      { key: "details", label: "Comment" },
      { key: "endorsement_status", label: "Verification", badge: true, valueLabels: VERIFICATION_LABELS,
        forRole: { VT: { label: "Verified?", badge: false, dot: "endorsement" } } },
      // where it was marked, for whoever reviews it - never shown to the trainer
      { key: "distance_from_school_m", label: "At school?", dot: "distance", hideFor: ["VT"] },
    ],
    fields: [
      // today and now, as the trainer marks it - not changeable by them
      { name: "date", label: "Date", required: true, ...PAST_DATE, readOnlyFor: ["VT"] },
      { name: "attendance_time", label: "Time", type: "time", required: true, defaultValue: nowTime, readOnlyFor: ["VT"] },
      // taken there and then: the camera only, never a picture from the gallery
      { name: "photo_url", label: "Photo", type: "photo", wide: true, cameraOnly: true },
      { name: "details", label: "Comment", type: "textarea", rows: 3, placeholder: "Anything to note about today (optional)" },
      { name: "trainer_id", label: "Trainer", type: "select", optionsKey: "trainers", autoFor: ["VT"], quiet: true },
      { name: "lab_id", label: "Lab", type: "select", optionsKey: "labs", required: true, autoFor: ["VT"], quiet: true,
        defaultValue: FIRST_LAB },
    ],
    // only the principal verifies attendance; everyone else just sees it
    // the Principal - or the coordinator (district manager) - verifies each day's attendance
    rowActions: [{ action: "view", roles: ["VT", "PR", "DM", "DEPT", "OA", "SA"] }, { action: "endorse", roles: ["PR", "DM"] }],
  },
  // MAPP - Maasik Anushravan Praman Patra (Monthly Progress Report): the trainer's whole month of
  // attendance, uploaded as one PDF for their lab. A trainer sees their own and those of
  // the trainers who were in the lab before them (api/registry.py "mapp", rbac/scope.py)
  mapp: {
    label: "Upload MAPP", pageTitle: "Upload Maasik Anushravan Praman Patra (Monthly Progress Report)",
    singular: "MAPP", addLabel: "Upload", formTitle: "Upload MAPP", group: "Daily Operations",
    columns: [
      { key: "academic_year", label: "Academic year" },
      { key: "month_label", label: "Month" },
      { key: "uploaded_on", label: "Uploaded on" },
      { key: "uploaded_by", label: "Uploaded by" },
    ],
    fields: [
      // this academic year only (the server checks it too) - so it's shown, not asked
      { name: "academic_year", label: "Academic year", type: "select", ...AY, valueKey: "label", required: true,
        defaultValue: ({ options }) => options?.academic_years?.find((y) => y.is_current)?.label, readOnlyFor: ["VT"] },
      // this month or an earlier one of the year (the filter still offers all twelve)
      { name: "month", label: "Month", type: "select", options: ACADEMIC_MONTHS, dynamicOptions: MONTHS_SO_FAR,
        required: true, defaultValue: () => String(new Date().getMonth() + 1) },
      { name: "document_url", label: "MAPP document", type: "pdf", required: true, hint: "PDF only" },
    ],
    rowActions: [{ action: "pdf", roles: ["VT"] }],
  },
  "class-attendance": {
    label: "Class Attendance", singular: "Class Attendance", icon: "🧑‍🏫", group: "Daily Operations",
    captureLocation: true,
    filtersFor: { PR: ["trainer_id", "lab_id", "class_grade", "section", "date", "endorsement_status"] },
    columns: [
      { key: "date", label: "Date" },
      { key: "time", label: "Time" },
      { key: "class_grade", label: "Class" },
      { key: "sections", label: "Sections" },
      { key: "activity", label: "Activity" },
      { key: "attended", label: "Attended" },
      { key: "endorsement_status", label: "Verification", badge: true, valueLabels: VERIFICATION_LABELS,
        forRole: { VT: { label: "Verified?", badge: false, dot: "endorsement" } } },
      // where it was marked, for whoever reviews it - never shown to the trainer
      { key: "distance_from_school_m", label: "At school?", dot: "distance", hideFor: ["VT"] },
    ],
    // only the principal verifies attendance; everyone else just sees it
    rowActions: [{ action: "view", roles: ["VT", "PR", "DM", "DEPT", "OA", "SA"] }, { action: "endorse", roles: ["PR"] }],
    fields: [
      { name: "date", label: "Date", required: true, ...PAST_DATE, readOnlyFor: ["VT"] },
      { name: "time", label: "Time", type: "time", required: true, defaultValue: nowTime, readOnlyFor: ["VT"] },
      // one lab: filled in silently; several: the first is preselected
      { name: "lab_id", label: "Lab", type: "select", optionsKey: "labs", required: true, autoFor: ["VT"], quiet: true,
        defaultValue: FIRST_LAB },
      { name: "class_grade", label: "Class", type: "select", dynamicOptions: CLASS_BY_LAB, required: true, remember: true },
      { name: "job_role_id", label: "Job role", type: "select", dynamicOptions: JOBROLE_BY_LAB,
        derive: DERIVE_JOB_ROLE("class_grade"), deriveNote: JOB_ROLE_NOTE,
        disabledWhen: (v) => !v.class_grade, dependsLabel: "class" },
      {
        name: "sections", label: "Section(s)", type: "multiselect",
        dynamicOptions: SECTIONS_FOR("class_grade"), dependsOn: { field: "class_grade" },
        remember: true,
      },
      { name: "student_marks", label: "Students", type: "studentmarks", mode: "attend",
        classField: "class_grade", sectionField: "sections" },
      { name: "activity", label: "Activity", type: "textarea", rows: 3, required: true, group: "Activity",
        placeholder: "What was done in class today?" },
      { name: "photo_url", label: "Photo", type: "photo", wide: true, group: "Activity" },
      { name: "comment", label: "Comment", type: "textarea", rows: 2, placeholder: "Anything else (optional)", group: "Activity" },
      { name: "trainer_id", label: "Trainer", type: "select", optionsKey: "trainers", autoFor: ["VT"], quiet: true },
    ],
    defaultGroup: "Class",
  },
  "principal-issues": {
    rowActions: [{ action: "resolve", roles: ["DM", "OA"] }],   // the admin resolves it; the principal is told
    label: "Principal Issues", singular: "Issue", icon: "📣", group: "Daily Operations",
    searchHint: "Search the issue text",
    columns: [
      { key: "reporting_date", label: "Date" },
      { key: "reporting_time", label: "Time" },
      { key: "details", label: "Issue" },
      { key: "principal_name", label: "Raised by", hideFor: ["PR"] },
      { key: "workflow_status", label: "Status", badge: true, valueLabels: ISSUE_STATUS_LABELS },
      { key: "resolution_note", label: "Resolution" },
    ],
    fields: [
      { name: "reporting_date", label: "Date", required: true, ...PAST_DATE },
      { name: "reporting_time", label: "Time", type: "time", required: true, defaultValue: nowTime },
      { name: "details", label: "Issue", type: "textarea", rows: 4, required: true, placeholder: "What is the issue?" },
    ],
  },
  issues: {
    label: "VT Issues", singular: "Issue", icon: "⚠️", group: "Daily Operations",
    searchHint: "Search the issue text",
    captureLocation: true,
    columns: [
      { key: "reporting_date", label: "Date" },
      { key: "reporting_time", label: "Time" },
      { key: "details", label: "Issue" },
      { key: "trainer_name", label: "Raised by", hideFor: ["VT"] },
      { key: "workflow_status", label: "Status", badge: true, valueLabels: ISSUE_STATUS_LABELS },
      { key: "resolution_note", label: "Resolution" },
    ],
    fields: [
      { name: "reporting_date", label: "Date", required: true, ...PAST_DATE },
      { name: "reporting_time", label: "Time", type: "time", required: true, defaultValue: nowTime,
        validate: (v, values) => (values.reporting_date === today() && v > nowTime() ? "Time can't be in the future." : null) },
      { name: "details", label: "Issue", type: "textarea", rows: 4, required: true, placeholder: "What is the issue?" },
      // recorded with the issue, never asked of a trainer
      { name: "trainer_id", label: "Trainer", type: "select", optionsKey: "trainers", autoFor: ["VT"], quiet: true },
      { name: "lab_id", label: "Lab", type: "select", optionsKey: "labs", required: true, autoFor: ["VT"], quiet: true,
        defaultValue: FIRST_LAB },
      { name: "academic_year", label: "Academic year", type: "select", ...AY, valueKey: "label", autoFor: ["VT", "PR", "DM"], quiet: true },
    ],
    rowActions: [{ action: "resolve", roles: ["DM", "OA"] }],   // the admin resolves it; the raiser is told
  },
  // an org admin's own issue log (the super admin reads it as "Org Admin Issues")
  "org-issues": {
    label: "My Issues", labelFor: { SA: "Org Admin Issues" }, singular: "Issue", icon: "", group: "Daily Operations",
    columns: [
      { key: "reporting_date", label: "Date" },
      { key: "reporting_time", label: "Time" },
      { key: "details", label: "Issue" },
      { key: "raised_by_name", label: "Raised by", hideFor: ["OA"] },
      { key: "organisation_name", label: "Organisation", hideFor: ["OA"] },
      { key: "workflow_status", label: "Status", badge: true, valueLabels: ISSUE_STATUS_LABELS },
      { key: "resolution_note", label: "Resolution" },
    ],
    fields: [
      { name: "reporting_date", label: "Date", required: true, ...PAST_DATE },
      { name: "reporting_time", label: "Time", type: "time", required: true, defaultValue: nowTime },
      { name: "details", label: "Issue", type: "textarea", rows: 4, required: true, placeholder: "What is the issue?" },
    ],
    // the org admin reads their own; the super admin resolves them (the org admin is told)
    rowActions: [{ action: "view", roles: ["OA"] }, { action: "resolve", roles: ["SA"] }],
  },
  // a department login's own issues: just what the issue is - the date and time
  // are filled in when it's saved. Only their org admin hears of it and resolves it.
  "dept-issues": {
    label: "My Issues", labelFor: { OA: "Department Issues", SA: "Department Issues" }, singular: "Issue", icon: "",
    group: "Daily Operations",
    columns: [
      { key: "reporting_date", label: "Date" },
      { key: "reporting_time", label: "Time" },
      { key: "details", label: "Issue" },
      { key: "raised_by_name", label: "Raised by", hideFor: ["DEPT"] },
      { key: "organisation_name", label: "Organisation", onlyFor: ["SA"] },
      { key: "workflow_status", label: "Status", badge: true, valueLabels: ISSUE_STATUS_LABELS },
      { key: "resolution_note", label: "Resolution" },
    ],
    fields: [
      // shown, not asked: now, as the form opens (the server stamps the moment it's saved)
      { name: "reporting_date", label: "Date", type: "date", defaultValue: today, readOnlyFor: ["DEPT"] },
      { name: "reporting_time", label: "Time", type: "time", defaultValue: nowTime, readOnlyFor: ["DEPT"] },
      { name: "details", label: "Issue", type: "textarea", rows: 5, required: true, placeholder: "What is the issue?" },
    ],
    // the department login reads their own; the org admin resolves them (the department login is told)
    rowActions: [{ action: "view", roles: ["DEPT"] }, { action: "resolve", roles: ["OA"] }],
  },
  "field-visits": {
    label: "Field / Industry Visits", singular: "Field Visit", icon: "🚌", group: "Daily Operations",
    defaultGroup: "Visit",
    searchHint: "Search by organisation, address or purpose",
    captureLocation: true,
    yearlyTarget: true,   // 2 per level per academic year (api/targets.py)
    // everyone who sees the list opens an entry - its row, or View - to read all of it;
    // the trainer who recorded it adds its report afterwards (components/ReportDialog.jsx)
    rowActions: [{ action: "view", roles: ["VT", "PR", "DM", "DEPT", "OA", "SA"] }, { action: "report", roles: ["VT"] }],
    rowOpensView: true,
    showRecordedAt: true,
    columns: [
      { key: "reporting_date", label: "Date" },
      { key: "organisation_name", label: "Organisation" },
      { key: "purpose", label: "Purpose" },
      { key: "class_grade", label: "Class" },
      { key: "sections", label: "Sections" },
    ],
    fields: [
      { name: "organisation_name", label: "Field visit organisation", required: true, placeholder: "e.g. Tata Motors, Pimpri plant" },
      { name: "address", label: "Organisation address", type: "textarea", rows: 2 },
      { name: "activities", label: "Field visit activity", type: "textarea", rows: 2 },
      { name: "purpose", label: "Purpose of visit", type: "textarea", rows: 2 },
      { name: "contact_person", label: "Contact person name" },
      { name: "contact_designation", label: "Contact person designation" },
      { name: "contact_email", label: "Contact person email", type: "email" },
      { name: "contact_mobile", label: "Contact person mobile", type: "tel" },
      // one lab: filled in silently; several: the first is preselected
      { name: "lab_id", label: "Lab", type: "select", optionsKey: "labs", required: true, autoFor: ["VT"], quiet: true,
        defaultValue: FIRST_LAB },
      { name: "class_grade", label: "Class", type: "select", dynamicOptions: CLASS_BY_LAB, required: true, remember: true },
      { name: "job_role_id", label: "Job role", type: "select", dynamicOptions: JOBROLE_BY_LAB,
        derive: DERIVE_JOB_ROLE("class_grade"), deriveNote: JOB_ROLE_NOTE,
        disabledWhen: (v) => !v.class_grade, dependsLabel: "class", required: true },
      {
        name: "sections", label: "Section(s)", type: "multiselect",
        dynamicOptions: SECTIONS_FOR("class_grade"), dependsOn: { field: "class_grade" },
        remember: true,
      },
      // everyone starts "not attended"; the trainer taps Attend per student
      { name: "student_marks", label: "Students", type: "studentmarks", mode: "attend",
        classField: "class_grade", sectionField: "sections" },
      { name: "reporting_date", label: "Date", required: true, ...PAST_DATE },
      // four photos of the visit, all needed (api/registry.py checks it too)
      ...photoSet(["picture_url", "picture_2_url", "picture_3_url", "picture_4_url"]),
      reportField,
    ],
  },
  "guest-lectures": {
    label: "Guest Lectures", singular: "Guest Lecture", icon: "🎤", group: "Daily Operations",
    defaultGroup: "Lecture",
    searchHint: "Search by topic or lecturer",
    captureLocation: true,
    yearlyTarget: true,   // 15 per level per academic year (api/targets.py)
    // everyone who sees the list opens an entry - its row, or View - to read all of it;
    // the trainer who recorded it adds its report afterwards (components/ReportDialog.jsx)
    rowActions: [{ action: "view", roles: ["VT", "PR", "DM", "DEPT", "OA", "SA"] }, { action: "report", roles: ["VT"] }],
    rowOpensView: true,
    showRecordedAt: true,
    columns: [
      { key: "reporting_date", label: "Date" },
      { key: "lecturer_name", label: "Lecturer" },
      { key: "topic", label: "Topic" },
      { key: "class_grade", label: "Class" },
    ],
    fields: [
      { name: "lecturer_name", label: "Guest lecturer's name", required: true },
      { name: "lecturer_qualification", label: "Qualification" },
      { name: "lecturer_email", label: "Email", type: "email" },
      { name: "lecturer_phone", label: "Phone", type: "tel" },
      { name: "lecturer_experience", label: "Work experience", placeholder: "e.g. 8 years as a network engineer" },
      { name: "topic", label: "Topic covered", required: true },
      // The class list depends on the lab: one lab is filled in silently, with
      // several the first is preselected and can be changed.
      { name: "lab_id", label: "Lab", type: "select", optionsKey: "labs", required: true, autoFor: ["VT"], quiet: true,
        defaultValue: FIRST_LAB },
      { name: "class_grade", label: "Class", type: "select", dynamicOptions: CLASS_BY_LAB, required: true, remember: true },
      { name: "job_role_id", label: "Job role", type: "select", dynamicOptions: JOBROLE_BY_LAB,
        derive: DERIVE_JOB_ROLE("class_grade"), deriveNote: JOB_ROLE_NOTE,
        disabledWhen: (v) => !v.class_grade, dependsLabel: "class" },
      {
        name: "sections", label: "Section(s)", type: "multiselect",
        dynamicOptions: SECTIONS_FOR("class_grade"), dependsOn: { field: "class_grade" },
        remember: true,
      },
      // everyone starts "not attended"; the trainer taps Attend per student
      { name: "student_marks", label: "Students", type: "studentmarks", mode: "attend",
        classField: "class_grade", sectionField: "sections" },
      { name: "reporting_date", label: "Date", required: true, ...PAST_DATE },
      // four photos of the lecture, all needed (api/registry.py checks it too)
      ...photoSet(["photo_url", "photo_2_url", "photo_3_url", "photo_4_url"]),
      reportField,
    ],
  },
  equipment: {
    label: "Lab Equipment", singular: "Equipment", icon: "🖥️", group: "Daily Operations",
    rowActions: [{ action: "view", roles: ["DEPT"] }],   // a department login reads every detail
    searchHint: "Search by equipment name, description or note",
    columns: [
      { key: "name", label: "Equipment" },
      { key: "lab_name", label: "Lab" },
      { key: "trainer_name", label: "Trainer" },
      { key: "receipt_date", label: "Date" },
      { key: "current_status", label: "Current status", badge: true, onlyFor: ["DEPT"] },
    ],
    fields: [
      // Every item is owned by a trainer, so it can be handed over when one
      // leaves. A trainer's own equipment is always theirs (the server
      // enforces it); they see it filled in, not a choice.
      { name: "trainer_id", label: "Vocational Trainer", type: "select", optionsKey: "trainers", required: true, autoFor: ["VT"], readOnlyFor: ["VT"] },
      // one lab: filled in; several: the first is preselected, still changeable
      { name: "lab_id", label: "Lab", type: "select", optionsKey: "labs", required: true, autoFor: ["VT"],
        defaultValue: ({ options }) => options?.labs?.[0]?.value },
      { name: "name", label: "Equipment name", required: true, placeholder: "e.g. Desktop computer" },
      { name: "receipt_date", label: "Date", required: true, ...PAST_DATE },
      { name: "details", label: "Description", type: "textarea" },
      { name: "photo_url", label: "Photo of the equipment", type: "file", accept: "image/*" },
      { name: "note", label: "Note", type: "textarea", rows: 2, placeholder: "Any short note" },
    ],
  },
  "equipment-maintenance": {
    rowActions: [{ action: "resolve", roles: ["DM", "OA"] }],   // the admin resolves it; the trainer is told
    label: "Maintenance Log", singular: "Maintenance", icon: "🔧", group: "Daily Operations",
    searchHint: "Search by issue or note",
    columns: [
      { key: "date", label: "Date" },
      { key: "equipment_name", label: "Equipment" },
      { key: "issue", label: "Issue" },
      { key: "logged_by", label: "Logged by", hideFor: ["VT"] },
      { key: "maintenance_status", label: "Status", badge: true },
      { key: "action", label: "Resolution" },
    ],
    fields: [
      { name: "equipment_id", label: "Lab equipment", type: "select", optionsKey: "equipment", async: true, required: true },
      { name: "date", label: "Date", required: true, ...PAST_DATE },
      { name: "issue", label: "Issue", type: "textarea", required: true },
      // always Reported when a trainer logs it; an admin moves it on (Resolve)
      { name: "maintenance_status", label: "Status", type: "select", enumKey: "maintenance_status", defaultValue: "Reported", readOnlyFor: ["VT"] },
      { name: "note", label: "Note", type: "textarea", rows: 2, placeholder: "Any short note" },
    ],
  },

  // ---------------- INTERNSHIP ----------------
  employers: {
    label: "Employers", singular: "Employer", icon: "🏢", group: "Internship & Placement",
    columns: [
      { key: "org_name", label: "Organisation" },
      { key: "poc_email", label: "Contact" },
      { key: "district", label: "District" },
      { key: "is_active", label: "Active", badge: true },
    ],
    fields: [
      { name: "org_name", label: "School / organisation name", required: true, group: "Business" },
      { name: "business_description", label: "Business description", type: "textarea", group: "Business" },
      { name: "employee_count", label: "Number of employees", type: "select", enumKey: "employee_count", group: "Business" },
      { name: "year_of_foundation", label: "Year of foundation", type: "number", min: 1800, max: 2100, group: "Business" },
      { name: "sector_id", label: "Lab / sector", type: "select", ...SECTOR, group: "Business", hint: "One of the sectors your organisation runs labs in." },
      { name: "is_active", label: "Active?", type: "checkbox", defaultValue: true, group: "Business" },

      { name: "first_name", label: "First name", group: "Contact person" },
      { name: "last_name", label: "Last name", group: "Contact person" },
      { name: "gender", label: "Gender", type: "select", enumKey: "genders", group: "Contact person" },

      { name: "branch_name", label: "Branch name", group: "Office address" },
      { name: "branch_address", label: "Branch address", type: "textarea", group: "Office address" },
      { name: "poc_mobile", label: "POC mobile number", type: "tel", group: "Office address" },
      { name: "poc_email", label: "POC email ID", type: "email", group: "Office address" },
      { name: "state", label: "State", type: "select", dynamicOptions: NAME_OPTS("states"), group: "Office address" },
      { name: "district", label: "District", type: "select", dynamicOptions: NAME_OPTS("districts"), group: "Office address" },
      { name: "pincode", label: "Pincode", group: "Office address" },
    ],
  },
  "employer-student-maps": {
    label: "Employer-Student Maps", singular: "Mapping", icon: "🔗", group: "Internship & Placement",
    columns: [
      { key: "student_name", label: "Student" },
      { key: "academic_year", label: "AY" },
      { key: "status", label: "Status", badge: true },
      { key: "ojt_hours_logged", label: "OJT hrs" },
    ],
    formHint: "Map a student to the employer they are interning with.",
    fields: [
      { name: "student_id", label: "Student", type: "select", optionsKey: "students", async: true, required: true, group: "Mapping" },
      { name: "employer_id", label: "Employer", type: "select", optionsKey: "employers", async: true, required: true, group: "Mapping" },
      { name: "job_role_id", label: "Job role", type: "select", ...JOBROLE, derive: FROM_STUDENT("job_role_id"), deriveNote: STUDENT_NOTE, autoFor: ["VT"], group: "Mapping" },
      { name: "academic_year", label: "Academic year", type: "select", ...AY, valueKey: "label", derive: FROM_STUDENT("academic_year"), deriveNote: STUDENT_NOTE, autoFor: ["VT", "PR", "DM"], group: "Mapping" },
      { name: "start_date", label: "Start date", type: "date", group: "Internship" },
      { name: "end_date", label: "End date", type: "date", group: "Internship" },
      { name: "status", label: "Status", type: "select", options: ["ongoing", "completed"], defaultValue: "ongoing", group: "Internship" },
      { name: "ojt_hours_target", label: "OJT hours target", type: "number", min: 0, defaultValue: 50, group: "Internship" },
      { name: "ojt_hours_logged", label: "OJT hours logged", type: "number", min: 0, group: "Internship" },
    ],
  },
  diaries: {
    label: "Daily Diaries", singular: "Diary", icon: "📔", group: "Internship & Placement",
    columns: [
      { key: "date", label: "Date" },
      { key: "student_name", label: "Student" },
      { key: "hours_spent", label: "Hours" },
    ],
    fields: [
      // Staff record a student's diary - school, lab, class and section come
      // from the chosen student's record.
      { name: "student_id", label: "Student", type: "select", optionsKey: "students", async: true, required: true },
      { name: "school_id", label: "School", type: "select", ...SCHOOL, derive: FROM_STUDENT("school_id"), deriveNote: STUDENT_NOTE, autoFor: ["VT"] },
      { name: "lab_id", label: "Lab", type: "select", ...LAB_BY_SCHOOL, derive: FROM_STUDENT("lab_id"), deriveNote: STUDENT_NOTE, autoFor: ["VT"] },
      { name: "class_grade", label: "Class", type: "select", enumKey: "class_grades", derive: FROM_STUDENT("class_grade"), deriveNote: STUDENT_NOTE },
      { name: "section", label: "Section", derive: FROM_STUDENT("section"), deriveNote: STUDENT_NOTE },
      { name: "date", label: "Date", type: "date", required: true, defaultValue: today },
      { name: "employer_id", label: "Employer", type: "select", optionsKey: "employers", async: true, hint: "The student's current internship placement." },
      { name: "learning", label: "What did the student learn today?", type: "textarea", rows: 5, required: true },
      { name: "hours_spent", label: "Hours spent", type: "number", min: 0, max: 24 },
      { name: "photo_url", label: "Photo (optional)", type: "file", accept: "image/*" },
    ],
  },
  "ojt-placements": {
    label: "OJT / Placement", singular: "OJT / Placement", icon: "🎓", group: "Internship & Placement",
    rowActions: [{ action: "view", roles: ["DEPT"] }],   // a department login reads every detail
    columns: [
      { key: "student_name", label: "Student" },
      { key: "ojt_hours_logged", label: "OJT hrs" },
      { key: "placement_placed", label: "Placed", badge: true },
    ],
    fields: [
      { name: "student_id", label: "Student", type: "select", optionsKey: "students", async: true, required: true, group: "Student" },
      { name: "academic_year", label: "Academic year", type: "select", ...AY, valueKey: "label", derive: FROM_STUDENT("academic_year"), deriveNote: STUDENT_NOTE, autoFor: ["VT", "PR", "DM"], group: "Student" },
      { name: "job_role_id", label: "Job role", type: "select", ...JOBROLE, derive: FROM_STUDENT("job_role_id"), deriveNote: STUDENT_NOTE, autoFor: ["VT"], group: "Student" },
      { name: "ojt_establishment", label: "OJT establishment", group: "OJT" },
      { name: "ojt_hours_required", label: "OJT hours required", type: "number", min: 0, defaultValue: 50, group: "OJT" },
      { name: "ojt_hours_logged", label: "OJT hours logged", type: "number", min: 0, group: "OJT" },
      { name: "ojt_start", label: "OJT start", type: "date", group: "OJT" },
      { name: "ojt_end", label: "OJT end", type: "date", group: "OJT" },
      { name: "apprenticeship_interested", label: "Interested in apprenticeship?", type: "checkbox", group: "Apprenticeship" },
      { name: "apprenticeship_placed", label: "Apprenticeship placed?", type: "checkbox", group: "Apprenticeship" },
      { name: "apprenticeship_employer_id", label: "Apprenticeship employer", type: "select", optionsKey: "employers", async: true, showIf: (v) => !!v.apprenticeship_placed, group: "Apprenticeship" },
      { name: "placement_interested", label: "Interested in placement?", type: "checkbox", group: "Placement" },
      { name: "placement_placed", label: "Placed?", type: "checkbox", group: "Placement" },
      { name: "placement_employer_id", label: "Placement employer", type: "select", optionsKey: "employers", async: true, showIf: (v) => !!v.placement_placed, group: "Placement" },
      { name: "placement_letter_date", label: "Placement letter date", type: "date", showIf: (v) => !!v.placement_placed, group: "Placement" },
      { name: "placement_letter_url", label: "Placement letter", type: "file", showIf: (v) => !!v.placement_placed, group: "Placement" },
    ],
  },

  // ---------------- CROSS-CUTTING ----------------
  feedback: {
    label: "Feedback", singular: "Feedback", icon: "💬", group: "Cross-cutting",
    searchHint: "Search subject or comments",
    columns: [
      { key: "date", label: "Date" },
      { key: "source", label: "Source" },
      { key: "subject", label: "Subject" },
      { key: "rating", label: "Rating" },
    ],
    fields: [
      { name: "date", label: "Date", type: "date", defaultValue: today },
      {
        name: "source", label: "Source", type: "select",
        options: ["student", "teacher", "inspection team"],
        defaults: { VT: "teacher", PR: "teacher" },
      },
      { name: "subject", label: "Subject" },
      { name: "rating", label: "Rating (1-5)", type: "number", min: 1, max: 5 },
      { name: "comments", label: "Comments", type: "textarea" },
      { name: "school_id", label: "School", type: "select", ...SCHOOL, autoFor: ["PR", "VT"] },
      { name: "lab_id", label: "Lab", type: "select", ...LAB_BY_SCHOOL, autoFor: ["VT"] },
    ],
  },
  notifications: {
    label: "Notifications", singular: "Notification", icon: "🔔", group: "Administration",
    roles: ["SA", "OA"],
    columns: [
      { key: "title", label: "Title" },
      { key: "category", label: "Category" },
      { key: "is_read", label: "Read", badge: true },
    ],
    fields: [
      { name: "title", label: "Title", required: true },
      { name: "body", label: "Body", type: "textarea" },
      { name: "category", label: "Category", type: "select", options: ["issue", "verification", "endorsement", "sla"] },
      { name: "link", label: "Link", placeholder: "/app/issues?workflow_status=open" },
    ],
  },
};

// Sections a role must not see as pages of their own. The role can still read
// them through the API, because its forms' dropdowns load from them (e.g. a
// trainer's attendance form lists curriculum modules/units/sessions) - this
// only removes the page, from the sidebar and from direct URLs.
/* An org admin sees nothing until they pick where to look: a state for the
   districts list, a district for the schools list, and a district then a
   school for everything that happens in a school. `param` is how the list
   asks the server for it. States - and set-up lists that belong to no school
   (years, sectors, job roles, categories) - show straight away. */
export const ORG_ADMIN_SCOPE = {
  districts: { needs: "state", param: "state_id" },
  schools: { needs: "district", param: "district_id" },
  principals: { needs: "school", param: "linked_school_id" },
  ...Object.fromEntries([
    "labs", "trainers", "students", "assessments", "attendance", "class-attendance", "principal-issues",
    "issues", "field-visits", "guest-lectures", "equipment", "equipment-maintenance", "ojt-placements",
  ].map((k) => [k, { needs: "school", param: "school_id" }])),
};

// the filters an org admin gets on each list (no search boxes for them). A
// list kept by lab is filtered by its trade (sector_id), not by lab: lab names
// repeat a trade school after school ("IT/ITeS Lab" x 247)
const ORG_ADMIN_FILTERS = {
  states: [], districts: [], sectors: [], "social-categories": [], principals: [],
  schools: ["school_type"],
  labs: ["sector_id"],
  trainers: ["sector_id", "trainer_status"],
  "academic-years": ["is_current"],
  "job-roles": ["sector_id", "class_band"],
  students: ["sector_id", "class_grade", "section", "academic_year", "verification_status", "enrolment_status"],
  assessments: ["academic_year", "assessment_type", "result"],
  attendance: ["trainer_id", "sector_id", "date", "endorsement_status"],
  "class-attendance": ["trainer_id", "sector_id", "class_grade", "section", "date", "endorsement_status"],
  "principal-issues": ["workflow_status", "academic_year"],
  "org-issues": ["workflow_status", "academic_year"],
  "dept-issues": ["workflow_status"],
  issues: ["trainer_id", "sector_id", "workflow_status", "academic_year"],
  "field-visits": ["sector_id", "academic_year", "class_grade", "section"],
  "guest-lectures": ["sector_id", "academic_year", "class_grade", "section"],
  equipment: ["sector_id", "trainer_id"],
  "equipment-maintenance": ["maintenance_status"],
  "ojt-placements": ["academic_year", "placement_placed", "apprenticeship_placed"],
  notifications: ["category", "is_read"],
};
for (const [key, cols] of Object.entries(ORG_ADMIN_FILTERS)) {
  // district managers (and department logins) work the same lists the same way
  if (MODULES[key]) MODULES[key].filtersFor = { ...(MODULES[key].filtersFor || {}), OA: cols, DM: cols, DEPT: cols };
}

export const HIDDEN_SECTIONS = {
  // feedback: switched off for trainers for now - remove it here to bring it back
  VT: ["sectors", "modules", "units", "sessions", "diaries", "employers", "employer-student-maps", "trainers", "feedback"],
  // feedback: switched off for principals for now too
  PR: ["sectors", "modules", "units", "sessions", "diaries", "employers", "employer-student-maps", "equipment-maintenance", "feedback"],
  // org admins: no curriculum tabs, employer lists or daily diaries; feedback off for now too
  // (notifications: they have their own, from the bell - not this list of everyone's)
  OA: ["modules", "units", "sessions", "diaries", "employers", "employer-student-maps", "feedback", "notifications"],
  // district managers: the same (feedback off for now too); notifications are their own, from the bell
  DM: ["modules", "units", "sessions", "diaries", "employers", "employer-student-maps", "feedback", "notifications"],
  // the super admin reads everything else; notifications are their own, from the bell
  SA: ["modules", "units", "sessions", "diaries", "feedback", "notifications", "employers", "employer-student-maps"],
};

export const isSectionHidden = (role, key) => !!HIDDEN_SECTIONS[role]?.includes(key);

// the sidebar group a module sits in for this role (`groupFor` moves it,
// e.g. Trainers into Master Data beside Labs for org admins)
export const groupOf = (mod, role) => mod?.groupFor?.[role] || mod?.group;
// a module's name for this role (`labelFor`: e.g. "My Issues" is "Org Admin Issues" to the super admin)
export const labelOf = (mod, role) => mod?.labelFor?.[role] || mod?.label;

// the modules this user can open, in catalog order: [[key, module], ...]
export const visibleModules = (boot, role) =>
  Object.entries(MODULES).filter(([key]) => boot?.resources?.[key] && !isSectionHidden(role, key));

// the sidebar shows this group as one entry opening a tabbed page
export const MASTER_GROUP = "Master Data";

export const NAV_GROUPS = [
  "Master Data",
  "People & Students",
  "Daily Operations",
  "Internship & Placement",
  "Cross-cutting",
  "Administration",
];

// Each role opens the app on the work it actually does: a trainer's day is
// daily entries, an admin's is the master data behind them.
export const NAV_GROUP_ORDER = {
  SA: NAV_GROUPS,
  OA: NAV_GROUPS,
  DM: ["People & Students", "Daily Operations", "Master Data", "Internship & Placement", "Cross-cutting", "Administration"],
  DEPT: ["People & Students", "Daily Operations", "Internship & Placement"],
  PR: ["Daily Operations", "People & Students", "Internship & Placement", "Master Data", "Cross-cutting", "Administration"],
  VT: ["Daily Operations", "People & Students", "Internship & Placement", "Master Data", "Cross-cutting", "Administration"],
};

export { YESNO };
