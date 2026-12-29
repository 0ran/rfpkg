using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Threading.Tasks;
#if GITHUB_RELEASES
using System.Net.Http;
using System.Web.Script.Serialization;
#endif

internal static partial class ProjectLinks {
    public const string Creator = "https://space.bilibili.com/111174060";
    public static string Home { get { return Repo.Length==0 ? null : "https://github.com/"+Repo; } }
    public static readonly Version Current = new Version(typeof(Studio).Assembly.GetName().Version.ToString(3));

    // Stable releases use vMAJOR.MINOR.PATCH. Never open a URL supplied by a server.
    public static Version ParseTag(string tag) {
        Version value;
        if(tag==null || !Regex.IsMatch(tag,@"\A[vV]?[0-9]+\.[0-9]+\.[0-9]+\z") ||
           !Version.TryParse(tag.TrimStart('v','V'),out value))
            throw new FormatException("版本标签格式不受支持。");
        return value;
    }

#if GITHUB_RELEASES
    public static async Task<string> LatestTag(HttpMessageHandler handler) {
        using(var client=new HttpClient(handler)) {
            client.Timeout=TimeSpan.FromSeconds(6);
            client.MaxResponseContentBufferSize=512*1024;
            client.DefaultRequestHeaders.UserAgent.ParseAdd("RFPKG/"+Current);
            try {
                return await ApiTag(client);
            } catch(Exception ex) {
                // Network failures, timeouts and malformed release metadata all allow one fallback.
                if(!(ex is HttpRequestException || ex is OperationCanceledException || ex is IOException ||
                     ex is FormatException || ex is ArgumentException || ex is InvalidOperationException))
                    throw;
            }
            return await ReleaseRedirectTag(client);
        }
    }

    static async Task<string> ApiTag(HttpClient client) {
        using(var response=await client.GetAsync("https://api.github.com/repos/"+Repo+"/releases/latest")) {
            if(response.StatusCode==System.Net.HttpStatusCode.NotFound) return null;
            response.EnsureSuccessStatusCode();
            var json=await response.Content.ReadAsStringAsync();
            var release=new JavaScriptSerializer().Deserialize<Release>(json);
            if(release==null) throw new FormatException();
            ParseTag(release.tag_name);
            return release.tag_name;
        }
    }

    static async Task<string> ReleaseRedirectTag(HttpClient client) {
        // Read only the redirect header. Never follow a server-provided URL.
        using(var response=await client.GetAsync(Home+"/releases/latest",HttpCompletionOption.ResponseHeadersRead)) {
            int status=(int)response.StatusCode;
            var location=response.Headers.Location;
            if(location==null || (status!=301 && status!=302 && status!=303 && status!=307 && status!=308))
                throw new FormatException();
            string url=location.OriginalString;
            string prefix=(location.IsAbsoluteUri ? Home : "/"+Repo)+"/releases/tag/";
            if(!url.StartsWith(prefix,StringComparison.OrdinalIgnoreCase)) throw new FormatException();
            string tag=url.Substring(prefix.Length);
            ParseTag(tag);
            return tag;
        }
    }
    sealed class Release { public string tag_name { get; set; } }
#endif

    public static string Notices() {
        using(var stream=Engine.Resource("engine.zip"))
        using(var archive=new ZipArchive(stream,ZipArchiveMode.Read)) {
            var files=new[]{"LICENSE.txt"}
                .Concat(archive.Entries.Where(e=>e.FullName.StartsWith("licenses/")).Select(e=>e.FullName));
            return String.Join("\n\n",files.Select(name=>{
                using(var reader=new StreamReader(archive.GetEntry(name).Open()))
                    return (name=="LICENSE.txt" ? "Python / LICENSE.txt" : name)+"\n\n"+reader.ReadToEnd();
            }));
        }
    }
}

public partial class Studio {
    string releaseUrl;
    int panelId;
    bool PanelOpen { get { return Get<Grid>("Overlay").Visibility==Visibility.Visible; } }

    protected virtual void LaunchBrowser(string url) {
        Process.Start(new ProcessStartInfo { FileName=url, UseShellExecute=true, Verb="open" });
    }
    void Visit(string url) {
        if(url==null) return;
        try { LaunchBrowser(url); }
        catch(Exception) {
            string message=L("无法打开默认浏览器，请检查系统设置。","Unable to open your default browser.");
            if(PanelOpen) Get<TextBlock>("PanelInfo").Text=message;
            else Error(message);
        }
    }

    void Credit(string id, string project) {
        var button=Btn(id);
        string url="https://github.com/"+project;
        button.Content=project+"  ↗";
        button.Tag=url;
        button.Click+=(s,e)=>Visit(url);
    }

