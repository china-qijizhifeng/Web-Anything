document.querySelectorAll('[data-carousel]').forEach(root => {
  const buttons = root.querySelectorAll('[data-select]');
  const slides = root.querySelectorAll('[data-slide]');
  buttons.forEach((button, index) => button.addEventListener('click', () => {
    slides.forEach((slide, i) => slide.hidden = i !== index);
    buttons.forEach((item, i) => item.setAttribute('aria-pressed', String(i === index)));
  }));
});

document.querySelectorAll('[data-save]').forEach(button => {
  const key = 'bili:' + button.dataset.save;
  function render() {
    const saved = localStorage.getItem(key) === '1';
    button.setAttribute('aria-pressed', String(saved));
    button.textContent = saved ? button.dataset.on : button.dataset.off;
  }
  button.onclick = () => {
    localStorage.setItem(key, localStorage.getItem(key) === '1' ? '0' : '1');
    render();
  };
  render();
});
