// A line chart of one percentage over the last few minutes.

const HEIGHT = 150;
const PAD = { top: 10, right: 10, bottom: 24, left: 44 };

const clock = new Intl.DateTimeFormat([], { timeStyle: 'medium' });

function element(name, attributes = {}) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

function html(name, className, text = '') {
  const node = document.createElement(name);
  node.className = className;
  node.textContent = text;
  return node;
}

export class Chart {
  /**
   * @param section where to put the chart
   * @param {{title: string, field: string, window: number, gap: number}} options
   *   field: the property of a point to draw; window: the time shown, in ms;
   *   gap: points further apart than this, in ms, are not joined
   */
  constructor(section, options) {
    Object.assign(this, options);
    this.points = [];
    this.picked = null; // the point under the pointer or chosen with the arrow keys
    this.described = null; // the point that the tip describes

    this.value = html('span', 'value');
    this.detail = html('span', 'detail');
    const heading = html('div', 'heading');
    heading.append(html('h2', '', this.title), this.value, this.detail);

    this.svg = element('svg', { height: HEIGHT, tabindex: 0, role: 'group' });
    this.grid = element('g', { class: 'grid' });
    this.area = element('path', { class: 'area' });
    this.line = element('path', { class: 'line' });
    this.cross = element('line', { class: 'cross', y1: PAD.top, y2: HEIGHT - PAD.bottom });
    this.dot = element('circle', { class: 'dot', r: 5 });
    this.svg.append(this.grid, this.area, this.line, this.cross, this.dot);

    this.tip = html('p', 'tip');
    this.tip.setAttribute('role', 'status');
    const plot = html('div', 'plot');
    plot.append(this.svg, this.tip);
    section.append(heading, plot);

    this.svg.addEventListener('pointermove', (event) => {
      this.pick(this.nearest(event.offsetX));
    });
    this.svg.addEventListener('pointerleave', () => this.pick(null));
    this.svg.addEventListener('blur', () => this.pick(null));
    this.svg.addEventListener('keydown', (event) => this.move(event));
    new ResizeObserver(() => {
      this.width = plot.clientWidth;
      this.draw();
    }).observe(plot);
  }

  /** Show these points, oldest first, each with a `time` in ms. */
  show(points, detail) {
    this.points = points;
    this.detail.textContent = detail;
    if (!points.includes(this.picked)) this.picked = null;
    this.draw();
  }

  x(time) {
    const end = this.points.at(-1).time;
    const width = this.width - PAD.left - PAD.right;
    return PAD.left + width * (1 - (end - time) / this.window);
  }

  y(percent) {
    return PAD.top + (HEIGHT - PAD.top - PAD.bottom) * (1 - percent / 100);
  }

  nearest(x) {
    const distance = (point) => Math.abs(this.x(point.time) - x);
    return this.points.reduce((a, b) => (distance(b) < distance(a) ? b : a), this.points[0]);
  }

  move(event) {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!step || !this.points.length) return;
    event.preventDefault();
    const from = this.picked ? this.points.indexOf(this.picked) : this.points.length - 1;
    this.pick(this.points[Math.min(Math.max(from + step, 0), this.points.length - 1)]);
  }

  pick(point) {
    this.picked = point ?? null;
    this.draw();
  }

  draw() {
    if (!this.points.length || !this.width) return;
    const last = this.points.at(-1);
    const percents = this.points.map((point) => point[this.field]);
    const average = percents.reduce((a, b) => a + b) / percents.length;

    this.value.textContent = `${Math.round(last[this.field])}%`;
    this.svg.setAttribute('width', this.width);
    this.svg.setAttribute(
      'aria-label',
      `${this.title} over the last 5 minutes. Now ${Math.round(last[this.field])}%, ` +
        `average ${Math.round(average)}%, highest ${Math.round(Math.max(...percents))}%. ` +
        'Use the left and right arrow keys to read earlier values.',
    );

    this.drawGrid();
    this.drawLine();
    this.drawPicked(last);
  }

  drawGrid() {
    if (this.gridWidth === this.width) return;
    this.gridWidth = this.width;
    this.grid.replaceChildren();
    const right = this.width - PAD.right;
    for (const percent of [0, 50, 100]) {
      const y = this.y(percent);
      const label = element('text', { x: PAD.left - 8, y, 'text-anchor': 'end', dy: '0.35em' });
      label.textContent = `${percent}%`;
      this.grid.append(element('line', { x1: PAD.left, x2: right, y1: y, y2: y }), label);
    }
    const from = element('text', { x: PAD.left, y: HEIGHT - 4 });
    from.textContent = '5 min ago';
    const to = element('text', { x: right, y: HEIGHT - 4, 'text-anchor': 'end' });
    to.textContent = 'Now';
    this.grid.append(from, to);
  }

  drawLine() {
    const runs = [];
    let previous = null;
    for (const point of this.points) {
      // The page asks for nothing while it is hidden, which leaves holes.
      if (!previous || point.time - previous.time > this.gap) runs.push([]);
      runs.at(-1).push(point);
      previous = point;
    }

    const base = this.y(0);
    let line = '';
    let area = '';
    for (const run of runs) {
      const path = run
        .map((point) => `${this.x(point.time).toFixed(1)} ${this.y(point[this.field]).toFixed(1)}`)
        .join('L');
      line += `M${path}`;
      const start = this.x(run[0].time).toFixed(1);
      const end = this.x(run.at(-1).time).toFixed(1);
      area += `M${start} ${base}L${path}L${end} ${base}Z`;
    }
    this.line.setAttribute('d', line);
    this.area.setAttribute('d', area);
  }

  drawPicked(last) {
    const point = this.picked ?? last;
    const x = this.x(point.time);
    this.dot.setAttribute('cx', x);
    this.dot.setAttribute('cy', this.y(point[this.field]));
    this.cross.setAttribute('x1', x);
    this.cross.setAttribute('x2', x);
    this.cross.toggleAttribute('hidden', !this.picked);
    this.tip.hidden = !this.picked;
    // Only write changes, or a screen reader would repeat this with every new point.
    if (this.picked && this.picked !== this.described) {
      const strong = document.createElement('strong');
      strong.textContent = `${Math.round(point[this.field])}%`;
      this.tip.replaceChildren(strong, ` ${clock.format(point.time)}`);
    }
    this.described = this.picked;
    if (!this.picked) return;

    const half = this.tip.offsetWidth / 2;
    const left = Math.min(Math.max(x, PAD.left + half), this.width - PAD.right - half);
    this.tip.style.left = `${left}px`;
  }
}
