using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Shell;
using Microsoft.Win32;

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]
[assembly: AssemblyTitle("RFPKG · 壁纸工程重建")]
[assembly: AssemblyProduct("RFPKG")]
[assembly: AssemblyCompany("Hope麻匪")]
[assembly: AssemblyDescription("Wallpaper Engine 场景工程重建、木偶动画还原与贴图修复")]
[assembly: AssemblyVersion("1.1.0.0")]

[DataContract]
class Meta {
    [DataMember(Name="title")] public string Title { get; set; }
}

public partial class Studio {
    public readonly FrameworkElement UI;
    public readonly Window Host;
    readonly List<Job> jobs = new List<Job>();
    string destination, customDestination;
    bool busy, stopping;
    static readonly string home = Path.GetDirectoryName(typeof(Studio).Assembly.Location);

    public T Get<T>(string id) where T : FrameworkElement { return (T)UI.FindName(id); }
    public Button Btn(string id) { return Get<Button>(id); }
    public static Brush ColorOf(string color) {
        var b = (SolidColorBrush)new BrushConverter().ConvertFromString(color);
        b.Freeze();
        return b;
    }
    public static void Visible(UIElement element, bool show) {
        element.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
    }

    public Studio() {
        UI = Engine.View("Main.xaml");
        Get<Border>("Logo").Child = Engine.View("Logo.xaml");
        Get<Border>("PuppetRig").Child = Engine.View("PuppetRig.xaml");
        Get<TextBlock>("VersionLabel").Text="v"+ProjectLinks.Current;
        Host = new Window {
            Content=UI, Width=800, Height=540, MinWidth=630, MinHeight=510,
            WindowStyle=WindowStyle.None, ResizeMode=ResizeMode.CanResize,
            Background=ColorOf("#10151F"), WindowStartupLocation=WindowStartupLocation.CenterScreen
        };
        using(var icon=Engine.Resource("studio.ico")) {
            Host.Icon = BitmapFrame.Create(icon, BitmapCreateOptions.None, BitmapCacheOption.OnLoad);
        }
        WindowChrome.SetWindowChrome(Host, new WindowChrome {
            CaptionHeight=0, GlassFrameThickness=new Thickness(0), CornerRadius=new CornerRadius(0),
            ResizeBorderThickness=new Thickness(5), UseAeroCaptionButtons=false
        });
        // At compact widths leave the log action's icon, tooltip and accessible name intact.
        Get<Border>("ActionBar").SizeChanged += (s,e) =>
            Visible(Get<TextBlock>("ClearLabel"), e.NewSize.Width >= 700);
        UI.PreviewMouseDown += ReleaseButtonFocus;
        Get<Grid>("Bar").MouseLeftButtonDown += (s,e) => {
            if (e.ClickCount == 2) Host.WindowState = Host.WindowState==WindowState.Maximized ? WindowState.Normal : WindowState.Maximized;
            else if(e.LeftButton==MouseButtonState.Pressed) Host.DragMove();
        };
        Btn("CloseBtn").Click += (s,e) => Host.Close();
        Btn("MinBtn").Click += (s,e) => Host.WindowState=WindowState.Minimized;
        SetupLinks();
        SetupLanguage();
        Host.Loaded+=(s,e)=>Btn(jobs.Count==0?"PickBtn":"Start").Focus();
        Host.Closing += (s,e) => {
            if (busy) {
                e.Cancel = true;
                if(MessageBox.Show(Host,L("处理完当前文件后退出？剩余任务将取消。","Exit after the current file? Remaining jobs will be canceled."),L("正在解包","Extracting"),
                                   MessageBoxButton.YesNo, MessageBoxImage.Question)==MessageBoxResult.Yes) {
                    stopping=true;
                    AnswerLayers(false,false);
                    if(!busy) Host.Dispatcher.BeginInvoke(new Action(Host.Close));
                    else Refresh();
                }
            }
        };
        var guide=Get<ToggleButton>("GuideToggle");
        guide.Checked+=(s,e)=>ShowGuide(true);
        guide.Unchecked+=(s,e)=>ShowGuide(false);
        Btn("CloseGuide").Click+=(s,e)=>{ guide.IsChecked=false; guide.Focus(); };
        var layers=Get<ToggleButton>("RecoverLayers");
        layers.Checked+=(s,e)=>{
            // A confirmation can set the switch without opening the prompt a second time.
            if(LayerPromptOpen) return;
            layers.IsChecked=false;
            ShowLayerPrompt();
        };
        Btn("RecoverOnce").Click+=(s,e)=>AnswerLayers(true);
        Btn("SkipLayers").Click+=(s,e)=>AnswerLayers(false);
        Host.PreviewKeyDown += (s,e) => {
            if(LayerPromptOpen) {
                if(e.Key==Key.Escape) { AnswerLayers(false,false); e.Handled=true; }
                return;
            }
            if(PanelOpen) {
                if(e.Key==Key.Escape) { BackOrClose(); e.Handled=true; }
                return;
            }
            if(e.Key==Key.Escape && guide.IsChecked==true) {
                guide.IsChecked=false;
                guide.Focus();
                e.Handled=true;
                return;
            }
            if (busy) return;
            if (e.Key==Key.O && Keyboard.Modifiers == ModifierKeys.Control) { PickFiles(); e.Handled=true; }
            if (e.Key==Key.Escape) Error(null);
        };
        foreach (string id in new[]{"PickBtn","MoreFiles"}) Btn(id).Click += (s,e) => PickFiles();
        foreach (string id in new[]{"PickFolder","MoreFolders"}) Btn(id).Click += (s,e) => PickFolder(false);
        Get<Grid>("Empty").MouseLeftButtonUp += (s,e) => PickFiles();
        Btn("Change").Click += (s,e) => PickFolder(true);
        Btn("Auto").Click += (s,e) => SetDestination(null);
        Btn("Browse").Click += (s,e) => Open(destination);
        Btn("ClearLogs").Click += (s,e) => ClearLogs();
        Btn("Clear").Click += (s,e) => {
            jobs.Clear(); Get<StackPanel>("Items").Children.Clear(); SetDestination(null);
        };
        Btn("Start").Click += async (s,e) => await Execute();
        UI.PreviewDragOver += (s,e) => {
            bool ok=!busy && !PanelOpen && !LayerPromptOpen && e.Data.GetDataPresent(DataFormats.FileDrop);
            e.Effects = ok ? DragDropEffects.Copy : DragDropEffects.None;
            Visible(Get<Border>("DropHighlight"),ok); e.Handled=true;
        };
        UI.PreviewDragLeave += (s,e) => Visible(Get<Border>("DropHighlight"),false);
        UI.PreviewDrop += (s,e) => {
            Visible(Get<Border>("DropHighlight"),false);
            if (!busy && !PanelOpen && !LayerPromptOpen && e.Data.GetDataPresent(DataFormats.FileDrop))
                Add((string[])e.Data.GetData(DataFormats.FileDrop));
            e.Handled=true;
        };
        Refresh();
    }

