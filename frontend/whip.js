/* Декоративный кожаный кнут. Координаты заданы в масштабе пейзажа. */
const rest = {x: 521, y: 155};
const stepMs = 1000 / 120;
const linkLength = 8;
const links = 29;
const woven = 22;

function createRope() {
  const rope = Array.from({length: links + 1}, (_, index) => {
    const y = rest.y + index * linkLength;
    return {x: rest.x, y, lastX: rest.x, lastY: y};
  });
  coil(rope, 1);
  return rope;
}

// Первые два звена продолжают рукоять. Остальные образуют один виток
// с коротким свободным кончиком. При захвате форма остаётся начальным
// состоянием для расчёта движения, без принудительного удержания кольца.
function coil(rope, amount) {
  const turn = 2 * Math.PI / (woven - 2);
  for (let index = 3; index <= links; index++) {
    const direction = turn * (Math.min(index, woven + 1) - 2.5);
    const previous = rope[index - 1], point = rope[index];
    point.x += amount * (previous.x + linkLength * Math.sin(direction) - point.x);
    point.y += amount * (previous.y + linkLength * Math.cos(direction) - point.y);
    point.lastX += amount * (point.x - point.lastX);
    point.lastY += amount * (point.y - point.lastY);
  }
}

// Шаг Верле. Рукоять ведёт первые звенья, дальше волна распространяется
// за счёт инерции и сопротивления кожи изгибу. Тонкий конец гибче основания.
function advance(rope, grip, angle) {
  for (let index = 0; index <= links; index++) {
    const point = rope[index];
    const vx = (point.x - point.lastX) * .984;
    const vy = (point.y - point.lastY) * .984;
    point.lastX = point.x;
    point.lastY = point.y;
    if (index <= 2) {
      point.x = grip.x - Math.sin(angle) * index * linkLength;
      point.y = grip.y + Math.cos(angle) * index * linkLength;
    } else {
      point.x += vx;
      point.y += vy + .16;
    }
  }
  for (let index = 3; index < links; index++) {
    const point = rope[index], before = rope[index - 1], after = rope[index + 1];
    const stiffness = .19 - .15 * index / links;
    point.x += stiffness * (before.x + after.x - 2 * point.x);
    point.y += stiffness * (before.y + after.y - 2 * point.y);
  }
  // Распределяем натяжение, затем устраняем растяжение от рукояти к концу.
  for (let pass = 0; pass <= 10; pass++) {
    for (let index = 3; index <= links; index++) {
      const left = rope[index - 1], right = rope[index];
      const dx = right.x - left.x, dy = right.y - left.y;
      const distance = Math.hypot(dx, dy);
      if (!distance) continue;
      const correction = 1 - linkLength / distance;
      const share = index === 3 || pass === 10 ? 1 : .5;
      left.x += dx * correction * (1 - share);
      left.y += dy * correction * (1 - share);
      right.x -= dx * correction * share;
      right.y -= dy * correction * share;
    }
  }
}


function createHitMusic() {
  const song = new Audio(new URL('./ding-dong-chorus.mp3', import.meta.url));
  song.preload = 'auto';
  song.volume = .45;
  return {
    unlock() {
      if (!song.paused) return;
      song.muted = true;
      song.play().then(() => { song.pause(); song.currentTime = 0; song.muted = false; }).catch(() => { song.muted = false; });
    },
    play() {
      if (song.paused) song.play().catch(() => {});
    },
  };
}

// Один цикл для всего парка. Повторный удар продлевает ускорение той же машины.
function createBoosts(scene, dropNotes) {
  const turbineCount = scene.querySelectorAll('[data-turbine]').length;
  const active = new Map();
  let nextDrop = 0;

  function update(now) {
    for (const [target, {spin, until}] of active) {
      const remaining = Math.max(0, Math.min(1, (until - now) / 3000));
      spin.updatePlaybackRate(1 + 16 * remaining ** 2);
      if (!remaining || spin.playState === 'idle') active.delete(target);
    }
    if (active.size !== turbineCount) {
      nextDrop = 0;
    } else if (now >= nextDrop) {
      dropNotes(scene, nextDrop ? 5 : 24);
      nextDrop = now + 130;
    }
    if (active.size) requestAnimationFrame(update);
  }

  return function accelerate(target) {
    const spin = target.rotor.getAnimations().find(animation => animation.animationName === 'spin');
    target.ring.animate([{opacity: 1, r: '10px'}, {opacity: 0, r: '55px'}], {duration: 420});
    if (!spin) return;
    if (!active.size) requestAnimationFrame(update);
    active.set(target, {spin, until: performance.now() + 3000});
  };
}


// Проверяем весь путь за шаг, чтобы быстрый взмах не проскочил сквозь ротор.
function crosses(point, center, radius) {
  const dx = point.x - point.lastX, dy = point.y - point.lastY;
  const x = center.e - point.lastX, y = center.f - point.lastY;
  const projection = (x * dx + y * dy) / (dx * dx + dy * dy || 1);
  const t = Math.max(0, Math.min(1, projection));
  return Math.hypot(x - t * dx, y - t * dy) <= radius;
}

