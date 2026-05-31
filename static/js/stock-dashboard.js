(() => {
  const MENU_API = "/api/pos/menu";
  const MENU_ALL_API = "/api/pos/menu/all";

  const debounce = (fn, ms = 250) => {
    let t;
    return (...args) => {
      clearTimeout(t);
      t = setTimeout(() => fn(...args), ms);
    };
  };

  const wireMenuAutocomplete = (inputId, listId) => {
    const menuInput = document.getElementById(inputId);
    const menuList = document.getElementById(listId);
    if (!menuInput || !menuList) return;

    const fetchMenuSuggestions = debounce(async (term) => {
      const query = (term || "").trim();
      if (query.length < 2) {
        menuList.innerHTML = "";
        return;
      }
      try {
        const res = await fetch(`${MENU_API}?q=${encodeURIComponent(query)}`);
        if (!res.ok) return;
        const data = await res.json();
        if (!Array.isArray(data)) return;
        menuList.innerHTML = "";
        data.forEach((item) => {
          if (!item || !item.name) return;
          const opt = document.createElement("option");
          opt.value = item.name;
          menuList.appendChild(opt);
        });
      } catch (err) {
        console.warn("Menu autocomplete fetch failed", err);
      }
    }, 250);

    menuInput.addEventListener("input", (event) => {
      fetchMenuSuggestions(event.target.value);
    });
  };

  wireMenuAutocomplete("pos_item_name", "pos-menu-items");
  wireMenuAutocomplete("stock_menu_item_name", "stock-menu-items");

  // ── POS mapping table filter ──────────────────────────────────────────────
  const mappingTable = document.getElementById("pos-mapping-table");
  const mappingFilter = document.getElementById("pos-mapping-filter");
  const mappingCount = document.getElementById("pos-mapping-count");

  if (mappingTable && mappingFilter) {
    const rows = Array.from(mappingTable.querySelectorAll("tbody tr"));
    const total = rows.length;

    const updateFilter = () => {
      const term = (mappingFilter.value || "").trim().toLowerCase();
      let visible = 0;
      rows.forEach((row) => {
        const haystack = (row.dataset.search || row.textContent || "").toLowerCase();
        const show = !term || haystack.includes(term);
        row.style.display = show ? "" : "none";
        if (show) visible += 1;
      });
      if (mappingCount) {
        mappingCount.textContent = term
          ? `${visible} / ${total} item`
          : `${total} item`;
      }
    };

    mappingFilter.addEventListener("input", updateFilter);
    updateFilter();
  }

  // ── Stock Item Wizard ─────────────────────────────────────────────────────
  const overlay = document.getElementById("stock-wizard-overlay");
  if (!overlay) return;

  const openBtn = document.getElementById("open-stock-wizard");
  const closeBtn = document.getElementById("close-stock-wizard");

  // Wizard state
  let wState = { name: "", unit: "", note: "", step: 1 };
  let editItemId = null;
  let allPOSItems = null; // null = not yet loaded
  // {pos_item_name: grams_string}  — only for checked items
  const selectedItems = {};

  const isWeightUnit = (u) => ["kg", "kilogram", "kilo", "g", "gram", "ons"].includes((u || "").toLowerCase());

  // Derive category from item name (first word)
  const getCategory = (name) => {
    const first = (name || "").trim().split(/\s+/)[0];
    return first || name;
  };

  // Step indicator
  const updateStepDots = (step) => {
    document.querySelectorAll(".wizard-dot").forEach((dot) => {
      const s = parseInt(dot.dataset.step, 10);
      if (s < step) {
        dot.style.background = "#16a34a";
        dot.style.color = "#fff";
        dot.textContent = "✓";
      } else if (s === step) {
        dot.style.background = "#2563eb";
        dot.style.color = "#fff";
        dot.textContent = s;
      } else {
        dot.style.background = "#e5e7eb";
        dot.style.color = "#9ca3af";
        dot.textContent = s;
      }
    });
    const l1 = document.getElementById("wizard-line-1");
    const l2 = document.getElementById("wizard-line-2");
    if (l1) l1.style.background = step > 1 ? "#16a34a" : "#e5e7eb";
    if (l2) l2.style.background = step > 2 ? "#16a34a" : "#e5e7eb";
  };

  const showStep = (n) => {
    wState.step = n;
    [1, 2, 3].forEach((i) => {
      const el = document.getElementById(`wizard-step-${i}`);
      if (el) el.style.display = i === n ? "" : "none";
    });
    updateStepDots(n);
    if (n === 3) ensurePOSItemsLoaded();
  };

  const openWizard = () => {
    editItemId = null;
    wState = { name: "", unit: "", note: "", step: 1 };
    Object.keys(selectedItems).forEach((k) => delete selectedItems[k]);
    const nameInput = document.getElementById("wiz-name");
    if (nameInput) nameInput.value = "";
    const noteInput = document.getElementById("wiz-note");
    if (noteInput) noteInput.value = "";
    clearUnitSelection();
    const titleEl = document.getElementById("wiz-title-action");
    if (titleEl) titleEl.textContent = "Tambah";
    overlay.style.display = "block";
    showStep(1);
    if (nameInput) nameInput.focus();
  };

  const openEditWizard = (itemId, name, unit, note) => {
    editItemId = itemId;
    wState = { name, unit, note, step: 1 };
    Object.keys(selectedItems).forEach((k) => delete selectedItems[k]);

    // Pre-populate existing POS mappings
    const allMappings = window._stockPosMappings || [];
    allMappings.forEach((m) => {
      if (m.stock_group === name) {
        const grams = m.estimated_grams_per_menu_unit;
        selectedItems[m.pos_item_name] = grams != null ? String(grams) : "";
      }
    });

    const nameInput = document.getElementById("wiz-name");
    if (nameInput) nameInput.value = name;
    const noteInput = document.getElementById("wiz-note");
    if (noteInput) noteInput.value = note || "";
    clearUnitSelection();
    selectUnit(unit);
    const titleEl = document.getElementById("wiz-title-action");
    if (titleEl) titleEl.textContent = "Edit";
    overlay.style.display = "block";
    showStep(1);
    if (nameInput) nameInput.focus();
  };

  const closeWizard = () => {
    overlay.style.display = "none";
  };

  if (openBtn) openBtn.addEventListener("click", openWizard);
  if (closeBtn) closeBtn.addEventListener("click", closeWizard);
  overlay.addEventListener("click", (e) => { if (e.target === overlay) closeWizard(); });

  document.querySelectorAll("[data-edit-item]").forEach((btn) => {
    btn.addEventListener("click", () => {
      openEditWizard(
        btn.dataset.itemId,
        btn.dataset.itemName,
        btn.dataset.itemUnit,
        btn.dataset.itemNote,
      );
    });
  });

  // ── Step 1 ────────────────────────────────────────────────────────────────
  document.getElementById("wiz-cancel-1")?.addEventListener("click", closeWizard);
  document.getElementById("wiz-next-1")?.addEventListener("click", () => {
    const nameInput = document.getElementById("wiz-name");
    const name = (nameInput?.value || "").trim();
    if (!name) { nameInput?.focus(); return; }
    wState.name = name;
    wState.note = (document.getElementById("wiz-note")?.value || "").trim();
    showStep(2);
  });

  // ── Step 2 ────────────────────────────────────────────────────────────────
  const unitCards = document.querySelectorAll(".wiz-unit-card");
  const unitCustom = document.getElementById("wiz-unit-custom");
  const unitLabel = document.getElementById("wiz-unit-selected-label");

  const clearUnitSelection = () => {
    unitCards.forEach((c) => {
      c.style.borderColor = "#e5e7eb";
      c.style.background = "#fff";
    });
    if (unitCustom) unitCustom.value = "";
    if (unitLabel) unitLabel.textContent = "";
    wState.unit = "";
  };

  const selectUnit = (u) => {
    wState.unit = u;
    unitCards.forEach((c) => {
      const selected = c.dataset.unit === u;
      c.style.borderColor = selected ? "#2563eb" : "#e5e7eb";
      c.style.background = selected ? "#eff6ff" : "#fff";
    });
    if (unitCustom && !["kg", "unit", "pcs"].includes(u)) {
      unitCustom.value = u;
    } else if (unitCustom && ["kg", "unit", "pcs"].includes(u)) {
      unitCustom.value = "";
    }
    if (unitLabel) {
      const labels = { kg: "Stock berbasis berat (kg)", unit: "Per unit 1:1", pcs: "Per porsi (pcs)" };
      unitLabel.textContent = `Unit dipilih: ${labels[u] || u}`;
    }
  };

  unitCards.forEach((card) => {
    card.addEventListener("click", () => selectUnit(card.dataset.unit));
  });

  unitCustom?.addEventListener("input", () => {
    const v = (unitCustom.value || "").trim();
    if (v) {
      unitCards.forEach((c) => { c.style.borderColor = "#e5e7eb"; c.style.background = "#fff"; });
      wState.unit = v;
      if (unitLabel) unitLabel.textContent = `Unit dipilih: ${v}`;
    }
  });

  document.getElementById("wiz-back-2")?.addEventListener("click", () => showStep(1));
  document.getElementById("wiz-next-2")?.addEventListener("click", () => {
    const unit = wState.unit || (unitCustom?.value || "").trim();
    if (!unit) { alert("Pilih unit stock terlebih dahulu."); return; }
    wState.unit = unit;
    showStep(3);
  });

  // ── Step 3: POS items ─────────────────────────────────────────────────────
  const posSearch = document.getElementById("wiz-pos-search");
  const posLoading = document.getElementById("wiz-pos-loading");
  const posCategoriesEl = document.getElementById("wiz-pos-categories");
  const posSelectedCount = document.getElementById("wiz-pos-selected-count");

  const updateSelectedCount = () => {
    const count = Object.keys(selectedItems).length;
    if (posSelectedCount) {
      posSelectedCount.textContent = count > 0 ? `${count} item dipilih` : "";
    }
  };

  const renderPOSItems = (items, filterTerm) => {
    if (!posCategoriesEl) return;
    const term = (filterTerm || "").trim().toLowerCase();

    // Group by category
    const cats = {};
    items.forEach((item) => {
      const cat = getCategory(item.name);
      if (!cats[cat]) cats[cat] = [];
      cats[cat].push(item);
    });

    // Filter
    const filteredCats = {};
    Object.entries(cats).forEach(([cat, catItems]) => {
      const filtered = term
        ? catItems.filter((i) => i.name.toLowerCase().includes(term))
        : catItems;
      if (filtered.length > 0) filteredCats[cat] = filtered;
    });

    const showGrams = isWeightUnit(wState.unit);

    posCategoriesEl.innerHTML = "";
    const sortedCats = Object.keys(filteredCats).sort();

    if (sortedCats.length === 0) {
      posCategoriesEl.innerHTML = '<p style="padding:0.75rem 1rem; margin:0; color:#9ca3af; font-size:0.85rem">Tidak ada item yang cocok.</p>';
      return;
    }

    sortedCats.forEach((cat) => {
      const catItems = filteredCats[cat];
      const catDiv = document.createElement("div");
      catDiv.style.cssText = "border-bottom:1px solid #e5e7eb";

      const checkedInCat = catItems.filter((i) => selectedItems[i.name] !== undefined).length;
      const catHeader = document.createElement("div");
      catHeader.style.cssText = "display:flex; align-items:center; justify-content:space-between; padding:0.5rem 0.75rem; background:#f9fafb; cursor:pointer; user-select:none; gap:0.5rem";

      const catTitle = document.createElement("span");
      catTitle.style.cssText = "font-weight:700; font-size:0.85rem; flex:1";
      catTitle.textContent = `${cat} (${catItems.length})`;

      const catCount = document.createElement("span");
      catCount.style.cssText = "font-size:0.75rem; color:#6b7280";
      catCount.dataset.catName = cat;
      catCount.textContent = checkedInCat > 0 ? `${checkedInCat} dipilih` : "";

      const selectAllBtn = document.createElement("button");
      selectAllBtn.type = "button";
      selectAllBtn.textContent = "Pilih semua";
      selectAllBtn.style.cssText = "font-size:0.72rem; color:#2563eb; background:none; border:none; cursor:pointer; padding:0; white-space:nowrap";

      catHeader.append(catTitle, catCount, selectAllBtn);

      const catBody = document.createElement("div");
      catBody.style.cssText = "padding:0.25rem 0";

      catItems.forEach((item) => {
        const row = document.createElement("label");
        row.style.cssText = "display:flex; align-items:center; gap:0.5rem; padding:0.3rem 0.75rem; cursor:pointer; font-size:0.85rem";
        row.addEventListener("mouseenter", () => row.style.background = "#f3f4f6");
        row.addEventListener("mouseleave", () => row.style.background = "");

        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.value = item.name;
        cb.checked = selectedItems[item.name] !== undefined;

        const nameSpan = document.createElement("span");
        nameSpan.style.cssText = "flex:1";
        nameSpan.textContent = item.name;

        row.append(cb, nameSpan);

        if (showGrams) {
          const gramsInput = document.createElement("input");
          gramsInput.type = "number";
          gramsInput.min = "0";
          gramsInput.step = "1";
          gramsInput.placeholder = "gram/porsi";
          gramsInput.style.cssText = "width:90px; padding:0.2rem 0.4rem; border:1px solid #d1d5db; border-radius:6px; font-size:0.8rem; display:" + (cb.checked ? "" : "none");
          gramsInput.value = selectedItems[item.name] || "";
          gramsInput.addEventListener("click", (e) => e.preventDefault());
          gramsInput.addEventListener("input", () => {
            if (selectedItems[item.name] !== undefined) {
              selectedItems[item.name] = gramsInput.value;
            }
          });

          cb.addEventListener("change", () => {
            if (cb.checked) {
              selectedItems[item.name] = gramsInput.value || "";
              gramsInput.style.display = "";
              if (!gramsInput.value) gramsInput.focus();
            } else {
              delete selectedItems[item.name];
              gramsInput.style.display = "none";
            }
            catCount.textContent = catItems.filter((i) => selectedItems[i.name] !== undefined).length > 0
              ? `${catItems.filter((i) => selectedItems[i.name] !== undefined).length} dipilih` : "";
            updateSelectedCount();
          });

          row.append(gramsInput);
        } else {
          cb.addEventListener("change", () => {
            if (cb.checked) selectedItems[item.name] = "";
            else delete selectedItems[item.name];
            catCount.textContent = catItems.filter((i) => selectedItems[i.name] !== undefined).length > 0
              ? `${catItems.filter((i) => selectedItems[i.name] !== undefined).length} dipilih` : "";
            updateSelectedCount();
          });
        }

        catBody.appendChild(row);
      });

      selectAllBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const allChecked = catItems.every((i) => selectedItems[i.name] !== undefined);
        catBody.querySelectorAll('input[type="checkbox"]').forEach((c) => {
          c.checked = !allChecked;
          c.dispatchEvent(new Event("change"));
        });
      });

      // Toggle collapse
      let collapsed = false;
      catHeader.addEventListener("click", (e) => {
        if (e.target === selectAllBtn) return;
        collapsed = !collapsed;
        catBody.style.display = collapsed ? "none" : "";
        catTitle.textContent = `${collapsed ? "▶" : "▼"} ${cat} (${catItems.length})`;
      });
      catTitle.textContent = `▼ ${cat} (${catItems.length})`;

      catDiv.append(catHeader, catBody);
      posCategoriesEl.appendChild(catDiv);
    });
  };

  const ensurePOSItemsLoaded = async () => {
    if (allPOSItems !== null) {
      renderPOSItems(allPOSItems, posSearch?.value || "");
      return;
    }
    if (posLoading) posLoading.style.display = "";
    if (posCategoriesEl) posCategoriesEl.innerHTML = "";
    try {
      const res = await fetch(MENU_ALL_API);
      if (!res.ok) throw new Error("fetch failed");
      allPOSItems = await res.json();
    } catch {
      allPOSItems = [];
    }
    if (posLoading) posLoading.style.display = "none";
    renderPOSItems(allPOSItems, posSearch?.value || "");
  };

  posSearch?.addEventListener("input", debounce(() => {
    if (allPOSItems) renderPOSItems(allPOSItems, posSearch.value);
  }, 200));

  document.getElementById("wiz-back-3")?.addEventListener("click", () => showStep(2));

  const doSubmit = () => {
    const mappings = Object.entries(selectedItems).map(([name, grams]) => ({
      pos_item_name: name,
      grams: grams || null,
    }));
    document.getElementById("wiz-form-name").value = wState.name;
    document.getElementById("wiz-form-unit").value = wState.unit;
    document.getElementById("wiz-form-note").value = wState.note;
    document.getElementById("wiz-form-mappings").value = JSON.stringify(mappings);
    document.getElementById("wiz-form-item-id").value = editItemId || "";
    document.getElementById("wiz-submit-form").submit();
  };

  document.getElementById("wiz-skip-3")?.addEventListener("click", () => {
    Object.keys(selectedItems).forEach((k) => delete selectedItems[k]);
    doSubmit();
  });
  document.getElementById("wiz-submit")?.addEventListener("click", doSubmit);
})();
