/* Paint the full schematic into an image independently of the viewport. */
const WiringExport = (() => {
  'use strict';

  async function boardImage(board) {
    const svg = board.element.shadowRoot?.querySelector('svg') ?? board.element.querySelector('svg');
    if (!board.graphic || !svg) return null;
    // The board's lettering is styled inside its shadow root. Carry that typography into the image.
    const artwork = svg.cloneNode(true);
    const labels = artwork.querySelectorAll('text, tspan');
    svg.querySelectorAll('text, tspan').forEach((label, index) => {
      const style = getComputedStyle(label);
      for (const property of ['font-family', 'font-size', 'font-weight', 'font-style', 'letter-spacing']) {
        labels[index].style.setProperty(property, style.getPropertyValue(property));
      }
    });
    const image = new Image();
    image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(new XMLSerializer().serializeToString(artwork));
    try {
      await image.decode();
      return image;
    } catch {
      return null;
    }
  }

  function drawBlock(context, part, theme) {
    const { left, top, width, height } = part;
    context.beginPath();
    context.roundRect(left, top, width, height, 9);
    context.fillStyle = theme.body;
    context.fill();
    context.lineWidth = 1;
    context.strokeStyle = part.mcu ? theme.accent : theme.edge;
    context.stroke();
    context.beginPath();
    context.moveTo(left + 1, top + 40);
    context.lineTo(left + width - 1, top + 40);
    context.stroke();
    context.strokeStyle = theme.accent;
    context.beginPath();
    context.roundRect(left + 11, top + 14, 12, 12, part.style === 'sensor' ? 6 : 3);
    context.stroke();
    context.fillStyle = theme.ink;
    context.font = 'bold 13px system-ui, sans-serif';
    context.textAlign = 'left';
    context.fillText(part.label, left + 34, top + 18, width - 43);
    context.fillStyle = theme.muted;
    context.font = '10px system-ui, sans-serif';
    context.fillText([part.groupLabel, part.caption].filter(Boolean).join(' · '), left + 34, top + 31, width - 43);
    context.font = 'bold 11px monospace';
    for (const pin of part.element.pinInfo ?? []) {
      const ground = pin.name === part.groundPin || part.groundPins?.includes(pin.name);
      const label = part.pinLabels?.[pin.name] ?? pin.name;
      const text = ground && !part.groundPins && label !== 'GND' ? label + ' · GND' : label;
      const right = pin.side === 'right';
      context.fillStyle = ground ? theme.ground : theme.ink;
      context.textAlign = right ? 'right' : 'left';
      context.fillText(text, left + (right ? width - 8 : 8), top + pin.y + 4, width / 2 - 10);
    }
  }

  function png(bounds, routes, parts, dots, theme, artwork) {
    const margin = 24;
    const width = bounds.right - bounds.left + margin * 2;
    const height = bounds.bottom - bounds.top + margin * 2;
    const scale = Math.min(2, 8192 / width, 8192 / height, Math.sqrt(24_000_000 / (width * height)));
    const canvas = document.createElement('canvas');
    canvas.width = Math.ceil(width * scale);
    canvas.height = Math.ceil(height * scale);
    const context = canvas.getContext('2d');
    context.fillStyle = theme.paper;
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.setTransform(scale, 0, 0, scale, (margin - bounds.left) * scale, (margin - bounds.top) * scale);
    for (const part of parts) {
      if (part.graphic && artwork) {
        context.drawImage(artwork, part.left, part.top, part.width, part.height);
        context.fillStyle = theme.ink;
        context.font = 'bold 11px system-ui, sans-serif';
        context.textAlign = 'center';
        context.fillText(part.badge.textContent, part.left + part.width / 2, part.bottom + 16);
      } else {
        drawBlock(context, part, theme);
      }
    }
    SchematicRoutes.paint(context, routes, theme, scale);
    for (const { x, y, ground, filled } of dots) {
      context.beginPath();
      context.arc(x, y, 3.1, 0, 2 * Math.PI);
      context.fillStyle = filled ? (ground ? theme.ground : theme.accent) : theme.paper;
      context.fill();
      context.lineWidth = 1;
      context.strokeStyle = filled ? theme.paper : (ground ? theme.ground : theme.accent);
      context.stroke();
    }
    return canvas.toDataURL('image/png');
  }

  return { boardImage, png };
})();
