using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Markup;

public class Report {
    public int stage { get; set; }
    public string message { get; set; }
    public string result { get; set; }
    public string details { get; set; }
    public string sourceInfo { get; set; }
    public string recovery { get; set; }
    public string layerInfo { get; set; }
}

// One UTF-8 file per attempt. A log I/O failure must never discard a conversion.
internal sealed class ConversionLog : IDisposable {
    StreamWriter writer;
    public string FilePath {get; private set;}
    public string Error {get; private set;}

    static bool IsLog(FileInfo file) {
        if((file.Directory.Attributes & FileAttributes.ReparsePoint)!=0 ||
           (file.Attributes & FileAttributes.ReparsePoint)!=0) return false;
        // A shared folder can contain unrelated .log files. Check the writer's
        // filename and first line, including files from previous versions.
        if(!Regex.IsMatch(file.Name,@"^\d{8}-\d{6}-\d{3}-.{0,48}-[a-f0-9]{6}\.log$")) return false;
        using(var reader=new StreamReader(file.FullName,Encoding.UTF8)) {
            var prefix=new char[96];
            string header=new string(prefix,0,reader.ReadBlock(prefix,0,prefix.Length));
            return Regex.IsMatch(header,@"^\[[^\r\n\]]{23}\] (?:RFPKG|壁纸解包) \d+\.\d+\.\d+\.\d+\r?\n");
        }
    }

    public static List<FileInfo> FindLogs(string home, out int skipped) {
        skipped=0;
        var logs=new List<FileInfo>();
        var dir=new DirectoryInfo(Path.Combine(home,"logs"));
        if(!dir.Exists) return logs;
        if((dir.Attributes & FileAttributes.ReparsePoint)!=0)
            throw new IOException("日志目录是链接，已停止清理。");
        foreach(var file in dir.EnumerateFiles("*.log",SearchOption.TopDirectoryOnly)) {
            try { if(IsLog(file)) logs.Add(file); }
            catch(IOException) { skipped++; }
            catch(UnauthorizedAccessException) { skipped++; }
        }
        return logs;
    }

    public static int DeleteLogs(List<FileInfo> logs) {
        int removed=0;
        foreach(var snapshot in logs) {
            try {
                var file=new FileInfo(snapshot.FullName);
                if(!file.Exists || file.LastWriteTimeUtc!=snapshot.LastWriteTimeUtc ||
                    file.Length!=snapshot.Length || !IsLog(file)) continue;
                file.Delete();
                removed++;
            } catch(IOException) { }
              catch(UnauthorizedAccessException) { }
        }
        return removed;
    }

    public ConversionLog(string home, string pkg, string destination, bool repair, bool? layers) {
        try {
            string dir = Directory.CreateDirectory(Path.Combine(home, "logs")).FullName;
            string label = Path.GetFileNameWithoutExtension(pkg);
            if(label.Equals("scene", StringComparison.OrdinalIgnoreCase))
                label = new DirectoryInfo(Path.GetDirectoryName(pkg)).Name;
            if(label.Length>48) label=label.Substring(0,48);
            string name=DateTime.Now.ToString("yyyyMMdd-HHmmss-fff")+"-"+label+"-"+Guid.NewGuid().ToString("N").Substring(0,6)+".log";
            string path=Path.Combine(dir,name);
            writer=new StreamWriter(new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.Read),new UTF8Encoding(true));
            FilePath=path;
            writer.AutoFlush=true;
            Write("RFPKG "+typeof(Engine).Assembly.GetName().Version);
            Write("输入  "+pkg);
            Write("保存位置  "+destination);
            Write("深度逆向  "+(layers==true?"开":layers==false?"关":"关（检测到调用时询问）"));
            Write("修复木偶和贴图  "+(repair?"开":"关"));
        } catch(Exception ex) { Error=ex.Message; }
    }
    public void Write(string line) {
        if(writer==null || Error!=null || String.IsNullOrEmpty(line)) return;
        try { writer.WriteLine(DateTime.Now.ToString("[yyyy-MM-dd HH:mm:ss.fff] ")+line); }
        catch(Exception ex) { Error=ex.Message; }
    }
    public void Dispose() {
        try { if(writer!=null) writer.Dispose(); }
        catch(Exception ex) { Error=ex.Message; }
    }
}

