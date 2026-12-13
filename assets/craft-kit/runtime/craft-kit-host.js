/* Mount trusted local primitives in private documents. The parent owns the film clock. */
(function (global) {
  "use strict";

  const gsapURL = new URL("gsap.min.js", document.currentScript.src).href;
  const mounts = new Map();
  let nextId = 0;
  let lastTime = 0;
  let defaultVariables = {};
  let defaultTheme = "";

  function seek(t) {
    lastTime = Math.max(0, Number(t) || 0);
    for (const instance of mounts.values()) instance.seek(lastTime);
    global.dispatchEvent(new CustomEvent("craftkit:seek", { detail: { t: lastTime } }));
  }

  // Measure actual text runs, including wrapped lines and nested slot markup.
  // Coordinates are projected through an axis-aligned iframe onto the parent viewport.
  function measureText(frame) {
    if (!frame.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return [];
    const doc = frame.contentDocument;
    const view = frame.contentWindow;
    const box = frame.getBoundingClientRect();
    const sx = box.width / view.innerWidth;
    const sy = box.height / view.innerHeight;
    const words = [];
    const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
    for (let node; (node = walker.nextNode());) {
      const el = node.parentElement;
      const word = node.textContent.trim();
      if (!word || el.closest("script,style,template") ||
          !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
      const range = doc.createRange();
      range.selectNodeContents(node);
      const style = view.getComputedStyle(el);
      let scaleX = sx, scaleY = sy;
      for (let ancestor = el; ancestor; ancestor = ancestor.parentElement) {
        const transform = view.getComputedStyle(ancestor).transform;
        if (transform === "none") continue;
        const m = new DOMMatrix(transform);
        scaleX *= Math.hypot(m.a, m.b);
        scaleY *= Math.hypot(m.c, m.d);
      }
      for (const rect of range.getClientRects()) {
        if (!rect.width || !rect.height) continue;
        const left = box.x + sx * rect.left, top = box.y + sy * rect.top;
        const right = box.x + sx * rect.right, bottom = box.y + sy * rect.bottom;
        const pts = [[left, top], [right, top], [right, bottom], [left, bottom]];
        const inFrame = rect.left >= 0 && rect.top >= 0 && rect.right <= view.innerWidth &&
          rect.bottom <= view.innerHeight && left >= 0 && top >= 0 && right <= innerWidth && bottom <= innerHeight;
        const squash = Math.min(scaleX, scaleY) / Math.max(scaleX, scaleY);
        words.push({ word, px: parseFloat(style.fontSize) * scaleY, squash,
          pts, inFrame, readState: inFrame ? "in-frame" : "cropped", instance: frame.name });
      }
    }
    return words;
  }

  function legible(t) {
    seek(t);
    return Array.from(mounts.values()).flatMap(instance => measureText(instance.frame));
  }

  function mount(target, html, options = {}) {
    const container = typeof target === "string" ? document.querySelector(target) : target;
    if (!container) throw new Error("CraftKit.mount: container not found");
    mounts.get(container)?.dispose();
    const frame = document.createElement("iframe");
    frame.name = "craft-kit-" + (++nextId);
    frame.title = options.title || frame.name;
    frame.style.cssText = "display:block;width:100%;height:100%;border:0;background:transparent";
    container.replaceChildren(frame);
    const view = frame.contentWindow;
    const doc = frame.contentDocument;
    doc.open();
    doc.write("<!doctype html><html><head></head><body></body></html>");
    doc.close();
    const parsed = new DOMParser().parseFromString(html, "text/html");
    const primitive = parsed.querySelector("template:not([data-slot])");
    const content = primitive ? primitive.content : parsed.body;
    const vars = { ...defaultVariables, ...options.variables };
    view.__hfVariables = vars;
    view.__hyperframes = { getVariables: () => ({ ...vars }) };
    view.__timelines = {};
    // Import without executing scripts until both the DOM and the slots exist.
    const fragment = doc.createDocumentFragment();
    for (const node of [...parsed.head.querySelectorAll("style,link[rel=stylesheet]"), ...content.childNodes]) {
      fragment.appendChild(doc.importNode(node, true));
    }
    const scripts = Array.from(fragment.querySelectorAll("script"));
    for (const script of scripts) script.remove();
    doc.documentElement.lang = parsed.documentElement.lang || document.documentElement.lang;
    for (const attr of parsed.documentElement.attributes) {
      if (attr.name.startsWith("data-")) doc.documentElement.setAttribute(attr.name, attr.value);
    }
    doc.body.style.margin = "0";
    doc.body.appendChild(fragment);
    const root = doc.querySelector("#root") || doc.querySelector("[data-composition-id]") || doc.body;
    if (options.duration != null) {
      root.dataset.duration = String(options.duration);
      doc.documentElement.dataset.compositionDuration = String(options.duration);
    }
    const theme = doc.createElement("style");
    theme.textContent = options.themeCss || defaultTheme;
    doc.head.appendChild(theme);
    // Carry the parent's selected CSS tokens across the document boundary, then apply local overrides.
    const inherited = getComputedStyle(container);
    const local = view.getComputedStyle(doc.documentElement);
    const properties = new Set([...inherited, ...local].filter(name => name.startsWith("--")));
    for (const name of properties) {
      const value = local.getPropertyValue(name) || inherited.getPropertyValue(name);
      root.style.setProperty(name, value, "important");
    }
    for (const [name, markup] of Object.entries(options.slots || {})) {
      const slot = doc.querySelector('[data-slot="' + CSS.escape(name) + '"]');
      if (slot) slot.innerHTML = markup;
      const tpl = doc.createElement("template");
      tpl.dataset.slot = name;
      tpl.innerHTML = markup;
      doc.body.appendChild(tpl);
    }

    const offset = Number(options.startOffset || 0);
    let time = options.seekAt ?? lastTime;
    function seekInstance(t) {
      time = t;
      frame.style.visibility = t < offset ? "hidden" : "visible";
      const localTime = Math.max(0, t - offset);
      for (const tl of Object.values(view.__timelines)) tl.seek(Math.min(localTime, tl.duration()), false);
      for (const animation of doc.getAnimations()) {
        animation.pause();
        animation.currentTime = localTime * 1000;
      }
    }
    const instance = { id: frame.name, frame, timelines: view.__timelines, seek: seekInstance,
      dispose() { if (mounts.get(container) === instance) mounts.delete(container); frame.remove(); } };
    mounts.set(container, instance);
    seekInstance(time);
    function loadScript(url) {
      return new Promise((resolve, reject) => {
        const script = doc.createElement("script");
        script.onload = resolve;
        script.onerror = () => reject(new Error("CraftKit could not load " + url));
        script.src = url;
        doc.head.appendChild(script);
      });
    }
    instance.ready = (async () => {
      let scriptError;
      view.addEventListener("error", event => { scriptError = event.message; });
      await loadScript(gsapURL);
      for (const original of scripts) {
        if (original.src) {
          if (!/\/gsap(?:\.min)?\.js(?:$|\?)/i.test(original.src)) await loadScript(original.src);
        } else {
          const script = doc.createElement("script");
          script.textContent = original.textContent;
          doc.body.appendChild(script);
        }
      }
      await doc.fonts.ready;
      await Promise.all(Object.values(view.__hf?.buildReady || {}));
      if (scriptError) throw new Error(frame.name + ": " + scriptError);
      seekInstance(time);
      return instance;
    })();
    return instance;
  }

  global.CraftKit = { mount, seek, legible,
    setVariables(vars) { defaultVariables = { ...defaultVariables, ...vars }; },
    applyTheme(css) { defaultTheme = css; } };
  if (typeof global.__seek !== "function") global.__seek = seek;
})(window);
