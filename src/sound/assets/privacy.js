/* The way back from the privacy page: to the night it was opened from (?from=YYYY-MM-DD, a real date), else as the page has it, to the front page. */
(() => {
  const back = document.getElementById('back');
  const found = /^\?from=(\d{4})-(\d{2})-(\d{2})$/.exec(location.search);
  if (!back || !found) return;
  const [year, month, day] = found.slice(1).map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (year < 1000 || date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return;
  // Only the parts of the date go into the page, written the way the night pages write it.
  const months = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const two = (value) => String(value).padStart(2, '0');
  back.href = '/' + year + '-' + two(month) + '-' + two(day) + '/';
  back.textContent = 'Back to ' + day + ' ' + months[month - 1] + ' ' + year;
})();
