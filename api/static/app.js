/* ModelMeter site: hash-router SPA over the read API.
   Views: leaderboard, model, compare, machines, machine, run, submit. */
"use strict";

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function api(path) {
  const r = await fetch("/api/v1" + path);
  if (r.status === 401) { location.href = "/login"; throw new Error("login required"); }
  if (!r.ok) {
    let msg = "HTTP " + r.status;
    try { msg = JSON.stringify(await r.json()); } catch {}
    throw new Error(msg);
  }
  return r.json();
}

/* number formatting: one source of truth, mono-aligned */
const fmt = {
  tps: (v) => v == null ? "\u2013" : v >= 1000 ? Math.round(v).toLocaleString("en-US") : v.toFixed(1),
  ms: (v) => v == null ? "\u2013" : v >= 1000 ? (v / 1000).toFixed(2) + " s" : v.toFixed(0) + " ms",
  gib: (v) => v == null ? "\u2013" : (v / 2 ** 30).toFixed(1) + " GiB",
  date: (iso) => (iso || "").slice(0, 10),
};

const stateEl = { leaderboard: { key: "prefill_4k_tps", dir: -1 } };

function loading() { return `<div class="state">loading&hellip;</div>`; }
function errorBox(err) {
  const msg = String(err && err.message || err);
  const title = msg === "Failed to fetch"
    ? "Could not reach the API." : "The API returned a problem.";
  return `<div class="state"><div class="big">${title}</div>
    ${esc(msg)}<br><br>
    <button class="action" onclick="render()">Retry</button></div>`;
}
function emptyState(big, small) {
  return `<div class="state"><div class="big">${esc(big)}</div>${small}</div>`;
}
const statusPill = (s) =>
  `<span class="pill ${esc(s)}">${esc(s)}</span>`;

let echartsPromise = null;
function loadEcharts() {
  // official UMD build, loaded on demand (the jsdelivr +esm conversion renders
  // empty canvases; verified 2026-12). Non-blocking: charts are not first paint.
  if (!echartsPromise) {
    echartsPromise = new Promise((resolve, reject) => {
      if (window.echarts) return resolve(window.echarts);
      const s = document.createElement("script");
      s.src = "https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js";
      s.onload = () => resolve(window.echarts);
      s.onerror = () => reject(new Error("chart library load failed"));
      document.head.appendChild(s);
    });
  }
  return echartsPromise;
}
async function chart(el, option) {
  try {
    const echarts = await loadEcharts();
    const c = echarts.init(el, null, { renderer: "canvas" });
    c.setOption(option);
    addEventListener("resize", () => c.resize());
  } catch (e) {
    el.textContent = "Chart library could not be loaded (offline?). " +
                     "The tables carry the same numbers.";
  }
}
const AXIS = { axisLine: { lineStyle: { color: "#242d36" } },
               axisLabel: { color: "#98a2ab", fontFamily: "mono" },
               splitLine: { lineStyle: { color: "#1a2129" } } };
const SERIES_COLORS = ["#f5a623", "#7fb3d5", "#82c99a", "#c98ba3", "#d5c17f"];

/* ---------------- leaderboard ---------------- */

