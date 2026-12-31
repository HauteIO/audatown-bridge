// SPDX-License-Identifier: GPL-3.0-only
// Modern browsers and Node 22+. Explicit pairing, no persistent tokens or automatic command retries.
(function (scope) {
    "use strict";

    class AudioControlViewer {
        constructor() {
            this.socket = null;
            this.session = null;
            this.latest = null;
            this.pending = new Map();
            this.serial = 0;
            this.onClock = () => {};
            this.onEvents = () => {};
            this.onDisconnect = () => {};
        }

        async connect(url, token) {
            if (this.socket) throw new Error("Close the current connection first.");
            const u = new URL(url);
            const local = /^(127\.\d+\.\d+\.\d+|localhost|\[::1\])$/.test(u.hostname);
            if ((u.protocol !== "wss:" && !(u.protocol === "ws:" && local)) ||
                u.username || u.password || u.search || u.hash || u.pathname !== "/")
                throw new Error("Use a local ws URL or a trusted wss URL.");
            if (!/^[a-f0-9]{64}$/.test(token)) throw new Error("Invalid viewer key.");
            const socket = new WebSocket(u.href);
            this.socket = socket;
            this.latest = this.session = null;
            socket.onmessage = event => {
                if (this.socket !== socket) return;
                let message;
                try { message = JSON.parse(event.data); } catch { socket.close(); return; }
                if (message.jsonrpc !== "2.0") { socket.close(); return; }
                if (message.method === "clock" || message.method === "events") {
                    const p = message.params;
                    if (!this.session || p.sessionId !== this.session.sessionId ||
                        p.projectId !== this.session.projectId) { socket.close(); return; }
                    if (message.method === "clock") {
                        // Only the most recent usable position is kept for the renderer.
                        if (p.positionNs !== null) this.latest = p;
                        this.onClock(p);
                    } else this.onEvents(p);
                    return;
                }
                const pending = this.pending.get(message.id);
                if (!pending) return;
                clearTimeout(pending.timer);
                this.pending.delete(message.id);
                if (message.error) pending.reject(new Error(message.error.message));
                else pending.resolve(message.result);
            };
            socket.onclose = () => this._forget(socket);
            try {
                await new Promise((resolve, reject) => {
                    const timer = setTimeout(() => reject(new Error("Connection timeout.")), 5000);
                    socket.onopen = () => { clearTimeout(timer); resolve(); };
                    socket.onerror = () => { clearTimeout(timer); reject(new Error("Cannot connect.")); };
                });
                this.session = await this.request("viewer.hello", {token});
                return this.session;
            } catch (error) {
                this.close();
                throw error;
            }
        }

        _forget(socket) {
            if (this.socket !== socket) return;
            this.socket = null;
            this.session = this.latest = null;
            for (const {reject, timer} of this.pending.values()) {
                clearTimeout(timer);
                reject(new Error("Disconnected. Check the editor before repeating a command."));
            }
            this.pending.clear();
            this.onDisconnect();
        }

        close() {
            if (this.socket) {
                const socket = this.socket;
                this._forget(socket);
                socket.close();
            }
        }

        request(method, params = {}) {
            if (!this.socket || this.socket.readyState !== 1) return Promise.reject(new Error("Offline."));
            if (this.pending.size >= 24) return Promise.reject(new Error("Too many pending calls."));
            const id = ++this.serial;
            return new Promise((resolve, reject) => {
                const timer = setTimeout(() => {
                    this.pending.delete(id);
                    reject(new Error("Request timed out. Check the editor before repeating a command."));
                }, 10000);
                this.pending.set(id, {resolve, reject, timer});
                try { this.socket.send(JSON.stringify({jsonrpc: "2.0", id, method, params})); }
                catch (error) { clearTimeout(timer); this.pending.delete(id); reject(error); }
            });
        }

        subscribe({clock = true, events = true} = {}) {
            return this.request("viewer.subscribe", {clock, events});
        }

        snapshot() { return this.request("viewer.snapshot"); }
        state() { return this.request("viewer.state"); }
        diagnostics() { return this.request("viewer.diagnostics"); }

        async transport(action, options = {}) {
            if (this.session?.role !== "transport") throw new Error("FORBIDDEN");
            if (!["seek", "stop", "pause", "resume"].includes(action)) throw new Error("Unknown transport action.");
            const info = await this.state();
            const entropy = crypto.getRandomValues(new Uint8Array(16));
            const requestKey = Array.from(entropy, b => b.toString(16).padStart(2, "0")).join("");
            const args = {sessionId: info.sessionId, projectId: info.projectId, expectedRevision: info.revision,
                expectedEpoch: info.transport.epoch, requestKey};
            if (action === "seek") {
                const ns = options.positionNs;
                if ((typeof ns !== "string" && typeof ns !== "bigint") || !/^(0|[1-9]\d*)$/.test(String(ns)))
                    throw new Error("Pass nanoseconds as a decimal string or BigInt.");
                args.mode = options.play === true ? "play" : "cursor";
                args.targetNs = String(ns);
            }
            return this.request("transport." + action, args);
        }
    }

    scope.AudioControlViewer = AudioControlViewer;
})(globalThis);
