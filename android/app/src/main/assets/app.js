"use strict";
const $ = id => document.getElementById(id);
const TF = { D: "Daily", W: "Weekly", M: "Monthly", Q: "Quarterly", H: "Half-yearly", Y: "Yearly" };
const EMA = [20, 50, 100, 200];
const PAGE = 40, NARROW = 1;
const SELECTS = ["sector", "cap", "width", "rsi", "sort"];
const view = { quick: "", tf: ["M"], desc: false, ema: [], sector: "", cap: "", width: "", rsi: "", sort: "s" };
let data = null, shown = PAGE, open = null, busy = false, lastTry = 0;

const store = {
  get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage full or off */ } }
};
const valid = d => d && d.v === 1 && Array.isArray(d.stocks) && d.stocks.length > 0;
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const inr = n => "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const pct = n => n == null ? "n/a" : n.toFixed(2) + "%";
const capText = c => c >= 1e5 ? "₹" + (c / 1e5).toFixed(2) + "L Cr" : "₹" + Math.round(c / 1e3) + "k Cr";
const day = iso => new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" });

const under = (x, k, w) => x.cw[k] != null && x.cw[k] < w;
// Narrow means narrow on every timeframe the user picked
const narrow = x => view.tf.every(k => under(x, k, NARROW));
const uptrend = x => x.t.every(Boolean);
const widest = x => Math.max(...view.tf.map(k => x.cw[k] ?? Infinity));
const QUICK = {
  breakout: x => narrow(x) && uptrend(x),
  trend: uptrend,
  squeeze: x => narrow(x) && !uptrend(x)
};
function signals(x) {
  const out = QUICK.breakout(x) ? ["🚀 SUPER BREAKOUT"] : uptrend(x) ? ["📈 UPTREND"] : narrow(x) ? ["⚡ SQUEEZE"] : [];
  if (under(x, "Q", NARROW)) out.push("🏛 QUARTERLY SQUEEZE");
  return out;
}

function status(msg, warn) {
  $("status").textContent = msg;
  $("status").classList.toggle("warn", !!warn);
}
function showAge(prefix) {
  const t = new Date(data.updated).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
  const old = Date.now() - new Date(data.updated) > 4 * 864e5;
  status(`${prefix || ""}Updated ${t}. CPR for ${day(data.session)}.${old ? " This data is several days old." : ""}`, prefix || old);
}

function filtered() {
  const q = $("search").value.trim().toUpperCase(), w = parseFloat(view.width);
  const out = data.stocks.filter(x => {
    return (!q || x.s.includes(q)) && (!view.sector || x.sec === view.sector) && (!view.cap || x.cat === view.cap)
      && (!view.width || view.tf.every(k => under(x, k, w))) && (!view.quick || QUICK[view.quick](x)) && view.ema.every(i => x.t[i])
      && (!view.rsi || (x.rsi != null && (view.rsi === "hi" ? x.rsi >= 70 : view.rsi === "lo" ? x.rsi <= 30 : x.rsi > 30 && x.rsi < 70)));
  });
  const k = view.sort;
  const cmp = {
    s: (a, b) => a.s.localeCompare(b.s),
    cw: (a, b) => { const x = widest(a), y = widest(b); return x === y ? 0 : x - y; }
  }[k] || ((a, b) => (b[k] ?? -Infinity) - (a[k] ?? -Infinity));
  const way = view.desc ? -1 : 1;
  return out.sort((a, b) => way * cmp(a, b) || a.s.localeCompare(b.s));
}

function row(x) {
  const b = el("button", "row"), isOpen = open === x.s;
  b.setAttribute("aria-expanded", isOpen);
  const l1 = el("div", "line"), l2 = el("div", "line sub"), l3 = el("div", "line sub");
  l1.append(el("span", "sym", x.s), el("span", "price", inr(x.p)));
  l2.append(el("span", "", `${x.sec}, ${capText(x.cap)}`),
    el("span", x.chg > 0 ? "up" : x.chg < 0 ? "down" : "", (x.chg > 0 ? "+" : "") + pct(x.chg)));
  const left = el("span", "cpr", "CPR "), dots = el("span", "dots");
  view.tf.forEach((k, i) => {
    if (i) left.append(", ");
    if (view.tf.length > 1) left.append(k + " ");
    left.append(el("b", under(x, k, NARROW) ? "up" : "", pct(x.cw[k])));
  });
  dots.setAttribute("role", "img");
  dots.setAttribute("aria-label", "Above EMA: " + (EMA.filter((_, i) => x.t[i]).join(", ") || "none"));
  x.t.forEach(v => dots.append(el("i", v ? "on" : "")));
  l3.append(left, dots, el("span", "", "RSI " + (x.rsi ?? "n/a")));
  b.append(l1, l2, l3);
  const s = signals(x);
  s.forEach(t => b.append(el("div", "tag", t)));
  if (!s.length) b.append(el("div", "wait", "Wait"));
  if (isOpen) {
    const m = el("div", "more");
    const cell = (k, v, c) => { const d = el("div", c, v); d.prepend(el("span", "", k)); m.append(d); };
    for (const k in TF) cell(TF[k] + " CPR", pct(x.cw[k]));
    EMA.forEach((n, i) => cell(n + " EMA", x.t[i] ? "Above" : "Below", x.t[i] ? "up" : "down"));
    b.append(m);
  }
  b.onclick = () => { open = isOpen ? null : x.s; render(); };
  return b;
}

