const roundness = document.querySelector('#roundness');
const weight = document.querySelector('#weight');
const tryText = document.querySelector('#try-text');
const loading = document.querySelector('#font-loading');
const hint = document.querySelector('#font-hint');
const progress = document.querySelector('#font-progress');
const percent = document.querySelector('#font-percent');
const error = document.querySelector('#font-error');
let fullFontReady = false;
let fullFontLoading = false;

function setAxis(input, property, output) {
  tryText.style.setProperty(property, input.value);
  document.querySelector(output).value = input.value;
}

roundness.addEventListener('input', () => setAxis(roundness, '--round', '#round-value'));
weight.addEventListener('input', () => setAxis(weight, '--weight', '#weight-value'));

async function loadFullFont() {
  if (fullFontReady || fullFontLoading) return;
  fullFontLoading = true;
  hint.hidden = true;
  loading.hidden = false;
  error.hidden = true;
  progress.removeAttribute('value');
  percent.textContent = '';
  try {
    const response = await fetch('fonts/MongdolVariable.woff2');
    if (!response.ok) throw new Error('Font download failed');
    const total = Number(response.headers.get('Content-Length'));
    const reader = response.body.getReader();
    const chunks = [];
    let received = 0;
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      chunks.push(value);
      received += value.byteLength;
      if (total > 0) {
        progress.max = total;
        progress.value = received;
        percent.textContent = `${Math.round(received / total * 100)}%`;
      }
    }
    const bytes = await new Blob(chunks).arrayBuffer();
    const face = new FontFace('MongdolFull', bytes, {weight: '45 930'});
    await face.load();
    document.fonts.add(face);
    fullFontReady = true;
    tryText.dataset.font = 'ready';
  } catch {
    error.hidden = false;
  } finally {
    loading.hidden = true;
    hint.hidden = !error.hidden;
    fullFontLoading = false;
  }
}
tryText.addEventListener('focus', loadFullFont);
tryText.addEventListener('input', loadFullFont);
document.querySelector('#retry-font').addEventListener('click', async () => {
  await loadFullFont();
  if (fullFontReady) tryText.focus();
});

document.querySelectorAll('.glyph').forEach(glyph => {
  let touchStart;
  glyph.addEventListener('touchstart', event => {
    const touch = event.changedTouches[0];
    touchStart = {x: touch.clientX, y: touch.clientY};
  }, {passive: true});
  glyph.addEventListener('touchend', event => {
    const touch = event.changedTouches[0];
    if (touchStart && Math.hypot(touch.clientX - touchStart.x, touch.clientY - touchStart.y) < 10) {
      event.preventDefault();
      glyph.click();
    }
    touchStart = null;
  });
  glyph.addEventListener('touchcancel', () => { touchStart = null; });
  glyph.addEventListener('click', () => {
    glyph.setAttribute('aria-pressed', glyph.getAttribute('aria-pressed') === 'true' ? 'false' : 'true');
    glyph.dataset.toggled = 'true';
  });
  glyph.addEventListener('blur', () => delete glyph.dataset.toggled);
  glyph.addEventListener('pointerleave', () => delete glyph.dataset.toggled);
});

const copyButton = document.querySelector('#copy-css');
const copyError = document.querySelector('#copy-error');
let copyTimer;
copyButton.addEventListener('click', async () => {
  clearTimeout(copyTimer);
  copyError.hidden = true;
  try {
    await navigator.clipboard.writeText(document.querySelector('#css-code').textContent);
    copyButton.textContent = '복사됨';
    copyButton.setAttribute('aria-label', '복사됨');
  } catch {
    copyButton.textContent = '복사 실패';
    copyButton.setAttribute('aria-label', '복사 실패');
    copyError.hidden = false;
  }
  copyTimer = setTimeout(() => {
    copyButton.textContent = '복사';
    copyButton.setAttribute('aria-label', 'CSS 복사');
    copyError.hidden = true;
  }, 2500);
});

const shorts = document.querySelector('.shorts');
const shortsDialog = document.querySelector('.shorts-dialog');
const shortsVideo = shortsDialog.querySelector('video');
const shortsClose = shortsDialog.querySelector('.shorts-close');
const shortsError = shortsDialog.querySelector('.shorts-error');

shorts.addEventListener('click', event => {
  event.preventDefault();
  if (shortsVideo.error) shortsVideo.load();
  shortsVideo.hidden = false;
  shortsError.hidden = true;
  shortsVideo.currentTime = 0;
  shortsVideo.muted = false;
  shortsDialog.showModal();
  shortsClose.focus();
  shortsVideo.play().catch(() => {});
});
shortsVideo.addEventListener('error', () => {
  shortsVideo.hidden = true;
  shortsError.hidden = false;
});
shortsClose.addEventListener('click', () => shortsDialog.close());
shortsDialog.addEventListener('click', event => {
  const bounds = shortsDialog.getBoundingClientRect();
  if (event.target === shortsDialog && (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom)) shortsDialog.close();
});
shortsDialog.addEventListener('close', () => {
  shortsVideo.pause();
  shorts.focus();
});
