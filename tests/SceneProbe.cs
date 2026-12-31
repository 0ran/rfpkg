using System;
using System.IO;
using System.Web.Script.Serialization;

// Invoke the desktop conversion API repeatedly using the same embedded runtime.
class SceneProbe {
    static void Main(string[] args) {
        Console.OutputEncoding = new System.Text.UTF8Encoding(false);
        var json = new JavaScriptSerializer();
        using (var engine = new Engine()) {
            foreach (var input in File.ReadAllLines(args[0])) {
                var job = json.Deserialize<string[]>(input);
                bool? enabled = job[1] == "ask" ? (bool?)null : job[1] == "on";
                string prompt = "";
                var report = engine.Run(job[0], args[1], true, enabled, rig => {
                    prompt += rig ? "rig" : "layers";
                    return job[2] == "yes";
                }, status => {});
                Console.WriteLine(json.Serialize(new { prompt, report }));
            }
        }
    }
}
