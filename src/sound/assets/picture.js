/* The photograph, and the finished plate in its place when the photograph does not come. */
(() => {
  const root = document.documentElement, $ = (selector) => document.querySelector(selector);
  const photograph = $('figure img');
  let plate = null;
  // The plate loads first and then takes the place, so that the words never leave before it is there.
  const usePlate = () => {
    if (plate) return;
    plate = document.importNode($('.still').content, true).firstElementChild;
    plate.querySelector('img').addEventListener('load', () => {
      if (photograph.complete && photograph.naturalWidth) return;
      photograph.replaceWith(plate);
      root.dataset.photo = 'plate';
    }, {once: true});
  };
  if (photograph.complete && !photograph.naturalWidth) usePlate(); else photograph.addEventListener('error', usePlate);
  // An address that never answers, or stops halfway, raises no error.
  setTimeout(() => { if (!photograph.naturalWidth) usePlate(); }, 5000);
  setTimeout(() => { if (!photograph.complete) usePlate(); }, 12000);
})();
