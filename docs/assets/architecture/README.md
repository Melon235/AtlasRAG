# AtlasRAG Architecture Diagram Sources & Regeneration

The [current architecture and MCP evidence path](../portfolio/README.md) cover both maintained branches. This directory preserves the five release-era views and their regeneration inputs:
- Editable **Mermaid source** (`*.mmd`)
- Scalable **vector graphics** (`*.svg`)
- High-resolution **2x PNG exports** (`*.png`)

## Reproducing `.mmd` and `.svg`

```bash
python3 docs/assets/architecture/generate_diagrams.py
```

## Optional `.png` Rasterization via Playwright + Chromium

```bash
PYTHONPATH="$PWD:/path/to/playwright-site-packages" \
python3 docs/assets/architecture/generate_diagrams.py \
  --render-png \
  --chromium-bin /path/to/chrome \
  --font-dir /path/to/cjk-fonts
```
