using System;
using System.IO;
using System.Windows.Controls;
using System.Windows.Automation;
using System.Text.RegularExpressions;

public partial class Studio {
    const string WallpaperEngineVersion = "2.9.74";
    bool english;
    readonly string languagePath = Path.Combine(home, "RFPKG.language");
    public string L(string zh, string en) { return english ? en : zh; }

    void SetupLanguage() {
        try { english = File.Exists(languagePath) && File.ReadAllText(languagePath).Trim()=="en"; }
        catch(IOException) {} catch(UnauthorizedAccessException) {}
        Btn("Language").Click+=(s,e)=>SwitchLanguage();
        Btn("PanelLanguage").Click+=(s,e)=>SwitchLanguage();
        SetLabels();
    }

    void SwitchLanguage() {
        english=!english;
        SetLabels();
        Error(null);
        foreach(var job in jobs) job.Translate();
        Refresh();
        if(PanelOpen) {
            ++panelId;
            UpdatePanel();
        }
        try { File.WriteAllText(languagePath,english?"en":"zh-CN"); }
        catch(Exception ex) {
            string message=L("语言已切换，无法保存偏好。","Language changed for this session only.");
            if(PanelOpen) Get<TextBlock>("PanelInfo").Text=message;
            else Error(message+" "+ex.Message);
        }
    }