async function viewLeaderboard(main) {
  main.innerHTML = `<h1>Leaderboard</h1>
    <p class="sub">Latest complete run per model, per machine.</p>` + loading();
  let models;
  try { models = (await api("/models")).models; }
  catch (e) { main.innerHTML += errorBox(e); return; }

  if (!models.length) {
    main.innerHTML += emptyState("Registry is empty.",
      `First numbers appear after a tester run: <code>modelmeter push</code>.
       See <a href="#/submit">Submit results</a>.`);
    return;
  }
  const machines = [...new Set(models.map(m => m.machine_id))];
  const backends = [...new Set(models.map(m => m.backend).filter(Boolean))];
  const runsN = models.reduce((a, m) => a + m.total_runs, 0);
  const strip = document.createElement("div");
  strip.className = "meta-strip";
  strip.innerHTML = `${new Set(models.map(m => m.slug)).size} models ·
    <b>${machines.length}</b> machines · ${runsN} runs`;
  main.appendChild(strip);

  const body = document.createElement("div");
  main.appendChild(body);
  const st = stateEl.leaderboard;

  function draw() {
    let rows = [...models];
    const msel = body.querySelector("#f-machine")?.value ?? "";
    const bsel = body.querySelector("#f-backend")?.value ?? "";
    if (msel) rows = rows.filter(r => String(r.machine_id) === msel);
    if (bsel) rows = rows.filter(r => r.backend === bsel);
    rows.sort((a, b) => {
      const va = a[st.key] ?? -Infinity, vb = b[st.key] ?? -Infinity;
      return (typeof va === "string" ? va.localeCompare(vb) : va - vb) * st.dir;
    });
    const cols = [
      ["name", "Model", 0], ["quantization", "Quant", 0], ["backend", "Backend", 0],
      ["prefill_4k_tps", "Prefill @4k", 1], ["decode_tps", "Decode", 1],
      ["ttft_ms", "TTFT", 1], ["vram_peak_bytes", "VRAM", 1],
      ["gpus", "Machine", 0], ["started_at", "Date", 0],
    ];
    body.innerHTML = `
      <div class="filters">
        <label>machine <select id="f-machine">
          <option value="">all</option>
          ${[...new Set(models.map(m => m.machine_id))].map(id =>
            `<option value="${id}" ${msel == id ? "selected" : ""}>#${id}</option>`).join("")}
        </select></label>
        <label>backend <select id="f-backend">
          <option value="">all</option>
          ${backends.map(b => `<option ${bsel === b ? "selected" : ""}>${esc(b)}</option>`).join("")}
        </select></label>
      </div>
      <div class="tbl-wrap"><table><thead><tr>${cols.map(([k, label, num]) =>
        `<th class="${num ? "n" : ""}" ${st.key === k ? `aria-sort="${st.dir === 1 ? "ascending" : "descending"}"` : ""}>
          <button data-sort="${k}">${label}${num ? "" : ""}</button></th>`).join("")}
        </tr></thead><tbody>${rows.map(r => `<tr>
          <td><a href="#/model/${esc(r.slug)}">${esc(r.name)}</a></td>
          <td class="dim">${esc(r.quantization ?? "\u2013")}</td>
          <td class="dim">${esc(r.backend ?? "\u2013")}</td>
          <td class="n">${fmt.tps(r.prefill_4k_tps)}</td>
          <td class="n">${fmt.tps(r.decode_tps)}</td>
          <td class="n">${fmt.ms(r.ttft_ms)}</td>
          <td class="n">${fmt.gib(r.vram_peak_bytes)}</td>
          <td><a class="dim" href="#/machine/${r.machine_id}">#${r.machine_id} ${esc(r.gpus ?? "")}</a></td>
          <td class="dim">${fmt.date(r.started_at)}</td>
        </tr>`).join("")}</tbody></table></div>`;
    body.querySelectorAll("[data-sort]").forEach(b => b.onclick = () => {
      const k = b.dataset.sort;
      if (st.key === k) st.dir *= -1; else { st.key = k; st.dir = -1; }
      draw();
    });
    body.querySelector("#f-machine").onchange = draw;
    body.querySelector("#f-backend").onchange = draw;
  }
  draw();
}

/* ---------------- model detail ---------------- */

async function viewModel(main, slug) {
  main.innerHTML = loading();
  let d;
  try { d = await api("/models/" + encodeURIComponent(slug)); }
  catch (e) { main.innerHTML = errorBox(e); return; }
  let me = null;
  try {
    const r = await fetch("/api/v1/me");
    me = r.ok ? (await r.json()).user : null;
  } catch {}
  const m = d.model;
  const latest = d.runs.filter(r => r.status === "complete" && Object.keys(r.cases).length);
  main.innerHTML = `
    <h1>${esc(m.name)}</h1>
    <p class="sub">${[m.params, m.quantization, m.family].filter(Boolean).map(esc).join(" · ") || "identity"}</p>
    <div class="detail-grid">
      <div>
        <table class="kv">
          <tr><td>params</td><td>${esc(m.params ?? "\u2013")}</td></tr>
          <tr><td>quantization</td><td>${esc(m.quantization ?? "\u2013")}</td></tr>
          <tr><td>context</td><td>${m.context_length ? m.context_length.toLocaleString("en-US") : "\u2013"}</td></tr>
          <tr><td>family</td><td>${esc(m.family ?? "\u2013")}</td></tr>
          ${m.source_url ? `<tr><td>source</td><td><a href="${esc(m.source_url)}">${esc(m.source_url).slice(0, 42)}</a></td></tr>` : ""}
        </table>
        ${latest[0] ? `<div class="script-head"><h2>How it was served</h2>
          ${latest[0].server_cmdline || latest[0].start_script
            ? `<a class="ghost" href="/api/v1/runs/${latest[0].id}/script"
               download>download as .sh</a>` : ""}</div>` : ""}
        ${latest[0] && (latest[0].server_cmdline || latest[0].start_script)
          ? `<pre class="cmd" id="script-block">${esc(latest[0].start_script || latest[0].server_cmdline)}</pre>` : ""}
        ${latest[0]?.notes ? `<h2>Tester notes</h2><p class="dim pre-wrap">${esc(latest[0].notes)}</p>` : ""}
        ${latest[0]?.comments?.length ? `<h2>Operator comments</h2>` +
          latest[0].comments.map(c => `<div class="comment">
            <div class="who"><span>${esc(c.author)} · ${esc((c.created_at || "").slice(0, 16))}</span>
            ${me ? `<button class="ghost cdel" data-cid="${c.id}">delete</button>` : ""}</div>
            <p>${esc(c.text)}</p></div>`).join("") : ""}
        ${me && latest[0] ? `<h2>Add operator comment</h2>
          <form id="cmt-form">
            <label class="dim" for="cmt-text"
              style="display:block;font-size:.8rem;margin-bottom:.3rem">
              What was tested, which prompt, what you got. Multiple lines kept.</label>
            <textarea id="cmt-text" rows="4" required></textarea>
            <p class="errc" id="cmt-err" hidden></p>
            <button class="action" type="submit">Add comment</button>
          </form>` : ""}
      </div>
      <div><h2 style="margin-top:0">Prefill speed vs context</h2>
        <div id="curve" class="chart"></div></div>
    </div>
    <h2>Runs</h2>
    <div class="tbl-wrap"><table>
      <thead><tr><th>run</th><th>machine</th><th>backend</th><th>status</th>
        <th class="n">prefill @4k</th><th class="n">decode</th><th class="n">date</th></tr></thead>
      <tbody>${d.runs.map(r => {
        const pf = (r.cases["prefill_4096"] || {}).prefill_med;
        const decs = Object.values(r.cases).filter(c => c.kind === "decode");
        const dec = decs.length ? Math.max(...decs.map(c => c.decode_med || 0)) : null;
        return `<tr>
          <td><a href="#/run/${r.id}">#${r.id}</a></td>
          <td><a href="#/machine/${r.machine_id}">#${r.machine_id}</a> <span class="dim">${esc(r.machine ?? "")}</span></td>
          <td class="dim">${esc(r.backend ?? "\u2013")}</td>
          <td>${statusPill(r.status)}</td>
          <td class="n">${fmt.tps(pf)}</td>
          <td class="n">${fmt.tps(dec)}</td>
          <td class="dim">${fmt.date(r.started_at)}</td></tr>`;
      }).join("")}</tbody></table></div>`;

  if (me && latest[0]) {
    document.getElementById("cmt-form").onsubmit = async (e) => {
      e.preventDefault();
      const text = document.getElementById("cmt-text").value.trim();
      const err = document.getElementById("cmt-err");
      if (!text) return;
      const r = await fetch(`/api/v1/runs/${latest[0].id}/comments`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (r.status === 201) render();
      else { err.hidden = false; err.textContent = "Could not save (HTTP " + r.status + ")"; }
    };
  }
  document.querySelectorAll(".cdel").forEach(b => b.onclick = async () => {
    if (!confirm("Delete this comment?")) return;
    await fetch(`/api/v1/runs/${latest[0].id}/comments/${b.dataset.cid}`,
                { method: "DELETE" });
    render();
  });

  if (latest[0]?.server_cmdline && !latest[0].start_script) {
    // server formats the cmdline as a bash script (same source as download)
    fetch("/api/v1/runs/" + latest[0].id + "/script")
      .then((r) => (r.ok ? r.text() : ""))
      .then((t) => {
        const el = document.getElementById("script-block");
        if (t && el) el.textContent = t;
      });
  }

  const perMachine = {};
  for (const r of latest) {
    const pts = Object.entries(r.cases)
      .map(([n, c]) => (c.kind === "prefill" && c.prefill_med != null)
        ? [c.size ?? Number(n.split("_")[1]), c.prefill_med] : null)
      .filter(Boolean).sort((a, b) => a[0] - b[0]);
    if (pts.length) perMachine[`#${r.machine_id} ${r.machine}`] = pts;
  }
  const names = Object.keys(perMachine);
  if (names.length) {
    chart(document.getElementById("curve"), {
      grid: { left: 55, right: 15, top: 30, bottom: 35 },
      legend: { textStyle: { color: "#98a2ab" }, top: 0 },
      tooltip: { trigger: "axis", valueFormatter: (v) => fmt.tps(v) + " tok/s" },
      xAxis: { type: "value", name: "prompt tokens", nameTextStyle: { color: "#98a2ab" }, ...AXIS },
      yAxis: { type: "value", name: "tok/s", nameTextStyle: { color: "#98a2ab" }, ...AXIS },
      color: SERIES_COLORS,
      series: names.map(n => ({ name: n, type: "line", data: perMachine[n],
                                lineStyle: { width: 2 }, symbolSize: 7 })),
    });
  }
}

