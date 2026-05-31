(() => {
  const sheetBody = document.getElementById("sheet-body");
  const form = document.getElementById("cashier-form");
  const addRowBtn = document.getElementById("add-row-btn");
  const clearAllBtn = document.getElementById("clear-all-btn");
  const purchaseDateInput = document.getElementById("purchase_date");
  const totalAmountEl = document.getElementById("total-amount");
  const remainingCashEl = document.getElementById("remaining-cash");
  const cashBalanceEl = document.getElementById("cash-balance");
  const errorBanner = document.getElementById("validation-errors");
  const errorList = document.getElementById("error-list");

  if (!sheetBody || !form) return;

  const MIN_ROWS = 5;

  const initialRows = (() => {
    const el = document.getElementById("cashier-initial-rows");
    if (!el) return [];
    try {
      const parsed = JSON.parse(el.textContent || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  })();

  function parseMoney(value) {
    const raw = (value || "").toString().trim();
    if (!raw) return 0;
    return parseFloat(raw.replace(/,/g, "")) || 0;
  }

  function formatIDR(n) {
    if (isNaN(n)) return "Rp0";
    return new Intl.NumberFormat("id-ID", {
      style: "currency",
      currency: "IDR",
      maximumFractionDigits: 0,
    }).format(n);
  }

  function updateRowNumbers() {
    sheetBody.querySelectorAll(".sheet-row").forEach((row, i) => {
      const cell = row.querySelector(".cell-idx");
      if (cell) cell.textContent = i + 1;
    });
  }

  function buildRow(defaults = {}) {
    const idx = sheetBody.querySelectorAll(".sheet-row").length + 1;
    const locked = Boolean(defaults.locked);
    const carryoverNote = defaults.carryover_note || "";
    const row = document.createElement("div");
    row.className = "sheet-row";
    row.innerHTML = `
      <div class="cell-idx">${idx}</div>
      <div class="cell-item">
        <input class="input title-input" name="title" placeholder="Judul" value="${
          defaults.title || ""
        }" ${locked ? "readonly" : ""} />
      </div>
      <div class="cell-desc">
        <input class="input desc-input" name="description" placeholder="Deskripsi" value="${
          defaults.description || ""
        }" ${locked ? "readonly" : ""} />
      </div>
      <div class="cell-price">
        <input class="input amount-input" name="amount" type="text" inputmode="decimal" data-money="true" value="${
          defaults.amount || ""
        }" ${locked ? "readonly" : ""} />
      </div>
      <div class="cell-actions row-actions">
        <button class="button button-secondary remove-row" type="button" ${
          locked ? "disabled" : ""
        }>Hapus</button>
      </div>
      <input type="hidden" name="is_carryover" value="${locked ? "1" : "0"}" />
      <input type="hidden" name="carryover_note" value="${carryoverNote}" />
    `;

    const amountInput = row.querySelector(".amount-input");
    if (amountInput) {
      amountInput.addEventListener("input", updateTotals);
    }

    const removeBtn = row.querySelector(".remove-row");
    if (removeBtn) {
      removeBtn.addEventListener("click", () => {
        row.remove();
        ensureRows(MIN_ROWS);
        updateRowNumbers();
        updateTotals();
      });
    }

    if (locked) {
      row.classList.add("row-locked");
    }

    return row;
  }

  function ensureRows(minCount = 1) {
    const current = sheetBody.querySelectorAll(".sheet-row").length;
    for (let i = current; i < minCount; i += 1) {
      sheetBody.appendChild(buildRow());
    }
    updateRowNumbers();
  }

  function updateTotals() {
    let total = 0;
    sheetBody.querySelectorAll(".sheet-row").forEach((row) => {
      const amount = parseMoney(
        row.querySelector(".amount-input")?.value || "0"
      );
      if (!isNaN(amount)) {
        total += amount;
      }
    });
    if (totalAmountEl) totalAmountEl.textContent = formatIDR(total);

    const cashBalance = parseMoney(cashBalanceEl?.dataset.cashBalance || "0");
    const existingTotal = parseMoney(
      remainingCashEl?.dataset.existingTotal || "0"
    );
    const remaining = cashBalance - existingTotal - total;
    if (remainingCashEl) {
      remainingCashEl.textContent = formatIDR(remaining);
    }
  }

  function hasRowData() {
    return Array.from(sheetBody.querySelectorAll(".sheet-row")).some((row) => {
      const title = row.querySelector(".title-input")?.value.trim() || "";
      const desc = row.querySelector(".desc-input")?.value.trim() || "";
      const amount = row.querySelector(".amount-input")?.value.trim() || "";
      return title || desc || amount;
    });
  }

  function refreshForDate(value) {
    if (!value) return;
    const action = form.getAttribute("action") || window.location.pathname;
    const url = new URL(action, window.location.origin);
    url.searchParams.set("purchase_date", value);
    window.location.assign(url.toString());
  }

  addRowBtn.addEventListener("click", () => {
    const newRow = buildRow();
    sheetBody.appendChild(newRow);
    updateRowNumbers();
    updateTotals();
    newRow.querySelector(".title-input")?.focus();
  });

  clearAllBtn.addEventListener("click", () => {
    const lockedRows = Array.from(sheetBody.querySelectorAll(".row-locked"));
    sheetBody.innerHTML = "";
    lockedRows.forEach((row) => sheetBody.appendChild(row));
    ensureRows(MIN_ROWS);
    updateTotals();
  });

  if (purchaseDateInput) {
    const initialDateValue = purchaseDateInput.value;
    purchaseDateInput.addEventListener("change", () => {
      const nextValue = purchaseDateInput.value;
      if (!nextValue || nextValue === initialDateValue) return;
      if (hasRowData()) {
        const ok = window.confirm(
          "Ganti tanggal akan memuat ulang halaman dan menghapus input belum tersimpan. Lanjutkan?"
        );
        if (!ok) {
          purchaseDateInput.value = initialDateValue;
          return;
        }
      }
      refreshForDate(nextValue);
    });
  }

  form.addEventListener("submit", (e) => {
    let valid = true;
    if (errorList) errorList.innerHTML = "";
    if (errorBanner) errorBanner.style.display = "none";

    const rows = Array.from(sheetBody.querySelectorAll(".sheet-row"));
    rows.forEach((row, idx) => {
      row.classList.remove("row-error");
      const title = row.querySelector(".title-input")?.value.trim() || "";
      const desc = row.querySelector(".desc-input")?.value.trim() || "";
      const amount = row.querySelector(".amount-input")?.value.trim() || "";
      const anyFilled = title || desc || amount;
      if (!anyFilled) return;
      if (!title || !amount) {
        valid = false;
        row.classList.add("row-error");
        if (errorList) {
          const li = document.createElement("li");
          li.textContent = `Baris ${idx + 1}: isi Judul dan Jumlah.`;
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

  if (initialRows && initialRows.length) {
    initialRows.forEach((row) => {
      sheetBody.appendChild(buildRow(row));
    });
    ensureRows(MIN_ROWS);
  } else {
    ensureRows(MIN_ROWS);
  }

  updateTotals();
})();
