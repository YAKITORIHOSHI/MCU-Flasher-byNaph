/* Orthogonal signal lanes, ground rails, and schematic wire bridges. */
const SchematicRoutes = (() => {
  'use strict';
  const spacing = 15;

  function lanes(board, sources, rightGrounds = 0) {
    const left = board?.left ?? 0;
    const right = board?.right ?? 0;
    const top = board?.top ?? 0;
    const bottom = board?.bottom ?? 0;
    const tracks = new Map();
    const rows = new Set();
    const signalStart = right + 28 + Math.max(0, rightGrounds - 1) * spacing;
    let over = 0;
    let under = 0;
    let leftExit = left - 12;
    for (const [id, pin] of sources) {
      const x = signalStart + tracks.size * spacing;
      let y = pin.y;
      const lead = [[pin.x, pin.y]];
      if (pin.side === 'left') {
        leftExit -= spacing;
        y = top - 16 - ++over * spacing;
        lead.push([leftExit, pin.y], [leftExit, y]);
      } else if (pin.side === 'top' || pin.side === 'bottom') {
        y = pin.side === 'top' ? top - 16 - ++over * spacing : bottom + 16 + ++under * spacing;
        lead.push([pin.x, y]);
      }
      lead.push([x, y]);
      tracks.set(id, { x, y, lead });
      rows.add(y);
    }
    return { tracks, rows: [...rows], leftExit, rightEdge: signalStart + 6 + tracks.size * spacing };
  }

  function bridgeClearance(line, x, radius, direction, horizontal, selected) {
    const gap = 4;
    let allowed = radius;
    for (const other of horizontal) {
      if (other === line || (other.y1 - line.y1) * direction <= 0) continue;
      const left = Math.min(other.x1, other.x2);
      const right = Math.max(other.x1, other.x2);
      if (left > x + radius + gap || right < x - radius - gap) continue;
      let space = Math.abs(other.y1 - line.y1) - gap;
      for (const hump of selected.get(other) ?? []) {
        if (hump.direction === -direction && Math.abs(x - hump.x) < radius + hump.radius + gap) {
          space = Math.min(space, Math.abs(other.y1 - line.y1) - hump.radius - gap);
        }
      }
      allowed = Math.min(allowed, space);
    }
    return Math.max(0, allowed);
  }

  function crosses(lines) {
    const horizontal = lines.filter(line => line.y1 === line.y2).sort((a, b) => a.y1 - b.y1);
    const vertical = lines.filter(line => line.x1 === line.x2);
    const bridges = new Map();
    for (const line of horizontal) {
      const y = line.y1;
      const left = Math.min(line.x1, line.x2);
      const right = Math.max(line.x1, line.x2);
      const crossings = new Set();
      for (const other of vertical) {
        if (other.net === line.net) continue;
        if (other.x1 > left + 1 && other.x1 < right - 1 &&
            y > Math.min(other.y1, other.y2) + .5 && y < Math.max(other.y1, other.y2) - .5) {
          crossings.add(other.x1);
        }
      }
      const xs = [...crossings].sort((a, b) => a - b);
      const humps = [];
      for (const [index, x] of xs.entries()) {
        const limit = Math.min(6, .46 * (x - (xs[index - 1] ?? left)), .46 * ((xs[index + 1] ?? right) - x));
        if (limit < 1) continue;
        const above = bridgeClearance(line, x, limit, -1, horizontal, bridges);
        const below = bridgeClearance(line, x, limit, 1, horizontal, bridges);
        const radius = Math.max(above, below);
        humps.push(radius >= 2.25 ? { x, radius, direction: above >= below ? -1 : 1 }
          : { x, radius: Math.min(3, limit), direction: 0 });
      }
      if (humps.length) bridges.set(line, humps);
    }
    return bridges;
  }

  function build(diagram, board, parts, signalLanes, endpoint) {
    const lines = [];
    const junctions = [];
    const resistors = [];
    const nets = new Map();
    const points = [];
    const groundLabels = [];
    const warnings = [...(diagram.warnings ?? [])];
    let count = 0;
    let groundCount = 0;
    function path(net, color, positions, target = null) {
      points.push(...positions);
      for (let i = 1; i < positions.length; ++i) {
        const [x1, y1] = positions[i - 1];
        const [x2, y2] = positions[i];
        if (x1 !== x2 || y1 !== y2) lines.push({ net, target, color, x1, y1, x2, y2 });
      }
    }
    const groups = new Map();
    for (const [from, to] of diagram.connections) {
      const a = endpoint(from);
      const b = endpoint(to);
      if (!a || !b) {
        warnings.push('Unavailable terminal ' + (!a ? from : to));
        continue;
      }
      count += 1;
      if (!groups.has(from)) groups.set(from, []);
      groups.get(from).push({ to, pin: b, resistance: diagram.series?.[to] });
    }
    for (const [from, destinations] of groups) {
      const lane = signalLanes.tracks.get(from);
      if (!lane) continue;
      nets.set(from, { from, targets: destinations.map(item => item.to), ground: false });
      const ys = destinations.map(item => item.pin.y);
      const minY = Math.min(lane.y, ...ys);
      const maxY = Math.max(lane.y, ...ys);
      path(from, 'signal', lane.lead);
      path(from, 'signal', [[lane.x, minY], [lane.x, maxY]]);
      if (lane.y > minY && lane.y < maxY) junctions.push([lane.x, lane.y, 'signal', from]);
      for (const { to, pin, resistance } of destinations) {
        if (pin.y > minY && pin.y < maxY) junctions.push([lane.x, pin.y, 'signal', from]);
        if (resistance !== undefined) {
          const center = pin.x - 42;
          path(from, 'signal', [[lane.x, pin.y], [center - 15, pin.y]], to);
          path(from, 'signal', [[center + 15, pin.y], [pin.x, pin.y]], to);
          resistors.push({ x: center, y: pin.y, resistance, net: from, target: to });
          points.push([center - 30, pin.y - 24], [center + 30, pin.y + 6]);
        } else {
          path(from, 'signal', [[lane.x, pin.y], [pin.x, pin.y]], to);
        }
      }
    }
    let nextRail = Math.max(...parts.map(part => part.right)) + 31;
    let topShelf = Math.min(...parts.map(part => part.top), ...signalLanes.rows) - 32;
    let bottomShelf = Math.max(...parts.map(part => part.bottom), ...signalLanes.rows) + 32;
    let leftGround = signalLanes.leftExit - spacing;
    let rightGround = board.right + 13;
    for (const group of diagram.grounds) {
      const source = endpoint(group.source);
      const sinks = group.sinks.map(target => ({ target, pin: endpoint(target) })).filter(sink => sink.pin);
      if (!source || !sinks.length) continue;
      groundCount += sinks.length;
      const net = group.source;
      nets.set(net, { from: group.source, targets: sinks.map(sink => sink.target), ground: true });
      const railX = nextRail;
      nextRail += spacing;
      const shelf = source.side === 'top' ? topShelf : bottomShelf;
      if (source.side === 'top') topShelf -= spacing;
      else bottomShelf += spacing;
      const lead = [[source.x, source.y]];
      let x = source.x;
      if (source.side === 'left') {
        x = leftGround;
        leftGround -= spacing;
        lead.push([x, source.y]);
      } else if (source.side === 'right') {
        x = rightGround;
        rightGround += spacing;
        lead.push([x, source.y]);
      }
      lead.push([x, shelf], [railX, shelf]);
      path(net, 'ground', lead);
      path(net, 'ground', [[railX, Math.min(shelf, ...sinks.map(sink => sink.pin.y))],
        [railX, Math.max(shelf, ...sinks.map(sink => sink.pin.y))]]);
      for (const { target, pin } of sinks) {
        path(net, 'ground', [[pin.x, pin.y], [railX, pin.y]], target);
        junctions.push([railX, pin.y, 'ground', net]);
      }
      groundLabels.push([railX, shelf, net]);
      points.push([railX + 36, shelf + 12]);
    }
    const bridges = crosses(lines);
    return { lines, junctions, resistors, nets, points, warnings, count, groundCount, groundLabels, bridges };
  }

  function ohms(resistance) {
    if (resistance >= 1_000_000) return (resistance / 1_000_000) + ' MΩ';
    if (resistance >= 1_000) return (resistance / 1000) + ' kΩ';
    return resistance + ' Ω';
  }

  function resistorPoints(x, y) {
    const points = [[x - 15, y]];
    for (let i = 1; i <= 7; ++i) points.push([x - 15 + i * 3.75, y + (i % 2 ? -5 : 5)]);
    points.push([x + 15, y]);
    return points;
  }

  function segmentDistance(x, y, x1, y1, x2, y2) {
    const dx = x2 - x1;
    const dy = y2 - y1;
    const squared = dx * dx + dy * dy;
    const progress = squared ? Math.min(1, Math.max(0, ((x - x1) * dx + (y - y1) * dy) / squared)) : 0;
    return Math.hypot(x - (x1 + dx * progress), y - (y1 + dy * progress));
  }

  function horizontalDistance(x, y, line, humps) {
    const centerY = line.y1;
    let start = Math.min(line.x1, line.x2);
    let closest = Infinity;
    for (const bridge of humps) {
      const left = bridge.x - bridge.radius;
      const right = bridge.x + bridge.radius;
      closest = Math.min(closest, segmentDistance(x, y, start, centerY, left, centerY));
      if (bridge.direction && (y - centerY) * bridge.direction >= 0) {
        closest = Math.min(closest, Math.abs(Math.hypot(x - bridge.x, y - centerY) - bridge.radius));
      }
      start = right;
    }
    return Math.min(closest, segmentDistance(x, y, start, centerY, Math.max(line.x1, line.x2), centerY));
  }

  function hitTest(routes, x, y, tolerance) {
    let nearest = null;
    let distance = tolerance;
    for (const line of routes.lines) {
      const humps = routes.bridges.get(line);
      const score = humps ? horizontalDistance(x, y, line, humps)
        : segmentDistance(x, y, line.x1, line.y1, line.x2, line.y2);
      if (score < distance || (score === distance && line.target && !nearest?.target)) {
        distance = score;
        nearest = line;
      }
    }
    for (const resistor of routes.resistors) {
      const points = resistorPoints(resistor.x, resistor.y);
      for (let i = 1; i < points.length; ++i) {
        const score = segmentDistance(x, y, ...points[i - 1], ...points[i]);
        if (score < distance) {
          distance = score;
          nearest = resistor;
        }
      }
    }
    return nearest ? { net: nearest.net, target: nearest.target } : null;
  }

  function arc(context, { x, radius, direction }, y) {
    context.arc(x, y, radius, Math.PI, direction < 0 ? 2 * Math.PI : 0, direction > 0);
  }

  function paint(context, routes, theme, scale, activeNet = null) {
    const color = value => value === 'ground' ? theme.ground : theme.accent;
    const lineWidth = Math.max(1.9, 1.45 / scale);
    const opacity = net => activeNet && net !== activeNet ? .25 : 1;
    context.save();
    context.lineCap = 'round';
    context.lineJoin = 'round';
    // The perpendicular leg is drawn first. The curved overpass has its own outline.
    const lines = [...routes.lines.filter(line => line.x1 === line.x2),
      ...routes.lines.filter(line => line.y1 === line.y2)];
    for (const line of lines) {
      const humps = routes.bridges.get(line);
      const width = line.net === activeNet ? lineWidth * 1.45 : lineWidth;
      context.globalAlpha = opacity(line.net);
      if (humps) {
        const y = line.y1;
        // Outline the arcs only so their halos do not erase nearby straight runs.
        context.beginPath();
        for (const bridge of humps) {
          if (!bridge.direction) continue;
          context.moveTo(bridge.x - bridge.radius, y);
          arc(context, bridge, y);
        }
        context.strokeStyle = theme.paper;
        context.lineWidth = width + 2.2;
        context.stroke();
        context.beginPath();
        context.moveTo(Math.min(line.x1, line.x2), y);
        for (const bridge of humps) {
          context.lineTo(bridge.x - bridge.radius, y);
          if (bridge.direction) arc(context, bridge, y);
          else context.moveTo(bridge.x + bridge.radius, y);
        }
        context.lineTo(Math.max(line.x1, line.x2), y);
      } else {
        context.beginPath();
        context.moveTo(line.x1, line.y1);
        context.lineTo(line.x2, line.y2);
      }
      context.lineWidth = width;
      context.strokeStyle = color(line.color);
      context.stroke();
    }
    for (const [x, y, value, net] of routes.junctions) {
      context.globalAlpha = opacity(net);
      context.beginPath();
      context.arc(x, y, Math.max(2.6, 1.8 / scale), 0, 2 * Math.PI);
      context.fillStyle = color(value);
      context.fill();
    }
    context.font = '650 11px system-ui, sans-serif';
    context.textAlign = 'center';
    for (const { x, y, resistance, net } of routes.resistors) {
      context.globalAlpha = opacity(net);
      context.beginPath();
      const points = resistorPoints(x, y);
      context.moveTo(...points[0]);
      for (const point of points.slice(1)) context.lineTo(...point);
      context.lineWidth = net === activeNet ? lineWidth * 1.45 : lineWidth;
      context.strokeStyle = theme.accent;
      context.stroke();
      context.fillStyle = theme.ink;
      context.fillText(ohms(resistance), x, y - 9);
    }
    for (const [x, y, net] of routes.groundLabels) {
      context.globalAlpha = opacity(net);
      context.fillStyle = theme.ground;
      context.textAlign = 'left';
      context.fillText('GND', x + 5, y + 4);
    }
    context.restore();
  }

  return { lanes, crosses, build, paint, hitTest, ohms };
})();