function render() {
  document.querySelectorAll("#tf button").forEach(b => b.setAttribute("aria-pressed", view.tf.includes(b.dataset.v)));
  document.querySelectorAll("#quick button").forEach(b => b.setAttribute("aria-pressed", b.dataset.v === view.quick));
  $("dir").setAttribute("aria-pressed", view.desc);
  document.querySelectorAll("#ema button").forEach(b => b.setAttribute("aria-pressed", view.ema.includes(+b.dataset.v)));
  const n = ["sector", "cap", "width", "rsi"].filter(k => view[k]).length + view.ema.length;
  $("fcount").textContent = n ? `(${n} on)` : "";
  if (!data) return;
  const rows = filtered();
  $("count").textContent = `${rows.length} of ${data.stocks.length} stocks`;
  $("list").replaceChildren(...(rows.length ? rows.slice(0, shown).map(row) : [el("p", "empty", "No stocks match. Try clearing a filter.")]));
  $("more").hidden = rows.length <= shown;
}
function changed() { shown = PAGE; open = null; store.set("view", view); render(); }

function use(d) {
  data = d;
  const secs = [...new Set(d.stocks.map(x => x.sec))].sort();
  $("sector").replaceChildren(new Option("All sectors", ""), ...secs.map(s => new Option(s, s)));
  if (!secs.includes(view.sector)) view.sector = "";
  SELECTS.forEach(k => { $(k).value = view[k]; });
  render();
}

async function refresh() {
  if (busy) return;
  busy = true;
  lastTry = Date.now();
  $("refresh").disabled = true;
  status("Getting the latest data…");
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 20000);
  try {
    if (!window.DATA_URL) throw new Error("no address set");
    const r = await fetch(`${window.DATA_URL}?t=${Date.now()}`, { cache: "no-store", signal: ctl.signal });
    if (!r.ok) throw new Error("HTTP " + r.status);
    const d = await r.json();
    if (!valid(d)) throw new Error("bad data");
    if (!data || d.updated !== data.updated) {
      store.set("data", d);
      use(d);
    }
    showAge();
  } catch (e) {
    console.warn("refresh failed:", e.message);
    if (data) showAge("Couldn't refresh, showing saved data. ");
    else {
      status("Couldn't load data. Check your internet connection and tap Refresh.", true);
      $("list").replaceChildren(el("p", "empty", "No data yet."));
    }
  } finally {
    clearTimeout(timer);
    busy = false;
    $("refresh").disabled = false;
  }
}

Object.assign(view, store.get("view") || {});
$("tf").onclick = e => {
  const v = e.target.dataset.v;
  if (!v) return;
  const next = Object.keys(TF).filter(k => view.tf.includes(k) !== (k === v));
  if (next.length) { view.tf = next; changed(); } // at least one stays on
};
$("quick").onclick = e => { if (e.target.dataset.v != null) { view.quick = e.target.dataset.v; changed(); } };
$("dir").onclick = () => { view.desc = !view.desc; changed(); };
$("ema").onclick = e => {
  if (!e.target.dataset.v) return;
  const i = +e.target.dataset.v;
  view.ema = view.ema.includes(i) ? view.ema.filter(x => x !== i) : [...view.ema, i];
  changed();
};
SELECTS.forEach(k => { $(k).value = view[k]; $(k).onchange = () => { view[k] = $(k).value; changed(); }; });
$("search").oninput = changed;
$("reset").onclick = () => {
  Object.assign(view, { quick: "", ema: [], sector: "", cap: "", width: "", rsi: "" });
  SELECTS.forEach(k => { $(k).value = view[k]; });
  changed();
};
$("more").onclick = () => { shown += PAGE; render(); };
$("refresh").onclick = refresh;
window.addEventListener("online", refresh);
// Pick up a new scan when the user comes back to the app, or leaves it open
const stale = () => { if (!document.hidden && Date.now() - lastTry > 5 * 60e3) refresh(); };
document.addEventListener("visibilitychange", stale);
setInterval(stale, 60e3);

// Start from the newest data on the phone: the last download, or the copy built into the app
const local = [store.get("data"), window.SNAPSHOT].filter(valid)
  .sort((a, b) => new Date(b.updated) - new Date(a.updated))[0];
if (local) use(local); else render();
refresh();