    void SetLabels() {
        UI.Resources["Text.SettingsTip"]=L("版本更新、项目链接与开源许可","Updates, project links and licenses");
        UI.Resources["Text.SettingsTitle"]=L("设置","Settings");
        UI.Resources["Text.ClearLogsTip"]=L("清空 Debug 日志","Clear debug logs");
        UI.Resources["Text.ClearLogsLabel"]=L("清空日志","Clear logs");
        UI.Resources["Text.Minimize"]=L("最小化","Minimize");
        UI.Resources["Text.Close"]=L("关闭","Close");
        UI.Resources["Text.Eyebrow"]=L("壁纸工程重建","WALLPAPER RECONSTRUCTION");
        UI.Resources["Text.Headline"]=L("拖入 PKG 文件或文件夹","Drop PKGs or folders");
        UI.Resources["Text.Subheading"]=L("支持批量解包，源文件保持不变","Batch extraction keeps your originals intact.");
        UI.Resources["Text.PickFilesTip"]=L("选择 PKG 文件 (Ctrl+O)","Choose PKG files (Ctrl+O)");
        UI.Resources["Text.PickFilesLabel"]=L("选择 PKG 文件","Choose PKG files");
        UI.Resources["Text.PickFiles"]=L("选择文件","Add files");
        UI.Resources["Text.PickFolderLabel"]=L("选择壁纸文件夹","Choose a wallpaper folder");
        UI.Resources["Text.PickFolderText"]=L("选择文件夹","Add folder");
        UI.Resources["Text.MoreFilesText"]=L("添加文件","Add files");
        UI.Resources["Text.MoreFoldersText"]=L("添加文件夹","Add folder");
        UI.Resources["Text.ClearText"]=L("清空","Clear");
        UI.Resources["Text.DropNow"]=L("松开鼠标添加文件","Drop to add files");
        UI.Resources["Text.Destination"]=L("保存位置","Save to");
        UI.Resources["Text.PathHintText"]=L("添加文件后自动选择保存位置","Set automatically when you add files");
        UI.Resources["Text.BrowseText"]=L("查看目录","Browse");
        UI.Resources["Text.BrowseTip"]=L("打开保存位置","Open output folder");
        UI.Resources["Text.ResetText"]=L("恢复自动","Auto");
        UI.Resources["Text.ResetTip"]=L("单个文件保存到原目录，多个文件保存到软件所在目录","Save one project beside its source, or a batch beside the app");
        UI.Resources["Text.ChangeText"]=L("更改","Change");
        UI.Resources["Text.ChangeTip"]=L("选择本批任务的保存位置","Choose a folder for this batch");
        UI.Resources["Text.Layers"]=L("深度逆向","Deep analysis");
        UI.Resources["Text.LayersTip"]=L("开启前会先确认，关闭后立即生效。","Confirm before enabling. Turning off takes effect immediately.");
        UI.Resources["Text.LayerQuestion"]=L("是否开启深度逆向？","Enable deep analysis?");
        UI.Resources["Text.RestoreQuestion"]=L("是否开启图层还原？","Recover layers?");
        UI.Resources["Text.LayerOverview"]=L("部分壁纸通过脚本动态创建图层及骨骼动画，正常播放时可以显示，\n但在壁纸编辑器中可能无法直接查看或编辑。",
            "Scripted layers and skeletal animations can appear during playback but may be unavailable to view or edit in Wallpaper Editor.");
        UI.Resources["Text.LayerManualAction"]=L("开启后，软件将根据工程内容自动识别并执行以下操作。",
            "RFPKG will choose the applicable steps for each project.");
        UI.Resources["Text.LayerReason"]=L("检测到该壁纸通过 .registerAsset() 登记资源。\n部分图层在壁纸正常播放时可以显示，但在编辑器中可能无法直接查看。",
            "This wallpaper uses .registerAsset(). Some layers may appear during playback but be missing from the editor.");
        UI.Resources["Text.LayerAction"]=L("开启后，软件将尝试创建对应的独立图层，方便在停止预览后查看和编辑。",
            "RFPKG will try to create separate layers you can inspect and edit after stopping the preview.");
        UI.Resources["Text.LayerAssets"]=L("字体、音效等无法独立显示的资源可在解包详情中查看。",
            "See Details for assets such as fonts and sounds that cannot be displayed as layers.");
        UI.Resources["Text.RigReason"]=L("检测到该壁纸通过脚本动态创建图层及骨骼动画。\n相关内容在壁纸正常播放时可以显示，但在编辑器中可能无法直接查看或编辑。",
            "This wallpaper creates layers and skeletal animations during playback. You may be unable to view or edit them in Wallpaper Editor.");
        UI.Resources["Text.RigAction"]=L("开启后，软件将尝试将这些内容重建为编辑器支持的图层、木偶及动画时间轴。",
            "RFPKG will try to rebuild them as editable layers, puppets and animation timelines.");
        UI.Resources["Text.ManualAdvice"]=L("深度逆向功能仍处于实验阶段，部分工程可能无法完整还原，\n转换效果可能与原工程存在差异。",
            "Deep analysis is experimental. Some projects may be incomplete or look different after recovery.");
        UI.Resources["Text.RigAdvice"]=L("此功能仍处于实验阶段，部分工程可能无法完整还原，\n转换效果可能与原工程存在差异。",
            "This feature is experimental. Some projects may be incomplete or look different after recovery.");
        UI.Resources["Text.LayerTip"]=L("如需在编辑器中学习制作，建议开启。如需使用 AI 分析原始工程及脚本逻辑，建议关闭。",
            "Turn this on to study the project in the editor. Leave it off when using AI to analyze the original project and scripts.");
        UI.Resources["Text.LayerOff"]=L("关闭","Disable");
        UI.Resources["Text.LayerOn"]=L("开启","Enable");
        UI.Resources["Text.RestoreLabel"]=L("图层还原","Layers");
        UI.Resources["Text.RigLabel"]=L("木偶重建","Puppets");
        UI.Resources["Text.RestoreBody"]=L("将脚本调用的图片资源还原为独立图层，方便在编辑器中查看和编辑。",
            "Create editable layers from images used by scripts.");
        UI.Resources["Text.RigBody"]=L("在图层还原的基础上，尝试重建骨骼、网格、顶点权重及动画时间轴。",
            "Also try to rebuild bones, meshes, vertex weights and animation timelines.");
        UI.Resources["Text.LayerSkipBody"]=L("保留原有工程结构及脚本运行方式。","Keep the original scene and scripted playback.");
        UI.Resources["Text.RestoreEnableBody"]=L("创建可还原的图层，正常播放时仍由原脚本控制。",
            "Recover supported layers and keep the original scripts in control during playback.");
        UI.Resources["Text.LayerEnableBody"]=L("尝试重建图层及木偶动画，支持时启用原生木偶播放。",
            "Rebuild layers and puppet animations. Use native playback when supported.");
        UI.Resources["Text.LayerRemember"]=L("本批次后续同类项目沿用此选择","Apply to remaining projects of this type in this batch");
        UI.Resources["Text.LayerSkip"]=L("保持关闭","Keep off");
        UI.Resources["Text.LayerEnable"]=L("开启并继续","Enable and continue");
        UI.Resources["Text.RepairText"]=L("修复木偶和贴图","Repair assets");
        UI.Resources["Text.RepairTip"]=L("重建木偶动画，识别简单两点曲线，复杂动作保留逐帧采样。修复方向贴图与法线贴图。","Rebuild puppets and animations, fit simple curves and repair texture channels.");
        UI.Resources["Text.Guide"]=L("使用教程","User guide");
        UI.Resources["Text.GuideTip"]=L("查看解包后工程文件夹的放置位置","See where to put the extracted project folder");
        UI.Resources["Text.GuideTitle"]=L("使用教程 · 在 Wallpaper Engine 中打开工程","User guide · Open a project in Wallpaper Engine");
        UI.Resources["Text.GuideFirst"]=L("1   解包后，复制整个工程文件夹","1   Copy the entire project folder after extraction");
        UI.Resources["Text.GuideCopy"]=L("将工程文件夹（例如「星空」）粘贴到下面的 myprojects 目录。","Copy the extracted folder (e.g. Starry Sky) and its contents into myprojects.");
        UI.Resources["Text.GuideDrive"]=L("以 D 盘为例，请按实际安装位置调整 Steam 库路径。","Example for drive D. Use your own Steam library path.");
        UI.Resources["Text.GuideSecond"]=L("2   检查文件结构","2   Check the folder structure");
        UI.Resources["Text.GuideExample"]=L(@"myprojects\星空\project.json",@"myprojects\Starry Sky\project.json");
        UI.Resources["Text.DebugText"]=L("Debug 日志","Debug log");
        UI.Resources["Text.DebugTip"]=L("每个任务单独记录到软件旁的「logs」文件夹。日志包含本机路径。","Write one file per job under logs beside the app. Logs include local paths.");
        UI.Resources["Text.StartLabel"]=L("开始解包","Extract");
        UI.Resources["Text.BackTip"]=L("返回设置","Back to settings");
        UI.Resources["Text.DismissTip"]=L("关闭设置","Close settings");
        UI.Resources["Text.Compatibility"]=L("兼容 Wallpaper Engine ", "Supports Wallpaper Engine ")+WallpaperEngineVersion;
        UI.Resources["Text.UpdateLabel"]=L("检查更新","Check updates");
        UI.Resources["Text.UpdateTip"]=L("仅在点击时查询 GitHub 正式版","Check GitHub for a stable release only when clicked");
        UI.Resources["Text.ReleaseText"]=L("查看发布页","View release");
        UI.Resources["Text.ReleaseTip"]=L("用浏览器打开对应版本的 GitHub 发布页","Open the release in your browser");
        UI.Resources["Text.RepositoryLabel"]=L("RFPKG GitHub 仓库","RFPKG GitHub repository");
        UI.Resources["Text.RepoTitle"]=L("GitHub 仓库","GitHub repository");
        UI.Resources["Text.CreatorLabel"]=L("Hope麻匪 制作，打开 B 站主页","Open Hope麻匪 on Bilibili");
        UI.Resources["Text.CreatorTitle"]=L("Hope麻匪 制作","By Hope麻匪");
        UI.Resources["Text.Profile"]=L("B 站主页","Bilibili");
        UI.Resources["Text.About"]=L("项目介绍与开源许可","About & licenses");
        UI.Resources["Text.Components"]=L("第三方组件","Third-party software");
        UI.Resources["Text.LocalTitle"]=L("本地转换","Local only");
        UI.Resources["Text.LocalNote"]=L("解包和修复均在本机完成，文件不会上传。","Files stay on your computer during extraction.");
        UI.Resources["Text.Thanks"]=L("特别感谢","Thanks to");
        UI.Resources["Text.NoticesTitle"]=L("随附组件的版权声明与许可原文","Copyright and license notices");
        UI.Resources["Text.NoticesLabel"]=L("第三方软件许可全文","Third-party licenses");
        UI.Resources["Text.Overview"]=L("Hope麻匪 开发的 RFPKG 自行解析 PKG 和 TEX，重建木偶骨骼、权重和动画，修复贴图通道并检查工程引用。","RFPKG by Hope麻匪 reads PKG and TEX files directly, rebuilds puppet rigs and animation tracks, repairs textures and checks project references.");
        Host.Title="RFPKG · "+L("壁纸工程重建","Wallpaper Reconstruction")+" v"+ProjectLinks.Current;
        foreach(string name in new[]{"Language","PanelLanguage"}) {
            var b=Btn(name);
            b.Content=L("English","简体中文");
            b.ToolTip=L("Switch to English","切换为简体中文");
            AutomationProperties.SetName(b,(string)b.ToolTip);
        }
        Btn("Creator").ToolTip=L("打开 Hope麻匪 的哔哩哔哩主页","Open Hope麻匪 on Bilibili")+"\n"+ProjectLinks.Creator;
        CreditLabel("FormatCredit",L("PKG 格式研究参考","PKG format research"));
        CreditLabel("ExtractorCredit",L("早期版本的解包工具参考","Extractor used in earlier versions"));
        if(ProjectLinks.Home==null) {
            Get<TextBlock>("RepoLabel").Text=L("GitHub 待发布","Coming soon");
            Btn("Repository").ToolTip=L("项目仓库尚未发布","Repository not configured");
            AutomationProperties.SetName(Btn("Repository"),(string)Btn("Repository").ToolTip);
        }
    }

