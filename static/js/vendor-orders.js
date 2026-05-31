(() => {
  const rows = document.getElementById("orderRows");
  const template = document.getElementById("orderRowTemplate");
  const addRowBtn = document.getElementById("addRow");
  const suggestionsList = document.getElementById("vendor-item-suggestions");

  if (!rows || !template || !addRowBtn) return;

  const ITEM_API = "/api/vendor/items";
  const itemCache = new Map();
  let activeItemInput = null;
  let lastFetchToken = 0;

  const debounce = (fn, ms = 250) => {
    let t;
    return (...args) => {
      clearTimeout(t);
      t = setTimeout(() => fn(...args), ms);
    };
  };

  const getRow = (el) => el?.closest("tr");

  const findPreviousVendor = (row) => {
    let prev = row?.previousElementSibling;
    while (prev) {
      const vendorSelect = prev.querySelector(".vendor-select");
      if (vendorSelect && vendorSelect.value) return vendorSelect.value;
      prev = prev.previousElementSibling;
    }
    return "";
  };

  const ensureVendor = (row) => {
    if (!row) return;
    const vendorSelect = row.querySelector(".vendor-select");
    if (!vendorSelect || vendorSelect.value) return;
    const prevVendor = findPreviousVendor(row);
    if (prevVendor) vendorSelect.value = prevVendor;
  };

  const updateSuggestionList = (items) => {
    if (!suggestionsList) return;
    suggestionsList.innerHTML = "";
    (items || []).forEach((item) => {
      if (!item || !item.name) return;
      const opt = document.createElement("option");
      opt.value = item.name;
      if (item.unit_default) opt.dataset.unit = item.unit_default;
      if (item.default_price !== null && item.default_price !== undefined) {
        opt.dataset.price = item.default_price;
      }
      suggestionsList.appendChild(opt);
    });
  };

  const cacheItems = (vendorId, items) => {
    if (!vendorId) return;
    const key = String(vendorId);
    let vendorMap = itemCache.get(key);
    if (!vendorMap) {
      vendorMap = new Map();
      itemCache.set(key, vendorMap);
    }
    (items || []).forEach((item) => {
      if (!item || !item.name) return;
      vendorMap.set(item.name.toLowerCase(), item);
    });
  };

  const fetchItems = debounce(async (vendorId, term) => {
    if (!vendorId) return;
    const query = (term || "").trim();
    const token = ++lastFetchToken;
    try {
      const url = new URL(ITEM_API, window.location.origin);
      if (query) url.searchParams.set("q", query);
      url.searchParams.set("vendor_id", vendorId);
      const res = await fetch(url.toString());
      if (!res.ok) return;
      const data = await res.json();
      if (token !== lastFetchToken) return;
      cacheItems(vendorId, data);
      updateSuggestionList(data);
    } catch (err) {
      console.warn("Vendor item fetch failed", err);
    }
  }, 250);

  const applyItemDetails = (row, name) => {
    const vendorId = row?.querySelector(".vendor-select")?.value;
    if (!vendorId || !name) return;
    const vendorMap = itemCache.get(String(vendorId));
    if (!vendorMap) return;
    const item = vendorMap.get(name.toLowerCase());
    if (!item) return;

    const unitInput = row.querySelector(".unit-input");
    const priceInput = row.querySelector(".price-input");

    if (unitInput && item.unit_default) unitInput.value = item.unit_default;
    if (priceInput && item.default_price !== null && item.default_price !== undefined) {
      priceInput.value = item.default_price;
    }
  };

  addRowBtn.addEventListener("click", () => {
    const clone = template.content.cloneNode(true);
    rows.appendChild(clone);
    const newRow = rows.lastElementChild;
    ensureVendor(newRow);
  });

  rows.addEventListener("focusin", (event) => {
    const row = getRow(event.target);
    ensureVendor(row);
    if (event.target.classList.contains("item-input")) {
      activeItemInput = event.target;
      const vendorId = row?.querySelector(".vendor-select")?.value;
      if (vendorId) fetchItems(vendorId, activeItemInput.value);
    }
  });

  rows.addEventListener("input", (event) => {
    if (!event.target.classList.contains("item-input")) return;
    const row = getRow(event.target);
    const vendorId = row?.querySelector(".vendor-select")?.value;
    if (!vendorId) return;
    activeItemInput = event.target;
    fetchItems(vendorId, event.target.value);
  });

  rows.addEventListener("change", (event) => {
    if (!event.target.classList.contains("item-input")) return;
    const row = getRow(event.target);
    applyItemDetails(row, event.target.value.trim());
  });

  rows.addEventListener("blur", (event) => {
    if (!event.target.classList.contains("item-input")) return;
    const row = getRow(event.target);
    applyItemDetails(row, event.target.value.trim());
  }, true);

  rows.addEventListener("change", (event) => {
    if (!event.target.classList.contains("vendor-select")) return;
    const row = getRow(event.target);
    const itemInput = row?.querySelector(".item-input");
    if (itemInput) fetchItems(event.target.value, itemInput.value);
  });
})();