function checkHits(targets, tip, screenToScene, music, accelerate) {
  for (const target of targets) {
    const center = screenToScene.multiply(target.hub.getScreenCTM());
    const radius = 118 * Math.hypot(center.a, center.b);
    const base = screenToScene.multiply(target.hub.parentElement.getScreenCTM());
    const contact = tip.some(point => {
      if (crosses(point, center, radius)) return true;
      // Стойка продолжается ниже ометаемого лопастями круга.
      const dx = point.x - point.lastX;
      const t = dx ? Math.max(0, Math.min(1, (center.e - point.lastX) / dx)) : 1;
      const y = point.lastY + t * (point.y - point.lastY);
      return y > center.f && y <= base.f && Math.abs(point.lastX + t * dx - center.e) <= 9 * center.a;
    });
    if (contact && !target.touching) {
      music.play();
      accelerate(target);
    }
    target.touching = contact;
  }
}

export function mountWhip(scene, dropNotes) {
  const accelerate = createBoosts(scene, dropNotes);
  scene.insertAdjacentHTML('beforeend', `
    <svg class="whip" viewBox="0 0 1440 620" aria-hidden="true">
      <defs>
        <linearGradient id="leather">
          <stop stop-color="#161416"/><stop offset=".35" stop-color="#a66041"/>
          <stop offset=".72" stop-color="#592b20"/><stop offset="1" stop-color="#1b1212"/>
        </linearGradient>
        <pattern id="grip-braid" width="16" height="16" patternUnits="userSpaceOnUse">
          <path d="M0 0L8 8L0 16L-8 8Z M16 0L24 8L16 16L8 8Z" fill="#171517" stroke="#c18d62" stroke-width=".8"/>
          <path d="M0 1L7 8M9 8L16 1" stroke="#67544a"/>
        </pattern>
      </defs>
      <path class="suspension" stroke="#503729" stroke-width="2" fill="none"/>
      <circle cx="521" cy="65" r="5" stroke="#b87742" stroke-width="2" fill="#33241d"/>
      <g class="whip-control">
        <title>Зажмите рукоять и резко смените направление взмаха</title>
        <g class="tail" pointer-events="none">
          <path class="thread" stroke="#251e1d" stroke-width="3"/>
          <path transform="translate(-.65 0)" class="glint" stroke="#a78b78" stroke-width=".8"/>
          <path class="hide" fill="#211819" stroke="#b58158" stroke-width=".8"/>
          <path class="braid" fill="#934b32" stroke="#d19a68" stroke-width=".55"/>
          <path class="shade" fill="#53271d"/>
          <path class="knot" d="M-5 -5L-4 3L-9 10L0 5L8 10L4 2L5 -5Z" fill="#251b19" stroke="#946247"/>
        </g>
        <g class="grip">
          <rect x="-20" y="-94" width="40" height="108" fill="transparent"/>
          <path d="M-4 -57C-26 -102 26 -102 4 -57" stroke="#191618" stroke-width="5"/>
          <path d="M-5 -57C-27 -102 25 -102 3 -57" stroke="#aa805f" stroke-width="1.2"/>
          <rect x="-8" y="-60" width="16" height="65" rx="5" fill="url(#leather)" stroke="#2b1814" stroke-width="2"/>
          <rect x="-8" y="-60" width="16" height="65" rx="5" fill="url(#grip-braid)"/>
          <rect x="-10" y="-63" width="20" height="12" rx="5" fill="url(#leather)" stroke="#261b19"/>
          <path d="M-9 -60L8 -54M8 -60L-8 -54M-7 -3H7M-7 1H7" stroke="#211918" stroke-width="2.5"/>
        </g>
      </g>
    </svg>`);
  const layer = scene.querySelector('.whip');
  const control = layer.querySelector('.whip-control');
  const grip = control.querySelector('.grip');
  const suspension = layer.querySelector('.suspension');
  const thread = layer.querySelector('.thread'), glint = layer.querySelector('.glint');
  const hide = layer.querySelector('.hide'), braid = layer.querySelector('.braid');
  const shade = layer.querySelector('.shade'), knot = layer.querySelector('.knot');

  const targets = Array.from(scene.querySelectorAll('[data-turbine]'), turbine => {
    const hub = turbine.querySelector('.boost').parentElement;
    hub.insertAdjacentHTML('beforeend',
      '<circle opacity="0" fill="none" stroke="#ffce56" stroke-width="5" pointer-events="none"/>');
    return {hub, rotor: hub.querySelector('.rotor'), ring: hub.lastElementChild};
  });
  const music = createHitMusic();
  let rope = createRope();
  let pointer = null, frame = 0, previousTime = 0, releasedAt = 0;
  let goal = {...rest};

  let angle = 0;
  function draw() {
    const handle = rope[0];
    const wristX = handle.x + 90 * Math.sin(angle);
    const wristY = handle.y - 90 * Math.cos(angle);
    suspension.setAttribute('d', 'M521 65L' + wristX + ',' + wristY);
    grip.setAttribute('transform', 'translate(' + handle.x + ',' + handle.y + ') rotate(' + angle * 180 / Math.PI + ')');

    // Каждое ромбовидное звено ориентировано по касательной к шнуру.
    const left = [], right = [], centers = [];
    for (let index = 0; index <= woven; index++) {
      const point = rope[index], before = rope[Math.max(0, index - 1)], after = rope[index + 1];
      const direction = Math.atan2(after.y - before.y, after.x - before.x);
      const width = 6.8 - 4 * index / woven;
      const dx = Math.sin(direction) * width, dy = Math.cos(direction) * width;
      left.push([point.x - dx, point.y + dy]);
      right.push([point.x + dx, point.y - dy]);
      centers.push([point.x, point.y]);
      if (index === woven) {
        knot.setAttribute('transform', 'translate(' + centers[index] + ') rotate(' + (direction * 180 / Math.PI - 90) + ')');
      }
    }
    let diamonds = '', shadows = '';
    for (let index = 1; index < woven; index++) {
      const side = index % 2 ? left : right;
      const start = centers[index - 1], end = centers[index + 1];
      diamonds += 'M' + start + 'L' + side[index] + 'L' + end + 'L' + side[index - 1] + 'Z';
      shadows += 'M' + side[index] + 'L' + end + 'L' + centers[index] + 'Z';
    }
    hide.setAttribute('d', 'M' + left.concat(right.reverse()).join(' ') + 'Z');
    braid.setAttribute('d', diamonds);
    shade.setAttribute('d', shadows);
    const tip = 'M' + rope.slice(woven).map(point => [point.x, point.y]).join(' ');
    thread.setAttribute('d', tip);
    glint.setAttribute('d', tip);
  }


  function tick(now) {
    if (pointer === null && now - releasedAt > 1400) {
      angle = 0;
      rope = createRope();
      draw();
      frame = 0;
      return;
    }
    const inverse = layer.getScreenCTM().inverse();
    previousTime = Math.max(previousTime, now - 50);
    while (previousTime + stepMs <= now) {
      previousTime += stepMs;
      const current = rope[0];
      const follow = pointer === null ? .055 : .38;
      const dx = (goal.x - current.x) * follow, dy = (goal.y - current.y) * follow;
      // При торможении рукоять выравнивается, а хвост продолжает взмах.
      const tilt = pointer === null ? 0 : -Math.atan2(dx, 9 + Math.max(0, dy));
      angle += (tilt - angle) * .19;
      advance(rope, {x: current.x + dx, y: current.y + dy}, angle);
      if (pointer === null) {
        const progress = Math.max(0, Math.min(1, (previousTime - releasedAt - 400) / 850));
        coil(rope, progress ** 2);
      } else if (moved) {
        checkHits(targets, rope, inverse, music, accelerate);
      } else {
        // Без взмаха гасим боковое раскачивание при раскрытии кольца.
        for (const point of rope) {
          point.lastX += .12 * (point.x - point.lastX);
          point.x += .018 * (rope[0].x - point.x);
        }
      }
    }
    draw();
    frame = requestAnimationFrame(tick);
  }

  let offsetX = 0, offsetY = 0, moved = false;
  function aim(event) {
    const position = new DOMPoint(event.clientX, event.clientY).matrixTransform(layer.getScreenCTM().inverse());
    if (event.type === 'pointerdown') {
      offsetX = rope[0].x - position.x;
      offsetY = rope[0].y - position.y;
    }
    goal = {
      x: Math.max(12, Math.min(1428, position.x + offsetX)),
      y: Math.max(15, Math.min(605, position.y + offsetY)),
    };
  }
  control.addEventListener('pointerdown', event => {
    if (pointer !== null || !event.isPrimary || event.button !== 0) return;
    pointer = event.pointerId;
    moved = false;
    music.unlock();
    control.setPointerCapture(pointer);
    control.classList.add('dragging');
    for (const target of targets) target.touching = false;
    aim(event);
    if (!frame) {
      previousTime = performance.now();
      frame = requestAnimationFrame(tick);
    }
  });
  control.addEventListener('pointermove', event => {
    if (pointer !== event.pointerId) return;
    aim(event);
    if (Math.hypot(goal.x - rope[0].x, goal.y - rope[0].y) > 1) moved = true;
  });
  function release(event) {
    if (event.pointerId !== pointer) return;
    if (moved && event.type === 'pointerup') {
      aim(event);
      advance(rope, goal, angle);
      checkHits(targets, rope, layer.getScreenCTM().inverse(), music, accelerate);
    }
    pointer = null;
    releasedAt = performance.now();
    goal = {...rest};
    control.classList.remove('dragging');
  }
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
    control.addEventListener(type, release);
  }
  draw();
}
