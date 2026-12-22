const API = "https://api.github.com";
const RAW = "https://raw.githubusercontent.com";
const REPO = "BulthuisRick/klootschiet-standen";
const BRANCH_PREFIX = "reclame-op-tv-";
const TOKEN_KEY = "klootschiet-standen-token";
const POLL_SECONDS = 10;
const MAX_POLLS = 90;
const MAX_FAILURES = 6;
const MAX_WIDTH = 1200;
const MAX_HEIGHT = 400;

const $ = id => document.getElementById(id);
const sleep = seconds => new Promise(r => setTimeout(r, seconds * 1000));
const isoDate = date => date.toLocaleDateString("sv-SE");
let pending = null;
let busy = false;

async function api(method, path, body, accept = "application/vnd.github+json") {
  const res = await fetch(`${API}/repos/${REPO}${path}`, {
    method,
    cache: "no-store",
    headers: { Accept: accept, Authorization: `Bearer ${localStorage.getItem(TOKEN_KEY)}` },
    body: body && JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = (await res.json().catch(() => ({}))).message || "";
    const hint = {
      401: "Het token klopt niet of is verlopen. Wis het en maak een nieuw token.",
      403: "Het token heeft te weinig rechten, of GitHub weigert even.",
    }[res.status] || "GitHub gaf een fout.";
    throw new Error(`${hint} (${res.status} ${detail})`);
  }
  if (res.status === 204) return null;
  return accept.includes("raw") ? res.text() : res.json();
}

function status(text, { error = false, link = null, cancel = false } = {}) {
  $("status").hidden = !text;
  $("status").classList.toggle("error", error);
  $("statusText").textContent = text;
  $("statusLink").hidden = !link;
  if (link) $("statusLink").href = link;
  $("cancel").hidden = !cancel;
}

function setBusy(value) {
  busy = value;
  document.querySelectorAll("#app button").forEach(b => { b.disabled = busy; });
}

async function readSponsors() {
  const head = (await api("GET", "/git/ref/heads/main")).object.sha;
  const json = await api("GET", `/contents/web/sponsors.json?ref=${head}`, null, "application/vnd.github.raw+json");
  return { head, sponsors: JSON.parse(json) };
}

async function openChange() {
  const open = await api("GET", "/pulls?state=open&base=main&per_page=100");
  // Anyone can open a PR from a fork with this branch name; those must never be merged from here.
  return open.find(p => p.head.repo?.full_name === REPO && p.head.ref.startsWith(BRANCH_PREFIX));
}

async function readForChange() {
  // Checked before reading main: a change merged in between is then already in the list.
  if (await openChange()) throw new Error("Er loopt nog een andere wijziging. Probeer het over een paar minuten opnieuw. Blijft dit staan, ververs dan de pagina.");
  return readSponsors();
}

function yearAfter(date) {
  return isoDate(new Date(date.getFullYear() + 1, date.getMonth(), date.getDate()));
}

function period(s) {
  const today = isoDate(new Date());
  const show = d => new Date(d + "T12:00:00").toLocaleDateString("nl-NL", { day: "numeric", month: "short", year: "numeric" });
  const days = [s.from && `van ${show(s.from)}`, s.until && `t/m ${show(s.until)}`].filter(Boolean).join(" ") || "altijd";
  if (s.until && s.until < today) return `Verlopen: ${days}`;
  if (s.from && s.from > today) return `Nog niet te zien: ${days}`;
  return `Te zien: ${days}`;
}

async function showList() {
  const { head, sponsors } = await readSponsors();
  $("list").replaceChildren(...sponsors.map(s => {
    const li = document.createElement("li");
    if (s.logo) {
      const img = document.createElement("img");
      img.src = `${RAW}/${REPO}/${head}/web/${s.logo}`;
      img.alt = "";
      li.append(img);
    }
    const info = document.createElement("div");
    const small = document.createElement("small");
    small.textContent = s.news ? "Automatisch nieuws van de website" : period(s);
    info.append(s.text || s.news || "Alleen afbeelding", small);
    li.append(info);
    if (!s.news) li.append(extendButton(s, info), removeButton(s));
    return li;
  }));
  setBusy(busy);
}

function extendButton(s, info) {
  const button = document.createElement("button");
  button.className = "extend";
  button.textContent = s.until ? "Verlengen" : "Einddatum";
  button.onclick = () => {
    const today = isoDate(new Date());
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "date";
    input.min = s.from > today ? s.from : today;
    input.value = yearAfter(new Date((s.until > today ? s.until : today) + "T12:00:00"));
    label.append("Nieuwe laatste dag", input);
    const noEndLabel = document.createElement("label");
    const noEnd = document.createElement("input");
    noEnd.type = "checkbox";
    noEnd.onchange = () => { input.disabled = noEnd.checked; };
    noEndLabel.className = "check";
    noEndLabel.append(noEnd, "Geen einddatum");
    info.append(label, noEndLabel);
    button.textContent = "Opslaan";
    button.onclick = () => input.reportValidity() && run(() => extend(s, noEnd.checked ? undefined : input.value));
  };
  return button;
}

function removeButton(s) {
  const button = document.createElement("button");
  button.className = "plain";
  button.textContent = "🗑";
  button.title = "Verwijderen";
  button.setAttribute("aria-label", `Verwijderen: ${s.text || s.logo}`);
  button.onclick = () => {
    if (button.dataset.sure) return run(() => remove(s));
    button.dataset.sure = "1";
    button.textContent = "Zeker weten?";
    button.removeAttribute("aria-label");
  };
  return button;
}

// Redrawing as PNG shrinks phone photos and gives every upload a format the TV can show.
async function toPng(file) {
  const img = new Image();
  img.src = URL.createObjectURL(file);
  try {
    await img.decode();
  } catch {
    throw new Error("Deze afbeelding kan niet gelezen worden. Probeer een png of jpg.");
  } finally {
    URL.revokeObjectURL(img.src);
  }
  const width = img.naturalWidth || MAX_HEIGHT;
  const height = img.naturalHeight || MAX_HEIGHT;
  const fit = Math.min(MAX_WIDTH / width, MAX_HEIGHT / height);
  const scale = file.type === "image/svg+xml" ? fit : Math.min(1, fit);
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/png").split(",")[1];
}

function slug(text) {
  return text.normalize("NFD").toLowerCase().replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]+/g, "-").slice(0, 40).replace(/^-+|-+$/g, "") || "reclame";
}

