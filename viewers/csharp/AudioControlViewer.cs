// SPDX-License-Identifier: GPL-3.0-only
// .NET Framework 4.8. Use one asynchronous consumer on a worker, never on a render thread.
using System;
using System.IO;
using System.Net.WebSockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace AudioControl
{
    public sealed class Viewer : IDisposable
    {
        private readonly ClientWebSocket socket = new ClientWebSocket();
        private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 1048576, RecursionLimit = 32 };
        private int sequence;
        private int busy;
        private string sessionId, projectId;
        public string Role { get; private set; }
        public Json Latest { get; private set; }
        public event Action<Json> Clock;
        public event Action<Json> Events;

        public async Task<Json> ConnectAsync(Uri url, string token, CancellationToken cancel)
        {
            if (!(url.Scheme == "wss" || (url.Scheme == "ws" && url.IsLoopback)) ||
                url.PathAndQuery != "/" || url.Fragment.Length != 0 || url.UserInfo.Length != 0 ||
                !Regex.IsMatch(token, @"\A[0-9a-f]{64}\z"))
                throw new ArgumentException("Expected a local ws or trusted wss URL and a viewer key.");
            socket.Options.Proxy = null;
            await socket.ConnectAsync(url, cancel).ConfigureAwait(false);
            Json reply = await CallAsync("viewer.hello", new Json { { "token", token } }, cancel).ConfigureAwait(false);
            sessionId = (string)reply["sessionId"];
            projectId = (string)reply["projectId"];
            Role = (string)reply["role"];
            return reply;
        }

        public Task<Json> SubscribeAsync(bool clock, bool events, CancellationToken cancel)
        {
            return CallAsync("viewer.subscribe", new Json { { "clock", clock }, { "events", events } }, cancel);
        }

        public Task<Json> StateAsync(CancellationToken cancel)
        {
            return CallAsync("viewer.state", new Json(), cancel);
        }

        public Task<Json> SnapshotAsync(CancellationToken cancel)
        {
            return CallAsync("viewer.snapshot", new Json(), cancel);
        }

        public Task<Json> DiagnosticsAsync(CancellationToken cancel)
        {
            return CallAsync("viewer.diagnostics", new Json(), cancel);
        }

        public async Task<Json> TransportAsync(string action, long positionNs, bool play, CancellationToken cancel)
        {
            if (Role != "transport")
                throw new UnauthorizedAccessException("FORBIDDEN");
            if (positionNs < 0 || !(action == "seek" || action == "pause" || action == "resume" || action == "stop"))
                throw new ArgumentException("Unknown transport request.");
            Json state = await StateAsync(cancel).ConfigureAwait(false);
            byte[] key = new byte[16];
            using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(key);
            var args = new Json {
                { "sessionId", sessionId }, { "projectId", projectId }, { "expectedRevision", state["revision"] },
                { "expectedEpoch", ((Json)state["transport"])["epoch"] },
                { "requestKey", BitConverter.ToString(key).Replace("-", "").ToLowerInvariant() }
            };
            if (action == "seek")
            {
                args["targetNs"] = positionNs.ToString(System.Globalization.CultureInfo.InvariantCulture);
                args["mode"] = play ? "play" : "cursor";
            }
            return await CallAsync("transport." + action, args, cancel).ConfigureAwait(false);
        }

        private async Task<Json> ReceiveAsync(CancellationToken cancel)
        {
            byte[] buffer = new byte[8192];
            using (var stream = new MemoryStream())
            {
                WebSocketReceiveResult result;
                do
                {
                    result = await socket.ReceiveAsync(new ArraySegment<byte>(buffer), cancel).ConfigureAwait(false);
                    if (result.MessageType != WebSocketMessageType.Text || stream.Length + result.Count > 1048576)
                        throw new IOException("Disconnected or invalid WebSocket payload.");
                    stream.Write(buffer, 0, result.Count);
                } while (!result.EndOfMessage);
                Json msg = json.Deserialize<Json>(Encoding.UTF8.GetString(stream.GetBuffer(), 0, (int)stream.Length));
                if ((string)msg["jsonrpc"] != "2.0") throw new IOException("Unsupported protocol.");
                if (msg.ContainsKey("method"))
                {
                    Json p = (Json)msg["params"];
                    if ((string)p["sessionId"] != sessionId || (string)p["projectId"] != projectId)
                        throw new IOException("The project changed. Pair again.");
                    if ((string)msg["method"] == "clock")
                    {
                        if (p["positionNs"] != null) Latest = p;
                        var handler = Clock;
                        if (handler != null) handler(p);
                    }
                    else if ((string)msg["method"] == "events")
                    {
                        var handler = Events;
                        if (handler != null) handler(p);
                    }
                }
                return msg;
            }
        }

        private void Enter()
        {
            if (Interlocked.Exchange(ref busy, 1) != 0)
                throw new InvalidOperationException("Use one sequential reader per WebSocket.");
        }

        public async Task<Json> NextFrameAsync(CancellationToken cancel)
        {
            Enter();
            try
            {
                for (;;)
                {
                    Json msg = await ReceiveAsync(cancel).ConfigureAwait(false);
                    if (msg.ContainsKey("method") && (string)msg["method"] == "clock") return (Json)msg["params"];
                }
            }
            finally { Interlocked.Exchange(ref busy, 0); }
        }

        private async Task<Json> CallAsync(string method, Json args, CancellationToken cancel)
        {
            Enter();
            try
            {
                int id = ++sequence;
                var msg = new Json { { "jsonrpc", "2.0" }, { "id", id }, { "method", method }, { "params", args } };
                byte[] raw = Encoding.UTF8.GetBytes(json.Serialize(msg));
                await socket.SendAsync(new ArraySegment<byte>(raw), WebSocketMessageType.Text, true, cancel).ConfigureAwait(false);
                for (;;)
                {
                    Json reply = await ReceiveAsync(cancel).ConfigureAwait(false);
                    if (!reply.ContainsKey("id") || (int)reply["id"] != id) continue;
                    if (reply.ContainsKey("error")) throw new IOException((string)((Json)reply["error"])["message"]);
                    return (Json)reply["result"];
                }
            }
            finally { Interlocked.Exchange(ref busy, 0); }
        }

        public void Dispose()
        {
            socket.Dispose();
            Latest = null;
        }
    }
}
