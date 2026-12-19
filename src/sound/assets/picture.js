/* The photograph, the finished plate in its place when the photograph does not come, and the night's own ground when neither comes. */
(() => {
  const root = document.documentElement, $ = (selector) => document.querySelector(selector);
  const photograph = $('figure img');
  let plate = null;
  const arrived = () => photograph.complete && photograph.naturalWidth;
  // Neither picture comes: the figure keeps its place and its ground, and nothing in it looks broken.
  const none = () => {
    if (arrived() || root.dataset.photo === 'plate') return;
    // A figure with no picture is a plain box of the picture's shape, on the night's ground: no broken-picture sign, no alternative text.
    const blank = document.createElement('div');
    blank.className = 'blank';
    photograph.replaceWith(blank);
    root.dataset.photo = 'none';
    root.dataset.space = 'whole';
  };
  // The plate loads first and then takes the place, so that the words never leave before it is there.
  const usePlate = () => {
    if (plate) return;
    plate = document.importNode($('.still').content, true).firstElementChild;
    const image = plate.querySelector('img');
    image.addEventListener('load', () => {
      if (arrived()) return;
      photograph.replaceWith(plate);
      root.dataset.photo = 'plate';
      root.dataset.space = 'whole';
    }, {once: true});
    image.addEventListener('error', none, {once: true});
  };
  const watch = () => {
    if (photograph.complete && !photograph.naturalWidth) usePlate(); else photograph.addEventListener('error', usePlate);
    // An address that never answers, or stops halfway, raises no error.
    setTimeout(() => { if (!photograph.naturalWidth) usePlate(); }, 5000);
    setTimeout(() => { if (!photograph.complete) usePlate(); }, 12000);
  };
  // While a drawing stands in its place the photograph is not asked for, so nothing is wrong when it does not come.
  if (root.dataset.layout === 'drawn') document.addEventListener('photograph', watch, {once: true}); else watch();
})();