    void ReleaseButtonFocus(object sender, MouseButtonEventArgs e) {
        if(e.ChangedButton!=MouseButton.Left || !(FocusManager.GetFocusedElement(Host) is ButtonBase)) return;
        // Template children (including icons) belong to their interactive parent.
        for(var hit=e.OriginalSource as DependencyObject; hit is Visual; hit=VisualTreeHelper.GetParent(hit))
            if(hit is ButtonBase || hit is TextBoxBase || hit is ScrollBar || hit is Thumb) return;

        var surface=Get<Grid>(LayerPromptOpen?"LayerPrompt":PanelOpen?"Overlay":"Workspace");
        FocusManager.SetFocusedElement(Host,surface);
    }

    void ShowGuide(bool show) {
        Visible(Get<Border>("GuidePage"),show);
        Visible(Get<Grid>("DropArea"),!show);
        Visible(Get<Grid>("SaveArea"),!show);
        if(show) Get<ScrollViewer>("GuideScroll").ScrollToTop();
    }

    void Error(string message) {
        var error = Get<TextBlock>("Error");
        error.Text=message; error.ToolTip=message;
        Visible(error,!String.IsNullOrEmpty(message));
    }

    void PickFiles() {
        var picker = new OpenFileDialog { Title=L("选择壁纸文件","Select wallpaper files"), Filter=L("壁纸包 (*.pkg)|*.pkg","Wallpaper packages (*.pkg)|*.pkg"),
                                         Multiselect=true, CheckFileExists=true };
        if(picker.ShowDialog(Host)==true) Add(picker.FileNames);
    }

