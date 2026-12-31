// SPDX-License-Identifier: GPL-3.0-only
// One opaque, ephemeral pairing key is supplied via stdin.
const assert = require("node:assert/strict");
const fs = require("node:fs");
require("../viewers/javascript/audiocontrol.js");

async function run() {
    const key = fs.readFileSync(0, "utf8").trim();
    const viewer = new AudioControlViewer();
    await assert.rejects(viewer.connect("ws://192.0.2.1:8765/", key), /trusted/);
    const samples = [];
    viewer.onClock = tick => { if (tick.scene) samples.push(tick); };
    try {
        const hello = await viewer.connect(process.argv[2], key);
        assert.equal(hello.scene.coordinates, "ADM");
        assert.equal(hello.scene.version, 1);
        await viewer.subscribe();
        if (hello.role === "viewer") {
            await assert.rejects(viewer.transport("seek", {positionNs: "0"}), /FORBIDDEN/);
        } else {
            const reply = await viewer.transport("seek", {positionNs: 1250000000n});
            assert.equal(reply.status, "observed");
        }
        const start = Date.now();
        while (samples.length < 25 || viewer.latest?.positionNs !== "1250000000") {
            assert(Date.now() - start < 5000);
            await new Promise(resolve => setTimeout(resolve, 10));
        }
        const scene = viewer.latest.scene;
        assert.equal(scene.objects.length, hello.scene.objects);
        assert.equal(scene.sample, String(Math.round(1.25 * scene.rate)));
        assert(scene.objects[0].xyz.every(Number.isFinite));
        assert((await viewer.snapshot()).tracks.length > 0);
        const metrics = await viewer.diagnostics();
        console.log(JSON.stringify({role: hello.role, count: scene.objects.length, xyz: scene.objects[0].xyz,
            seq: viewer.latest.seq, dropped: metrics.oscDrops, samples: samples.length}));
    } finally { viewer.close(); }
}

run().catch(error => { console.error(error.message); process.exitCode = 1; });
