document.addEventListener('change', (event) => {
  const input = event.target;
  if (input.matches('input[type=file][name=csv]') && input.files.length) {
    input.setCustomValidity(input.files[0].size > 2 * 1024 * 1024 ? 'Choose a CSV of 2 MiB or less.' : '');
    input.form.requestSubmit();
  }
});