    void PickFolder(bool save) {
        try {
            var selected = FolderPicker.Choose(Host, save?L("选择保存位置","Choose output folder"):L("选择包含 PKG 的文件夹","Choose a folder containing PKG files"),save?destination:null);
            if(String.IsNullOrEmpty(selected)) return;
            if(save) SetDestination(selected);
            else Add(new[]{selected});
        } catch(Exception ex) { Error(ex.Message); }
    }

    string LocalPath(string input) {
        string path=Path.GetFullPath(input);
        if(path.StartsWith(@"\\",StringComparison.Ordinal) ||
           new DriveInfo(Path.GetPathRoot(path)).DriveType==DriveType.Network)
            throw new IOException(L("仅支持本地文件和保存位置，请先复制到本机。","Only local files and folders are supported."));
        return path;
    }

    public void SetDestination(string path) {
        if(busy) return;
        customDestination = String.IsNullOrEmpty(path) ? null : LocalPath(path);
        Error(null); Refresh();
    }

    string AutomaticDestination(int pending) {
        if(pending>1) return home;
        if(pending==1) return Path.GetDirectoryName(jobs.First(j=>!j.Done).Input);
        return jobs.Count==0 ? null : Path.GetDirectoryName(jobs.Last().Result);
    }

    public void Add(IEnumerable<string> inputs) {
        if(busy) return;
        Error(null);
        Get<ToggleButton>("GuideToggle").IsChecked=false;
        int duplicates=0, ignored=0;
        foreach(var input in inputs) {
            try {
                string path=LocalPath(input);
                string[] files;
                if(Directory.Exists(path)) {
                    files = Directory.GetFiles(path,"*.pkg");
                    if(files.Length==0) files=Directory.GetDirectories(path)
                        .Where(dir=>(File.GetAttributes(dir) & FileAttributes.ReparsePoint)==0)
                        .SelectMany(dir=>Directory.GetFiles(dir,"*.pkg")).ToArray();
                } else files = new[]{path};
                if(files.Length==0) ignored++;
                foreach(var file in files) {
                    if(!File.Exists(file)||!Path.GetExtension(file).Equals(".pkg",StringComparison.OrdinalIgnoreCase)) { ignored++; continue; }
                    if(jobs.Any(j=>j.Input.Equals(file,StringComparison.OrdinalIgnoreCase) && !j.Done)) { duplicates++; continue; }
                    var job = new Job(this,file);
                    jobs.Add(job);
                    Get<StackPanel>("Items").Children.Add(job.Row);
                }
            } catch(Exception ex) { Error(ex.Message); }
        }
        if(ignored>0) Error(jobs.Count==0 ? L("没有找到 PKG 文件，请选择 .pkg 文件或包含它的文件夹。","No PKG files found. Choose a package or a folder containing one.") :
                                           L("已跳过 "+ignored+" 项，未找到 PKG 文件。","No packages found in "+ignored+" items."));
        else if(duplicates>0) Error(L("已跳过队列中重复的文件。","Duplicate files skipped."));
        Refresh();
        Get<ScrollViewer>("Scroller").ScrollToEnd();
    }

    public void Remove(Job job) {
        if(busy || !jobs.Remove(job)) return;
        Get<StackPanel>("Items").Children.Remove(job.Row);
        if(jobs.Count==0 || (!job.Done && jobs.All(j=>j.Done))) customDestination=null;
        Error(null); Refresh();
    }

    public virtual void Open(string dir) {
        try {
            if(!Directory.Exists(dir)) throw new DirectoryNotFoundException(L("找不到结果目录，文件可能已移动。","Output folder not found. It may have been moved."));
            Process.Start(new ProcessStartInfo { FileName=dir, UseShellExecute=true, Verb="open" });
        } catch(Exception ex) { Error(ex.Message); }
    }

    public void OpenLog(string file) {
        try {
            if(!File.Exists(file)) throw new FileNotFoundException(L("日志文件已被移动或删除。","The log file has been moved or deleted."));
            Process.Start(Path.Combine(Environment.SystemDirectory,"notepad.exe"),"\""+file+"\"");
        } catch(Exception ex) { Error(ex.Message); }
    }

