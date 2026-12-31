// Copyright (c) 2026, Nardo and contributors
(function () {
  // The server supplies the same colour map used by the portal picker.
  let colours = new Map(Object.entries((frappe.boot && frappe.boot.consignor_status_colours) || {}));
  let pending = false;
  const requested = new Set();

  function cssString(value) {
    // Quote status text safely for use in a CSS attribute selector.
    return '"' + Array.from(value).map(function (ch) {
      return /^[a-zA-Z0-9 -]$/.test(ch) ? ch : "\\" + ch.codePointAt(0).toString(16) + " ";
    }).join("") + '"';
  }

  function valid(info) {
    return info && /^#[0-9a-f]{6}$/i.test(info.colour);
  }

  function installStyles() {
    let style = document.getElementById("consignor-status-colours");
    if (!style) {
      style = document.createElement("style");
      style.id = "consignor-status-colours";
      document.head.appendChild(style);
    }
    const rules = [];
    colours.forEach(function (info, status) {
      if (!valid(info)) return;
      const selectors = ["consignor_status", "contract_status"].map(function (field) {
        return ".es-badge[data-filter=" + cssString(field + ",=," + status) + "]";
      });
      selectors.push(".page-indicator-pill[data-consignor-status=" + cssString(status) + "]");
      const terminated = status === "Terminated" ? ";font-style:italic" : "";
      rules.push(selectors.join(",") + "{color:" + info.colour + " !important;background-color:" +
        info.colour + "1a !important" + terminated + "}");
    });
    style.textContent = rules.join("\n");
  }

  function refreshColours() {
    if (pending) return;
    pending = true;
    const done = function () { pending = false; };
    const request = frappe.call({
      method: "retail_consignor_management.statuses.get_desk_status_colours",
      type: "GET",
      callback: function (r) {
        done();
        if (r.message) {
          colours = new Map(Object.entries(r.message));
          if (frappe.boot) frappe.boot.consignor_status_colours = r.message;
          installStyles();
          const frm = window.cur_frm;
          if (frm && frm.doctype === "Store Consignor" && frm.toolbar && frm.toolbar.set_indicator) {
            frm.toolbar.set_indicator();
          }
        }
      },
      always: done
    });
    if (request && typeof request.then === "function") request.then(done, done);
  }

  function applyFormIndicator(doc, status) {
    const frm = window.cur_frm;
    if (!frm || doc.doctype !== "Store Consignor" || frm.doctype !== "Store Consignor" ||
        !frm.page || !frm.page.indicator || frm.doc !== doc) return;
    const page = frm.page;
    if (!page.__consignorStatusIndicator) {
      page.__consignorStatusIndicator = true;
      const original = page.set_indicator;
      page.set_indicator = function (label) {
        const result = original.apply(this, arguments);
        this.indicator.removeAttr("data-consignor-status");
        const current = this.__consignorStatus;
        if (current && label === __(current)) {
          this.indicator.attr("data-consignor-status", current);
        }
        return result;
      };
    }
    page.__consignorStatus = status || "";
  }

  // Temporary colour for a newly added status while its saved colour loads.
  // The refreshed server map replaces it in both the list and the form.
  function temporaryColour(status) {
    let hash = 0;
    for (const ch of status) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
    const palette = [
      {colour: "#db2777", theme: "pink"},
      {colour: "#7c3aed", theme: "purple"},
      {colour: "#0d9488", theme: "cyan"},
      {colour: "#2563eb", theme: "blue"}
    ];
    return palette[hash % palette.length];
  }

  frappe.listview_settings["Store Consignor"] = {
    add_fields: ["consignor_status", "contract_status"],
    onload: function () {
      refreshColours();
    },
    get_indicator(doc) {
      const status = doc.consignor_status || doc.contract_status;
      const field = doc.consignor_status ? "consignor_status" : "contract_status";
      applyFormIndicator(doc, status);
      if (!status) return;
      let info = colours.get(status);
      if (!valid(info)) {
        info = temporaryColour(status);
        colours.set(status, info);
        installStyles();
        if (!requested.has(status)) {
          requested.add(status);
          refreshColours();
        }
      }
      return [__(status), info.theme, field + ",=," + status];
    }
  };

  installStyles();
})();
