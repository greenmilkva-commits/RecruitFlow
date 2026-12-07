'use strict';
document.querySelector('.mobile-menu')?.addEventListener('click', function () {
  const opened = document.body.classList.toggle('menu-open');
  this.setAttribute('aria-expanded', String(opened));
});
document.querySelectorAll('[data-confirm]').forEach(form => {
  form.addEventListener('submit', event => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});
document.querySelectorAll('[data-back]').forEach(button => {
  button.addEventListener('click', () => history.length > 1 ? history.back() : location.assign('/'));
});