    protected virtual bool LogDialog(string message, bool confirm) {
        return MessageBox.Show(Host,message,L("清空 Debug 日志","Clear debug logs"),
            confirm ? MessageBoxButton.YesNo : MessageBoxButton.OK,
            confirm ? MessageBoxImage.Warning : MessageBoxImage.Information,
            confirm ? MessageBoxResult.No : MessageBoxResult.OK)==MessageBoxResult.Yes;
    }

    void ClearLogs() {
        if(busy) return;
        try {
            int skipped;
            var files=ConversionLog.FindLogs(home,out skipped);
            if(files.Count>0 && !LogDialog(L("确定永久删除 "+files.Count+" 份 Debug 日志？","Permanently delete "+files.Count+" debug logs?")+"\n\n"+
                Path.Combine(home,"logs")+"\n\n"+L("原始 PKG、解包结果和任务列表都会保留。","Original packages, results and queued jobs will be kept."),true)) return;
            int removed=ConversionLog.DeleteLogs(files);
            skipped+=files.Count-removed;
            foreach(var job in jobs) job.HideMissingLog();
            string result=files.Count==0 && skipped==0 ? L("没有可清理的 Debug 日志。","No debug logs to clear.") : L("已清理 "+removed+" 份 Debug 日志。","Logs deleted: "+removed+".");
            if(skipped>0) result+="\n"+L("另有 "+skipped+" 份文件被占用、已变更或无法访问，已跳过。","Skipped locked, changed or inaccessible files: "+skipped+".");
            LogDialog(result,false);
        } catch(Exception ex) { Error(L("清理 Debug 日志失败，","Could not clear logs. ")+TranslateDetails(ex.Message)); }
    }

    void Refresh() {
        int count=jobs.Count;
        int done=jobs.Count(j=>j.Done), failed=jobs.Count(j=>j.Failed);
        int warnings=jobs.Count(j=>j.Warning);
        int sources=jobs.Count(j=>j.HasSourceInfo);
        Visible(Get<Grid>("Empty"),count==0); Visible(Get<Grid>("Queue"),count>0);
        foreach(var key in new[]{"Clear","MoreFiles","MoreFolders","Repair","RecoverLayers","Change","Auto","DebugLog","ClearLogs"})
            Get<FrameworkElement>(key).IsEnabled=!busy;
        foreach(var job in jobs) job.RemoveBtn.IsEnabled=!busy;
        Btn("Start").IsEnabled=!busy && count>0;
        Get<TextBlock>("Count").Text=L("解包任务  ·  ","Queue  ·  ")+count;
        Get<TextBlock>("StartText").Text = busy?L("正在处理","Working"):done==count && count>0?L("打开结果","Results"):failed>0 && failed+done==count?L("重试失败项","Retry failed"):L("开始解包","Extract");
        var path=Get<TextBlock>("DirectoryText");
        // Keep the entire batch in its initial folder as the pending count decreases.
        if(!busy) destination=customDestination ?? AutomaticDestination(count-done);
        path.Text=destination ?? ""; path.ToolTip=destination;
        Visible(Btn("Auto"),customDestination!=null);
        Visible(Btn("Browse"),Directory.Exists(destination));
        Visible(Get<TextBlock>("PathHint"),String.IsNullOrEmpty(destination));
        string summary;
        if(busy) {
            int current=Math.Min(count,done+failed+1);
            summary=stopping?L("正在完成当前任务","Finishing current job"):
                L("正在处理第 "+current+" 个文件","Processing file "+current);
        } else if(done+failed==0) summary=L("可继续拖入文件或文件夹","Drop more files or folders to add them");
        else {
            summary=L("已完成 "+done+" 个",done+" done");
            if(warnings>0) summary+=L("，"+warnings+" 个有解包警告",", "+warnings+" with warnings");
            if(sources>0) summary+=L("，"+sources+" 个有属性说明",", "+sources+" with notes");
            if(failed>0) summary+=L("，失败 "+failed+" 个",", "+failed+" failed");
            if(count>done+failed) summary+=L("，等待 "+(count-done-failed)+" 个",", "+(count-done-failed)+" queued");
        }
        Get<TextBlock>("Summary").Text=summary;
        Get<TextBlock>("Ratio").Text=busy? (done+failed)+" / "+count:"";
    }

    TaskCompletionSource<bool> layerAnswer;
    bool? batchLayers, batchRig;
    bool askingRig;
    bool LayerPromptOpen { get { return Get<Grid>("LayerPrompt").Visibility==Visibility.Visible; } }

