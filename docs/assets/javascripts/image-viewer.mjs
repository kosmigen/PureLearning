const clamp = (n, low, high) => Math.min(high, Math.max(low, n));

export function mountViewer(content, dialog, signal) {
  if (!dialog.showModal) return;
  const images = [...content.querySelectorAll("img[src]")].filter(image =>
    !image.closest("a, button, nav, .twemoji, .kb-diagram, [role=button]:not([data-zoomable]), [aria-hidden=true]") &&
    !(image.hasAttribute("width") && Number(image.getAttribute("width")) <= 48)
  );
  if (!images.length) return;

  const stage = dialog.querySelector(".kb-viewer__stage");
  const caption = dialog.querySelector(".kb-viewer__caption");
  const counter = dialog.querySelector("[data-counter]");
  const reset = dialog.querySelector("[data-reset]");
  const plus = dialog.querySelector("[data-in]");
  const minus = dialog.querySelector("[data-out]");
  const previous = dialog.querySelector("[data-previous]");
  const next = dialog.querySelector("[data-next]");
  const photo = new Image();
  photo.draggable = false;
  stage.append(photo);
  document.body.append(dialog);
  previous.hidden = next.hidden = images.length === 1;

  let index = 0, scale = 1, x = 0, y = 0;
  const pointers = new Map();
  let swipe, moved = false;

  function render() {
    const maxX = Math.max(0, (photo.offsetWidth * scale - stage.clientWidth) / 2);
    const maxY = Math.max(0, (photo.offsetHeight * scale - stage.clientHeight) / 2);
    x = clamp(x, -maxX, maxX);
    y = clamp(y, -maxY, maxY);
    photo.style.transform = "translate(" + x + "px," + y + "px) scale(" + scale + ")";
    stage.classList.toggle("is-zoomed", scale > 1);
    reset.textContent = Math.round(scale * 100) + "%";
    plus.disabled = scale >= 5;
    minus.disabled = scale <= 1;
  }

  // Keep the pixel under the pointer or the pinch midpoint in place.
  function zoom(value, point) {
    const target = clamp(value, 1, 5);
    const rect = stage.getBoundingClientRect();
    const dx = point ? point.clientX - rect.left - rect.width / 2 : 0;
    const dy = point ? point.clientY - rect.top - rect.height / 2 : 0;
    x = dx + (x - dx) * target / scale;
    y = dy + (y - dy) * target / scale;
    scale = target;
    render();
  }

  function show(at) {
    index = (at + images.length) % images.length;
    const source = images[index];
    caption.textContent = source.closest("figure")?.querySelector("figcaption")?.textContent
      || source.alt;
    counter.textContent = (index + 1) + " / " + images.length;
    photo.alt = source.alt;
    // The src fallback is the desktop WebP, even on a narrow screen.
    photo.src = source.src;
    if (!dialog.open) dialog.showModal();
    zoom(1);
  }

  images.forEach((image, at) => {
    image.dataset.zoomable = "";
    image.tabIndex = 0;
    image.setAttribute("role", "button");
    image.setAttribute("aria-haspopup", "dialog");
    image.setAttribute("aria-label", "放大图片 " + (image.alt || at + 1));
    image.addEventListener("click", () => show(at), { signal });
    image.addEventListener("keydown", event => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      show(at);
    }, { signal });
  });

  dialog.querySelector("[data-close]").onclick = () => dialog.close();
  previous.onclick = () => show(index - 1);
  next.onclick = () => show(index + 1);
  plus.onclick = () => zoom(scale + .5);
  minus.onclick = () => zoom(scale - .5);
  reset.onclick = () => zoom(1);
  dialog.onkeydown = event => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    switch (event.key) {
      case "ArrowLeft": show(index - 1); break;
      case "ArrowRight": show(index + 1); break;
      case "+": case "=": zoom(scale + .5); break;
      case "-": zoom(scale - .5); break;
      case "0": zoom(1); break;
      default: return;
    }
    event.preventDefault();
    event.stopPropagation();
  };
  stage.addEventListener("wheel", event => {
    event.preventDefault();
    zoom(scale * Math.exp(-event.deltaY * .003), event);
  }, { passive: false, signal });

  stage.onpointerdown = event => {
    if (event.button !== 0 || pointers.size >= 2) return;
    if (!pointers.size) {
      moved = false;
      swipe = scale === 1 ? event : null;
    } else {
      moved = true;
      swipe = null;
    }
    pointers.set(event.pointerId, event);
    stage.setPointerCapture(event.pointerId);
  };
  stage.onpointermove = event => {
    const old = pointers.get(event.pointerId);
    if (!old) return;
    const dx = event.clientX - old.clientX;
    const dy = event.clientY - old.clientY;
    if (!moved && Math.hypot(dx, dy) < 5) return;
    moved = true;
    pointers.set(event.pointerId, event);
    if (pointers.size === 2) {
      const other = [...pointers.values()].find(p => p.pointerId !== event.pointerId);
      const distance = p => Math.hypot(p.clientX - other.clientX, p.clientY - other.clientY);
      zoom(scale * distance(event) / Math.max(1, distance(old)), {
        clientX: (event.clientX + other.clientX) / 2,
        clientY: (event.clientY + other.clientY) / 2,
      });
    } else if (scale > 1) {
      x += dx;
      y += dy;
      render();
    }
  };
  stage.onpointerup = event => {
    if (!pointers.delete(event.pointerId) || pointers.size) return;
    if (!moved) {
      if (document.elementFromPoint(event.clientX, event.clientY) === photo) {
        zoom(scale > 1 ? 1 : 2, event);
      } else dialog.close();
    } else if (swipe && images.length > 1) {
      const dx = event.clientX - swipe.clientX;
      if (Math.abs(dx) > Math.max(50, Math.abs(event.clientY - swipe.clientY))) {
        show(index + (dx > 0 ? -1 : 1));
      }
    }
  };
  stage.onlostpointercapture = event => pointers.delete(event.pointerId);
  dialog.onclose = () => pointers.clear();
  window.addEventListener("resize", () => { if (dialog.open) render(); }, { signal });
  signal.addEventListener("abort", () => {
    if (dialog.open) dialog.close();
    dialog.remove();
  }, { once: true });
}