/* ---------------- compare ---------------- */

async function viewCompare(main, params) {
  let chosen = (params.get("models") || "").split(",").filter(Boolean);
  main.innerHTML = `<h1>Compare</h1>
    <p class="sub">Select 2 to 5 models. Matched hardware compares the same machine;
    any hardware shows every machine that has data.</p>
    <div id="picker">${loading()}</div>`;
  let all;
  try { all = (await api("/models")).models; }
  catch (e) { main.innerHTML += errorBox(e); return; }
  const slugs = [...new Set(all.map(m => m.slug))];
  if (slugs.length < 1) {
    document.getElementById("picker").innerHTML =
      emptyState("Nothing to compare yet.", "Push a result first.");
    return;
  }
  const picker = document.getElementById("picker");
  picker.innerHTML = `
    <div class="chips">${slugs.map(s => `
      <label class="chip"><input type="checkbox" value="${esc(s)}"
        ${chosen.includes(s) ? "checked" : ""}><span>${esc(s)}</span></input></label>`).join("")}
    </div>
    <div style="display:flex;gap:1rem;align-items:center;flex-wrap:wrap">
      <button class="action" id="go">Compare</button>
      <label class="dim" style="font-size:.85rem;display:flex;gap:.4rem;cursor:pointer">
        <input type="checkbox" id="matched" checked> same hardware only</label>
    </div>`;
  function readSelection() {
    return [...picker.querySelectorAll(".chip input:checked")].map(i => i.value);
  }
  const go = picker.querySelector("#go");
  function sync() { go.disabled = readSelection().length < 2 || readSelection().length > 5; }
  picker.querySelectorAll(".chip input").forEach(i => i.onchange = sync);
  sync();
  go.onclick = () => {
    const sel = readSelection();
    const matched = picker.querySelector("#matched").checked;
    if (sel.length < 2) return;
    location.hash = "#/compare?models=" + sel.join(",") +
                    (matched ? "" : "&hw=any");
  };
  if (chosen.length >= 2) await drawCompare(chosen, params.get("hw") !== "any");
}