    Task<bool> AskLayers(Job job, bool more, bool rig) {
        if(stopping) return Task.FromResult(false);
        var choice=rig ? batchRig : batchLayers;
        if(choice.HasValue) return Task.FromResult(choice.Value);
        var answer=new TaskCompletionSource<bool>();
        layerAnswer=answer;
        askingRig=rig;
        ShowLayerPrompt(job,more,rig);
        return answer.Task;
    }

    void ShowLayerPrompt(Job job=null, bool more=false, bool rig=false) {
        bool manual=job==null;
        var label=Get<TextBlock>("LayerProject");
        label.Text=manual ? "" : job.SourceTitle;
        label.ToolTip=manual ? null : job.Input;
        Visible(label,!manual);
        Get<TextBlock>("LayerHeading").SetResourceReference(TextBlock.TextProperty,
            manual || rig ? "Text.LayerQuestion" : "Text.RestoreQuestion");
        Get<TextBlock>("LayerReason").SetResourceReference(TextBlock.TextProperty,
            manual?"Text.LayerOverview":rig?"Text.RigReason":"Text.LayerReason");
        Get<TextBlock>("LayerAction").SetResourceReference(TextBlock.TextProperty,
            manual?"Text.LayerManualAction":rig?"Text.RigAction":"Text.LayerAction");
        Visible(Get<TextBlock>("LayerAdvice"),rig);
        Visible(Get<TextBlock>("ManualAdvice"),manual);
        Visible(Get<TextBlock>("LayerAssets"),!manual && !rig);
        Get<TextBlock>("SkipLabel").SetResourceReference(TextBlock.TextProperty,
            manual?"Text.RestoreLabel":"Text.LayerSkip");
        Get<TextBlock>("EnableLabel").SetResourceReference(TextBlock.TextProperty,
            manual?"Text.RigLabel":"Text.LayerEnable");
        Get<TextBlock>("SkipBody").SetResourceReference(TextBlock.TextProperty,
            manual?"Text.RestoreBody":"Text.LayerSkipBody");
        Get<TextBlock>("EnableBody").SetResourceReference(TextBlock.TextProperty,
            manual?"Text.RigBody":rig?"Text.LayerEnableBody":"Text.RestoreEnableBody");
        Btn("SkipLayers").SetResourceReference(ContentControl.ContentProperty,
            manual?"Text.LayerOff":"Text.LayerSkip");
        Btn("RecoverOnce").SetResourceReference(ContentControl.ContentProperty,
            manual?"Text.LayerOn":"Text.LayerEnable");
        var remember=Get<CheckBox>("RememberLayers");
        remember.IsChecked=false;
        Visible(remember,more);
        Get<Grid>("Workspace").IsEnabled=false;
        Get<Grid>("Overlay").IsEnabled=false;
        Visible(Get<Grid>("LayerPrompt"),true);
        Get<ScrollViewer>("LayerScroll").ScrollToTop();
        Btn("SkipLayers").Focus();
    }

    void AnswerLayers(bool enable, bool confirmed=true) {
        if(!LayerPromptOpen) return;
        var answer=layerAnswer;
        if(confirmed) {
            if(answer==null) Get<ToggleButton>("RecoverLayers").IsChecked=enable;
            else if(Get<CheckBox>("RememberLayers").IsChecked==true) {
                if(askingRig) batchRig=enable;
                else batchLayers=enable;
            }
        }
        layerAnswer=null;
        Visible(Get<Grid>("LayerPrompt"),false);
        Get<Grid>("Overlay").IsEnabled=true;
        Get<Grid>("Workspace").IsEnabled=!PanelOpen;
        if(answer==null) Get<ToggleButton>("RecoverLayers").Focus();
        else {
            if(PanelOpen) Btn("Dismiss").Focus();
            else Get<Grid>("Workspace").Focus();
            answer.SetResult(enable);
        }
    }