    void SetupLinks() {
        Btn("Creator").Click+=(s,e)=>Visit(ProjectLinks.Creator);
        Credit("FormatCredit","redpfire/we");
        Credit("ExtractorCredit","notscuffed/repkg");
        var repo=Btn("Repository");
        repo.IsEnabled=ProjectLinks.Home!=null;
        Get<TextBlock>("RepoLabel").Text=ProjectLinks.Repo;
        Visible(Get<FrameworkElement>("RepoArrow"),repo.IsEnabled);
        repo.ToolTip=ProjectLinks.Home;
        repo.Click+=(s,e)=>Visit(ProjectLinks.Home);
        Get<Border>("SettingsLogo").Child=Engine.View("Logo.xaml");
        Get<TextBlock>("PanelSubtitle").Text="RFPKG   v"+ProjectLinks.Current;
        Btn("Settings").Click+=(s,e)=>OpenSettings();
        Btn("Licenses").Click+=(s,e)=>LicensePage(true);
        Btn("Back").Click+=(s,e)=>LicensePage(false);
        Btn("Update").Click+=async (s,e)=>await CheckLatest(panelId);
        Btn("Release").Click+=(s,e)=>Visit(releaseUrl);
        Btn("Dismiss").Click+=(s,e)=>ClosePanel();
    }

    void ClosePanel() {
        ++panelId;
        Visible(Get<Grid>("Overlay"),false);
        Get<Grid>("Workspace").IsEnabled=true;
        Btn("Settings").Focus();
    }

    void BackOrClose() {
        if(Get<Grid>("LicensePage").Visibility==Visibility.Visible) LicensePage(false);
        else ClosePanel();
    }

    void OpenSettings() {
        if(PanelOpen) return;
        Get<Grid>("Workspace").IsEnabled=false;
        Visible(Get<Grid>("Overlay"),true);
        if(Get<Grid>("LicensePage").Visibility==Visibility.Visible) LicensePage(false);
        UpdatePanel();
        Btn("Dismiss").Focus();
    }

    void UpdatePanel() {
        releaseUrl=null;
        Visible(Btn("Release"),false);
        Visible(Btn("Update"),true);
        Btn("Update").IsEnabled=ProjectLinks.Home!=null;
        Btn("Update").Content=L("检查更新","Check updates");
        Get<TextBlock>("PanelInfo").Text=ProjectLinks.Home==null ? L("未启用更新检查，本次未联网。","Updates disabled. No connection made.") : L("仅在手动检查时连接 GitHub","GitHub is contacted only on request");
    }

    void LicensePage(bool show) {
        Visible(Get<Grid>("LicensePage"),show);
        Visible(Get<StackPanel>("SettingsPage"),!show);
        Visible(Btn("Back"),show);
        Visible(Btn("PanelLanguage"),!show);
        Get<TextBlock>("PanelHeading").SetResourceReference(TextBlock.TextProperty,show?"Text.About":"Text.SettingsTitle");
        if(!show) { Btn("Licenses").Focus(); return; }
        var notices=Get<TextBox>("Notices");
        try {
            if(notices.Text.Length==0) notices.Text=ProjectLinks.Notices();
            notices.ScrollToHome();
        } catch(IOException) { Get<TextBlock>("LicenseInfo").Text=L("读取内置许可失败。","Cannot read bundled licenses."); }
        Btn("Back").Focus();
    }

#if GITHUB_RELEASES
    protected virtual HttpMessageHandler CreateUpdateHandler() {
        return new HttpClientHandler { AllowAutoRedirect=false, UseCookies=false };
    }
#endif

    Task<string> FetchTag() {
#if GITHUB_RELEASES
        return ProjectLinks.LatestTag(CreateUpdateHandler());
#else
        throw new InvalidOperationException("此版本未启用在线更新。");
#endif
    }

    async Task CheckLatest(int id) {
        var button=Btn("Update");
        if(!PanelOpen || !button.IsEnabled) return;
        button.IsEnabled=false;
        button.Content=L("检查中…","Checking…");
        var info=Get<TextBlock>("PanelInfo");
        info.Text=L("正在查询 GitHub 的最新正式版…","Checking GitHub for a stable release…");
        try {
            var tag=await FetchTag();
            if(id!=panelId) return;
            if(tag==null) info.Text=L("未找到公开的正式版。","No public release found.");
            else ShowLatest(tag);
        } catch(Exception) {
            if(id==panelId) info.Text=L("未能获取版本信息，请检查网络后重试。","Update failed. Check your connection and retry.");
        } finally {
            if(id==panelId) { button.IsEnabled=true; button.Content=L("检查更新","Check updates"); }
        }
    }
    void ShowLatest(string tag) {
        var latest=ProjectLinks.ParseTag(tag);
        var info=Get<TextBlock>("PanelInfo");
        if(latest>ProjectLinks.Current) {
            info.Text=L("发现新版本 v"+latest+"。","Version "+latest+" available.");
            releaseUrl=ProjectLinks.Home+"/releases/tag/"+tag;
            Visible(Btn("Update"),false);
            Visible(Btn("Release"),true);
        } else info.Text=latest==ProjectLinks.Current ? L("当前已是最新正式版。","You're up to date.") : L("当前版本高于最新正式版 v"+latest+"。","Newer than release v"+latest+".");
    }
}