async function drawCompare(slugs, matched) {
  let out = document.getElementById("result");
  if (!out) { out = document.createElement("div"); out.id = "result"; document.querySelector("main").appendChild(out); }
  out.innerHTML = loading();
  let d;
  try { d = await api("/compare?models=" + slugs.map(encodeURIComponent).join(",") +
                    "&hardware=" + (matched ? "matched" : "any")); }
  catch (e) { out.innerHTML = errorBox(e); return; }
  if (!d.machines.length) {
    out.innerHTML = emptyState(matched
      ? "No machine has data for all selected models."
      : "No data for selected models.",
      matched ? 'Try turning off "same hardware only".' : "");
    return;
  }
  out.innerHTML = d.machines.map((mc, i) => `
    <h2>On machine #${mc.machine_id}
      <span class="pill ${mc.matched ? "ok" : "partial"}">${mc.matched ? "hardware matched" : "partial coverage"}</span>
    </h2>
    <p class="dim" style="font-size:.85rem">${esc(mc.cpu)} · ${esc(mc.gpus)}</p>
    <div class="chart" id="ch${i}"></div>
    <div class="tbl-wrap"><table>
      <thead><tr><th>model</th><th class="n">1k</th><th class="n">4k</th>
        <th class="n">8k</th><th class="n">16k</th><th class="n">32k</th>
        <th class="n">decode</th><th class="n">TTFT</th></tr></thead>
      <tbody>${slugs.filter(s => mc.data[s]).map(s => {
        const e = mc.data[s];
        const pf = {}; for (const c of Object.values(e.cases))
          if (c.kind === "prefill") pf[c.size] = c.prefill_med;
        const decs = Object.values(e.cases).filter(c => c.kind === "decode");
        const dec = decs.length ? Math.max(...decs.map(c => c.decode_med || 0)) : null;
        const tt = decs.length ? Math.min(...decs.map(c => c.ttft_med_ms || 1e9)) : null;
        return `<tr><td><a href="#/model/${esc(s)}">${esc(s)}</a></td>
          ${[1024, 4096, 8192, 16384, 32768].map(k => `<td class="n">${fmt.tps(pf[k])}</td>`).join("")}
          <td class="n">${fmt.tps(dec)}</td><td class="n">${fmt.ms(tt)}</td></tr>`;
      }).join("")}</tbody></table></div>`).join("");
  d.machines.forEach((mc, i) => {
    const present = slugs.filter(s => mc.data[s]);
    const bars = present.map(s => ({
      name: s, type: "bar", barMaxWidth: 26,
      data: Object.values(mc.data[s].cases).filter(c => c.kind === "prefill")
        .sort((a, b) => a.size - b.size).map(c => c.prefill_med),
    }));
    const labels = Object.values(mc.data[present[0]].cases)
      .filter(c => c.kind === "prefill").sort((a, b) => a.size - b.size)
      .map(c => (c.size / 1024) + "k");
    chart(document.getElementById("ch" + i), {
      grid: { left: 55, right: 15, top: 30, bottom: 35 },
      legend: { textStyle: { color: "#98a2ab" }, top: 0 },
      tooltip: { trigger: "axis", valueFormatter: (v) => fmt.tps(v) + " tok/s" },
      xAxis: { type: "category", data: labels, ...AXIS },
      yAxis: { type: "value", name: "tok/s", nameTextStyle: { color: "#98a2ab" }, ...AXIS },
      color: SERIES_COLORS, series: bars,
    });
  });
}

