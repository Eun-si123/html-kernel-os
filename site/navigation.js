(() => {
  const menu = document.querySelector('.menu');
  const header = menu.closest('header');
  const toggle = open => menu.setAttribute('aria-expanded', String(open));
  menu.hidden = false;
  menu.addEventListener('click', event => {
    const opening = menu.getAttribute('aria-expanded') === 'false';
    toggle(opening);
    if (opening && event.detail === 0) header.querySelector('.nav a').focus();
  });
  document.addEventListener('click', event => {
    if (!menu.contains(event.target)) toggle(false);
    const link = event.target.closest('a');
    if (link?.hash && link.hash === location.hash) revealPanel();
  });
  header.addEventListener('focusout', event => {
    if (!header.contains(event.relatedTarget)) toggle(false);
  });
  header.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu.getAttribute('aria-expanded') === 'true') {
      toggle(false);
      menu.focus();
    }
  });

  // Wait for the grammar module to register its lazy toggle listener.
  function revealPanel() {
    const panel = document.getElementById(location.hash.slice(1));
    if (panel instanceof HTMLDetailsElement) panel.open = true;
  }
  window.addEventListener('hashchange', revealPanel);
  document.addEventListener('DOMContentLoaded', revealPanel);
})();
