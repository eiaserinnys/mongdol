const root = document.documentElement;
const roundness = document.querySelector('#roundness');
const weight = document.querySelector('#weight');
const hero = document.querySelector('#hero-text');
const loading = document.querySelector('#font-loading');
const error = document.querySelector('#font-error');
let fullFontReady = false;
let fullFontLoading = false;
let animation;

function setAxis(input, property, output) {
  root.style.setProperty(property, input.value);
  document.querySelector(output).value = input.value;
}

function resizeHero() {
  hero.style.height = 'auto';
  hero.style.height = `${hero.scrollHeight}px`;
}

roundness.addEventListener('input', () => {
  cancelAnimationFrame(animation);
  setAxis(roundness, '--round', '#round-value');
});
weight.addEventListener('input', () => setAxis(weight, '--weight', '#weight-value'));
hero.addEventListener('input', resizeHero);
window.addEventListener('resize', resizeHero);

async function loadFullFont() {
  if (fullFontReady || fullFontLoading) return;
  fullFontLoading = true;
  loading.hidden = false;
  error.hidden = true;
  try {
    const face = new FontFace('MongdolFull', "url('fonts/MongdolVariable.woff2') format('woff2')", {weight: '45 930'});
    await face.load();
    document.fonts.add(face);
    fullFontReady = true;
    hero.dataset.font = 'ready';
    resizeHero();
  } catch {
    error.hidden = false;
  } finally {
    loading.hidden = true;
    fullFontLoading = false;
  }
}
hero.addEventListener('focus', loadFullFont);
document.querySelector('#retry-font').addEventListener('click', async () => {
  await loadFullFont();
  if (fullFontReady) hero.focus();
});

const copyButton = document.querySelector('#copy-css');
copyButton.addEventListener('click', async () => {
  const status = document.querySelector('#copy-status');
  try {
    await navigator.clipboard.writeText(document.querySelector('#css-code').textContent);
    status.textContent = '복사했어요.';
  } catch {
    status.textContent = '복사하지 못했어요. 코드를 선택해 복사하세요.';
  }
});

if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
  const start = performance.now();
  const animate = now => {
    const progress = Math.min((now - start) / 1600, 1);
    roundness.value = Math.round(100 * (1 - (1 - progress) ** 3));
    setAxis(roundness, '--round', '#round-value');
    if (progress < 1) animation = requestAnimationFrame(animate);
  };
  roundness.value = 0;
  setAxis(roundness, '--round', '#round-value');
  animation = requestAnimationFrame(animate);
}
resizeHero();
document.fonts.ready.then(resizeHero);
