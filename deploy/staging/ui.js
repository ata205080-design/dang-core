const form = document.querySelector('#test');
const result = document.querySelector('#result');
form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = form.querySelector('button');
  const message = form.querySelector('input').value.trim();
  if (!message) return;
  button.disabled = true;
  result.textContent = 'در حال بررسی…';
  try {
    const response = await fetch('/v1/customer/demo-store/chat', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message}), cache: 'no-store',
    });
    if (!response.ok) throw new Error('test failed');
    result.textContent = (await response.json()).text;
  } catch {
    result.textContent = 'سرویس آزمایشی پاسخ نداد.';
  } finally {
    button.disabled = false;
  }
});
