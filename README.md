# RFPKG · Wallpaper Project Recovery

**English** · [简体中文](README.zh-CN.md)

RFPKG turns Wallpaper Engine scene packages (`.pkg`) into projects you can open in Wallpaper Editor. It processes individual files or batches locally and leaves the original packages untouched.

![RFPKG main window](docs/images/main.png)

## Features

- **Puppet animation** — Rebuild bones, meshes, vertex weights and animation tracks.
- **Textures and video** — Extract images, sprite sheets and embedded videos from TEX files. Repair direction and normal maps.
- **Project settings** — Preserve existing custom properties and translations, copy external assets and flag missing references.

## Deep analysis

Some wallpapers use `.registerAsset()` to register assets and create layers during playback. These layers may be missing from the editor’s layer list.

**Deep analysis** is off by default. Asset registration alone triggers a **Recover layers?** prompt. Supported images without known positions are arranged in a preview grid. Check **Details** for the assets found. If a supported dynamic rig is detected, a single **Deep analysis** prompt covers both layers and experimental puppet recovery.

Batch decisions are remembered separately for each prompt type. Enable the top switch beforehand to select the appropriate method automatically without further prompts.

Stop the preview to inspect recovered layers. For supported rigs and draw loops, RFPKG creates editable puppets and adds **Native playback** to the controller script. Turn it off to restore the original renderer. Other scripts retain their original playback. Shading, clipping, physics and interaction may differ.

## How puppet animation is recovered

RFPKG reads each bone’s position, rotation and scale at each sampled frame in the compiled `.mdl` file and uses those values to rebuild an editable timeline.

For simple loops and back-and-forth motions, RFPKG tries to fit a curve to each moving bone using **two keyframes, one at the start and one at the turning point**. If the motion is complex or any bone exceeds the error limits, RFPKG rebuilds the entire clip from the original samples.

RFPKG reads the curves back and compares them with the source data frame by frame. Different keyframe layouts can produce the same motion, so the number and timing of recovered keyframes may differ from the author’s original timeline.

## Quick start

Requires 64-bit Windows and .NET Framework 4.8.

1. Run `RFPKG.exe` and select **English** in the title bar. Drop PKG files or wallpaper folders into the window. Keep `project.json` and the `assets` folder alongside each package.
2. Choose an output folder. Leave **Repair assets** enabled to rebuild animations and repair textures, then click **Extract**.
3. When a job finishes, click **Open** to view the exported project. If a warning appears, click **Details** to see what needs attention.

## Open a project in Wallpaper Editor

Copy the **entire exported project folder** into `projects\myprojects` inside your Wallpaper Engine installation. For a project called Starry Sky, the resulting path should be `myprojects\Starry Sky\project.json`.

## Building RFPKG

After [setting up the build environment](docs/dependencies.md), run `python -B scripts/build.py`. Use and share the same `dist/RFPKG.exe`. Share only the executable to keep local settings, logs and exports private.

## Author and credits

Developed and maintained by [Hope麻匪](https://space.bilibili.com/111174060). Thanks to [redpfire/we](https://github.com/redpfire/we) and [notscuffed/repkg](https://github.com/notscuffed/repkg).

Only work with projects you own or have permission to use.

[Build from source](docs/dependencies.md)
