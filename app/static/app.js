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
let analyzedItems = [];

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
  analyzedItems = data.items || [];
  const items = (data.items || [])
    .map((item, index) => {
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
          <div class="search-actions" aria-label="Product search options">
            <button type="button" class="search-trigger is-primary" data-item-index="${index}" data-bucket="best_fit">Best Fit</button>
            <button type="button" class="search-trigger" data-item-index="${index}" data-bucket="similar">Similar</button>
            <button type="button" class="search-trigger" data-item-index="${index}" data-bucket="related">Related</button>
          </div>
          <div id="search-${index}" class="search-panel hidden"></div>
        </article>
      `;
    })
    .join("");

  results.innerHTML = `
    <div class="summary">
      <strong>${analyzedItems.length} item(s)</strong>
      <p>${escapeHtml(data.outfit_vibe || "")}</p>
      <div class="meta">${(data.palette || []).map(chip).join("")}</div>
    </div>
    ${items}
    <details class="raw-details">
      <summary>Raw JSON</summary>
      <pre class="raw">${escapeHtml(JSON.stringify(data, null, 2))}</pre>
    </details>
  `;
  results.classList.remove("hidden");
}

results.addEventListener("click", async (event) => {
  const button = event.target.closest(".search-trigger");
  if (!button) return;

  const index = Number(button.dataset.itemIndex);
  const bucket = button.dataset.bucket;
  const panel = document.getElementById(`search-${index}`);
  const item = analyzedItems[index];
  if (!panel || !item) return;

  button.disabled = true;
  panel.classList.remove("hidden");
  button.textContent = "Searching…";

  try {
    const request = {
      item,
      hint: hintInput.value.trim(),
      bucket,
      image_url: "",
      image_base64: "",
    };
    if (bucket === "best_fit") {
      request.image_base64 = await cropItemToDataUrl(
        fileInput.files[0],
        item.bounding_box,
      );
      renderCropPreview(panel, request.image_base64, item.subcategory);
    }
    const response = await fetch("/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || "Search failed");
    }
    renderSearchGroup(panel, {
      heading: bucketLabels[data.bucket],
      bucket: data.bucket,
      queryUsed: data.query_used,
      items: data.results,
    });
  } catch (error) {
    renderSearchError(panel, bucket, error.message);
  } finally {
    button.disabled = false;
    button.textContent = bucketLabels[bucket];
  }
});

results.addEventListener("error", (event) => {
  if (!event.target.matches(".product-card img")) return;
  const media = event.target.closest(".product-media");
  event.target.remove();
  media.classList.add("is-placeholder");
}, true);

function formatPrice(price, currency = "USD") {
  if (price == null) return "";
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: currency || "USD",
    }).format(price);
  } catch {
    return `${currency || "USD"} ${price}`;
  }
}

function loadImageFile(file) {
  if (!file) return Promise.reject(new Error("Select the source photo again for Best Fit."));
  return new Promise((resolve, reject) => {
    const sourceUrl = URL.createObjectURL(file);
    const image = new Image();
    image.onload = () => {
      URL.revokeObjectURL(sourceUrl);
      resolve(image);
    };
    image.onerror = () => {
      URL.revokeObjectURL(sourceUrl);
      reject(new Error("Could not read the source photo."));
    };
    image.src = sourceUrl;
  });
}

async function cropItemToDataUrl(file, boundingBox) {
  if (!boundingBox) {
    throw new Error("Re-analyze the photo to enable an item-specific Best Fit search.");
  }

  const image = await loadImageFile(file);
  const padding = 0.12;
  const left = Math.max(0, boundingBox.x - boundingBox.width * padding);
  const top = Math.max(0, boundingBox.y - boundingBox.height * padding);
  const right = Math.min(1, boundingBox.x + boundingBox.width * (1 + padding));
  const bottom = Math.min(1, boundingBox.y + boundingBox.height * (1 + padding));
  const sourceX = Math.round(left * image.naturalWidth);
  const sourceY = Math.round(top * image.naturalHeight);
  const sourceWidth = Math.max(1, Math.round((right - left) * image.naturalWidth));
  const sourceHeight = Math.max(1, Math.round((bottom - top) * image.naturalHeight));
  const longestSide = Math.max(sourceWidth, sourceHeight);
  const shortestSide = Math.min(sourceWidth, sourceHeight);
  const scale = Math.min(1200 / longestSide, Math.max(1, 256 / shortestSide));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(sourceWidth * scale));
  canvas.height = Math.max(1, Math.round(sourceHeight * scale));
  canvas.getContext("2d").drawImage(
    image,
    sourceX,
    sourceY,
    sourceWidth,
    sourceHeight,
    0,
    0,
    canvas.width,
    canvas.height,
  );
  return canvas.toDataURL("image/jpeg", 0.88);
}

function ProductCard({
  title,
  url,
  thumbnail = null,
  price = null,
  currency = "USD",
  merchant = "",
}) {
  const media = thumbnail
    ? `<div class="product-media"><img src="${escapeHtml(thumbnail)}" alt="" loading="lazy" /></div>`
    : "";
  const formattedPrice = formatPrice(price, currency);
  const cardClass = thumbnail || price != null ? "product-card" : "product-card is-link-only";

  return `
    <article class="${cardClass}">
      ${media}
      <div class="product-copy">
        <a class="product-title" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(title)}</a>
        ${formattedPrice ? `<strong class="product-price">${escapeHtml(formattedPrice)}</strong>` : ""}
        ${merchant ? `<span class="product-merchant">${escapeHtml(merchant)}</span>` : ""}
      </div>
    </article>
  `;
}

function ResultGroup({ heading, bucket, queryUsed = "", items }) {
  const cards = items.map(ProductCard).join("");
  return `
    <section class="search-group" data-bucket="${escapeHtml(bucket)}">
      <h4>${escapeHtml(heading)}</h4>
      ${queryUsed ? `<p class="query-used">Compared with: ${escapeHtml(queryUsed)}</p>` : ""}
      ${cards ? `<div class="product-grid">${cards}</div>` : '<p class="empty-group">No results in this group</p>'}
    </section>
  `;
}

function renderCropPreview(panel, imageUrl, itemName) {
  const existing = panel.querySelector(".search-crop");
  const markup = `
    <figure class="search-crop">
      <img src="${escapeHtml(imageUrl)}" alt="Crop sent to Google Lens for ${escapeHtml(itemName)}" />
      <figcaption>Image used for Best Fit</figcaption>
    </figure>
  `;
  if (existing) {
    existing.outerHTML = markup;
  } else {
    panel.insertAdjacentHTML("afterbegin", markup);
  }
}

const bucketLabels = {
  best_fit: "Best Fit",
  similar: "Similar",
  related: "Related",
};

function renderSearchGroup(panel, group) {
  const existing = panel.querySelector(`[data-bucket="${group.bucket}"]`);
  const markup = ResultGroup(group);
  if (existing) {
    existing.outerHTML = markup;
  } else {
    panel.insertAdjacentHTML("beforeend", markup);
  }
}

function renderSearchError(panel, bucket, message) {
  const existing = panel.querySelector(`[data-bucket="${bucket}"]`);
  const markup = `<p class="search-error" data-bucket="${escapeHtml(bucket)}">${escapeHtml(message)}</p>`;
  if (existing) {
    existing.outerHTML = markup;
  } else {
    panel.insertAdjacentHTML("beforeend", markup);
  }
}
