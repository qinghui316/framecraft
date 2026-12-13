# Third-party components

onecut's own code and docs are licensed under MIT (including upstream MIT components from `huashu-motion` / `huashu-art-motion`). Note that the non-MIT personal cartoon likeness (`bean` / `storytime`) from upstream was intentionally removed so the entire codebase here is MIT-clean. These bundled third-party components keep their own licenses:

| Component | Where | License |
|---|---|---|
| GSAP 3.14.2 | `templates/blank/vendor/`, copied into new projects | GSAP Standard "no charge" License, see `GSAP-LICENSE.html` next to the file |
| three.js r186 (0.186.1) with its example add-ons | `runtime/three/three.min.js`, copied into `object-3d` projects | MIT, see `runtime/three/LICENSE` (`vendor/THREE-LICENSE.txt`) |
| Font library: Noto Sans SC (500–900), LXGW WenKai, Inter, EB Garamond, Playfair Display, Poppins, Anton and more | `fonts/`, copied into projects by `om new` / `om fonts add` | SIL Open Font License 1.1 (`fonts/LICENSES.md`, `fonts/OFL.txt`) |

Rendering, stills and the preview use Chrome / Chromium / Edge already installed on the machine. `om voice` downloads Kokoro and whisper.cpp models on first use under their own licenses.
