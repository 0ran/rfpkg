using System;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Input;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
#if GITHUB_RELEASES
using System.Net;
using System.Net.Http;
#endif

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]

// Exercise the shipped assembly on a WPF dispatcher without touching the user's editor.
class Smoke {
    class TestStudio : Studio {
        public bool approve;
        public string prompt, result;
        public string visited;
        public int requests=0;
#if GITHUB_RELEASES
        public string tag, redirect;
        public int apiStatus=200, redirects;

        protected override HttpMessageHandler CreateUpdateHandler() { return new Releases(this); }

        class Releases : HttpMessageHandler {
            readonly TestStudio studio;
            public Releases(TestStudio studio) { this.studio=studio; }
            protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token) {
                string repo=studio.Get<TextBlock>("RepoLabel").Text;
                string url=request.RequestUri.AbsoluteUri;
                if(url=="https://api.github.com/repos/"+repo+"/releases/latest") {
                    studio.requests++;
                    if(studio.apiStatus==0) throw new TaskCanceledException();
                    if(studio.apiStatus==-1) throw new HttpRequestException();
                    var response=new HttpResponseMessage((HttpStatusCode)studio.apiStatus);
                    response.Content=new StringContent(studio.tag==null ? "invalid" :
                        "{\"tag_name\":\""+studio.tag+"\"}");
                    return Task.FromResult(response);
                }
                Check(url=="https://github.com/"+repo+"/releases/latest","Unexpected update URL");
                studio.redirects++;
                if(studio.redirect==null) throw new HttpRequestException();
                var page=new HttpResponseMessage(HttpStatusCode.Found);
                page.Headers.Location=new Uri(studio.redirect,UriKind.RelativeOrAbsolute);
                return Task.FromResult(page);
            }
        }
#endif
        public string openedFolder;
        public override void Open(string dir) { openedFolder=dir; }
        protected override void LaunchBrowser(string url) { visited=url; }
        protected override bool LogDialog(string message, bool confirm) {
            if(confirm) prompt=message;
            else result=message;
            return approve;
        }
    }
    static string images;
    static void Layout(Studio app, int w, int h) {
        var ui=app.UI;
        ui.Measure(new Size(w,h));
        ui.Arrange(new Rect(0,0,w,h));
        ui.UpdateLayout();
    }

    static void Capture(Studio app, string name, int w=800, int h=540, int dpi=96) {
        Layout(app,w,h);
        if(images=="") return;
        var ui=app.UI;
        var bmp=new RenderTargetBitmap((int)Math.Ceiling(w*dpi/96.0),(int)Math.Ceiling(h*dpi/96.0),dpi,dpi,PixelFormats.Pbgra32);
        bmp.Render(ui);
        var png=new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(bmp));
        using(var stream=File.Create(Path.Combine(images,name+".png"))) png.Save(stream);
    }

    static void Check(bool ok, string message) {
        if(!ok) throw new Exception(message);
    }

    static T VisualChild<T>(DependencyObject parent) where T: DependencyObject {
        var hit=parent as T;
        if(hit!=null) return hit;
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(parent);i++) {
            var found=VisualChild<T>(VisualTreeHelper.GetChild(parent,i));
            if(found!=null) return found;
        }
        return null;
    }

    static void CheckHeaderButton(Button button) {
        var header=(FrameworkElement)button.Parent;
        var origin=button.TranslatePoint(new Point(),header);
        var clip=VisualTreeHelper.GetClip(button);
        Check(button.ActualWidth>0 && origin.X>=-0.5 &&
              origin.X+button.ActualWidth<=header.ActualWidth+0.5 &&
              (clip==null || clip.Bounds.Contains(new Rect(button.RenderSize))),
              button.Name+" focus border must fit inside the header");
    }

    static void CheckBlankClick(Studio studio, Button button, FrameworkElement blank, string surface) {
        FocusManager.SetFocusedElement(studio.Host,button);
        foreach(var source in new UIElement[]{VisualChild<ContentPresenter>(button),blank}) {
            var click=new MouseButtonEventArgs(Mouse.PrimaryDevice,Environment.TickCount,MouseButton.Left) {
                RoutedEvent=Mouse.PreviewMouseDownEvent
            };
            source.RaiseEvent(click);
            var expected=source==blank ? (UIElement)studio.Get<Grid>(surface) : button;
            Check(!click.Handled && FocusManager.GetFocusedElement(studio.Host)==expected,
                  "Blank click should release button focus only on "+surface);
        }
    }

    static void CheckToolbars(Studio studio) {
        foreach (var names in new[] {
            new[]{"VersionLabel","RecoverLayers","Language","Settings","MinBtn","CloseBtn"},
            new[]{"Repair","DebugLog","ClearLogs","GuideToggle","Start"}
        }) {
            double right=0;
            foreach(var name in names) {
                var control=studio.Get<FrameworkElement>(name);
                var origin=control.TranslatePoint(new Point(),studio.UI);
                var clip=VisualTreeHelper.GetClip(control);
                Check(control.ActualWidth>0 && origin.X>=right-.5 && origin.Y>=0 &&
                      origin.X+control.ActualWidth<=studio.UI.ActualWidth-.5 &&
                      origin.Y+control.ActualHeight<=studio.UI.ActualHeight-.5 &&
                      (clip==null || clip.Bounds.Contains(new Rect(control.RenderSize))),
                      name+" exceeds toolbar bounds or overlaps at "+studio.UI.ActualWidth+" DIP: "+
                      origin+" previous "+right+" size "+control.RenderSize+" clip "+(clip==null?"none":clip.Bounds.ToString()));
                right=origin.X+control.ActualWidth;
                if(name=="Start") {
                    var bar=studio.Get<Border>("ActionBar");
                    Check(Math.Abs(right-(bar.ActualWidth-bar.Padding.Right))<=1.1,
                          "Primary button clipped at "+studio.UI.ActualWidth+" DIP: right edge "+right);
                    Check(studio.Get<TextBlock>("ClearLabel").Visibility==
                          (bar.ActualWidth>=700 ? Visibility.Visible : Visibility.Collapsed),"Compact log action");
                }
            }
        }
    }

    static void CheckResize(Studio studio) {
        foreach(int width in new[]{630,631,654,680,699,700,701,716,748,799,800,1024,1280,699,630}) {
            Layout(studio,width,510);
            CheckToolbars(studio);
        }
    }

    static void CheckScroll(Studio studio) {
        var box=studio.Get<TextBox>("Notices");
        var track=VisualChild<System.Windows.Controls.Primitives.Track>(box);
        Check(track!=null && track.Thumb!=null && box.ExtentHeight>box.ViewportHeight,"License scroll track");
        double last=-1;
        foreach(double ratio in new double[]{0,0.5,1}) {
            box.ScrollToVerticalOffset((box.ExtentHeight-box.ViewportHeight)*ratio);
            box.UpdateLayout();
            Capture(studio,"license-scroll-"+(int)(100*ratio));
            var thumb=track.Thumb;
            double pos=thumb.TranslatePoint(new Point(0,0),track).Y;
            Console.WriteLine("Scroll {0} length {1} top {2} thumb {3}x{4} clip {5}",ratio,track.ActualHeight,pos,thumb.ActualWidth,thumb.ActualHeight,VisualTreeHelper.GetClip(thumb));
            Check(thumb.ActualHeight>=24 && thumb.ActualHeight>thumb.ActualWidth &&
                  pos>=0 && pos>last && pos+thumb.ActualHeight<=track.ActualHeight+1 &&
                  VisualTreeHelper.GetClip(thumb)==null,"Fully visible rounded scroll thumb");
            last=pos;
        }
        Check(Math.Abs(track.ActualHeight-last-track.Thumb.ActualHeight)<1.1,"Thumb reaches bottom");
        Console.WriteLine("PASS: long license scroll thumb at top, middle and bottom");
    }

    static Button FindRemove(DependencyObject root) {
        var button=root as Button;
        if(button!=null && AutomationProperties.GetName(button).StartsWith("移除 ")) return button;
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(root);i++) {
            var found=FindRemove(VisualTreeHelper.GetChild(root,i));
            if(found!=null) return found;
        }
        return null;
    }

    static void Click(Button button) {
        Check(button!=null && button.IsEnabled && button.Visibility==Visibility.Visible,"Button unavailable");
        button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
    }

    static async Task CheckForUpdates(Studio studio) {
        var button=studio.Btn("Update");
        Click(button);
        for(int attempt=0; !button.IsEnabled && attempt<500; attempt++) await Task.Delay(10);
        Check(button.IsEnabled,"Update check timed out");
    }

    static async Task CheckQueue(string home) {
        var studio=new TestStudio();
        string version="v"+typeof(Studio).Assembly.GetName().Version.ToString(3);
        Check(studio.Host.Title.EndsWith(version) && studio.Get<TextBlock>("VersionLabel").Text==version,"Visible version");
        Check(studio.Host.Title.StartsWith("RFPKG ") &&
              AutomationProperties.GetName(studio.Btn("Creator")).Contains("Hope麻匪"),"Product and author");
        var clearLogs=studio.Btn("ClearLogs");
        Click(clearLogs);
        Check(studio.result.Contains("没有可清理") && studio.prompt==null,"Empty log directory");
        var items=studio.Get<StackPanel>("Items");
        var path=studio.Get<TextBlock>("DirectoryText");
        string root=Path.GetDirectoryName(home);
        string a=Path.Combine(root,"甲"), b=Path.Combine(root,"乙");
        string first=Path.Combine(a,"one.pkg"), second=Path.Combine(b,"two.pkg");
        string custom=Path.Combine(root,"自选 位置");
        string initial=path.Text;
        var layers=studio.Get<System.Windows.Controls.Primitives.ToggleButton>("RecoverLayers");
        Check(studio.Btn("LayerHelp")==null,"No separate question-mark button");
        Check(layers.IsChecked==false && (string)layers.Content=="深度逆向" && ((string)layers.ToolTip).Contains("确认"),"Layer recovery defaults");
        Capture(studio,"start-125",800,540,120);
        Capture(studio,"start");
        CheckBlankClick(studio,clearLogs,studio.Get<Border>("ActionBar"),"Workspace");
        CheckBlankClick(studio,studio.Btn("Language"),studio.Get<Grid>("Bar"),"Workspace");
        CheckToolbars(studio);
        Capture(studio,"compact",630,510);
        CheckResize(studio);
        var guide=studio.Get<System.Windows.Controls.Primitives.ToggleButton>("GuideToggle");
        var guidePage=studio.Get<Border>("GuidePage");
        Check(guide.IsChecked==false && guidePage.Visibility==Visibility.Collapsed,"Guide off on startup");
        var panel=studio.Get<Grid>("LayerPrompt");
        var title=studio.Get<TextBlock>("LayerHeading");
        layers.IsChecked=true;
        Capture(studio,"layer-help",800,540,120);
        CheckBlankClick(studio,studio.Btn("SkipLayers"),studio.Get<Border>("LayerDialog"),"LayerPrompt");
        CheckLayerDialog(studio);
        Check(panel.Visibility==Visibility.Visible && title.Text=="是否开启深度逆向？" &&
              studio.Get<TextBlock>("LayerProject").Visibility==Visibility.Collapsed &&
              studio.Get<CheckBox>("RememberLayers").Visibility==Visibility.Collapsed &&
              guidePage.Visibility==Visibility.Collapsed && layers.IsChecked==false,"Shared manual prompt");
        Capture(studio,"layer-help-compact",630,510);
        CheckLayerDialog(studio);
        Click(studio.Btn("RecoverOnce"));
        Check(layers.IsChecked==true && panel.Visibility==Visibility.Collapsed,"Enable after confirmation");
        layers.IsChecked=false;
        Check(panel.Visibility==Visibility.Collapsed,"Disable without prompting");
        layers.IsChecked=true;
        Check(panel.Visibility==Visibility.Visible && layers.IsChecked==false,"Wait for confirmation");
        Click(studio.Btn("SkipLayers"));
        Check(layers.IsChecked==false && panel.Visibility==Visibility.Collapsed,"Decline activation");
        Click(studio.Btn("Language"));
        layers.IsChecked=true;
        Capture(studio,"layer-help-en",630,510,120);
        CheckLayerDialog(studio);
        Check(title.Text=="Enable deep analysis?" && layers.IsChecked==false,"English switch prompt");
        Click(studio.Btn("RecoverOnce"));
        Check(layers.IsChecked==true && panel.Visibility==Visibility.Collapsed,"Confirm activation");
        layers.IsChecked=false;
        Check(panel.Visibility==Visibility.Collapsed,"Turning off should never prompt");
        Click(studio.Btn("Language"));
        guide.IsChecked=true;
        Capture(studio,"guide");
        Check(guidePage.Visibility==Visibility.Visible &&
              studio.Get<TextBox>("GuidePath").Text.EndsWith(@"wallpaper_engine\projects\myprojects") &&
              studio.Get<TextBlock>("GuideExample").Text==@"myprojects\星空\project.json","Chinese project folder guide");
        Capture(studio,"guide-compact",630,510);
        CheckHeaderButton(studio.Btn("CloseGuide"));
        Check(studio.Get<ScrollViewer>("GuideScroll").ScrollableHeight==0,"Chinese steps fit at minimum size");
        Click(studio.Btn("Language"));
        Capture(studio,"guide-en");
        Capture(studio,"guide-compact-en",630,510);
        CheckHeaderButton(studio.Btn("CloseGuide"));
        Check(studio.Get<ScrollViewer>("GuideScroll").ScrollableHeight==0,"English steps fit at minimum size");
        Check(studio.Get<TextBlock>("GuideExample").Text==@"myprojects\Starry Sky\project.json","English guide");
        Click(studio.Btn("CloseGuide"));
        Check(guide.IsChecked==false && guidePage.Visibility==Visibility.Collapsed,"Close guide");
        Click(studio.Btn("Language"));
        Check(studio.visited==null && studio.requests==0,"Silent launch");
        var settings=studio.Btn("Settings");
        var overlay=studio.Get<Grid>("Overlay");
        Check(overlay.Visibility==Visibility.Collapsed && studio.Get<Grid>("Workspace").RowDefinitions.Count==5,"No footer");
        Click(settings);
        Check(overlay.Visibility==Visibility.Visible && !studio.Get<Grid>("Workspace").IsEnabled &&
              studio.visited==null && studio.requests==0,"Settings must open offline");
        var compatibility=studio.Get<TextBlock>("Compatibility");
        Check(compatibility.Text=="兼容 Wallpaper Engine 2.9.74","Wallpaper Engine compatibility in Chinese");
        Capture(studio,"settings");
        CheckBlankClick(studio,studio.Btn("Dismiss"),overlay,"Overlay");
        CheckHeaderButton(studio.Btn("Dismiss"));
        Capture(studio,"settings-compact",630,510);
        CheckHeaderButton(studio.Btn("Dismiss"));
        Click(studio.Btn("PanelLanguage"));
        Capture(studio,"settings-en");
        Capture(studio,"settings-compact-en",630,510);
        CheckHeaderButton(studio.Btn("Dismiss"));
        Check(compatibility.Text=="Supports Wallpaper Engine 2.9.74" &&
              compatibility.ActualHeight>0 && compatibility.ActualHeight<24,"English compatibility fits in one line");
        Check(studio.Host.Title.Contains("Wallpaper Reconstruction") &&
              new TestStudio().Host.Title==studio.Host.Title,"Language persistence");
        Click(studio.Btn("Licenses"));
        Capture(studio,"license-en",630,510);
        CheckHeaderButton(studio.Btn("Dismiss"));
        CheckHeaderButton(studio.Btn("Back"));
        Check(studio.Get<TextBlock>("LicenseInfo").Text.Contains("RFPKG by Hope麻匪"),"English notices");
        Click(studio.Btn("Dismiss"));
        Check((string)layers.Content=="Deep analysis" && ((string)layers.ToolTip).Contains("Confirm"),"Layer recovery translation");
        Capture(studio,"start-en");
        CheckToolbars(studio);
        Capture(studio,"compact-en-150",630,510,144);
        Capture(studio,"compact-en",630,510);
        CheckResize(studio);
        Click(studio.Btn("Language"));
        Check(studio.Host.Title.Contains("壁纸工程重建") && new TestStudio().Host.Title==studio.Host.Title,"Restore Chinese");
        Click(settings);
        Console.WriteLine("PASS: language buttons, English notices and preference persistence");
        Check(studio.Btn("Acknowledgement")==null && studio.Get<TextBlock>("AcknowledgedName")==null,
              "No separate credits row");
        var repo=studio.Btn("Repository");
        bool configured=repo.IsEnabled;
        var info=studio.Get<TextBlock>("PanelInfo");
        if(!configured) {
            Check(!studio.Btn("Update").IsEnabled,"Unconfigured update");
            Check(info.Text.Contains("未联网") && studio.visited==null && studio.requests==0,"No update request");
            Check(!typeof(Studio).Assembly.GetReferencedAssemblies().Any(assembly=>assembly.Name=="System.Net.Http"),"HTTP excluded");
        } else {
#if GITHUB_RELEASES
            string tagPath="/"+studio.Get<TextBlock>("RepoLabel").Text+"/releases/tag/";
            studio.tag=version;
            await CheckForUpdates(studio);
            Check(studio.requests==1 && studio.redirects==0 && info.Text=="当前已是最新正式版。","API success");
            studio.apiStatus=404;
            await CheckForUpdates(studio);
            Check(info.Text.Contains("未找到公开") && studio.redirects==0,"No public releases");
            studio.redirect=tagPath+version;
            foreach(int code in new[]{403,429,503,0,-1,200}) {
                studio.apiStatus=code;
                studio.tag=null;
                int count=studio.redirects;
                await CheckForUpdates(studio);
                Check(studio.redirects==count+1 && info.Text=="当前已是最新正式版。" &&
                      studio.Btn("Update").IsEnabled && studio.visited==null,"Fallback for "+code);
            }
            studio.apiStatus=403;
            studio.redirect=null;
            Click(studio.Btn("PanelLanguage"));
            await CheckForUpdates(studio);
            Check(info.Text.Contains("Check your connection") && studio.Btn("Release").Visibility==Visibility.Collapsed,
                  "Both sources unavailable");
            Click(studio.Btn("PanelLanguage"));
            studio.apiStatus=200;
            studio.tag="v1.2.3/other";
            foreach(string target in new[]{"https://example.org"+tagPath+version,"/another/repo/releases/tag/v1.2.3",
                                           tagPath+"v1.2.3/other",tagPath+"v1.2.3?test",tagPath+"v1.2.3-beta"}) {
                studio.redirect=target;
                await CheckForUpdates(studio);
                Check(info.Text.Contains("检查网络") && studio.Btn("Release").Visibility==Visibility.Collapsed &&
                      studio.Btn("Update").IsEnabled && studio.visited==null,"Failed or untrusted redirect");
            }
            studio.apiStatus=403;
            studio.redirect="https://github.com"+tagPath+"v999.10.0";
            await CheckForUpdates(studio);
            Check(info.Text.Contains("发现新版本") && studio.visited==null,"Manual release navigation");
            Capture(studio,"new-release",630,510);
            Click(studio.Btn("Release"));
            string release=studio.visited;
            Click(repo);
            Check(studio.visited=="https://github.com/"+studio.Get<TextBlock>("RepoLabel").Text,"RFPKG repository");
            Check(studio.visited.StartsWith("https://github.com/") && release==studio.visited+"/releases/tag/v999.10.0","Release URL");
            int beforeReopen=studio.requests;
            Click(studio.Btn("Dismiss"));
            Click(settings);
            Check(studio.requests==beforeReopen && studio.Btn("Update").Visibility==Visibility.Visible,"Reopen offline");
            studio.apiStatus=200;
            studio.tag="v0.0.1";
            await CheckForUpdates(studio);
            Check(info.Text.Contains("高于") && studio.Btn("Release").Visibility==Visibility.Collapsed,"Older version");
            Console.WriteLine("PASS: API, rate limits, timeout, fallback, invalid redirects and retry");
#else
            throw new Exception("Update client and test build settings differ");
#endif
        }
        Check(compatibility.Text=="兼容 Wallpaper Engine 2.9.74","Update status must preserve compatibility");
        Capture(studio,"updates");
        studio.visited=null;
        int requests=studio.requests;
        Click(studio.Btn("Licenses"));
        var credits=studio.Get<TextBlock>("LicenseInfo").Text;
        Check(studio.Get<TextBlock>("PanelSubtitle").Text.Contains(version) &&
              credits.Contains("Hope麻匪") && credits.Contains("PKG") && credits.Contains("动画") &&
              studio.visited==null && studio.requests==requests,"Offline project introduction");
        var license=studio.Get<TextBox>("Notices").Text;
        Check(license.Contains("Python / LICENSE.txt") && !license.Contains("RePKG/LICENSE") &&
              license.Contains("licenses/lz4/") && license.Contains("licenses/numpy/") && license.Contains("licenses/pillow/"),"Local licenses");
        Capture(studio,"license",630,510);
        CheckHeaderButton(studio.Btn("Dismiss"));
        CheckHeaderButton(studio.Btn("Back"));
        var page=studio.Get<Grid>("LicensePage");
        foreach(var pair in new[]{new[]{"FormatCredit","redpfire/we"},new[]{"ExtractorCredit","notscuffed/repkg"}}) {
            var credit=studio.Btn(pair[0]);
            Check(page.IsAncestorOf(credit) && credit.Content.ToString().StartsWith(pair[1]) &&
                  credit.ActualWidth>0 && credit.TranslatePoint(new Point(credit.ActualWidth,0),page).X<=page.ActualWidth,
                  "Visible credit on license page: "+pair[1]);
            Click(credit);
            Check(studio.visited=="https://github.com/"+pair[1],"Credit target: "+pair[1]);
        }
        Capture(studio,"license-full");
        CheckScroll(studio);
        Click(studio.Btn("Back"));
        Check(studio.Get<StackPanel>("SettingsPage").Visibility==Visibility.Visible && overlay.Visibility==Visibility.Visible,"Return to settings");
        Click(studio.Btn("Creator"));
        Check(studio.visited=="https://space.bilibili.com/111174060","Hope麻匪 profile");
        Click(studio.Btn("Dismiss"));
        Check(studio.Get<Grid>("Workspace").IsEnabled && overlay.Visibility==Visibility.Collapsed,"Restore controls");
        Console.WriteLine("PASS: "+(repo.IsEnabled?"simulated GitHub releases":"offline build")+", browser targets intercepted, local notices, update panel");
        studio.Add(new[]{@"\\example.invalid\share\scene.pkg"});
        Check(items.Children.Count==0 && studio.Get<TextBlock>("Error").Text.Contains("仅支持本地"),"Decline UNC paths before file I/O");
        studio.Add(new[]{a,first,second});
        Check(items.Children.Count==2,"Deduplicate inputs");
        Capture(studio,"batch");
        var row=items.Children[0];
        string batch=path.Text;
        layers.IsChecked=false;
        guide.IsChecked=true;
        layers.IsChecked=true;
        Click(studio.Btn("SkipLayers"));
        Check(guidePage.Visibility==Visibility.Visible && guide.IsChecked==true && layers.IsChecked==false,
              "Return to the guide after closing the prompt");
        Console.WriteLine("PASS: blank-click focus release, enable confirmation and direct disable");
        guide.IsChecked=false;
        Check(items.Children.Count==2 && items.Children[0]==row && path.Text==batch,"Retain jobs after closing the guide");
        Console.WriteLine("PASS: bilingual guide, folder examples, close and queue retention");
        Click(studio.Btn("Language"));
        Capture(studio,"batch-en");
        Check(items.Children.Count==2 && items.Children[0]==row && path.Text==batch,"Preserve queue across languages");
        Click(studio.Btn("Language"));
        Click(FindRemove(items.Children[1]));
        Check(items.Children.Count==1 && items.Children[0]==row,"Clicking X must remove only row 2");
        Check(initial=="","Startup path must be empty");
        Check(batch==home,"Multiple pending inputs use the executable directory");
        Check(path.Text==a,"Removing a row switches to the remaining source directory");
        Capture(studio,"single");
        Click(FindRemove(items.Children[0]));
        Check(path.Text=="" && !studio.Btn("Start").IsEnabled && items.Children.Count==0,"Last removal resets queue");
        Check(File.Exists(first) && File.Exists(second),"X must preserve both inputs");

        studio.Add(new[]{second});
        Check(path.Text==b,"Replacement input");
        studio.SetDestination(custom);
        studio.Add(new[]{first});
        Check(path.Text==custom,"Manual path takes priority");
        Capture(studio,"override",630,510);
        Click(studio.Btn("Auto"));
        Check(path.Text==home,"Restore automatic path");
        studio.Get<CheckBox>("Repair").IsChecked=false;
        var work=studio.Execute();
        Check(!layers.IsEnabled && !studio.Btn("Change").IsEnabled && !FindRemove(items.Children[0]).IsEnabled,"Lock while running");
        await work;
        Check(studio.openedFolder==null,"Batch completion must not open Explorer");
        Click(studio.Btn("Start"));
        Check(studio.openedFolder==home,"Manual batch results button");
        studio.openedFolder=null;
        Check(File.Exists(Path.Combine(home,"甲 - one","content.txt")) &&
              File.Exists(Path.Combine(home,"乙 - two","content.txt")),"Both batch results next to EXE");
        Check(path.Text==home && !Directory.Exists(Path.Combine(home,"转换结果")),"No intermediate folder");
        studio.Add(new[]{second});
        Check(path.Text==b,"Finished jobs must not count towards the next batch");
        await studio.Execute();
        Check(File.Exists(Path.Combine(b,"乙 - two","content.txt")),"Single output next to input");
        Click(FindRemove(items.Children[2]));
        Check(File.Exists(Path.Combine(b,"乙 - two","content.txt")) && File.Exists(second),"X must preserve results");
        Click(studio.Btn("Clear"));
        studio.Add(new[]{first});
        studio.SetDestination(custom);
        await studio.Execute();
        Check(File.Exists(Path.Combine(custom,"甲 - one","content.txt")),"Manual output");
        Check(studio.openedFolder==null,"Single completion must not open Explorer");
        Click(studio.Btn("Start"));
        Check(studio.openedFolder==Path.Combine(custom,"甲 - one"),"Manual single result button");
        studio.openedFolder=null;
        studio.Add(new[]{second});
        Check(path.Text==b,"Next batch returns to automatic");
        studio.SetDestination(custom);
        Click(studio.Btn("Clear"));
        Check(path.Text=="" && studio.Btn("Browse").Visibility==Visibility.Collapsed,"Clearing resets manual path");
        Console.WriteLine("PASS: row removal, input preservation, empty/single/multiple/override, real outputs, next batch");
        string logs=Path.Combine(home,"logs");
        var debug=studio.Get<CheckBox>("DebugLog");
        Check(debug.IsChecked==false && !Directory.Exists(logs),"Silent by default");
        layers.IsChecked=false;
        debug.IsChecked=true;
        string broken=Path.Combine(root,"broken.pkg");
        File.WriteAllText(broken,"broken input");
        studio.Add(new[]{first,broken});
        studio.SetDestination(custom);
        var logging=studio.Execute();
        Check(!debug.IsEnabled && !clearLogs.IsEnabled,"Lock log options during conversion");
        await logging;
        Check(studio.openedFolder==null,"Partial success must not open Explorer");
        Console.WriteLine("PASS: single, batch and partial completion stay in app. Manual results still work.");
        var lines=Directory.GetFiles(logs,"*.log").Select(File.ReadAllText).ToList();
        Check(lines.All(s=>s.Contains("深度逆向  关")),"Recovery option log");
        Check(lines.Count==2 && lines.Any(s=>s.Contains("完成") && s.Contains(first)) &&
              lines.Any(s=>s.Contains("失败") && s.Contains("ValueError") && s.Contains(broken)),"Success and failure logs");
        Capture(studio,"logs");
        debug.IsChecked=false;
        await studio.Execute();
        Check(Directory.GetFiles(logs,"*.log").Length==2,"No new logs after disabling");
        Console.WriteLine("PASS: debug off/on/off, log for each attempt, details on failure");
        string[] generated=Directory.GetFiles(logs,"*.log");
        string unrelated=Path.Combine(logs,"20261001-124501-222-test-123abc.log");
        File.WriteAllText(unrelated,"another program");
        string copy=Path.Combine(logs,"personal.log");
        File.Copy(generated[0],copy);
        string nested=Directory.CreateDirectory(Path.Combine(logs,"archive")).FullName;
        File.Copy(generated[1],Path.Combine(nested,Path.GetFileName(generated[1])));
        var actions=(StackPanel)FindRemove(items.Children[0]).Parent;
        var link=actions.Children.OfType<Button>().Single(btn=>Equals(btn.Content,"日志"));
        Check(link.Visibility==Visibility.Visible,"Existing log link");
        Click(clearLogs);
        Check(studio.prompt.Contains("删除 2 份") && generated.All(File.Exists),"Cancel deletion");
        studio.approve=true;
        using(File.Open((string)link.Tag,FileMode.Open,FileAccess.Read,FileShare.None)) {
            Click(clearLogs);
            Check(studio.result.Contains("已清理 1 份") && studio.result.Contains("已跳过") &&
                  link.Visibility==Visibility.Visible,"Skip open files and keep links");
        }
        Click(clearLogs);
        Check(!generated.Any(File.Exists) && link.Visibility==Visibility.Collapsed &&
              items.Children.Count==2 && File.Exists(first) && File.Exists(unrelated) && File.Exists(copy) &&
              Directory.GetFiles(nested).Length==1 && !debug.IsChecked.Value,"Only remove owned logs");
        Console.WriteLine("PASS: version, empty/cancelled/locked/successful log cleanup, queue and unrelated files preserved");
    }

    static void CheckLayerDialog(Studio studio) {
        var panel=studio.Get<Grid>("LayerPrompt");
        Check(panel.Visibility==Visibility.Visible,"Shared dialog visible");
        var dialog=studio.Get<Border>("LayerDialog");
        var skip=studio.Get<TextBlock>("SkipLabel");
        var enable=studio.Get<TextBlock>("EnableLabel");
        bool manual=studio.Get<TextBlock>("LayerProject").Visibility==Visibility.Collapsed;
        bool rig=!manual && (studio.Get<TextBlock>("LayerHeading").Text=="是否开启深度逆向？" ||
                             studio.Get<TextBlock>("LayerHeading").Text=="Enable deep analysis?");
        var tip=studio.Get<TextBlock>("LayerTip");
        Check(tip.Text=="如需在编辑器中学习制作，建议开启。如需使用 AI 分析原始工程及脚本逻辑，建议关闭。" ||
              tip.Text.Contains("using AI to analyze the original project"),"Shared editor and AI guidance");
        Check(tip.ActualHeight>0 && tip.TranslatePoint(new Point(0,tip.ActualHeight),studio.Btn("SkipLayers")).Y<=0,
              "Shared guidance above actions");
        Check((studio.Get<TextBlock>("ManualAdvice").Visibility==Visibility.Visible)==manual &&
              (studio.Get<TextBlock>("LayerAdvice").Visibility==Visibility.Visible)==rig &&
              (studio.Get<TextBlock>("LayerAssets").Visibility==Visibility.Visible)==(!manual && !rig),
              "Only relevant guidance is shown");
        Check(!String.IsNullOrWhiteSpace(studio.Get<TextBlock>("LayerAction").Text),"Missing recovery explanation");
        if(manual) Check((skip.Text=="图层还原" && enable.Text=="木偶重建") ||
                         (skip.Text=="Layers" && enable.Text=="Puppets"),"Manual overview");
        else Check(skip.Text==(string)studio.Btn("SkipLayers").Content &&
                   enable.Text==(string)studio.Btn("RecoverOnce").Content,"Action labels");
        Check(skip.TranslatePoint(new Point(0,skip.ActualHeight),enable).Y<=0,"Explanation rows fit");
        Check(dialog.ActualHeight+dialog.Margin.Top+dialog.Margin.Bottom<=panel.ActualHeight+1 &&
              studio.Btn("RecoverOnce").TranslatePoint(new Point(0,studio.Btn("RecoverOnce").ActualHeight),dialog).Y<dialog.ActualHeight,
              "Layer prompt and actions fit");
    }

    static async Task CheckLayerChoices(string home) {
        var studio=new TestStudio();
        var root=Path.GetDirectoryName(home);
        var toggle=studio.Get<System.Windows.Controls.Primitives.ToggleButton>("RecoverLayers");
        var panel=studio.Get<Grid>("LayerPrompt");
        var remember=studio.Get<CheckBox>("RememberLayers");
        for(int run=0;run<4;run++) {
            if(run>0) Click(studio.Btn("Clear"));
            if(run==1 || run==2) Click(studio.Btn("Language"));
            var cases=run==0 ? new[]{"plain","forest","river","hill","lake","cloud"} :
                run==1 ? new[]{"forest","hill","lake","cloud"} : run==2 ? new[]{"lake"} : new[]{"forest","lake"};
            if(run==3) {
                toggle.IsChecked=true;
                Click(studio.Btn("RecoverOnce"));
            }
            var output=Directory.CreateDirectory(Path.Combine(root,"choice-"+run)).FullName;
            studio.Add(cases.Select(name=>Path.Combine(root,name,"scene.pkg")));
            studio.SetDestination(output);
            var running=studio.Execute();
            int prompts=0;
            for(int i=0; !running.IsCompleted && i<1500; i++) {
                await Task.Delay(20);
                if(panel.Visibility!=Visibility.Visible) continue;
                string current=studio.Get<TextBlock>("LayerProject").Text;
                string expectedProject=run==2?"lake":prompts==0?"forest":run==0 && prompts==1?"river":"hill";
                Check(current==expectedProject,"Unexpected layer prompt "+current);
                bool rig=current=="hill";
                var question=studio.Get<TextBlock>("LayerHeading").Text;
                Check(question==(run==1?(rig?"Enable deep analysis?":"Recover layers?"):
                                       (rig?"是否开启深度逆向？":"是否开启图层还原？")),"Wrong prompt "+question);
                Check(!rig || studio.Get<TextBlock>("LayerAdvice").Text.Contains(run==1?"experimental":"实验阶段"),
                      "Experimental warning only on rig");
                Check(!remember.IsChecked.Value && !toggle.IsEnabled && !studio.Get<Grid>("Workspace").IsEnabled,
                      "Remember should be off and queue locked");
                Check((remember.Visibility==Visibility.Visible)==(run<2),"Offer batch choice only with more jobs");
                Capture(studio,"choice-"+run+"-"+prompts,run==0?800:630,run==0?540:510,120);
                CheckLayerDialog(studio);
                Capture(studio,"small-choice-"+run+"-"+prompts,630,510);
                CheckLayerDialog(studio);
                remember.IsChecked=run==1 || (run==0 && prompts>=1);
                Click(studio.Btn(run==0 && prompts==1?"RecoverOnce":"SkipLayers"));
                prompts++;
            }
            Check(running.IsCompleted,"Layer decision stalled");
            await running;
            Check(prompts==(run==0?3:run==1?2:run==3?0:1) && toggle.IsChecked==(run==3) &&
                  panel.Visibility==Visibility.Collapsed && studio.Get<Grid>("Workspace").IsEnabled,"Layer decision scope");
            foreach(var name in cases) {
                var scene=File.ReadAllText(Path.Combine(output,name+" - "+name,"scene.json"));
                bool expected=run==3 || (run==0 && (name=="river" || name=="lake"));
                Check(scene.Contains("RFPKG: editor rig")==expected,"Layer output "+run+" "+name);
            }
        }
        Console.WriteLine("PASS: per-project prompt, batch apply/skip, reset and manual enable");
    }

    static async Task CheckReports(string home) {
        var studio=new Studio();
        var root=Path.GetDirectoryName(home);
        var cases=new[]{"source","mixed","clean","no_metadata"};
        var example=new Job(studio,Path.Combine(root,"clean","scene.pkg"));
        example.Finish(new Report{stage=5,message="OK",result=root,layerInfo="可编辑木偶 2"});
        var controls=(StackPanel)example.RemoveBtn.Parent;
        Check(example.Done && !example.Warning && controls.Children.OfType<Button>()
              .Any(b=>b.Visibility==Visibility.Visible && Equals(b.Content,"详情")),"Conversion notes must be accessible without a warning");
        example.Finish(new Report{stage=5,message="OK",result=root,layerInfo="可编辑木偶 2",details="缺少资源"});
        Check(example.Warning,"Conversion notes must not hide a warning");
        studio.Add(cases.Select(name=>Path.Combine(root,name,"scene.pkg")));
        studio.Get<CheckBox>("DebugLog").IsChecked=true;
        await studio.Execute();
        Capture(studio,"reports");
        Click(studio.Btn("Language"));
        Capture(studio,"reports-en");
        Click(studio.Btn("Language"));
        var items=studio.Get<StackPanel>("Items");
        var summary=studio.Get<TextBlock>("Summary").Text;
        Check(summary=="已完成 4 个，2 个有解包警告，2 个有属性说明",summary);
        for(int i=0; i<cases.Length; ++i) {
            var row=items.Children[i];
            var actions=(StackPanel)FindRemove(row).Parent;
            var buttons=actions.Children.OfType<Button>().Where(b=>b.Visibility==Visibility.Visible).ToArray();
            Check(buttons.Any(b=>Equals(b.Content,"属性说明"))==(i==0),"Info button "+cases[i]);
            Check(buttons.Any(b=>Equals(b.Content,"详情"))==(i==1 || i==3),"Warning button "+cases[i]);
            var log=File.ReadAllText((string)buttons.Single(b=>Equals(b.Content,"日志")).Tag);
            Check(log.Contains("解包警告  ")==(i==1 || i==3),"Warning log "+cases[i]);
            Check(log.Contains("源工程信息  ")==(i<2),"Source log "+cases[i]);
            if(i<2) Check(log.Contains("missing_control（2 处）") && log.Contains("alpha.scriptproperties.user.user")
                         && log.Contains("缺少 1 个属性定义"),"Nested bindings");
            if(i==1) Check(log.Contains("broken_puppet.mdl") && log.Contains("重建 0/1 个木偶") &&
                           log.Contains("遮罩缺失") && log.Contains("完成（有警告）"),
                           "Partial rebuild must still check other resources");
        }
        Console.WriteLine("PASS: source-only, mixed warning, clean, missing metadata and per-binding debug paths");
    }

    static async Task Run(string[] args) {
        images=args.Length>2?args[2]:"";
        await CheckQueue(args[1]);
        await CheckLayerChoices(args[1]);
        await CheckReports(args[1]);
        var batch=new Studio();
        batch.Add(new[]{Path.Combine(Path.GetDirectoryName(args[1]),"订阅")});
        Check(batch.Get<StackPanel>("Items").Children.Count==2,"Find both scene and gifscene");
        await batch.Execute();
        Check(batch.Get<TextBlock>("Summary").Text=="已完成 2 个","Alternate scene entry");
        string sample=Path.Combine(args[0],"clean"), pkg=Path.Combine(sample,"scene.pkg");
        string invalid=Path.Combine(args[1],"坏包.pkg"), output=Path.Combine(args[1],"转换结果");
        File.WriteAllText(invalid,"bad input");
        var studio=new Studio();
        var items=studio.Get<StackPanel>("Items");
        Check(!studio.Btn("Start").IsEnabled,"Start must be disabled on launch");
        Check(studio.Get<TextBlock>("DirectoryText").Text=="", "Default output path");
        Capture(studio,"empty");
        studio.Add(new[]{sample,pkg});
        Check(studio.Btn("Start").IsEnabled && items.Children.Count==1,"Duplicate check");
        studio.Add(new[]{invalid});
        Capture(studio,"queue");
        studio.SetDestination(output);
        var task=studio.Execute();
        Check(!studio.Btn("Start").IsEnabled && !studio.Btn("Change").IsEnabled,"Job lock");
        Capture(studio,"busy",630,510);
        CheckToolbars(studio);
        await task;
        Console.WriteLine(studio.Get<TextBlock>("Error").Text);
        Console.WriteLine(studio.Get<TextBlock>("Summary").Text);
        Capture(studio,"retry-compact",630,510,120);
        CheckToolbars(studio);
        Capture(studio,"mixed");
        Check(studio.Get<TextBlock>("StartText").Text=="重试失败项","One success and one failure expected");
        Check(Directory.GetFileSystemEntries(output).Length==1,"Clean up staging");
        File.Copy(pkg,invalid,true);
        studio.Get<CheckBox>("Repair").IsChecked=false;
        await studio.Execute();
        Check(studio.Get<TextBlock>("StartText").Text=="打开结果","Retry");
        Check(Directory.GetFileSystemEntries(output).Length==2,"Only retry failed tasks");
        studio.Btn("Clear").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Check(items.Children.Count==0 && !studio.Btn("Start").IsEnabled,"Clear");
        studio.Get<CheckBox>("Repair").IsChecked=true;
        studio.Add(new[]{pkg,Path.Combine(args[0],"source")});
        studio.SetDestination(output);
        await studio.Execute();
        Console.WriteLine(studio.Get<TextBlock>("Summary").Text);
        Capture(studio,"completed");
        Check(studio.Get<TextBlock>("StartText").Text=="打开结果","Both fixtures");
        Check(studio.Btn("Browse").Visibility==Visibility.Visible, "Browse output");
        Check(Directory.GetFileSystemEntries(output).Length==4,"Never overwrite previous conversions");
        studio.Add(new[]{pkg,invalid,Path.Combine(args[0],"source")});
        Capture(studio,"scroll");
    }

    [STAThread]
    static int Main(string[] args) {
        var app=new Application();
        SynchronizationContext.SetSynchronizationContext(new DispatcherSynchronizationContext());
        var frame=new DispatcherFrame();
        int result=0;
        Dispatcher.CurrentDispatcher.BeginInvoke(new Action(async ()=>{
            try { await Run(args); }
            catch(Exception ex) { Console.Error.WriteLine(ex); result=1; }
            finally { frame.Continue=false; }
        }));
        Dispatcher.PushFrame(frame);
        app.Shutdown();
        return result;
    }
}
