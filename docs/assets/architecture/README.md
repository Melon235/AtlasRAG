# AtlasRAG Architecture Diagram Sources & Regeneration

This directory stores the 5 verified system architecture diagrams in three synchronized formats:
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