public sealed class Engine : IDisposable {
    readonly string parent, folder;
    public static Stream Resource(string name) {
        var stream = typeof(Engine).Assembly.GetManifestResourceStream(name);
        if(stream == null) throw new FileNotFoundException(name);
        return stream;
    }
    public static FrameworkElement View(string name) {
        using(var stream = Resource(name)) return (FrameworkElement)XamlReader.Load(stream);
    }
    public Engine() {
        parent = new DirectoryInfo(Path.GetTempPath()).FullName.TrimEnd('\\');
        folder = Path.Combine(parent + "\\", "PkgStudio-" + Guid.NewGuid().ToString("N"));
        try {
            Directory.CreateDirectory(folder);
            using(var stream = Resource("engine.zip"))
            using(var archive = new ZipArchive(stream, ZipArchiveMode.Read))
                archive.ExtractToDirectory(folder);
        } catch { Dispose(); throw; }
    }
    public void Dispose() {
        var directory = new DirectoryInfo(folder);
        if(!directory.Exists || directory.Parent == null ||
           !String.Equals(directory.Parent.FullName.TrimEnd('\\'), parent, StringComparison.OrdinalIgnoreCase) ||
           !directory.Name.StartsWith("PkgStudio-", StringComparison.Ordinal) ||
           (directory.Attributes & FileAttributes.ReparsePoint) != 0) return;
        try { directory.Delete(true); } catch(IOException) {} catch(UnauthorizedAccessException) {}
    }
    static string Quote(string path) {
        if(path.Contains("\"")) throw new ArgumentException("路径中包含双引号");
        return "\"" + path + (path.EndsWith("\\") ? "\\" : "") + "\"";
    }
    public Report Run(string pkg, string destination, bool repair, bool? layers, Func<bool,bool> askLayers,
                      Action<Report> onProgress, Action<string> log=null) {
        Report final = null;
        var errors = new StringBuilder();
        var json = new JavaScriptSerializer();
        var config = new ProcessStartInfo {
            FileName = Path.Combine(folder, "python.exe"), WorkingDirectory = folder,
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
            RedirectStandardInput = !layers.HasValue,
            RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            Arguments = "-B -X utf8 -u -m src.engine.worker " + Quote(pkg) + " " + Quote(destination) + (repair ? " 1" : " 0") + (layers==true ? " 1" : layers==false ? " 0" : " ask")
        };
        config.EnvironmentVariables["RFPKG_DEBUG"]=log==null?"0":"1";
        using(var proc = new Process { StartInfo = config }) {
            proc.ErrorDataReceived += (s, e) => { if (e.Data != null && errors.Length < 4096) errors.AppendLine(e.Data); };
            proc.Start();
            proc.BeginErrorReadLine();
            string line;
            while((line = proc.StandardOutput.ReadLine()) != null) {
                if(!line.StartsWith("@pkg ",StringComparison.Ordinal)) {
                    if(log!=null) log(line);
                    continue;
                }
                var status = json.Deserialize<Report>(line.Substring(5));
                if(status.stage==6 && !layers.HasValue) {
                    // Wait on the worker thread. The UI dispatcher remains free to handle the choice.
                    using(var input=proc.StandardInput) {
                        layers=askLayers(status.recovery=="rig");
                        input.WriteLine(layers.Value ? "1" : "0");
                    }
                    if(log!=null) log(status.message+(status.recovery=="rig"?"  深度逆向  ":"  图层还原  ")+(layers.Value?"开":"关"));
                    continue;
                }
                if(log!=null) {
                    string tag=status.stage<0?"失败":status.stage!=5?"进度":
                        String.IsNullOrEmpty(status.details)?"完成":"完成（有警告）";
                    log(tag+"  "+status.message);
                    if(!String.IsNullOrEmpty(status.details)) log((status.stage<0?"错误  ":"解包警告  ")+status.details);
                    if(!String.IsNullOrEmpty(status.sourceInfo)) log("源工程信息  "+status.sourceInfo);
                    if(!String.IsNullOrEmpty(status.layerInfo)) log("转换详情  "+status.layerInfo);
                    if(!String.IsNullOrEmpty(status.result)) log("结果  "+status.result);
                }
                if(status.stage == 5 || status.stage == -1) final = status;
                else onProgress(status);
            }
            proc.WaitForExit();
            if(log!=null) {
                if(errors.Length>0) log(errors.ToString());
                log("进程退出码 "+proc.ExitCode);
            }
            if(final == null || (final.stage == 5 && (proc.ExitCode != 0 || !Directory.Exists(final.result))))
                throw new IOException("解包进程未能完成。\n" + errors.ToString());
        }
        return final;
    }
}