    void CreditLabel(string id, string role) {
        var b=Btn(id);
        b.ToolTip=role+"\n"+b.Tag;
        AutomationProperties.SetName(b,b.Content+" · "+role);
    }

    public string TranslateStatus(string raw) {
        if(!english || String.IsNullOrEmpty(raw)) return raw;
        switch(raw) {
            case "等待解包": return "Queued";
            case "正在准备解包工具": return "Preparing engine";
            case "正在读取文件": return "Reading package";
            case "正在解包并校验文件": return "Extracting and verifying files";
            case "正在处理纹理": return "Decoding textures";
            case "正在重建木偶和动画": return "Rebuilding puppets and animations";
            case "正在转换动态图层": return "Recovering dynamic layers";
            case "正在检查工程引用": return "Checking project references";
        }
        if(raw.StartsWith("失败   ·   ")) return "Failed   ·   "+TranslateDetails(raw.Substring("失败   ·   ".Length));
        string result=raw.Replace("有警告   ·   ","Warnings   ·   ").Replace("已完成   ·   ","Done   ·   ")
            .Replace(" 个文件"," files").Replace("另复制 ","").Replace(" 个外置资源"," external assets")
            .Replace(" 个动态图层"," dynamic layers").Replace("转换 ","").Replace(" 张纹理"," textures").Replace("重建 ","").Replace(" 个木偶"," puppets")
            .Replace("其中 ","").Replace("有通道另存"," with sidecars").Replace(" 段动画"," clips");
        return Regex.Replace(result, @"\b1 (files|textures|puppets|clips|external assets)\b",
            m=>m.Value.TrimEnd('s'));
    }

