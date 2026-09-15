const form = document.getElementById("form");
const fileInput = document.getElementById("file");
const hintInput = document.getElementById("hint");
const filename = document.getElementById("filename");
const submit = document.getElementById("submit");
const statusEl = document.getElementById("status");
const results = document.getElementById("results");
const previewWrap = document.getElementById("preview-wrap");
const preview = document.getElementById("preview");
let previewUrl;

fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  filename.textContent = file ? file.name : "Choose a JPEG, PNG, or WebP image";
  if (previewUrl) {
    URL.revokeObjectURL(previewUrl);
    previewUrl = undefined;
  }
  if (!file) {
    previewWrap.classList.add("hidden");
    return;
  }
  previewUrl = URL.createObjectURL(file);
  preview.src = previewUrl;
  previewWrap.classList.remove("hidden");
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = fileInput.files[0];
  if (!file) return;

  submit.disabled = true;
  results.classList.add("hidden");
  results.innerHTML = "";
  statusEl.classList.remove("hidden");
  statusEl.textContent = "Analyzing outfit…";

  const body = new FormData();
  body.append("file", file);
  if (hintInput.value.trim()) {
    body.append("hint", hintInput.value.trim());
  }

  try {
    const response = await fetch("/analyze", { method: "POST", body });
    const responseText = await response.text();
    let data;
    try {
      data = JSON.parse(responseText);
    } catch {
      throw new Error(response.ok ? "Invalid server response" : "Analysis failed");
    }
    if (!response.ok) {
      throw new Error(data.detail || "Analysis failed");
    }
    statusEl.classList.add("hidden");
    render(data);
  } catch (error) {
    statusEl.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

function chip(text) {
  return `<span class="chip">${escapeHtml(text)}</span>`;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function render(data) {
  const items = (data.items || [])
    .map((item) => {
      const tags = [
        item.category,
        item.color_primary,
        item.pattern,
        item.fit,
        item.material_guess,
      ]
        .filter(Boolean)
        .map(chip)
        .join("");
      const extras = (item.visible_details || []).concat(item.style_tags || []).map(chip).join("");
      return `
        <article class="item">
          <h3>${escapeHtml(item.subcategory)}</h3>
          <div class="meta">${tags}${extras}</div>
          <p class="query">Search: ${escapeHtml(item.search_query)} · confidence ${item.confidence}</p>
        </article>
      `;
    })
    .join("");

  results.innerHTML = `
    <div class="summary">
      <strong>${data.item_count} item(s)</strong>
      <p>${escapeHtml(data.outfit_vibe || "")}</p>
      <div class="meta">${(data.palette || []).map(chip).join("")}</div>
    </div>
    ${items}
    <pre class="raw">${escapeHtml(JSON.stringify(data, null, 2))}</pre>
  `;
  results.classList.remove("hidden");
}
