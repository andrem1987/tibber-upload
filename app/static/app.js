"use strict";
const $ = (s, r = document) => r.querySelector(s);
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
flatpickr.localize(flatpickr.l10ns.de);

let state, reading = null;
const NAMES = { openhab: "openHAB", homeassistant: "Home Assistant" };

async function api(method, path, body) {
  let r;
  try {
    r = await fetch("/api" + path, { method, headers: { "Content-Type": "application/json", "X-App": "1" }, body: body && JSON.stringify(body) });
  } catch { throw new Error("Die App ist nicht erreichbar. Läuft der Container?"); }
  if (r.status === 401) { location.href = "/login"; return new Promise(() => {}); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail
    : Array.isArray(data.detail) ? "Ungültige Eingabe bei: " + data.detail.map(d => d.loc.slice(1).join(" ")).join(", ")
    : `Fehler ${r.status}`);
  return data;
}

const fmt = (ts, opt) => new Intl.DateTimeFormat("de-DE", { timeZone: state.timezone, ...opt }).format(new Date(ts * 1000));
const when = ts => fmt(ts, { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
const kwh = v => v.toLocaleString("de-DE") + "\u00a0kWh";
const parts = d => new Date(d + "T12:00:00");
const deDate = d => parts(d).toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });

function describe(s) {
  const d = parts(s.date);
  return {
    once: () => deDate(s.date),
    daily: () => "Täglich",
    weekly: () => "Jeden " + d.toLocaleDateString("de-DE", { weekday: "long" }),
    monthly: () => `Monatlich am ${d.getDate()}.` + (d.getDate() > 28 ? " (sonst am letzten Tag)" : ""),
    month_end: () => "Monatlich am letzten Tag",
  }[s.repeat]() + `, ${s.time} Uhr`;
}

/* ---------- Zählwerk ---------- */
function drawCounter(value) {
  const box = $("#counter");
  const text = value === null ? "–––––––" : value.toFixed(1).replace(".", "").padStart(7, "0");
  if (box.querySelectorAll(".drum").length !== text.length) {
    box.replaceChildren(...[...text].map((_, i) => {
      const strip = el("i");
      for (let n = 0; n < 10; n++) strip.append(el("b", { textContent: n }));
      const last = i === text.length - 1;
      return el("span", { className: "drum" + (last ? " dec first" : "") }, strip);
    }), el("span", { className: "unit", textContent: "kWh" }));
    box.offsetWidth; // Startposition festhalten, damit die Rollen sichtbar drehen
  }
  box.querySelectorAll(".drum i").forEach((s, i) => { s.style.transform = `translateY(${value === null ? 0 : -text[i] * 10}%)`; });
  box.style.opacity = value === null ? .45 : 1;
  box.setAttribute("aria-label", value === null ? "Noch kein Zählerstand" : `Zählerstand ${kwh(value)}`);
}

async function loadReading() {
  const note = $("#reading-note"), s = state.settings;
  reading = null;
  note.classList.remove("bad");
  if (!s.source_url || !s.source_item) {
    drawCounter(null);
    note.textContent = "Wähle in den Einstellungen openHAB oder Home Assistant und das Item deines Stromzählers aus.";
  } else {
    note.textContent = "Zählerstand wird abgelesen …";
    try {
      reading = await api("GET", "/reading");
      drawCounter(Math.floor(reading.kwh * 10 + 1e-6) / 10);
      note.textContent = `Aus ${NAMES[s.source]}, ${s.source_item}. Gesendet werden ganze Kilowattstunden: ${kwh(reading.value)}.`;
    } catch (e) { drawCounter(null); note.textContent = e.message; note.classList.add("bad"); }
  }
  $("#send").disabled = !reading;
}

/* ---------- Anzeige ---------- */
const STATUS = { ok: ["Gesendet", "good"], error: ["Fehler", "bad"], skipped: ["Übersprungen", ""], missed: ["Verpasst", "bad"] };

async function refresh() {
  state = await api("GET", "/state");
  const next = state.schedules.filter(s => s.enabled && s.next_run).map(s => s.retry_at || s.next_run);
  $("#next").textContent = next.length ? when(Math.min(...next)) : "Kein Zeitpunkt aktiv";
  const l = state.last_ok;
  $("#last").textContent = l ? `${kwh(l.value)} am ${when(l.ts)}` : "Noch nichts gesendet";
  $("#open-password").hidden = state.password_from_env;

  $("#schedules").replaceChildren(...(state.schedules.length ? state.schedules.map(scheduleRow)
    : [el("li", { className: "empty", textContent: "Noch keine Zeitpunkte. Ohne Zeitpunkt sendet die App nur, wenn du es selbst auslöst." })]));
  await loadRuns();
}

/* ---------- Protokoll ---------- */
let page = 1;
const expanded = new Set(); // aufgeklappte Einträge bleiben beim automatischen Aktualisieren offen

