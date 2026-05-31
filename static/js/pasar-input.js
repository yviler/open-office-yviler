(() => {
  const sheetBody = document.getElementById("sheet-body");
  const pasarForm = document.getElementById("pasar-form");
  const addRowBtn = document.getElementById("add-row-btn");
  const clearAllBtn = document.getElementById("clear-all-btn");
  const itemSuggestions = document.getElementById("item-suggestions");
  const totalAmountEl = document.getElementById("total-amount");
  const totalItemsEl = document.getElementById("total-items");
  const apiPriceValue = document.getElementById("api-price-value");
  const apiPriceItem = document.getElementById("api-price-item");
  const apiPriceStatus = document.getElementById("api-price-status");
  const apiPriceNote = document.getElementById("api-price-note");
  const apiPriceRow = document.getElementById("api-price-row");
  const apiHistoryList = document.getElementById("api-price-history");
  const apiHistoryEmpty = document.getElementById("api-history-empty");
  const errorBanner = document.getElementById("validation-errors");
  const errorList = document.getElementById("error-list");

  if (!sheetBody || !pasarForm) return;

  const MIN_ROWS = 5;
  const PRICE_API = "/api/pasar/price";
  const ITEM_API = "/api/pasar/items";

  const initialRows = (() => {
    const el = document.getElementById("pasar-initial-rows");
    if (!el) return [];
    try {
      const parsed = JSON.parse(el.textContent || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  })();

  let activeRow = null;
  const priceCache = new Map();

  const debounce = (fn, ms = 250) => {
    let t;
    return (...args) => {
      clearTimeout(t);
      t = setTimeout(() => fn(...args), ms);
    };
  };

  function parseQty(value) {
    const raw = (value || "").toString().trim();
    if (!raw) return 0;
    if (raw.includes(",") && raw.includes(".")) {
      return parseFloat(raw.replace(/\./g, "").replace(",", ".")) || 0;
    }
    return parseFloat(raw.replace(",", ".")) || 0;
  }

  function parseMoney(value) {
    const raw = (value || "").toString().trim();
    if (!raw) return 0;
    return parseFloat(raw.replace(/,/g, "")) || 0;
  }

  const fetchSuggestions = debounce(async (term) => {
    if (!term || term.length < 2) return;
    try {
      const res = await fetch(`${ITEM_API}?q=${encodeURIComponent(term)}`);
      if (!res.ok) return;
      const data = await res.json();
      itemSuggestions.innerHTML = "";
      (data || []).forEach((item) => {
        const opt = document.createElement("option");
        opt.value = item.name;
        if (item.unit_default) opt.dataset.unit = item.unit_default;
        itemSuggestions.appendChild(opt);
      });
    } catch (err) {
      console.warn("Autocomplete fetch failed", err);
    }
  }, 250);

  function safeNumber(value) {
    if (value === null || value === undefined) return null;
    const num = typeof value === "number" ? value : Number(value);
    return Number.isFinite(num) ? num : null;
  }

  function formatIDR(n) {
    if (isNaN(n)) return "Rp0";
    return new Intl.NumberFormat("id-ID", {
      style: "currency",
      currency: "IDR",
      maximumFractionDigits: 0,
    }).format(n);
  }

  function getRowIndex(row) {
    const cell = row?.querySelector(".cell-idx");
    const parsed = cell ? parseInt(cell.textContent, 10) : NaN;
    return Number.isNaN(parsed) ? null : parsed;
  }

  function renderHistory(history = [], state = "idle") {
    if (!apiHistoryList || !apiHistoryEmpty) return;
    apiHistoryList.innerHTML = "";
    const hasData = Array.isArray(history) && history.length > 0;

    const showEmpty = (text) => {
      apiHistoryEmpty.textContent = text;
      apiHistoryEmpty.style.display = "block";
    };

    if (state === "loading") return showEmpty("Mengambil riwayat harga...");
    if (state === "error") return showEmpty("Tidak bisa memuat riwayat.");
    if (
      !hasData ||
      state === "idle" ||
      state === "prompt" ||
      state === "notfound"
    )
      return showEmpty("Belum ada data harga untuk item ini.");

    history.slice(0, 10).forEach((val, idx) => {
      const priceVal = safeNumber(val);
      if (priceVal === null) return;
      const chip = document.createElement("div");
      chip.className = "api-history-chip";
      chip.textContent = `#${idx + 1} ${formatIDR(priceVal)}`;
      apiHistoryList.appendChild(chip);
    });

    if (!apiHistoryList.children.length) {
      apiHistoryEmpty.textContent = "Belum ada data harga untuk item ini.";
      apiHistoryEmpty.style.display = "block";
    } else {
      apiHistoryEmpty.style.display = "none";
    }
  }

  function updatePricePanel({
    state = "idle",
    itemName = "",
    price = null,
    rowIndex = null,
    history = [],
  } = {}) {
    if (apiPriceRow) {
      apiPriceRow.textContent = rowIndex ? `Baris ${rowIndex}` : "Pilih baris";
    }
    if (apiPriceItem) {
      apiPriceItem.textContent = itemName || "Belum ada item dipilih";
    }
    if (apiPriceStatus) {
      apiPriceStatus.dataset.state = state;
      const statusText =
        {
          idle: "Menunggu",
          loading: "Mengambil harga...",
          ready: "Harga ditemukan",
          notfound: "Belum ada data",
          error: "Gagal memuat",
          prompt: "Ketik 2+ huruf",
        }[state] || "Menunggu";
      apiPriceStatus.textContent = statusText;
    }
    if (apiPriceValue) {
      if (state === "ready" && price !== null) {
        apiPriceValue.textContent = formatIDR(price);
      } else {
        apiPriceValue.textContent = "-";
      }
    }
    if (apiPriceNote) {
      let note = "Pilih salah satu baris lalu isi nama barang.";
      if (state === "loading") {
        note = `Mengambil harga untuk "${itemName}".`;
      } else if (state === "ready") {
        note = `Harga rata-rata historis untuk "${itemName}".`;
      } else if (state === "notfound") {
        note = `Belum ada data harga untuk "${itemName}".`;
      } else if (state === "error") {
        note = "Tidak bisa mengambil harga. Coba lagi.";
      } else if (state === "prompt") {
        note = "Ketik minimal 2 huruf untuk mencari harga.";
      } else if (!itemName) {
        note = "Isi nama barang di baris yang dipilih.";
      }
      apiPriceNote.textContent = note;
    }
    renderHistory(history, state);
  }

  function setActiveRow(row) {
    if (activeRow === row) return;
    if (activeRow) activeRow.classList.remove("row-active");
    activeRow = row || null;
    if (activeRow) {
      activeRow.classList.add("row-active");
      requestPriceForRow(activeRow);
    } else {
      updatePricePanel({ state: "idle" });
    }
  }

  function requestPriceForRow(row) {
    if (!row) {
      updatePricePanel({ state: "idle" });
      return;
    }
    const itemName = (row.querySelector(".item-input")?.value || "").trim();
    const rowIndex = getRowIndex(row);
    if (!itemName) {
      updatePricePanel({ state: "idle", rowIndex });
      return;
    }
    if (itemName.length < 2) {
      updatePricePanel({ state: "prompt", itemName, rowIndex });
      return;
    }
    const cacheKey = itemName.toLowerCase();
    if (priceCache.has(cacheKey)) {
      const cached = priceCache.get(cacheKey) || {};
      const price = cached.price ?? null;
      const history = cached.history || [];
      const hasHistory = Array.isArray(history) && history.length > 0;
      const noData = !hasHistory && (price === null || price === 0);
      if (noData) {
        updatePricePanel({ state: "notfound", itemName, rowIndex, history });
      } else {
        updatePricePanel({
          state: "ready",
          itemName,
          price,
          rowIndex,
          history,
        });
      }
      return;
    }
    updatePricePanel({ state: "loading", itemName, rowIndex });
    fetchPriceForRow(row, itemName, rowIndex, cacheKey);
  }

  async function fetchPriceForRow(row, itemName, rowIndex, cacheKey) {
    try {
      const res = await fetch(
        `${PRICE_API}?item=${encodeURIComponent(itemName)}`
      );
      if (!res.ok) throw new Error("Response not ok");
      const data = await res.json();
      const price = safeNumber(data?.mean_price);
      const history = Array.isArray(data?.past_10_price)
        ? data.past_10_price
            .map((val) => safeNumber(val))
            .filter((val) => val !== null)
        : [];
      priceCache.set(cacheKey, { price, history });
      const stillSameItem =
        (row.querySelector(".item-input")?.value || "").trim() === itemName;
      if (row !== activeRow || !stillSameItem) return;
      const hasHistory = history.length > 0;
      const noData = !hasHistory && (price === null || price === 0);
      if (noData) {
        updatePricePanel({ state: "notfound", itemName, rowIndex, history });
        return;
      }
      updatePricePanel({
        state: "ready",
        itemName,
        price,
        rowIndex,
        history,
      });
    } catch (err) {
      console.warn("Price lookup failed", err);
      if (row === activeRow) {
        updatePricePanel({ state: "error", itemName, rowIndex });
      }
    }
  }

  const triggerPriceLookup = debounce((row) => requestPriceForRow(row), 300);

  function buildRow(defaults = {}) {
    const idx = sheetBody.querySelectorAll(".sheet-row").length + 1;
    const row = document.createElement("div");
    row.className = "sheet-row";
    row.innerHTML = `
      <div class="cell-idx">${idx}</div>
      <div class="cell-item">
        <input class="input item-input" name="item_name" list="item-suggestions" placeholder="Ketik nama" value="${
          defaults.name || ""
        }" autocomplete="off" />
      </div>
      <div class="cell-unit">
        <input class="input unit-input" name="unit" placeholder="Satuan" value="${
          defaults.unit || ""
        }" />
      </div>
      <div class="cell-qty">
        <input class="input qty-input" name="qty" type="text" inputmode="decimal" value="${
          defaults.qty || ""
        }" />
      </div>
      <div class="cell-price">
        <input class="input price-input" name="price" type="text" inputmode="decimal" data-money="true" value="${
          defaults.price || ""
        }" />
      </div>
      <div class="cell-desc">
        <input class="input desc-input" name="note" placeholder="Catatan/grup" value="${
          defaults.note || ""
        }" />
      </div>
      <div class="cell-actions row-actions">
        <button class="button button-secondary remove-row" type="button">Hapus</button>
      </div>
    `;
    const itemInput = row.querySelector(".item-input");
    const unitInput = row.querySelector(".unit-input");
    const qtyInput = row.querySelector(".qty-input");
    const priceInput = row.querySelector(".price-input");
    const descInput = row.querySelector(".desc-input");
    const markActive = () => setActiveRow(row);
    row.addEventListener("click", markActive);
    [itemInput, unitInput, qtyInput, priceInput, descInput].forEach((el) => {
      if (el) {
        el.addEventListener("focus", markActive);
      }
    });
    itemInput.addEventListener("input", (e) => {
      fetchSuggestions(e.target.value);
      if (activeRow !== row) markActive();
      triggerPriceLookup(row);
    });
    itemInput.addEventListener("change", () => {
      const opt = itemSuggestions.querySelector(
        `option[value="${CSS.escape(itemInput.value)}"]`
      );
      if (opt && opt.dataset.unit) {
        unitInput.value = opt.dataset.unit;
      }
      triggerPriceLookup(row);
    });
    [qtyInput, priceInput].forEach((el) => {
      el.addEventListener("input", updateTotals);
    });
    row.querySelector(".remove-row").addEventListener("click", () => {
      const rowWasActive = activeRow === row;
      row.remove();
      ensureRows(MIN_ROWS);
      updateRowNumbers();
      updateTotals();
      if (rowWasActive) {
        setActiveRow(sheetBody.querySelector(".sheet-row"));
      }
    });
    return row;
  }

  function ensureRows(minCount = 1) {
    const current = sheetBody.querySelectorAll(".sheet-row").length;
    for (let i = current; i < minCount; i += 1) {
      sheetBody.appendChild(buildRow());
    }
    updateRowNumbers();
  }

  function updateRowNumbers() {
    sheetBody.querySelectorAll(".sheet-row").forEach((row, i) => {
      const cell = row.querySelector(".cell-idx");
      if (cell) cell.textContent = i + 1;
    });
  }

  function updateTotals() {
    let total = 0;
    let items = 0;
    sheetBody.querySelectorAll(".sheet-row").forEach((row) => {
      const qty = parseQty(row.querySelector(".qty-input")?.value || "0");
      const price = parseMoney(
        row.querySelector(".price-input")?.value || "0"
      );
      if (!isNaN(qty) && !isNaN(price)) {
        total += qty * price;
        if (qty > 0 || price > 0) items += 1;
      }
    });
    if (totalAmountEl) totalAmountEl.textContent = formatIDR(total);
    if (totalItemsEl) totalItemsEl.textContent = items;
  }

  addRowBtn.addEventListener("click", () => {
    const newRow = buildRow();
    sheetBody.appendChild(newRow);
    updateRowNumbers();
    setActiveRow(newRow);
    updateTotals();
    newRow.querySelector(".item-input")?.focus();
  });

  clearAllBtn.addEventListener("click", () => {
    sheetBody.innerHTML = "";
    ensureRows(MIN_ROWS);
    updateTotals();
    setActiveRow(sheetBody.querySelector(".sheet-row"));
  });

  // Client-side validation: if any cell is filled, require the full row.
  pasarForm.addEventListener("submit", (e) => {
    const submitter = e.submitter || document.activeElement;
    const isDraftSubmit = submitter?.id === "save-draft-btn";

    let valid = true;
    if (errorList) errorList.innerHTML = "";
    if (errorBanner) errorBanner.style.display = "none";

    if (isDraftSubmit) return;

    const rows = Array.from(sheetBody.querySelectorAll(".sheet-row"));
    rows.forEach((row, idx) => {
      row.classList.remove("row-error");
      const name = row.querySelector(".item-input")?.value.trim() || "";
      const unit = row.querySelector(".unit-input")?.value.trim() || "";
      const qty = row.querySelector(".qty-input")?.value.trim() || "";
      const price = row.querySelector(".price-input")?.value.trim() || "";
      const note = row.querySelector(".desc-input")?.value.trim() || "";
      const anyFilled = name || unit || qty || price || note;
      if (!anyFilled) return;
      if (!name || !unit || !qty || !price) {
        valid = false;
        row.classList.add("row-error");
        if (errorList) {
          const li = document.createElement("li");
          li.textContent = `Baris ${
            idx + 1
          }: isi Nama, Satuan, Qty, dan Harga.`;
          errorList.appendChild(li);
        }
      }
    });
    if (!valid) {
      e.preventDefault();
      if (errorBanner) {
        errorBanner.style.display = "block";
        errorBanner.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    }
  });

  // seed from server rows if present, else empty rows
  if (initialRows && initialRows.length) {
    initialRows.forEach((r) => {
      // r expected as [name, unit, qty, price, note]; coerce undefined to ""
      const [name, unit, qty, price, note] = r;
      sheetBody.appendChild(
        buildRow({
          name: name || "",
          unit: unit || "",
          qty: qty ?? "",
          price: price ?? "",
          note: note || "",
        })
      );
    });
    ensureRows(MIN_ROWS);
  } else {
    ensureRows(MIN_ROWS);
  }
  updateTotals();
  setActiveRow(sheetBody.querySelector(".sheet-row"));
})();
