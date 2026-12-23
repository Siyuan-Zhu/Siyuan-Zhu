/* The way back from the privacy page: to the night it was opened from (?from=YYYY-MM-DD, a real date), else as the page has it, to the front page.
   With the mark of that night's icon (&icon=, as in its file's name) the tab shows it. */
(() => {
  const back = document.getElementById('back');
  const found = /^\?from=(\d{4})-(\d{2})-(\d{2})(?:&icon=([0-9a-f]{10}))?$/.exec(location.search);
  if (!back || !found) return;
  const [year, month, day] = found.slice(1, 4).map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (year < 1000 || date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return;
  // Only the parts of the date go into the page, written the way the night pages write it.
  const months = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const two = (value) => String(value).padStart(2, '0');
  back.href = '/' + year + '-' + two(month) + '-' + two(day) + '/';
  back.textContent = 'Back to ' + day + ' ' + months[month - 1] + ' ' + year;
  if (!found[4]) return;
  // The page has the front page's icon, which stays when the night's own is gone.
  const icon = new Image();
  icon.onload = () => {
    document.querySelectorAll('link[rel="icon"], link[rel="apple-touch-icon"]').forEach((link) => link.remove());
    document.head.append(Object.assign(document.createElement('link'), {rel: 'icon', type: 'image/png', href: icon.src}));
  };
  icon.src = back.getAttribute('href') + 'tab-64.' + found[4] + '.png';
})();