/* ---------------- machines ---------------- */

async function viewMachines(main) {
  main.innerHTML = `<h1>Machines</h1>
    <p class="sub">Every result is bound to the hardware it was measured on.</p>` + loading();
  let ms;
  try { ms = (await api("/machines")).machines; }
  catch (e) { main.innerHTML += errorBox(e); return; }
  if (!ms.length) { main.innerHTML += emptyState("No machines registered."); return; }
  main.innerHTML += `<div class="tbl-wrap"><table>
    <thead><tr><th>id</th><th>cpu</th><th>ram</th><th>gpus</th><th>first seen</th></tr></thead>
    <tbody>${ms.map(m => `<tr>
      <td><a href="#/machine/${m.id}">#${m.id}</a></td>
      <td>${esc(m.cpu)}</td><td class="n">${fmt.gib(m.ram_bytes)}</td>
      <td>${esc(m.gpus)}</td><td class="dim">${esc((m.first_seen || "").slice(0, 10))}</td>
    </tr>`).join("")}</tbody></table></div>`;
}

function gpuRow(g) {
  const capW = g.pcie_width_cap, negW = g.pcie_width_neg;
  const downgraded = capW && negW && negW < capW;
  return `<tr>
    <td>${g.index}</td><td>${esc(g.model)}</td>
    <td class="n">${fmt.gib(g.vram_total_bytes)}</td>
    <td class="dim">${esc(g.pci_bdf ?? "\u2013")}</td>
    <td class="n">Gen${g.pcie_gen_neg ?? "?"} x${negW ?? "?"}</td>
    <td class="n ${downgraded ? "alert" : "dim"}">${capW ? `Gen${g.pcie_gen_cap ?? "?"} x${capW}` : "not readable"}</td>
    ${downgraded ? `<td class="alert">downgraded</td>` : `<td></td>`}
  </tr>`;
}

async function viewMachine(main, id) {
  main.innerHTML = loading();
  let ms;
  try { ms = (await api("/machines")).machines; }
  catch (e) { main.innerHTML = errorBox(e); return; }
  const m = ms.find(x => String(x.id) === String(id));
  if (!m) { main.innerHTML = errorBox(new Error("machine #" + id + " not found")); return; }
  const hw = m.hw || {};
  main.innerHTML = `
    <h1>Machine #${m.id}</h1>
    <p class="sub">${esc(m.cpu)} · ${esc(m.gpus)}</p>
    <table class="kv">
      <tr><td>cpu</td><td>${esc(hw.cpu?.model ?? m.cpu)}</td></tr>
      <tr><td>cores</td><td>${hw.cpu?.cores_physical ?? "?"} physical, ${hw.cpu?.threads ?? "?"} threads</td></tr>
      <tr><td>ram</td><td>${fmt.gib(hw.cpu?.ram_bytes ?? m.ram_bytes)}</td></tr>
      <tr><td>os</td><td>${esc(hw.os?.os ?? "\u2013")} (kernel ${esc(hw.os?.kernel ?? "?")})</td></tr>
    </table>
    <h2>GPUs</h2>
    <div class="tbl-wrap"><table>
      <thead><tr><th>#</th><th>model</th><th class="n">VRAM</th><th>bdf</th>
        <th class="n">negotiated</th><th class="n">capable</th><th></th></tr></thead>
      <tbody>${(hw.gpus ?? []).map(gpuRow).join("")}</tbody></table></div>
    <p class="dim" style="font-size:.8rem">Link capability needs root on the test
    machine; "not readable" rows were detected without it.</p>`;
}

