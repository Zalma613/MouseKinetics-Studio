/* MouseKinetics Studio UI: Profiles.
 * Classic script: shares the page's global scope with the other files in js/, loaded in order by index.html.
 * A profile says who is working (no password). The list and the active profile live on the computer
 * (/api/profiles), so the phone app sees the same ones. The active name goes into the Jegyzőkönyv by itself and
 * fills the "who" of reviews, fixes and Journal entries. */
"use strict";

const profile = { list: [], active: "", fallback: "", asked: false };

function whoName() {
  return profile.active || profile.fallback || "";
}

function applyProfiles(r) {
  profile.list = r.profiles || [];
  profile.active = r.active || "";
  profile.fallback = r.default_user || "";
  // the review and the Journal read their "who" from these two fields; the profile fills them
  for (const id of ["inpReviewer", "inpJrRecorder"]) if ($(id)) $(id).value = profile.active;
  $("lblProfile").textContent = profile.active || "Profil választása";
  $("btnProfile").title = profile.active ? `Aktív profil: ${profile.active}` : "Nincs profil kiválasztva";
  if ($("lstProfiles")) renderProfileList();
  if (typeof loadValGuide === "function") loadValGuide(); // the scoring guide follows whoever is active
}

async function loadProfiles() {
  try {
    applyProfiles(await (await api("/api/profiles")).json());
  } catch (_) { /* older program or offline: the field stays empty and the computer's name is used */ }
  // nobody chosen yet: ask once per page load
  if (!profile.active && !profile.asked) {
    profile.asked = true;
    openProfileDialog();
  }
}

function renderProfileList() {
  const ul = $("lstProfiles");
  ul.innerHTML = "";
  for (const name of profile.list) {
    const li = el("li");
    const pick = el("button", { type: "button", className: "btn", textContent: name });
    pick.setAttribute("aria-current", String(name === profile.active));
    pick.addEventListener("click", async () => {
      try {
        applyProfiles(await (await api("/api/profiles/active", { method: "PUT", body: JSON.stringify({ name }) })).json());
        $("dlgProfile").close();
      } catch (err) { setStatus("stProfile", err.message, "error"); }
    });
    const del = el("button", { type: "button", className: "btn btn-quiet", textContent: "×" });
    del.setAttribute("aria-label", `${name} profil törlése`);
    del.addEventListener("click", async () => {
      if (!(await confirmDialog(`A(z) „${name}” profil törlése? A jegyzőkönyv korábbi sorai megmaradnak.`, { ok: "Törlés" }))) return;
      try {
        applyProfiles(await (await api("/api/profiles/delete", { method: "POST", body: JSON.stringify({ name }) })).json());
      } catch (err) { setStatus("stProfile", err.message, "error"); }
    });
    li.append(pick, del);
    ul.appendChild(li);
  }
}

function openProfileDialog() {
  const dlg = $("dlgProfile");
  setStatus("stProfile", "");
  renderProfileList();
  if (dlg.showModal && !dlg.open) dlg.showModal();
  if (!profile.list.length) $("inpProfileNew").focus();
}

function bindProfile() {
  $("btnProfile").addEventListener("click", openProfileDialog);
  $("btnProfileClose").addEventListener("click", () => $("dlgProfile").close());
  $("frmProfileNew").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const name = $("inpProfileNew").value.trim();
    if (!name) return;
    try {
      applyProfiles(await (await api("/api/profiles", { method: "POST", body: JSON.stringify({ name }) })).json());
      $("inpProfileNew").value = "";
      $("dlgProfile").close();
    } catch (err) { setStatus("stProfile", err.message, "error"); }
  });
  loadProfiles();
}