async function propose(title, head, sponsors, files) {
  const content = `[\n${sponsors.map(s => "  " + JSON.stringify(s)).join(",\n")}\n]\n`;
  const base = await api("GET", `/git/commits/${head}`);
  const tree = await api("POST", "/git/trees", {
    base_tree: base.tree.sha,
    tree: [{ path: "web/sponsors.json", mode: "100644", type: "blob", content }, ...files],
  });
  const commit = await api("POST", "/git/commits", { message: title, tree: tree.sha, parents: [head] });
  const branch = BRANCH_PREFIX + Date.now();
  await api("POST", "/git/refs", { ref: `refs/heads/${branch}`, sha: commit.sha });
  try {
    return await api("POST", "/pulls", { title, head: branch, base: "main", body: "Gemaakt met de reclamepagina." });
  } catch (e) {
    await api("DELETE", `/git/refs/heads/${branch}`).catch(() => {});
    throw e;
  }
}

async function add() {
  const file = $("image").files[0];
  const text = $("text").value.trim();
  const from = $("from").value;
  const until = $("noEnd").checked ? undefined : $("until").value;
  if (!file && !text) throw new Error("Kies een afbeelding of vul een tekst in.");
  if (until !== undefined && until < from) throw new Error("De laatste dag ligt voor de eerste dag.");

  status("Reclame wordt klaargezet…");
  const files = [];
  const entry = {};
  const png = file && await toPng(file);
  const { head, sponsors } = await readForChange();
  if (png) {
    const blob = await api("POST", "/git/blobs", { content: png, encoding: "base64" });
    entry.logo = `logos/${slug(text || file.name.replace(/\.[^.]*$/, ""))}-${Date.now()}.png`;
    files.push({ path: `web/${entry.logo}`, mode: "100644", type: "blob", sha: blob.sha });
  }
  if (text) entry.text = text;
  Object.assign(entry, { from, until });
  const pr = await propose(`Reclame toevoegen: ${text || file.name}`, head, [...sponsors, entry], files);
  resetForm();
  await follow(pr);
}

async function find(sponsor) {
  const { head, sponsors } = await readForChange();
  const index = sponsors.findIndex(s => JSON.stringify(s) === JSON.stringify(sponsor));
  if (index < 0) throw new Error("Deze reclame staat niet meer in de lijst. Ververs de pagina.");
  return { head, sponsors, index };
}

