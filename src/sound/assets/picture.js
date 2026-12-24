/* The photograph, the finished plate in its place when the photograph does not come, and the night's own ground when neither comes. */
(() => {
  const root = document.documentElement, $ = (selector) => document.querySelector(selector);
  const photograph = $('figure img');
  let plate = null;
  const arrived = () => photograph.complete && photograph.naturalWidth;
  // Without the photograph the page is the plain one.
  const leave = () => { root.dataset.space = 'whole'; root.removeAttribute('data-alone'); root.removeAttribute('data-wait'); $('.alone')?.remove(); };
  // Neither picture comes: the figure keeps its place and its ground, and nothing in it looks broken.
  const none = () => {
    if (arrived() || root.dataset.photo === 'plate') return;
    // A figure with no picture is a plain box of the picture's shape, on the night's ground: no broken-picture sign, no alternative text.
    const blank = document.createElement('div');
    blank.className = 'blank';
    photograph.replaceWith(blank);
    root.dataset.photo = 'none';
    leave();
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
      leave();
    }, {once: true});
    image.addEventListener('error', none, {once: true});
  };
  const watch = () => {
    // The pages off the middle open with the photograph (space.css), so on a slow line that waits until the photograph is there.
    const come = () => root.removeAttribute('data-wait');
    root.toggleAttribute('data-wait', !photograph.complete);
    photograph.addEventListener('load', come);
    setTimeout(come, 5000);
    if (photograph.complete && !photograph.naturalWidth) usePlate(); else photograph.addEventListener('error', usePlate);
    // An address that never answers, or stops halfway, raises no error.
    setTimeout(() => { if (!photograph.naturalWidth) usePlate(); }, 5000);
    setTimeout(() => { if (!photograph.complete) usePlate(); }, 12000);
  };
  // Where the word lies on the photograph, a press on the photograph shows it alone; the next press, or Escape, brings the word back.
  const {space, place, layout} = root.dataset;
  const alone = () => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'alone';
    button.setAttribute('aria-label', 'Show the photograph without the word');
    const turn = (on) => { root.toggleAttribute('data-alone', on); button.setAttribute('aria-pressed', on); };
    // A short press on one spot counts. A hand that rested on the photograph or was drawn across it asked for nothing. The keyboard's press has no detail and always counts.
    let down = null;
    // In a very wide window the upright word stands beside the photograph, so a press on it has to be heard there. After leave() nothing answers.
    for (const pressed of space === 'spine' ? [button, $('.word')] : [button]) {
      pressed.addEventListener('pointerdown', ({clientX: x, clientY: y, timeStamp: at}) => { down = {x, y, at}; });
      pressed.addEventListener('click', ({detail, clientX, clientY, timeStamp}) => {
        const rested = detail && down && (timeStamp - down.at > 600 || Math.hypot(clientX - down.x, clientY - down.y) > 8);
        down = null;
        if (!rested && root.dataset.space === space) turn(!root.hasAttribute('data-alone'));
      });
    }
    document.addEventListener('keydown', (event) => { if (event.key === 'Escape') turn(false); });
    turn(false);
    $('figure').append(button);
  };
  if (layout !== 'drawn' && (['corner', 'spine', 'room', 'window'].includes(space) || place === 'on')) alone();
  // While a drawing stands in its place the photograph is not asked for, so nothing is wrong when it does not come.
  if (root.dataset.layout === 'drawn') document.addEventListener('photograph', watch, {once: true}); else watch();
})();