    public async Task Execute() {
        if(busy || LayerPromptOpen || jobs.Count==0) return;
        Get<ToggleButton>("GuideToggle").IsChecked=false;
        var pending=jobs.Where(j=>!j.Done).ToList();
        if(pending.Count==0) { Open(ResultFolder(jobs)); return; }
        string outputDirectory=destination;
        busy=true; Error(null);
        foreach(var job in pending) job.Reset();
        Refresh();
        // A manual opt-in authorizes matching projects. Otherwise ask on detection.
        batchLayers=batchRig=null;
        bool? layers=Get<ToggleButton>("RecoverLayers").IsChecked==true
            ? (bool?)true : null;
        bool fix=Get<CheckBox>("Repair").IsChecked==true;
        bool debug=Get<CheckBox>("DebugLog").IsChecked==true;
        Engine engine=null;
        try {
            pending[0].Status("正在准备解包工具", 0);
            foreach(var job in pending) {
                if(stopping) break;
                Refresh();
                job.Row.BringIntoView();
                var log=debug ? new ConversionLog(home,job.Input,outputDirectory,fix,layers) : null;
                try {
                    if(log!=null) job.ShowLog(log.FilePath);
                    if(engine==null) engine=await Task.Run(()=>new Engine());
                    job.Status("正在读取文件",0);
                    var progress=new Progress<Report>(r=>{ if(!job.Done && !job.Failed) job.Status(r.message,r.stage); });
                    var result=await Task.Run(()=>engine.Run(job.Input,outputDirectory,fix,layers,
                                       rig=>Host.Dispatcher.Invoke(()=>AskLayers(job,job!=pending.Last(),rig)).GetAwaiter().GetResult(),
                                       r=>((IProgress<Report>)progress).Report(r),
                                       log==null?null:new Action<string>(log.Write)));
                    job.Finish(result);
                } catch(Exception ex) {
                    if(log!=null) log.Write("异常  "+ex);
                    job.Fail(ex.Message);
                } finally {
                    if(log!=null) {
                        log.Dispose();
                        if(log.Error!=null) Error(L("Debug 日志写入失败，","Could not save log. ")+log.Error);
                    }
                }
            }
        } catch(Exception ex) {
            foreach(var job in pending.Where(j=>!j.Done && !j.Failed)) job.Fail(L("解包工具启动失败，","Engine failed to start. ")+ex.Message);
        }
        if(engine!=null) await Task.Run(()=>engine.Dispose());
        if(pending.All(j=>j.Done)) customDestination=null;
        busy=false; Refresh();
        if(stopping) Host.Close();
    }

    string ResultFolder(List<Job> list) {
        return list.Count==1 ? list[0].Result : Path.GetDirectoryName(list[list.Count-1].Result);
    }

    [STAThread]
    public static void Main(string[] args) {
        try {
            var application=new Application();
            var studio=new Studio();
            if(args.Length>0) studio.Add(args);
            application.Run(studio.Host);
        } catch(Exception error) { MessageBox.Show(error.GetBaseException().Message,"RFPKG",MessageBoxButton.OK,MessageBoxImage.Error); }
    }
}


public class Job {
    public readonly string Input;
    public string Result;
    public bool Done, Warning, Failed, HasSourceInfo;
    public readonly Border Row;
    public readonly Button RemoveBtn;
    readonly Button open, notice, logButton;
    readonly TextBlock title, path, status;
    readonly Border progress;
    readonly ColumnDefinition filled, remaining;
    readonly string sourceTitle, sourceInfo;
    public string SourceTitle { get { return sourceTitle; } }
    readonly Studio studio;
    string details, rawStatus;
    bool hasLayerInfo;

    static string Title(string file) {
        string stem=Path.GetFileNameWithoutExtension(file);
        if(!String.Equals(stem,"scene",StringComparison.OrdinalIgnoreCase) &&
           !String.Equals(stem,"gifscene",StringComparison.OrdinalIgnoreCase)) return stem;
        string dir=Path.GetDirectoryName(file);
        try {
            var info=new FileInfo(Path.Combine(dir,"project.json"));
            if(info.Exists && info.Length <= 4194304) {
                using(var stream=info.OpenRead()) {
                    var item=(Meta)new DataContractJsonSerializer(typeof(Meta)).ReadObject(stream);
                    if(!String.IsNullOrWhiteSpace(item.Title)) return item.Title.Trim().Replace('\n',' ').Replace('\r',' ');
                }
            }
        } catch(Exception) { /* Metadata and cover images are optional. */ }
        return new DirectoryInfo(dir).Name;
    }

