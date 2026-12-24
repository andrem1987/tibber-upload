"use strict";
const $ = s => document.querySelector(s), form = $("#login"), f = form.elements;
let setup = false;

fetch("/api/auth").then(r => r.json()).then(d => {
  setup = d.setup;
  if (setup) {
    document.title = "Zugang festlegen – Tibber Zählerstand";
    $("#intro").hidden = $("#repeat-box").hidden = false;
    $(".check").hidden = true;
    $("#pw-label").textContent = "Passwort (mindestens 8 Zeichen)";
    f.password.autocomplete = "new-password"; f.password.minLength = 8;
    f.repeat.required = true;
    $("[type=submit]").textContent = "Zugang festlegen";
  }
  form.hidden = false;
  f.user.focus();
}).catch(() => { $("#offline").textContent = "Die App ist nicht erreichbar. Läuft der Container?"; });

form.onsubmit = async e => {
  e.preventDefault();
  const out = $("#error"), btn = $("[type=submit]");
  out.textContent = "";
  if (setup && f.password.value !== f.repeat.value) { out.textContent = "Die Passwörter stimmen nicht überein."; return; }
  btn.disabled = true;
  try {
    const r = await fetch(setup ? "/api/setup" : "/api/login", {
      method: "POST", headers: { "Content-Type": "application/json", "X-App": "1" },
      body: JSON.stringify({ user: f.user.value, password: f.password.value, remember: f.remember.checked }),
    });
    if (r.ok) { location.href = "/"; return; }
    const d = await r.json().catch(() => ({}));
    out.textContent = typeof d.detail === "string" ? d.detail : "Prüfe Benutzername und Passwort.";
    if (!setup) { f.password.value = ""; f.password.focus(); }
  } catch { out.textContent = "Die App ist nicht erreichbar. Läuft der Container?"; }
  btn.disabled = false;
};
