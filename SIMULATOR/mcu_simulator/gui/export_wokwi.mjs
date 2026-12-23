import { spawnSync } from 'node:child_process';
import { copyFileSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

// The desktop canvas consumes the exported vectors and runs offline.
const require = createRequire(import.meta.url);
const source = dirname(require.resolve('@wokwi/elements/package.json'));
const { version } = JSON.parse(readFileSync(join(source, 'package.json'), 'utf8'));
const bundle = readFileSync(join(source, 'dist/wokwi-elements.bundle.min.js')).toString('base64');

async function exportElements() {
  const namespace = 'http://www.w3.org/2000/svg';
  const assets = {};
  const svgNode = (name, attrs) => {
    const node = document.createElementNS(namespace, name);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  };

  async function capture(name, tag, properties = {}, edit = () => ({})) {
    const element = document.createElement(`wokwi-${tag}`);
    Object.assign(element, properties);
    document.body.append(element);
    await element.updateComplete;
    const svg = [...element.shadowRoot.querySelectorAll('svg')].reduce((largest, candidate) => {
      const area = svg => svg.clientWidth * svg.clientHeight;
      return area(candidate) > area(largest) ? candidate : largest;
    });
    const box = svg.getBoundingClientRect();
    const matrix = svg.getScreenCTM();
    const toPixel = (x, y) => [matrix.a * x + matrix.c * y + matrix.e - box.x,
      matrix.b * x + matrix.d * y + matrix.f - box.y];
    const bounds = (x, y, w, h) => [...toPixel(x, y), w * matrix.a, h * matrix.d];
    const pins = Object.fromEntries(element.pinInfo.map(pin => [pin.name, [pin.x, pin.y]]));
    const textStyle = [...svg.querySelectorAll('text')].map(node => {
      const style = getComputedStyle(node);
      return [style.fontSize, style.fontFamily, style.fill];
    });
    const clone = svg.cloneNode(true);
    [...clone.querySelectorAll('text')].forEach((node, index) => {
      const [size, family, fill] = textStyle[index];
      node.setAttribute('font-size', size);
      node.setAttribute('font-family', family);
      node.setAttribute('fill', fill);
    });
    const extras = edit(clone, { bounds, element, pins, svg, toPixel }) ?? {};
    for (const path of clone.querySelectorAll('path[d=""]')) path.remove();
    const view = extras.crop ?? [0, 0, box.width, box.height];
    const frame = svgNode('svg', { width: view[2], height: view[3], viewBox: view.join(' ') });
    frame.setAttributeNS('http://www.w3.org/2000/xmlns/', 'xmlns:xlink', 'http://www.w3.org/1999/xlink');
    const group = svgNode('g', { transform: `matrix(${matrix.a} ${matrix.b} ${matrix.c} ${matrix.d} ${matrix.e - box.x} ${matrix.f - box.y})` });
    group.append(...clone.childNodes);
    frame.append(group);
    const xml = new XMLSerializer().serializeToString(frame).replace(/<!--[\s\S]*?-->/g, '').replace(/>\s+</g, '><');
    assets[name] = { svg: xml, size: view.slice(2), pins, ...extras };
    element.remove();
  }

  await capture('socket', 'arduino-uno', {}, (clone, { bounds }) => {
    const pattern = clone.querySelector('#pins-female');
    const base = pattern.firstElementChild;
    base.setAttribute('fill', '#d1cabe');
    const contents = [...pattern.children];
    clone.replaceChildren(...contents);
    return { crop: bounds(0, 0, 2.54, 2.54) };
  });
  await capture('led', 'led', { color: '#a10203', lightColor: '#a20304', flip: true },
    (_, { toPixel }) => ({ lens: toPixel(7.0877, 10) }));
  await capture('led-lit', 'led', { color: '#a10203', lightColor: '#a20304', flip: true, value: true });
  await capture('rgbled', 'rgb-led', {}, (_, { toPixel }) => ({ lens: toPixel(1.7, 4) }));
  await capture('button', 'pushbutton');
  await capture('button-pressed', 'pushbutton', { pressed: true });
  await capture('pot', 'potentiometer', {}, (clone, { toPixel, element }) => {
    clone.querySelector('#rotating').remove();
    return { pivot: toPixel(10, 8), degrees: [element.startDegree, element.endDegree] };
  });
  await capture('pot-mark', 'potentiometer', {}, (clone) => clone.replaceChildren(clone.querySelector('#rotating')));
  await capture('ldr', 'photoresistor-sensor');
  await capture('buzzer', 'buzzer', {}, (_, { pins, toPixel }) => {
    pins['1'] = toPixel(7.23, 20);
    pins['2'] = toPixel(9.77, 20);
  });
  await capture('dht22', 'dht22');
  await capture('hcsr04', 'hc-sr04');
  await capture('resistor', 'resistor', {}, (clone, { bounds }) => {
    const bands = [...clone.querySelector('#body').parentNode.children].slice(2, 6);
    bands.forEach(band => band.remove());
    return { bands: bounds(4, 0.29411, 7.7, 2.4117) };
  });
  await capture('servo-connector', 'servo', {}, (clone, { bounds, pins, toPixel }) => {
    const layers = [...clone.children];
    // The servo housing comes from the project's original artwork.
    clone.replaceChildren(...layers.slice(0, 6));
    const crop = bounds(0, 39, 70, 41);
    for (const [name, y] of [['GND', 50.06], ['V+', 59.66], ['PWM', 69.26]]) {
      const [xInFrame, yInFrame] = toPixel(6.56, y);
      pins[name] = [xInFrame - crop[0], yInFrame - crop[1]];
    }
    return { crop };
  });
  await capture('oled', 'ssd1306', {}, (clone, { pins, bounds }) => {
    const contacts = [...clone.querySelector('g[transform="translate(33 9)"]').children];
    const labels = clone.querySelector('text');
    const mapped = { GND: 'GND', VCC: 'VIN', SCL: 'CLK', SDA: 'DATA' };
    const sourceXs = Object.fromEntries(Object.entries(mapped).map(([label, original]) => [label, pins[original][0]]));
    labels.replaceChildren();
    for (const contact of contacts) {
      const x = Number(contact.getAttribute('cx')) + 33;
      const label = Object.keys(sourceXs).find(key => sourceXs[key] === x);
      if (label) {
        const text = svgNode('tspan', { x, y: 22 });
        text.textContent = label;
        labels.append(text);
      } else {
        contact.remove();
      }
    }
    return { screen: bounds(11.4, 26, 128, 64) };
  });
  for (const cols of [16, 20]) {
    for (const rows of [2, 4]) {
      await capture(`lcd-${cols}x${rows}`, 'lcd1602', { text: '', numCols: cols, numRows: rows },
        (_, { bounds }) => ({ screen: bounds(12.45, 12.55, cols * 3.5125, rows * 5.75) }));
    }
  }
  document.querySelector('#receipt').textContent = btoa(Array.from(new TextEncoder().encode(JSON.stringify(assets)),
    value => String.fromCharCode(value)).join(''));
}

const scratch = mkdtempSync(join(tmpdir(), 'mcu-wokwi-'));
try {
  const html = join(scratch, 'export.html');
  writeFileSync(html, `<!doctype html><meta charset="utf-8"><pre id="receipt"></pre>
<script type="importmap">${JSON.stringify({ imports: { '@wokwi/elements': `data:text/javascript;base64,${bundle}` } })}</script>
<script type="module">import '@wokwi/elements';
try { await (${exportElements})(); } catch (error) { document.querySelector('#receipt').textContent = error.stack; }</script>`);
  const browser = process.env.MCU_SIM_CHROME || 'google-chrome';
  const result = spawnSync(browser, ['--headless', '--no-first-run', `--user-data-dir=${join(scratch, 'profile')}`,
    '--disable-background-networking', '--force-device-scale-factor=1', '--timeout=7000', '--dump-dom', pathToFileURL(html).href],
    { encoding: 'utf8', timeout: 25_000, maxBuffer: 16 * 1024 * 1024 });
  const receipt = result.stdout?.match(/<pre id="receipt">([^<]*)<\/pre>/)?.[1];
  if (!receipt || !/^[\w+/=]+$/.test(receipt)) throw new Error(receipt || result.error || result.stderr);
  const assets = JSON.parse(Buffer.from(receipt, 'base64').toString('utf8'));
  const destination = dirname(fileURLToPath(import.meta.url));
  const entries = Object.entries(assets).map(([name, value]) => `    ${JSON.stringify(name)}: ${JSON.stringify(value)}`);
  writeFileSync(join(destination, 'wokwi_art.json'), `{"version":${JSON.stringify(version)},"assets":{\n${entries.join(',\n')}\n}}\n`);
  copyFileSync(join(source, 'LICENSE'), join(destination, 'WOKWI-LICENSE'));
  console.log(`Exported ${entries.length} Wokwi Elements ${version} graphics.`);
} finally {
  rmSync(scratch, { force: true, recursive: true });
}