    static Border Preview(string file) {
        var cover = new Border { Width=68, Height=68, CornerRadius=new CornerRadius(8), Background=Studio.ColorOf("#203548") };
        foreach(var ext in new[]{".gif",".jpg",".png",".jpeg",".webp"}) {
            try {
                var info=new FileInfo(Path.Combine(Path.GetDirectoryName(file),"preview"+ext));
                if(!info.Exists || info.Length>16777216) continue;
                var image=new BitmapImage();
                using(var stream=info.OpenRead()) {
                    image.BeginInit();
                    image.CacheOption=BitmapCacheOption.OnLoad;
                    image.StreamSource=stream;
                    image.DecodePixelWidth=144;
                    image.EndInit();
                }
                image.Freeze();
                cover.Background=new ImageBrush(image){ Stretch=Stretch.UniformToFill };
                return cover;
            } catch(Exception) {}
        }
        cover.Padding=new Thickness(16);
        cover.Child=Engine.View("Logo.xaml");
        return cover;
    }

    static TextBlock Line(double size, string color) {
        return new TextBlock { FontSize=size, Foreground=Studio.ColorOf(color),
            TextTrimming=TextTrimming.CharacterEllipsis, TextWrapping=TextWrapping.NoWrap };
    }

    public Job(Studio studio, string file) {
        this.studio=studio;
        Input=file;
        sourceTitle=Title(file);
        var parent=new DirectoryInfo(Path.GetDirectoryName(file)).Name;
        if(parent.Length>0 && parent.All(Char.IsDigit) && sourceTitle!=parent)
            sourceTitle=parent+" - "+sourceTitle;
        long bytes=new FileInfo(file).Length;
        sourceInfo=(bytes>=1048576 ? (bytes/1048576.0).ToString("0.#")+" MB" : Math.Ceiling(bytes/1024.0)+" KB")+"   ·   "+file;

        var layout=new Grid();
        layout.ColumnDefinitions.Add(new ColumnDefinition { Width=GridLength.Auto });
        layout.ColumnDefinitions.Add(new ColumnDefinition());
        layout.ColumnDefinitions.Add(new ColumnDefinition { Width=GridLength.Auto });
        layout.Children.Add(Preview(file));
        var info=new StackPanel { VerticalAlignment=VerticalAlignment.Center, Margin=new Thickness(15,0,10,0) };
        Grid.SetColumn(info,1);
        layout.Children.Add(info);
        title=Line(15,"#F2F6FC"); title.FontWeight=FontWeights.DemiBold;
        path=Line(12,"#A6B4C9"); path.Margin=new Thickness(0,3,0,6);
        status=Line(13,"#ACB8CB");
        status.TextWrapping=TextWrapping.Wrap;
        info.Children.Add(title); info.Children.Add(path); info.Children.Add(status);
        var track=new Grid();
        filled=new ColumnDefinition(); remaining=new ColumnDefinition();
        track.ColumnDefinitions.Add(filled); track.ColumnDefinitions.Add(remaining);
        track.Children.Add(new Border { Background=Studio.ColorOf("#5DE3C4"), CornerRadius=new CornerRadius(2) });
        progress=new Border { Background=Studio.ColorOf("#344455"), CornerRadius=new CornerRadius(2),
            Height=3, Margin=new Thickness(0,5,0,0), Child=track };
        info.Children.Add(progress);
        var actions=new StackPanel { Orientation=Orientation.Horizontal, VerticalAlignment=VerticalAlignment.Center };
        Grid.SetColumn(actions,2);
        layout.Children.Add(actions);
        var style=(Style)studio.UI.FindResource("Flat");
        logButton=new Button { Style=style, Padding=new Thickness(6,0,6,0) };
        logButton.Click+=(s,e)=>studio.OpenLog((string)logButton.Tag);
        notice=new Button { Style=style };
        notice.Click+=(s,e)=>MessageBox.Show(studio.Host,studio.TranslateDetails(details),
            Failed?studio.L("解包失败","Extraction failed"):Warning?studio.L("解包警告","Warnings"):
            hasLayerInfo?studio.L("转换详情","Conversion details"):studio.L("源工程属性","Source properties"),
            MessageBoxButton.OK,Failed?MessageBoxImage.Error:Warning?MessageBoxImage.Warning:MessageBoxImage.Information);
        open=new Button { Style=style, Foreground=Studio.ColorOf("#66E8C9"), FontWeight=FontWeights.DemiBold };
        open.Click+=(s,e)=>studio.Open(Result);
        RemoveBtn=new Button { Style=style, Width=34, Content=new System.Windows.Shapes.Path {
            Data=Geometry.Parse("M0,0 L10,10 M10,0 L0,10"), Stroke=Studio.ColorOf("#A6B4C9"), StrokeThickness=1.5 } };
        RemoveBtn.Click+=(s,e)=>studio.Remove(this);
        actions.Children.Add(logButton); actions.Children.Add(notice); actions.Children.Add(open); actions.Children.Add(RemoveBtn);
        Row=new Border { CornerRadius=new CornerRadius(12), Padding=new Thickness(12,11,9,11),
            Margin=new Thickness(0,0,0,9), Background=Studio.ColorOf("#1B2331"), Child=layout };
        Reset();
    }

