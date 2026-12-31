// SPDX-License-Identifier: GPL-3.0-only
"use strict";

const byId = id => document.getElementById(id);
const viewer = new AudioControlViewer();
const canvas = byId("room");
const ctx = canvas.getContext("2d");
const trails = new Map();
const states = {stopped:"Detenido", playing:"Reproducción", paused:"Pausa", recording:"Grabación"};
const qualities = {cursor:"Cursor", offline:"Sin reloj", gap:"Esperando", output_estimate:"Salida estimada", stream:"Flujo"};
let last = null, points = [], lastArrival = 0, arrivals = 0, windowStart = 0, dirty = true;
let listSignature = "", listUpdate = 0;
const port = location.hash.slice(1);
if (/^[1-9]\d{0,4}$/.test(port) && Number(port) < 65536) byId("port").value = port;

function status(text, state) {
    byId("status").textContent = text;
    byId("status").dataset.live = state;
}
function paired(connected) {
    byId("submit").hidden = byId("secretLabel").hidden = connected;
    byId("disconnect").hidden = !connected;
    byId("port").disabled = connected;
}
function reset() {
    paired(false);
    status("Sin conexión", "no");
    byId("hint").textContent = "Copia la clave de lectura desde Conectar visor y pégala arriba.";
    byId("tc").textContent = "--:--:--:--";
    for (const id of ["state","quality","hz","fps"]) byId(id).textContent = "—";
    byId("socket").textContent = "127.0.0.1";
    points = []; last = null; trails.clear();
    arrivals = lastArrival = windowStart = listUpdate = 0;
    dirty = true;
}
byId("pairing").addEventListener("submit", async event => {
    event.preventDefault();
    let token = byId("secret").value.trim();
    byId("secret").value = "";
    byId("submit").disabled = true;
    const url = "ws://127.0.0.1:" + Number(byId("port").value) + "/";
    try {
        status("Conectando…", "no");
        const info = await viewer.connect(url, token);
        if (info.role !== "viewer") throw new Error("Se necesita una clave de lectura.");
        await viewer.subscribe({clock:true, events:false});
        paired(true);
        byId("fps").textContent = info.fps + " fps";
        byId("socket").textContent = url;
        byId("hint").textContent = info.scene ?
            "El diámetro indica la altura. Los objetos silenciados desaparecen de la vista." :
            "Recibiendo solo el reloj. Abre una escena para visualizar movimientos.";
        windowStart = performance.now();
        status("Conectado · Solo lectura", "yes");
    } catch (error) {
        viewer.close();
        status("Revisa el puerto y la clave de lectura", "error");
    } finally { token = ""; byId("submit").disabled = false; }
});
viewer.onDisconnect = reset;
byId("disconnect").onclick = () => viewer.close();
byId("trails").onchange = () => { trails.clear(); dirty = true; };
window.addEventListener("pagehide", () => viewer.close());
new ResizeObserver(() => { dirty = true; }).observe(canvas);

viewer.onClock = tick => {
    lastArrival = performance.now();
    ++arrivals;
    if (tick.discontinuity || tick.quality === "offline") trails.clear();
    if (tick.positionNs !== null || tick.quality === "offline") points = tick.scene?.objects || [];
    if (tick.state === "playing" || !last || tick.positionNs !== last.positionNs ||
        tick.state !== last.state || tick.quality !== last.quality ||
        JSON.stringify(tick.scene) !== JSON.stringify(last.scene)) dirty = true;
    last = tick;
};

