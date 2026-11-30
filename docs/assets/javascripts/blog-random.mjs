document.addEventListener("click", (event) => {
  const link = event.target.closest?.("[data-blog-random]");
  if (!link) return;

  const choices = JSON.parse(link.dataset.blogRandom);
  // Set the destination before Material handles the link in the bubble phase.
  link.href = choices[Math.floor(Math.random() * choices.length)];
}, { capture: true });