    public void Translate() {
        open.Content=studio.L("打开","Open");
        logButton.Content=studio.L("日志","Log");
        RemoveBtn.ToolTip=studio.L("从列表移除","Remove from queue");
        AutomationProperties.SetName(RemoveBtn,studio.L("移除 ","Remove ")+sourceTitle);
        bool notes=HasSourceInfo && !Warning && !hasLayerInfo;
        notice.Content=notes?studio.L("属性说明","Notes"):studio.L("详情","Details");
        notice.ToolTip=notes?studio.L("查看源文件中的属性引用，导出的属性表与原表一致","Source references. Exported properties match the original."):null;
        if(Done) path.Text=studio.L("来源   ","Source   ")+Input;
        status.Text=studio.TranslateStatus(rawStatus);
        status.ToolTip=status.Text;
    }

    public void HideMissingLog() {
        if(!File.Exists(logButton.Tag as string)) ShowLog(null);
    }

    public void ShowLog(string file) {
        logButton.ToolTip=logButton.Tag=file;
        Studio.Visible(logButton,!String.IsNullOrEmpty(file));
    }

    public void Reset() {
        ShowLog(null);
        Done=Failed=Warning=HasSourceInfo=hasLayerInfo=false;
        Result=details=null;
        notice.Foreground=Studio.ColorOf("#F5C884");
        title.Text=sourceTitle; title.ToolTip=sourceTitle;
        path.Text=sourceInfo; path.ToolTip=Input;
        Studio.Visible(open,false); Studio.Visible(notice,false);
        Status("等待解包",-1);
    }

    public void Status(string message, int stage) {
        rawStatus=message;
        Translate();
        status.Foreground=Studio.ColorOf(Failed?"#FFAB9A":Warning?"#F5C884":stage<0?"#ACB8CB":"#66E8C9");
        Studio.Visible(progress,stage>=0 && stage<5);
        if(stage>=0 && stage<5) {
            filled.Width=new GridLength(stage+0.4,GridUnitType.Star);
            remaining.Width=new GridLength(4.6-stage,GridUnitType.Star);
        }
    }

    public void Finish(Report report) {
        if(report.stage!=5) {
            Fail(report.message);
            if(!String.IsNullOrWhiteSpace(report.details)) details=report.details;
            return;
        }
        Done=true; Result=report.result; details=report.details;
        Warning=!String.IsNullOrWhiteSpace(details);
        hasLayerInfo=!String.IsNullOrWhiteSpace(report.layerInfo);
        if(hasLayerInfo) {
            details=(Warning?details+"\n\n":"")+report.layerInfo;
            if(!Warning) notice.Foreground=Studio.ColorOf("#93C9FF");
        }
        HasSourceInfo=!String.IsNullOrWhiteSpace(report.sourceInfo);
        if(HasSourceInfo) {
            if(Warning || hasLayerInfo) details+="\n\n源工程属性\n"+report.sourceInfo;
            else {
                details=report.sourceInfo;
                notice.Foreground=Studio.ColorOf("#93C9FF");
            }
        }
        title.Text=Path.GetFileName(Result); title.ToolTip=Result;
        path.ToolTip=Input;
        open.ToolTip=Result;
        Studio.Visible(open,true); Studio.Visible(notice,Warning || HasSourceInfo || hasLayerInfo);
        Status((Warning?"有警告   ·   ":"已完成   ·   ")+report.message,5);
    }

    public void Fail(string message) {
        Failed=true; details=message;
        notice.Foreground=Studio.ColorOf("#FFAB9A");
        Studio.Visible(notice,true);
        Status("失败   ·   "+message.Split('\n')[0],-1);
    }
}
