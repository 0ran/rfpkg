# RFPKG · 壁纸工程重建

[English](README.md) · **简体中文**

RFPKG 可将 Wallpaper Engine 场景壁纸包（`.pkg`）还原为可编辑的工程。支持本地批量解包，原包保持不变。

![RFPKG 主界面](docs/images/main.zh-CN.png)

## 主要功能

- 重建木偶的骨骼、网格、顶点权重和动画轨道。
- 从 TEX 中提取图片、图集和内嵌视频，修复方向图和法线贴图。
- 保留自定义属性和翻译，复制包外资源并检查引用。

## 木偶动画如何还原

RFPKG 从编译后的 `.mdl` 模型中读取每根骨骼在各帧的位置、旋转和缩放，用这些数据重建可编辑的时间轴。

对于简单的循环或往返动作，程序会尝试用**起点和转折点两个关键帧**拟合每根骨骼的运动曲线。如果动作较复杂，或任一骨骼的拟合误差超出限值，程序就按原始采样重建整段动画。

程序会回读生成的曲线，逐帧与原始采样比对。由于不同的关键帧组合可以产生相同的动作，重建后的关键帧数量和时间点可能与原稿不同。

## 快速开始

运行环境为 64 位 Windows 和 .NET Framework 4.8。

1. 打开 `RFPKG.exe`，拖入 PKG 文件或壁纸文件夹。请保留与 PKG 同目录的 `project.json` 和 `assets` 文件夹。
2. 选择保存位置，按需勾选 **修复木偶和贴图**，点击 **开始解包**。
3. 完成后，点击任务右侧的 **打开** 查看导出的工程。若有警告，点击 **详情** 查看未能还原的内容。

## 在壁纸编辑器中打开

将导出的 **整个工程文件夹** 复制到 Wallpaper Engine 安装目录下的 `projects\myprojects`。以「星空」为例，复制后的目录结构应为 `myprojects\星空\project.json`。

## 作者与致谢

由 [Hope麻匪](https://space.bilibili.com/111174060) 开发维护。感谢 [redpfire/we](https://github.com/redpfire/we) 和 [notscuffed/repkg](https://github.com/notscuffed/repkg)。

请仅处理自己拥有或已获授权的作品。

[使用说明](docs/usage.zh-CN.md) · [从源码构建](docs/dependencies.md)
