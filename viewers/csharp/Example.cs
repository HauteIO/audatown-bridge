// SPDX-License-Identifier: GPL-3.0-only
// Read one ephemeral role key from standard input. No editor or viewer keys on the command line.
using AudioControl;
using System;
using System.Threading;
using System.Threading.Tasks;

class Example
{
    static async Task ReadAsync(Uri url)
    {
        using (var timeout = new CancellationTokenSource(10000))
        using (var viewer = new Viewer())
        {
            var cancel = timeout.Token;
            var hello = await viewer.ConnectAsync(url, Console.ReadLine(), cancel);
            await viewer.SubscribeAsync(true, true, cancel);
            var frame = await viewer.NextFrameAsync(cancel);
            var state = await viewer.SnapshotAsync(cancel);
            Console.WriteLine("{0} {1} {2} {3}", hello["role"], frame["timecode"], frame["quality"], state["revision"]);
        }
    }

    static int Main(string[] args)
    {
        if (args.Length != 1) return 2;
        try { ReadAsync(new Uri(args[0])).GetAwaiter().GetResult(); return 0; }
        catch (Exception ex) { Console.Error.WriteLine(ex.Message); return 1; }
    }
}
