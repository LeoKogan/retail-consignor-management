// Searchable staff picker. The original select remains the submitted form control.
(function () {
  "use strict";

  function init() {
    var select = document.getElementById("consignor-pick");
    if (!select || document.getElementById("consignor-pick-button")) return;
    var label = document.getElementById("consignor-pick-label");
    var form = select.form;

    function el(tag, className) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      return node;
    }

    var root = el("div", "cx-combo");
    var button = el("button", "cx-combo-button");
    button.type = "button";
    button.id = "consignor-pick-button";
    button.setAttribute("aria-haspopup", "listbox");
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-controls", "consignor-pick-list");
    button.setAttribute("aria-labelledby", "consignor-pick-label consignor-pick-current");
    button.disabled = select.disabled;

    var current = el("span", "cx-combo-current");
    current.id = "consignor-pick-current";
    var arrow = el("span", "cx-combo-arrow");
    arrow.setAttribute("aria-hidden", "true");
    arrow.textContent = "▾";
    button.appendChild(current);
    button.appendChild(arrow);

    var popup = el("div", "cx-combo-popup");
    popup.hidden = true;
    var search = el("input", "cx-combo-search");
    search.type = "text";
    search.placeholder = "Search consignors";
    search.autocomplete = "off";
    search.setAttribute("role", "combobox");
    search.setAttribute("aria-label", "Search consignors");
    search.setAttribute("aria-autocomplete", "list");
    search.setAttribute("aria-expanded", "false");
    search.setAttribute("aria-controls", "consignor-pick-list");

    var list = el("ul", "cx-combo-list");
    list.id = "consignor-pick-list";
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-labelledby", "consignor-pick-label");
    var empty = el("div", "cx-combo-empty");
    empty.textContent = "No consignors found";
    empty.setAttribute("role", "status");
    empty.hidden = true;
    popup.appendChild(search);
    popup.appendChild(list);
    popup.appendChild(empty);

    var active = -1;
    var entries = [];
    var opened = false;

    function content(option) {
      var box = el("span", "cx-combo-content");
      var name = el("span", "cx-combo-name");
      var status = option.getAttribute("data-status") || "";
      var colour = option.getAttribute("data-colour") || "";
      name.textContent = option.hasAttribute("data-label")
        ? option.getAttribute("data-label") : option.textContent.trim();
      box.appendChild(name);
      if (status) {
        var word = el("span", "cx-combo-status");
        word.textContent = status;
        if (/^#[0-9a-f]{6}$/i.test(colour)) word.style.color = colour;
        box.appendChild(word);
      }
      if (status === "Terminated") box.classList.add("cx-combo-terminated");
      return box;
    }

    Array.prototype.forEach.call(select.options, function (option, index) {
      var item = el("li", "cx-combo-option");
      item.id = "consignor-pick-option-" + index;
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", String(index === select.selectedIndex));
      item.appendChild(content(option));
      // Keep focus in the search box when choosing with a pointer.
      item.addEventListener("mousedown", function (event) { event.preventDefault(); });
      item.addEventListener("click", function () { choose(index); });
      item.addEventListener("mousemove", function () {
        if (active !== index) setActive(index, false);
      });
      list.appendChild(item);
      entries.push({
        index: index,
        option: option,
        item: item,
        text: ((option.getAttribute("data-label") || option.textContent || "") + " " +
          (option.getAttribute("data-status") || "")).toLocaleLowerCase()
      });
    });

    function sync() {
      current.replaceChildren();
      if (select.selectedIndex >= 0) current.appendChild(content(select.options[select.selectedIndex]));
      entries.forEach(function (entry) {
        entry.item.setAttribute("aria-selected", String(entry.index === select.selectedIndex));
      });
      button.disabled = select.disabled;
    }

    function available() {
      return entries.filter(function (entry) { return !entry.item.hidden && !entry.option.disabled; });
    }

    function setActive(index, scroll) {
      active = index;
      entries.forEach(function (entry) {
        entry.item.classList.toggle("cx-combo-active", entry.index === index);
      });
      if (index < 0) {
        search.removeAttribute("aria-activedescendant");
        return;
      }
      var item = entries[index].item;
      search.setAttribute("aria-activedescendant", item.id);
      if (scroll) {
        if (item.offsetTop < list.scrollTop) list.scrollTop = item.offsetTop;
        else if (item.offsetTop + item.offsetHeight > list.scrollTop + list.clientHeight)
          list.scrollTop = item.offsetTop + item.offsetHeight - list.clientHeight;
      }
    }

    function filter(initial) {
      var terms = search.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
      entries.forEach(function (entry) {
        var matches = terms.every(function (term) { return entry.text.indexOf(term) !== -1; });
        entry.item.hidden = !matches;
      });
      var visible = available();
      empty.hidden = visible.length !== 0;
      var selected = visible.some(function (entry) { return entry.index === select.selectedIndex; });
      var next = initial && selected ? select.selectedIndex : (visible.length ? visible[0].index : -1);
      setActive(next, true);
    }

    function open(initialText) {
      if (button.disabled) return;
      if (!opened) {
        opened = true;
        popup.hidden = false;
        root.classList.add("cx-combo-open");
        form.classList.add("cx-picker-open");
        button.setAttribute("aria-expanded", "true");
        search.setAttribute("aria-expanded", "true");
        search.value = initialText || "";
      }
      search.focus({ preventScroll: true });
      filter(!search.value);
    }

    function close(returnFocus) {
      if (!opened) return;
      opened = false;
      popup.hidden = true;
      root.classList.remove("cx-combo-open");
      form.classList.remove("cx-picker-open");
      button.setAttribute("aria-expanded", "false");
      search.setAttribute("aria-expanded", "false");
      search.removeAttribute("aria-activedescendant");
      if (returnFocus) button.focus({ preventScroll: true });
    }

    function choose(index) {
      var option = select.options[index];
      if (!option || option.disabled || entries[index].item.hidden) return;
      var changed = select.selectedIndex !== index;
      close(true);
      if (changed) {
        select.selectedIndex = index;
        sync();
        select.dispatchEvent(new Event("change", { bubbles: true }));
      }
    }

    function move(step) {
      var visible = available();
      if (!visible.length) return;
      var pos = visible.findIndex(function (entry) { return entry.index === active; });
      var next = pos < 0 ? (step > 0 ? 0 : visible.length - 1)
        : Math.max(0, Math.min(visible.length - 1, pos + step));
      setActive(visible[next].index, true);
    }

    button.addEventListener("click", function () {
      if (opened) close(true);
      else open("");
    });
    button.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp" || event.key === "Enter") {
        event.preventDefault();
        open("");
      } else if (event.key.length === 1 && event.key !== " " && !event.ctrlKey && !event.metaKey && !event.altKey) {
        event.preventDefault();
        open(event.key);
      } else if (event.key === "Escape" && opened) {
        event.preventDefault();
        close(true);
      }
    });
    search.addEventListener("input", function () { list.scrollTop = 0; filter(false); });
    search.addEventListener("keydown", function (event) {
      if (event.isComposing) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        move(event.key === "ArrowDown" ? 1 : -1);
      } else if ((event.key === "Home" || event.key === "End") && (event.ctrlKey || !search.value)) {
        event.preventDefault();
        var visible = available();
        if (visible.length) setActive(visible[event.key === "Home" ? 0 : visible.length - 1].index, true);
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (active >= 0) choose(active);
      } else if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        close(true);
      } else if (event.key === "Tab") {
        // Return to the button so normal Tab navigation continues from the picker.
        close(true);
      }
    });

    document.addEventListener("pointerdown", function (event) {
      if (opened && !root.contains(event.target)) close(false);
    });
    document.addEventListener("click", function (event) {
      if (opened && !root.contains(event.target)) close(false);
    });
    root.addEventListener("focusout", function (event) {
      if (opened && event.relatedTarget && !root.contains(event.relatedTarget)) close(false);
    });
    select.addEventListener("change", sync);
    window.addEventListener("pageshow", sync);
    form.addEventListener("reset", function () { setTimeout(sync, 0); });

    select.parentNode.insertBefore(root, select.nextSibling);
    root.appendChild(button);
    root.appendChild(popup);
    select.hidden = true;
    if (label) label.htmlFor = button.id;
    sync();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