    public string TranslateDetails(string text) {
        if(!english || String.IsNullOrEmpty(text)) return text;
        text=Regex.Replace(text,@"登记资源（(\d+)）","Registered assets ($1)")
            .Replace("停止预览可查看新增图层。位置未知的图片按网格排列，播放仍由原脚本控制。",
                     "Stop the preview to inspect new layers. Unplaced images use a grid. Original scripts control playback.")
            .Replace("未找到可单独显示的图片模型，已保留原脚本和资源。",
                     "No standalone images found. Original scripts and assets retained.");
        text=Regex.Replace(text,@"原 project.json 缺少 (\d+) 个属性定义，涉及 (\d+) 处绑定。",
            "Source project.json is missing $1 property definitions used by $2 bindings.");
        text=Regex.Replace(text,@"（(\d+) 处）"," ($1 uses)");
        text=Regex.Replace(text, @"图层 (\d+) / ", "Layer $1 / ");
        text=Regex.Replace(text, @"场景 / ", "Scene / ");
        text=Regex.Replace(text, @" 等(\r?$)", " and more$1", RegexOptions.Multiline);
        text=text.Replace("(1 uses)", "(1 use)").Replace(" 1 property definitions ", " 1 property definition ")
            .Replace(" 1 bindings.", " 1 binding.");
        return text.Replace("已保留原有绑定和值。此处仅记录源文件中的差异，无法据此判断运行效果。","Original bindings and values are intact. Their runtime behavior has not been verified.")
            .Replace("其余属性可在开启 Debug 日志后查看。","Enable debug logging to see remaining properties.")
            .Replace("无法安全转换动态图层，已保留原脚本。","Could not recover dynamic layers safely. Original script retained.")
            .Replace("无法安全还原部分图片位置。","Could not recover some image positions safely.")
            .Replace("未找到可安全重建的动态图层，已保留原脚本。","No suitable dynamic layers found. Original script retained.")
            .Replace("。已启用原生木偶播放。材质、裁剪和交互可能不同，可在控制脚本中关闭原生播放。",
                     ". Native playback enabled. Shading, clipping and interaction may differ. Disable native playback in the controller script to restore the original renderer.")
            .Replace("可编辑木偶 ","Editable puppets ").Replace("，简化权重的顶点 ",", vertices with reduced weights ")
            .Replace("。剪贴蒙版 ", ". Clipping masks ")
            .Replace("。已启用原生木偶播放。可在控制脚本中关闭原生播放，对比裁剪效果。",
                     ". Native playback enabled. Disable it in the controller script to compare clipping.")
            .Replace("。默认保留原脚本播放。", ". Original playback is the default.")
            .Replace("部分动态裁剪无法转为原生剪贴蒙版，相关图集仍由原脚本绘制。",
                     "Some dynamic masks could not be converted. The original script draws the affected pages.")
            .Replace("。未启用原生木偶播放，已保留原脚本。编辑轨道为近似转换。",
                     ". Native playback unavailable. Original script retained. Editable tracks are approximations.")
            .Replace("源工程属性","Source properties").Replace("请检查工程属性：","Check project properties: ")
            .Replace("请检查工程引用：","Check references: ").Replace("遮罩缺失：","Missing mask: ")
            .Replace("未生成配置，已保留原始 TEX。","Original TEX retained without a configuration. ")
            .Replace("尚不支持带条件的纹理变体","Conditional variants are not supported.")
            .Replace("图集不是规则单序列","Unsupported sprite layout.").Replace("图集保留总时长，逐帧时长可能不同。","Total duration retained. Individual frame timing may differ.")
            .Replace("纹理切换","Texture switching").Replace("骨骼混合","Bone blending")
            .Replace("数据已另存到 "," saved to ").Replace("，编辑器重新编译时不会自动应用这些通道。",". Recompiling does not automatically apply these channels.")
            .Replace("未找到有效的场景 project.json，已用本地模板创建工程。原壁纸的自定义属性可能缺失。","No valid scene project.json. A local template was used. Custom properties may be missing.")
            .Replace("包内不是标准单场景结构，未重建木偶。","No supported scene entry. Puppets were not rebuilt.")
            .Replace("找不到文件，请重新选择","File not found. Select it again.")
            .Replace("无法读写文件，请检查权限或更换输出目录","Cannot access files. Check permissions or choose a different output folder.")
            .Replace("处理失败，请尝试取消勾选修复选项","Conversion failed. Try disabling asset repair.")
            .Replace("无效的 PKG 字符串长度","Invalid PKG string length").Replace("无法识别 PKG 文件头","Invalid PKG header")
            .Replace("数据块越界：","Data out of bounds: ").Replace("非法资源路径：","Invalid resource path: ")
            .Replace("包数据区长度不匹配","Package size mismatch").Replace("包数据区不连续或越界","Invalid package offsets")
            .Replace("资源路径大小写冲突：","Case conflict: ").Replace("同名资源内容冲突：","Conflicting entries: ")
            .Replace("异常的包目录大小","Invalid archive directory size").Replace("未适配的 TEX 数据块","Unsupported TEX data block")
            .Replace("图集尺寸过大","Sprite sheet exceeds the size limit").Replace("图集帧越界","Sprite outside image")
            .Replace("图集帧尺寸异常","Invalid sprite dimensions").Replace("图集帧数异常","Invalid sprite count")
            .Replace("目标图片已存在","Destination image already exists").Replace("已有视频或配置","Video or configuration already exists")
            .Replace("纹理格式或尺寸异常","Invalid texture format or dimensions").Replace("纹理尺寸异常或数据截断","Invalid or truncated texture")
            .Replace("纹理解压长度异常","Invalid decompressed size").Replace("纹理解压长度不匹配","Decompressed size mismatch")
            .Replace("包里已有编辑源文件，未覆盖","Existing editable file preserved")
            .Replace("未找到原始属性表，无法核对场景绑定。","Cannot check bindings without the original property table.")
            .Replace("原 project.json 中的属性表无效。","Invalid source property table.")
            .Replace("导出的属性表与原 project.json 不一致。","Exported properties differ from the source.")
            .Replace("已跳过链接：","Skipped link: ").Replace("输出路径已被占用，请重试","Output path in use. Try again.")
            .Replace("外置资源与包内资源不同，已保留包内资源：","Conflicting external asset. Kept the archived version: ")
            .Replace("日志目录是链接，已停止清理。","Log folder is a link. Cleanup stopped.")
            .Replace("解包进程未能完成。","The extraction process did not finish.")
            .Replace("缺少原始 TEX","Missing original TEX").Replace("未适配的 TEX 版本","Unsupported TEX version");
    }
}