async function loadRuns(p = page) {
  const d = await api("GET", `/runs?page=${p}`);
  page = d.page;
  $("#runs").replaceChildren(...(d.runs.length ? d.runs.map(runRow)
    : [el("li", { className: "empty", textContent: "Hier steht später jede Übermittlung mit der Antwort von Tibber." })]));
  $("#pager").hidden = d.pages < 2;
  $("#page-info").textContent = `Seite ${d.page} von ${d.pages}`;
  $("#newer").disabled = d.page <= 1;
  $("#older").disabled = d.page >= d.pages;
  markOverflow();
}
function runRow(r) {
  const msg = el("span", { className: "msg", id: `run-${r.id}`, textContent: (r.value !== null ? `${kwh(r.value)}. ` : "") + `${r.message} (${r.origin})` });
  const btn = el("button", { className: "fold", hidden: true });
  btn.setAttribute("aria-controls", msg.id);
  const li = el("li", {},
    el("span", { textContent: fmt(r.ts, { day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" }) }),
    el("span", { className: STATUS[r.status][1], textContent: STATUS[r.status][0] }), msg, btn);
  const show = () => {
    const open = expanded.has(r.id);
    li.classList.toggle("open", open);
    btn.setAttribute("aria-expanded", open);
    btn.ariaLabel = open ? "Text einklappen" : "Ganzen Text anzeigen";
  };
  btn.onclick = () => { expanded.has(r.id) ? expanded.delete(r.id) : expanded.add(r.id); show(); };
  show();
  return li;
}
// Der Pfeil erscheint nur, wenn der Text nicht in eine Zeile passt.
function markOverflow() {
  document.querySelectorAll("#runs li:not(.empty)").forEach(li => {
    const m = $(".msg", li);
    $(".fold", li).hidden = !li.classList.contains("open") && m.scrollWidth <= m.clientWidth;
  });
}
addEventListener("resize", markOverflow);
document.fonts?.ready.then(markOverflow);
$("#newer").onclick = () => loadRuns(page - 1).catch(e => alert(e.message));
$("#older").onclick = () => loadRuns(page + 1).catch(e => alert(e.message));

function scheduleRow(s) {
  const done = s.repeat === "once" && !s.next_run, name = describe(s);
  const info = done ? "Erledigt" : !s.enabled ? "Pausiert" : s.retry_at ? `Fehlgeschlagen, neuer Versuch ${when(s.retry_at)}`
    : s.repeat === "once" ? "Einmalig" : `Nächster Termin ${when(s.next_run)}`;
  const sw = el("input", { type: "checkbox", className: "switch", checked: !!s.enabled, disabled: done, ariaLabel: `${name} aktiv` });
  sw.onchange = () => act(() => api("PATCH", `/schedules/${s.id}`, { enabled: sw.checked }));
  const edit = el("button", { className: "quiet", textContent: "Ändern", ariaLabel: `${name} ändern`, onclick: () => openSchedule(s) });
  const del = el("button", { className: "quiet", textContent: "Löschen", ariaLabel: `${name} löschen`,
    onclick: () => confirm(`„${name}“ löschen?`) && act(() => api("DELETE", `/schedules/${s.id}`)) });
  return el("li", { className: s.enabled ? "" : "off" }, sw,
    el("div", { className: "what" }, el("strong", { textContent: name }), el("span", { className: s.retry_at ? "retry" : "", textContent: info })), edit, del);
}

async function act(fn) {
  try { await fn(); } catch (e) { alert(e.message); }
  await refresh().catch(() => {});
}
async function busy(btn, fn) {
  btn.disabled = true;
  try { await fn(); } finally { btn.disabled = false; }
}
document.querySelectorAll("[data-close]").forEach(b => b.onclick = () => b.closest("dialog").close());

/* ---------- Zeitpunkte: Date/Timepicker ---------- */
const sd = $("#schedule-dialog");
let editing = null, datePicker, timePickers = [];
const iso = d => flatpickr.formatDate(d, "Y-m-d");
const todayIso = () => new Intl.DateTimeFormat("sv-SE", { timeZone: state.timezone }).format(new Date());

function buildDatePicker(selected) {
  datePicker?.destroy();
  const single = editing || $("#repeat").value === "daily";
  datePicker = flatpickr("#dates", {
    inline: true, mode: single ? "single" : "multiple", dateFormat: "Y-m-d", defaultDate: single ? selected[0] : selected,
    minDate: editing && editing.date < todayIso() ? editing.date : todayIso(), onChange: summarize,
  });
}
function addTime(value) {
  const input = el("input", { ariaLabel: "Uhrzeit" });
  const row = el("div", { className: "time-row" }, input);
  $("#times").append(row);
  const fp = flatpickr(input, { enableTime: true, noCalendar: true, time_24hr: true, dateFormat: "H:i", defaultDate: value,
    minuteIncrement: 1, allowInput: true, static: true, disableMobile: true, onChange: summarize }); // static: Picker bleibt im Dialog direkt am Feld
  timePickers.push(fp);
  if (timePickers.length > 1) row.append(el("button", { type: "button", className: "quiet", textContent: "Entfernen", onclick: () => {
    fp.destroy(); row.remove(); timePickers = timePickers.filter(p => p !== fp); summarize();
  } }));
  summarize();
}
function selection() {
  const repeat = $("#repeat").value;
  return { repeat, dates: repeat === "month_end" ? [todayIso()] : (datePicker?.selectedDates || []).map(iso).sort(),
    times: [...new Set(timePickers.map(p => p.input.value.trim()).filter(Boolean))].sort() };
}
function summarize() {
  const { repeat, dates, times } = selection();
  $("#sd-error").textContent = "";
  $("#date-box").hidden = repeat === "month_end";
  $("#date-label").textContent = { once: editing ? "Tag" : "Tage (mehrere möglich)", daily: "Beginnt am", weekly: editing ? "Wochentag" : "Wochentage (mehrere möglich)",
    monthly: editing ? "Tag im Monat" : "Tage im Monat (mehrere möglich)" }[repeat] || "";
  const n = [...new Set(dates.flatMap(d => times.map(t => describe({ repeat, date: d, time: t }))))];
  $("#summary").textContent = !n.length ? "Wähle mindestens einen Tag und eine Uhrzeit."
    : (n.length > 1 ? `${n.length} Zeitpunkte: ` : "") + n.slice(0, 4).join("; ") + (n.length > 4 ? " …" : "");
  $("#sd-save").disabled = !n.length;
}
function openSchedule(s) {
  editing = s || null;
  timePickers.forEach(p => p.destroy()); timePickers = []; $("#times").replaceChildren();
  $("#sd-title").textContent = s ? "Zeitpunkt ändern" : "Zeitpunkte hinzufügen";
  $("#sd-save").textContent = s ? "Speichern" : "Hinzufügen";
  $("#time-label").textContent = s ? "Uhrzeit" : "Uhrzeiten";
  $("#add-time").hidden = !!s;
  $("#repeat").value = s ? s.repeat : "once";
  buildDatePicker(s ? [s.date] : []);
  addTime(s ? s.time : "23:45");
  sd.showModal();
}
$("#add").onclick = () => openSchedule();
$("#add-time").onclick = () => addTime("12:00");
$("#repeat").onchange = () => { buildDatePicker((datePicker?.selectedDates || []).map(iso)); summarize(); };
$("#schedule-form").onsubmit = e => {
  e.preventDefault();
  busy($("#sd-save"), async () => {
    const sel = selection();
    try {
      if (editing) await api("PUT", `/schedules/${editing.id}`, { repeat: sel.repeat, date: sel.dates[0], time: sel.times[0] });
      else await api("POST", "/schedules", sel);
      sd.close();
    } catch (err) { $("#sd-error").textContent = err.message; return; }
    await refresh();
  });
};

/* ---------- Senden ---------- */
$("#refresh").onclick = e => busy(e.target, loadReading);
$("#send").onclick = () => {
  $("#send-text").textContent = `${kwh(reading.value)} mit dem heutigen Ablesedatum an Tibber senden. Der Stand wird direkt vor dem Senden noch einmal abgelesen.`;
  $("#send-error").textContent = ""; $("#force").checked = false;
  $("#send-dialog").showModal();
};
$("#send-form").onsubmit = e => {
  e.preventDefault();
  busy(e.submitter || $("#send-form .primary"), async () => {
    try {
      const r = await api("POST", "/send", { force: $("#force").checked });
      page = 1; // neuer Eintrag steht oben auf der ersten Seite
      if (r.status === "ok") $("#send-dialog").close(); else $("#send-error").textContent = r.message;
    } catch (err) { $("#send-error").textContent = err.message; }
    await refresh();
  });
};

/* ---------- Einstellungen ---------- */
const sf = $("#settings-form");
function sourceHints() {
  const ha = sf.source.value === "homeassistant";
  sf.source_url.placeholder = ha ? "http://homeassistant:8123" : "http://openhab:8080";
  $("#item-label").textContent = ha ? "Entität" : "Item";
  $("#load-items").textContent = ha ? "Speichern und Entitäten laden" : "Speichern und Items laden";
  sf.source_item.placeholder = ha ? "sensor.stromzaehler_bezug" : "Stromzaehler_Bezug";
  $("#token-hint").textContent = ha ? "Erforderlich. In Home Assistant im Benutzerprofil unter Sicherheit als langlebigen Zugangstoken erstellen."
    : "Nur nötig, wenn openHAB den Zugriff ohne Anmeldung nicht erlaubt.";
}
function meterOptions(list) {
  const s = state.settings, sel = $("#meter"), cur = s.tibber_register_id ? `${s.tibber_meter_id}|${s.tibber_register_id}` : "";
  sel.replaceChildren(el("option", { value: "", textContent: "Automatisch (aktueller Zähler)" }),
    ...list.map(m => el("option", { value: `${m.meter_id}|${m.register_id}`,
      textContent: `${m.meter_no || m.meter_id}, Zählwerk ${m.register_id}${m.current ? "" : " (nicht aktuell)"}` })));
  if (cur && ![...sel.options].some(o => o.value === cur)) sel.append(el("option", { value: cur, textContent: `Zählwerk ${s.tibber_register_id}` }));
  sel.value = cur;
}
function fillSettings() {
  const s = state.settings;
  for (const [k, v] of Object.entries(s)) {
    const f = sf.elements[k];
    if (!f) continue;
    if (f.type === "checkbox") f.checked = v; else f.value = v;
  }
  for (const k of ["source_token", "tibber_password"]) {
    sf[k].value = ""; sf[k].placeholder = s[k + "_set"] ? "Gespeichert, leer lassen zum Beibehalten" : "";
  }
  for (const k of state.env) {
    const f = sf.elements[k];
    (f instanceof RadioNodeList ? [...f] : [f]).forEach(i => { i.disabled = true; i.title = "Über eine Umgebungsvariable vorgegeben"; });
  }
  meterOptions([]); sourceHints();
  $("#items-result").textContent = $("#meters-result").textContent = $("#set-error").textContent = "";
}
async function saveSettings() {
  if (!sf.reportValidity()) throw new Error("Prüfe die markierte Eingabe.");
  const b = {};
  for (const f of sf.elements) {
    if (!f.name || f.disabled || (f.type === "radio" && !f.checked)) continue;
    b[f.name] = f.type === "checkbox" ? f.checked : f.type === "number" ? Number(f.value) : f.value;
  }
  [b.tibber_meter_id, b.tibber_register_id] = $("#meter").value ? $("#meter").value.split("|") : ["", ""];
  state.settings = await api("PUT", "/settings", b);
}
function check(btn, out, fn) {
  $(btn).onclick = e => busy(e.target, async () => {
    const o = $(out); o.className = "result"; o.textContent = "Wird geprüft …";
    try { await saveSettings(); o.textContent = await fn(); o.classList.add("good"); }
    catch (err) { o.textContent = err.message; o.classList.add("bad"); }
  });
}
check("#load-items", "#items-result", async () => {
  const items = await api("GET", "/items");
  $("#items").replaceChildren(...items.map(i => el("option", { value: i.id, label: [i.label, i.state].filter(Boolean).join(", ") })));
  return `Verbunden. ${items.length} Einträge mit Zahlenwert gefunden, wähle unten deinen Stromzähler aus.`;
});
check("#load-meters", "#meters-result", async () => {
  const m = await api("POST", "/tibber/meters");
  meterOptions(m);
  if (!m.length) throw new Error("Anmeldung erfolgreich, aber im Tibber-Konto gibt es keinen Zähler für die Selbstablesung.");
  return `Anmeldung erfolgreich. ${m.length === 1 ? "Ein Zählwerk" : m.length + " Zählwerke"} gefunden.`;
});
sf.querySelectorAll("[name=source]").forEach(r => r.onchange = sourceHints);
$("#open-settings").onclick = () => { fillSettings(); $("#settings-dialog").showModal(); };
$("#settings-dialog").onclose = () => refresh().then(loadReading).catch(() => {});
sf.onsubmit = async e => {
  e.preventDefault();
  try { await saveSettings(); $("#settings-dialog").close(); } catch (err) { $("#set-error").textContent = err.message; }
};

/* ---------- Zugang ---------- */
$("#logout").onclick = () => api("POST", "/logout").then(() => { location.href = "/login"; }, e => alert(e.message));
const pf = $("#password-form");
$("#open-password").onclick = () => { pf.reset(); $("#pw-error").textContent = ""; $("#settings-dialog").close(); $("#password-dialog").showModal(); };
pf.onsubmit = e => {
  e.preventDefault();
  const f = pf.elements, out = $("#pw-error");
  if (f.new.value !== f.repeat.value) { out.textContent = "Die neuen Passwörter stimmen nicht überein."; return; }
  busy($(".primary", pf), async () => {
    try { await api("POST", "/password", { current: f.current.value, new: f.new.value }); $("#password-dialog").close(); }
    catch (err) { out.textContent = err.message; }
  });
};

drawCounter(null);
refresh().then(loadReading).catch(e => { $("#reading-note").textContent = e.message; });
setInterval(() => refresh().catch(() => {}), 30000);
