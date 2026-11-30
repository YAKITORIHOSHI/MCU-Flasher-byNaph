/* ESP32 board artwork with wire endpoints at the centers of the drawn sockets. */
const WiringBoards = (() => {
  'use strict';
  const svgNamespace = 'http://www.w3.org/2000/svg';
  const width = 176;
  const pitch = 13;
  const firstPinY = 23;
  const socketInset = 9;

  function add(parent, tag, attributes) {
    const element = document.createElementNS(svgNamespace, tag);
    for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
    parent.append(element);
    return element;
  }

  function label(parent, text, attributes) {
    add(parent, 'text', {
      fill: '#eef4f6', 'font-family': 'ui-monospace, monospace', 'font-size': 9,
      'font-weight': 600, ...attributes,
    }).textContent = text;
  }

  function moduleArt(svg, name) {
    add(svg, 'rect', { x: 57, y: 9, width: 62, height: 105, rx: 4, fill: '#141d23', stroke: '#56636c' });
    add(svg, 'path', { d: 'M65 33 V17 H108 V26 H99 V17 H90 V26 H81 V17 H72 V26 H65',
      fill: 'none', stroke: '#b4a16e', 'stroke-width': 1.45, 'stroke-linejoin': 'round', opacity: .8 });
    add(svg, 'rect', { x: 61, y: 37, width: 54, height: 67, rx: 3, fill: 'url(#esp32-shield)', stroke: '#aeb8bd' });
    add(svg, 'path', { d: 'M65 42 H111 M65 97 H111', fill: 'none', stroke: '#e3e9eb', opacity: .58 });
    label(svg, name, { x: width / 2, y: 72, 'text-anchor': 'middle', fill: '#263940', 'font-size': 9.5 });
    for (const x of [55, 115]) {
      for (let y = 40; y < 100; y += 7) {
        add(svg, 'rect', { x, y, width: 5, height: 3, rx: 1, fill: '#bfaa72' });
      }
    }
  }

  function controlsArt(svg, height, dualUsb) {
    const center = width / 2;
    add(svg, 'rect', { x: center - 10, y: height - 61, width: 20, height: 17, rx: 2,
      fill: '#11171d', stroke: '#849294', 'stroke-width': .7 });
    add(svg, 'path', { d: `M${center - 13} ${height - 59} v13 m26 -13 v13`,
      fill: 'none', stroke: '#a79b77', 'stroke-width': 2, 'stroke-dasharray': '1.6 2.2' });
    for (const [x, name] of [[49, 'RST'], [127, 'BOOT']]) {
      add(svg, 'rect', { x: x - 6, y: height - 29, width: 12, height: 10, rx: 2, fill: '#8d9a9e' });
      add(svg, 'circle', { cx: x, cy: height - 24, r: 3, fill: '#202a31' });
      label(svg, name, { x, y: height - 34, 'text-anchor': 'middle', 'font-size': 7 });
    }
    const ports = dualUsb ? [center - 17, center + 17] : [center];
    for (const x of ports) {
      add(svg, 'rect', { x: x - 13, y: height - 14, width: 26, height: 13, rx: 3,
        fill: 'url(#esp32-shield)', stroke: '#ccd5d9' });
      add(svg, 'rect', { x: x - 10, y: height - 5, width: 20, height: 3, rx: 1.5, fill: '#24333b' });
    }
  }

  function create(part, theme) {
    const element = document.createElement('div');
    element.className = 'esp32-board';
    element.dataset.layout = part.headers ? 'physical' : 'logical';
    const rows = { left: [], right: [] };
    for (const pin of part.pins) rows[part.pinSides[pin]].push(pin);
    const rowCount = Math.max(1, rows.left.length, rows.right.length);
    const height = Math.max(193, firstPinY + (rowCount - 1) * pitch + 31);
    const svg = add(element, 'svg', { width, height, viewBox: `0 0 ${width} ${height}`, 'aria-hidden': 'true' });
    const definitions = add(svg, 'defs', {});
    const shield = add(definitions, 'linearGradient', { id: 'esp32-shield', x2: '100%', y2: '100%' });
    for (const [offset, color] of [['0%', '#dae1e3'], ['55%', '#b5bfc5'], ['100%', '#7e8d95']]) {
      add(shield, 'stop', { offset, 'stop-color': color });
    }
    const pcb = add(definitions, 'linearGradient', { id: 'esp32-pcb', x2: '100%', y2: '100%' });
    add(pcb, 'stop', { offset: '0%', 'stop-color': theme.scheme === 'light' ? '#405966' : '#293b46' });
    add(pcb, 'stop', { offset: '100%', 'stop-color': '#16242c' });
    add(svg, 'rect', { x: 1, y: 1, width: width - 2, height: height - 2, rx: 9,
      fill: 'url(#esp32-pcb)', stroke: '#607780' });
    add(svg, 'path', { d: `M44 46 V${height - 78} l22 22 M132 49 V${height - 83} l-22 22
      M52 100 v19 l19 19 V${height - 48} M124 100 v24 l-15 15 V${height - 48}`,
      fill: 'none', stroke: '#76a1a4', 'stroke-width': 1, opacity: .35 });
    moduleArt(svg, part.moduleLabel);
    controlsArt(svg, height, ['ESP32-C6', 'ESP32-S3'].includes(part.moduleLabel));

    element.pinInfo = [];
    for (const [side, pins] of Object.entries(rows)) {
      if (!pins.length) continue;
      const left = side === 'left';
      const x = left ? socketInset : width - socketInset;
      const y0 = part.headers ? firstPinY : (height - (pins.length - 1) * pitch) / 2;
      add(svg, 'rect', { x: x - 6, y: y0 - 6, width: 12, height: (pins.length - 1) * pitch + 12,
        rx: 3, fill: '#172128' });
      if (part.headers) {
        label(svg, part.headers[side], { x: left ? 14 : width - 14, y: 11,
          'text-anchor': left ? 'start' : 'end', fill: '#bfcdd0', 'font-size': 8 });
      }
      pins.forEach((name, index) => {
        const y = y0 + index * pitch;
        const ground = part.groundPins.includes(name);
        const text = ground ? 'GND' : part.pinLabels[name];
        add(svg, 'circle', { cx: x, cy: y, r: 4.5, fill: '#bfae80', 'data-board-pad': name });
        add(svg, 'circle', { cx: x, cy: y, r: 2.6, fill: '#202a30' });
        label(svg, text, { x: x + (left ? 10 : -10), y: y + 3,
          'text-anchor': left ? 'start' : 'end', fill: text === 'NC' ? '#a9bac0' : '#eef4f6' });
        element.pinInfo.push({ name, x, y, side });
      });
    }
    return element;
  }

  return { create };
})();