/* ---------------- run raw ---------------- */

async function viewRun(main, id) {
  main.innerHTML = loading();
  let d;
  try { d = await api("/runs/" + id); }
  catch (e) { main.innerHTML = errorBox(e); return; }
  main.innerHTML = `<h1>Run #${esc(id)}</h1>
    <p class="sub">${esc(d.model?.name ?? "")} on machine ·
      ${statusPill(d.status)} · ${fmt.date(d.started_at)}</p>
    <p><a class="ghost" href="/api/v1/runs/${esc(id)}">raw json from API</a></p>
    <pre class="cmd">${esc(JSON.stringify(d, null, 2))}</pre>`;
}

/* ---------------- submit ---------------- */

function viewSubmit(main) {
  main.innerHTML = `
    <h1>Submit results</h1>
    <p class="sub">The tester runs on any Ubuntu-based Linux machine with a model
    already serving an OpenAI-compatible endpoint. It never starts models.</p>
    <h2>1. Install the tester</h2>
    <pre class="cmd">curl -fsSL https://mm.vabist.com/install.sh | sh
# or, if you already have uv:
uv tool install "modelmeter @ git+https://github.com/sviktor75/modelmeter#subdirectory=runner"</pre>
    <p class="muted">Prefer forms over CLI? After installing, run <code>modelmeter serve</code>
    on the machine that serves your model and open <code>http://&lt;that-machine&gt;:8756</code>
    - guided probe, run, review and publish from the browser.</p>
    <h2>2. Check your endpoint</h2>
    <pre class="cmd">modelmeter doctor --endpoint http://127.0.0.1:8080/v1</pre>
    <h2>3. Create a run config and run the suite</h2>
    <pre class="cmd">modelmeter init-config --endpoint http://127.0.0.1:8080/v1 -o my-model.yaml
# edit my-model.yaml (name, quantization, notes), then:
modelmeter run --config my-model.yaml   # prefill 1k-32k, decode 128/256, 5 reps</pre>
    <h2>4. Publish (optional)</h2>
    <pre class="cmd">modelmeter push results/&lt;file&gt;.json --url https://mm.vabist.com --key &lt;key&gt;</pre>
    <p class="dim">Publishing keys are issued by the operator for now. Runs without a
    key stay on your machine; the report is the same file either way. Payloads are
    hash-checked, duplicates rejected, edited results fail verification.</p>
    <p>Config file example: <code>runner/examples/qwen3-1.7b-llamacpp.yaml</code> in
    <a href="https://github.com/sviktor75/modelmeter">the repo</a>.</p>`;
}

/* ---------------- router ---------------- */

async function render() {
  const main = document.getElementById("main");
  const hash = location.hash.slice(2) || "";
  const [route, query] = hash.split("?");
  const params = new URLSearchParams(query || "");
  const parts = route.split("/").filter(Boolean);
  document.querySelectorAll(".nav-links a").forEach(a => {
    const href = a.getAttribute("href").slice(2).split("/")[0] || "";
    if (href === (route.split("/")[0] || "")) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  try {
    if (parts[0] === "model") await viewModel(main, parts[1]);
    else if (parts[0] === "machine") await viewMachine(main, parts[1]);
    else if (parts[0] === "run") await viewRun(main, parts[1]);
    else if (parts[0] === "compare") await viewCompare(main, params);
    else if (parts[0] === "machines") await viewMachines(main);
    else if (parts[0] === "submit") viewSubmit(main);
    else await viewLeaderboard(main);
  } catch (e) {
    main.innerHTML = errorBox(e);
  }
  main.focus({ preventScroll: true });
}
window.render = render;
addEventListener("hashchange", render);
render();