function paintRoom() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const ratio = Math.min(3, window.devicePixelRatio || 1);
    const cw = Math.round(w * ratio), ch = Math.round(h * ratio);
    if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }
    ctx.setTransform(ratio,0,0,ratio,0,0);
    ctx.clearRect(0,0,w,h);
    const x0 = w / 2, y0 = h / 2;
    const r = Math.max(10, Math.min(w,h) / 2 - 32);
    ctx.save(); ctx.translate(x0,y0);
    ctx.font = "600 11px Segoe UI, sans-serif"; ctx.textAlign = "center"; ctx.fillStyle = "#b3c2d7";
    ctx.fillText("FRENTE", 0, -r - 19); ctx.fillText("ATRÁS", 0, r + 26);
    ctx.fillStyle = "#111c2c"; ctx.fillRect(-r,-r,2*r,2*r);
    ctx.lineWidth = 1;
    for (let i=-4; i<=4; i++) {
        const d = r * i / 4;
        ctx.beginPath(); ctx.moveTo(-r,d); ctx.lineTo(r,d); ctx.moveTo(d,-r); ctx.lineTo(d,r);
        ctx.strokeStyle = i === 0 || Math.abs(i) === 4 ? "#3d526c" : "#233248"; ctx.stroke();
    }
    ctx.beginPath(); ctx.arc(0,0,r,0,Math.PI*2); ctx.strokeStyle = "#344860"; ctx.stroke();
    ctx.fillStyle = "#c9d6e5";
    ctx.beginPath(); ctx.moveTo(0,-10);ctx.lineTo(7,7);ctx.lineTo(0,4);ctx.lineTo(-7,7);ctx.closePath();ctx.fill();
    const seen = new Set(points.map(item => item.id));
    for (const id of trails.keys()) if (!seen.has(id)) trails.delete(id);
    for (const point of points) {
        const [x,y,z] = point.xyz;
        const px = x*r, py = -y*r;
        if (byId("trails").checked) {
            let path = trails.get(point.id) || [];
            const prev = path.at(-1);
            if (!prev || Math.hypot(x - prev[0], y - prev[1]) > 0.3) path = [];
            if (!prev || x !== prev[0] || y !== prev[1]) path.push([x,y]);
            if (path.length > 50) path.shift();
            trails.set(point.id, path);
            ctx.strokeStyle = point.color; ctx.lineWidth = 2; ctx.globalAlpha = 0.5;
            ctx.beginPath();
            for (const [a,b] of path) ctx.lineTo(a*r,-b*r);
            ctx.stroke(); ctx.globalAlpha = 1;
        }
        ctx.fillStyle = point.color;
        const radius = 6 + (z + 1) * 3;
        ctx.beginPath(); ctx.arc(px,py,radius,0,Math.PI*2); ctx.fill();
        ctx.strokeStyle = "#101724"; ctx.lineWidth = 1.5; ctx.stroke();
        const text = point.id.length <= 8 ? point.id : point.id.slice(0,7) + "…";
        ctx.lineWidth = 3; ctx.strokeText(text, px, py - radius - 4);
        ctx.fillStyle = "#eef4fe"; ctx.fillText(text, px, py - radius - 4);
    }
    ctx.restore();
}

function renderList(now) {
    const signature = JSON.stringify(points.map(p => [p.id,p.label,p.color]));
    const ul = byId("objects");
    if (signature !== listSignature) {
        ul.replaceChildren();
        for (const p of points) {
            const row = document.createElement("li"), dot = document.createElement("i");
            const label = document.createElement("span");
            dot.style.backgroundColor = p.color;
            label.textContent = p.label;
            row.append(dot, label, document.createElement("small")); ul.append(row);
        }
        listSignature = signature;
        byId("count").textContent = points.length;
        listUpdate = 0;
    }
    if (now >= listUpdate) {
        listUpdate = now + 90;
        points.forEach((p, index) => {
            const value = Number.isFinite(p.peakDbfs) ? p.peakDbfs.toFixed(1) + " dBFS" :
                "Z  " + p.xyz[2].toFixed(2);
            ul.children[index].lastChild.textContent = value;
        });
    }
}
function draw(now) {
    if (viewer.session && windowStart && now - windowStart >= 1000) {
        byId("hz").textContent = Math.round(arrivals * 1000 / (now-windowStart)) + " Hz";
        windowStart = now; arrivals = 0;
        const online = now - lastArrival < 1000 && last && last.quality !== "offline";
        status(online ? "Conectado · Solo lectura" : "Esperando reloj", online ? "yes":"no");
    }
    if (dirty) {
        dirty = false;
        if (last) {
            if (last.timecode) byId("tc").textContent = last.timecode;
            byId("state").textContent = states[last.state] || last.state;
            byId("quality").textContent = qualities[last.quality] || last.quality;
        }
        paintRoom(); renderList(now);
    }
    requestAnimationFrame(draw);
}
requestAnimationFrame(draw);