async function extend(sponsor, until) {
  if (until === "") throw new Error("Kies een laatste dag of vink Geen einddatum aan.");
  status("Einddatum wordt aangepast…");
  const { head, sponsors, index } = await find(sponsor);
  sponsors[index] = { ...sponsor, until };
  await follow(await propose(`Reclame ${until ? `t/m ${until}` : "zonder einddatum"}: ${sponsor.text || sponsor.logo}`, head, sponsors, []));
}

async function remove(sponsor) {
  status("Reclame wordt verwijderd…");
  const { head, sponsors, index } = await find(sponsor);
  const rest = sponsors.filter((_, i) => i !== index);
  const unused = sponsor.logo && !rest.some(s => s.logo === sponsor.logo);
  const files = unused ? [{ path: `web/${sponsor.logo}`, mode: "100644", type: "blob", sha: null }] : [];
  await follow(await propose(`Reclame verwijderen: ${sponsor.text || sponsor.logo}`, head, rest, files));
}

async function tryMerge(pr) {
  const now = await api("GET", `/pulls/${pr.number}`);
  if (now.merged) return true;
  if (now.state === "closed") throw Object.assign(new Error("De wijziging is op GitHub gesloten. Ververs de pagina."), { final: true });
  const { workflow_runs: runs } = await api("GET", `/actions/runs?event=pull_request&head_sha=${pr.head.sha}`);
  if (!runs.length || runs.some(r => r.status !== "completed")) return false;
  if (runs.some(r => r.conclusion !== "success")) throw Object.assign(new Error("De controle is mislukt."), { final: true });
  await api("PUT", `/pulls/${pr.number}/merge`, { sha: pr.head.sha });
  return true;
}

async function follow(pr) {
  pending = pr;
  const link = pr.html_url;
  status(`"${pr.title}" wordt gecontroleerd. Dit duurt een paar minuten; laat de pagina open.`, { link });
  let failures = 0;
  for (let i = 0; i < MAX_POLLS; i++) {
    await sleep(POLL_SECONDS);
    let merged = false;
    try {
      merged = await tryMerge(pr);
      failures = 0;
    } catch (e) {
      if (e.final || ++failures >= MAX_FAILURES) throw e;
    }
    if (merged) {
      pending = null;
      await api("DELETE", `/git/refs/heads/${pr.head.ref}`).catch(() => {});
      status("Klaar! De tv neemt de wijziging binnen een half uur vanzelf over.", { link });
      await showList();
      return;
    }
  }
  throw new Error("De controle duurt te lang. Ververs de pagina om verder te gaan.");
}

async function cancel() {
  const pr = pending;
  await api("PATCH", `/pulls/${pr.number}`, { state: "closed" });
  await api("DELETE", `/git/refs/heads/${pr.head.ref}`).catch(() => {});
  pending = null;
  status("De wijziging is geannuleerd.");
}

async function run(action) {
  setBusy(true);
  try {
    await action();
  } catch (e) {
    status(e.message, { error: true, link: pending?.html_url, cancel: !!pending });
  }
  // Two open changes would conflict in sponsors.json, so an unfinished one blocks the next.
  setBusy(!!pending);
  $("logout").disabled = false;
}

function resetForm() {
  $("addForm").reset();
  $("preview").hidden = true;
  $("until").disabled = false;
  const today = new Date();
  $("from").value = isoDate(today);
  $("until").value = yearAfter(today);
}

async function start() {
  const loggedIn = !!localStorage.getItem(TOKEN_KEY);
  $("login").hidden = loggedIn;
  $("app").hidden = !loggedIn;
  if (!loggedIn) return;
  resetForm();
  await run(async () => {
    await showList();
    const pr = await openChange();
    if (pr) await follow(pr);
  });
}

$("loginForm").onsubmit = e => {
  e.preventDefault();
  localStorage.setItem(TOKEN_KEY, $("token").value.trim());
  $("token").value = "";
  start();
};
$("addForm").onsubmit = e => {
  e.preventDefault();
  run(add);
};
$("image").onchange = () => {
  const file = $("image").files[0];
  $("preview").hidden = !file;
  if (file) $("preview").src = URL.createObjectURL(file);
};
$("noEnd").onchange = () => { $("until").disabled = $("noEnd").checked; };
$("cancel").onclick = () => run(cancel);
$("logout").onclick = () => {
  localStorage.removeItem(TOKEN_KEY);
  location.reload();
};

start();
