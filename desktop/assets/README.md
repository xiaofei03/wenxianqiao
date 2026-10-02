# Application icon

## Current shared artwork — 2026-10-02

`BookBridgeWarm.png` is the shared source for Mac app/Dock/sidebar and Windows
app/taskbar/sidebar/installer icons. Generated using the built-in imagegen edit
tool from `BookBridge.png`. The open book and its bridge-shaped arch are retained;
only the violet palette changes to amber orange, ivory pages and warm shadows.
Transparent outer pixels are preserved. Do not substitute OS book glyphs or a
second hand-drawn Windows mark. Packaging converts the same raster to ICNS/ICO.
Old source artwork remains in Git for traceability and is not the build input.

Prompt: Preserve the existing symmetrical open-book/bridge geometry and centered
rounded tile. Change only violet to the UI's amber-orange (#FCA443), ivory/warm
cream pages (#F3EDE4), warm brown shadows (#302820). Keep layered pages and bridge
arch, quiet dimensional shading, transparent outside the rounded tile. No text,
dot, extra symbols, closed book, literal added bridge, mockup or checkerboard.

## Historical artwork

`AppIcon.png` is the canonical raster artwork, generated with the built-in
imagegen tool on 2026-09-09. It is an independent mark, not AbleSci's official logo.
The generated alpha channel is preserved. `desktop/build_icon.py` uses macOS
sips/iconutil to create all ten standard 16–1024 pixel icon representations.

## Generation prompt

Use case: logo-brand. Create ONE finished macOS desktop app icon for an independent Chinese academic literature helping utility. No lettering, no words, no official AbleSci logo. Core visual: a beautifully simple ivory open book whose two thick curved pages also suggest two mutually supporting hands, with a small warm amber circular dot centered just above the book representing knowledge. Clear large single silhouette, very legible at 32px. Contemporary premium native Mac icon, subtly dimensional satin ceramic, precise edges, quiet soft studio lighting, restrained not glossy or toy-like. Background tile is a deep desaturated indigo-violet rounded superellipse with very subtle violet illumination, consistent with a reliable academic desktop utility. Straight-on orthographic view, symmetrical centered composition, no perspective tilt. Square 1024x1024 PNG composition; tile occupies about 88 percent width with balanced transparent margins. Genuine transparent background outside the rounded tile; no white square backdrop, no checkerboard baked in, no extra objects, no mockup, no watermark, no decorative stars, no tiny text. Refined, calm, distinctive, ready to use as an application icon.
