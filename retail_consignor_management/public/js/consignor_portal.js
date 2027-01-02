document.addEventListener("DOMContentLoaded", function () {
  var path = (window.location.pathname || "").replace(/\/$/, "") || "/";
  // Frappe's account page offers Desk to website logins too, which can't open it.
  if (path === "/me" && /(?:^|;\s*)system_user=no(?:;|$)/.test(document.cookie)) {
    document.querySelectorAll('a[href="/desk"]').forEach(function (a) { a.remove(); });
  }
  addApplyToConsignLink(path);
});

function addApplyToConsignLink(path) {
  var href = "/consignor-applicant";
  var label = "Apply to consign";
  function alreadyLinked(root) {
    return root && root.querySelector('a[href="' + href + '"]');
  }
  function addNavLink(nav) {
    if (!nav || alreadyLinked(nav)) return;
    var item = document.createElement(nav.classList.contains("navbar-nav") || nav.classList.contains("nav") ? "li" : "div");
    if (item.tagName === "LI") item.className = "nav-item";
    var link = document.createElement("a");
    link.href = href;
    link.textContent = label;
    if (item.tagName === "LI") link.className = "nav-link";
    item.appendChild(link);
    nav.appendChild(item);
  }
  // The website context already puts this on the top bar. Adding it to every
  // .navbar-nav and .nav listed the same link on the left and the right.
  var navbar = document.querySelector(".navbar");
  if (navbar) {
    if (!alreadyLinked(navbar)) {
      addNavLink(
        navbar.querySelector(".navbar-nav.ml-auto, .navbar-nav.ms-auto") ||
          navbar.querySelector(".navbar-nav, .nav")
      );
    }
  } else {
    addNavLink(document.querySelector(".navbar-nav, .nav"));
  }
  document.querySelectorAll(".footer-links, .web-footer").forEach(function (footer) {
    if (alreadyLinked(footer) || alreadyLinked(footer.parentNode)) return;
    addNavLink(footer);
  });
  var signIn = path === "/login" || path === "/" || document.querySelector(".for-login, .login-content, .login-box");
  if (!signIn) return;
  var box = document.querySelector(".for-login, .login-content, .page-card, .login-box, .page_content, form");
  if (!box || alreadyLinked(box)) return;
  var wrap = document.createElement("p");
  wrap.className = "cx-apply-login";
  wrap.innerHTML = 'Want to sell with us? <a href="' + href + '">' + label + "</a>";
  box.appendChild(wrap);
}

// Consignor website portals use the name and logo configured for this site.
(function () {
  try {
    var path = location.pathname || "";
    if (!(path.indexOf("/consignor") === 0)) return;
    var data = document.getElementById("consignor-branding");
    var siteBrand = data ? JSON.parse(data.textContent || "{}") : {};
    document.querySelectorAll(".web-footer, .footer-powered, .powered-by").forEach(function (el) {
      el.style.display = "none";
    });
    if (siteBrand.footer && !document.querySelector(".cx-crafted-footer")) {
      var footer = document.createElement("div");
      footer.className = "cx-crafted-footer";
      footer.textContent = siteBrand.footer;
      document.body.appendChild(footer);
    }
    var brand = document.querySelector(".navbar-brand");
    if (!brand || (!siteBrand.logo && !siteBrand.name)) return;
    var text = (brand.textContent || "").trim();
    if (!text || /^(frappe|erpnext|label\s*creator|consignor portal)$/i.test(text) || !brand.querySelector("img")) {
      brand.setAttribute("href", "/consignor/home");
      if (siteBrand.name) brand.setAttribute("aria-label", siteBrand.name);
      if (siteBrand.logo) {
        var image = document.createElement("img");
        image.className = "cx-brand-logo";
        image.setAttribute("src", siteBrand.logo);
        image.setAttribute("alt", siteBrand.name || "");
        brand.textContent = "";
        brand.appendChild(image);
      } else {
        brand.textContent = siteBrand.name;
      }
    }
  } catch (e) {}
})();

// Retail Store draws one default person icon for every consignment link. Give each page its own.
(function () {
  var icons = {
    "Home": '<path d="M4 11l8-7 8 7v9H4z"/>',
    "Consignor Portal": '<path d="M4 11l8-7 8 7v9H4z"/>',
    "Consignor Applicants": '<circle cx="10" cy="8" r="3.5"/><path d="M3 20c1.5-4 12.5-4 14 0M18 8v6M15 11h6"/>',
    "Details": '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c1.5-4 12.5-4 14 0"/>',
    "Products": '<path d="M4 8l8-4 8 4-8 4-8-4z"/><path d="M4 8v8l8 4 8-4V8"/>',
    "New product": '<path d="M12 5v14M5 12h14"/>',
    "Consignor Stock Drop-offs": '<path d="M12 3v12"/><path d="M8 11l4 4 4-4"/><path d="M5 21h14"/>',
    "Consignor Stock Returns": '<path d="M9 14H4V9"/><path d="M4 14a8 8 0 108-8"/>',
    "Transfer stock": '<path d="M7 7h11l-3-3"/><path d="M17 17H6l3 3"/>',
    "Adjustments": '<path d="M4 7h16M4 12h10M4 17h13"/>',
    "Ledger": '<path d="M6 4h12v16H6z"/><path d="M9 8h6M9 12h6M9 16h4"/>',
    "Payouts": '<rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/>',
    "Rent and fees": '<circle cx="12" cy="12" r="8"/><path d="M12 8v8M9.5 10.5c.6-1 4.4-1 5 0s-1.2 2-2.5 2-3.2.8-2.5 2 4.4 1 5 0"/>',
    "Sales": '<path d="M4 16l5-5 4 3 7-8"/>',
    "Monthly reports": '<path d="M7 3h8l4 4v14H7z"/><path d="M15 3v4h4"/>',
    "Send reports": '<path d="M4 6h16v12H4z"/><path d="M4 7l8 6 8-6"/>',
    "Consignment": '<path d="M4 8l8-4 8 4-8 4-8-4z"/>'
  };
  function paint() {
    document.querySelectorAll(".rs-menu a, .rs-menu .rs-acc-head").forEach(function (row) {
      var label = (row.textContent || "").trim();
      var body = icons[label];
      var slot = row.querySelector(".rs-acc-icon");
      if (!body || !slot) return;
      slot.innerHTML = '<svg class="rs-acc-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + body + "</svg>";
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", paint); else paint();
})();

// Line charts: <div class="cx-line-chart" data-name="…" data-chart='{"labels": […], "datasets": [{"values": […]}]}'>
(function () {
  var NS = "http://www.w3.org/2000/svg";
  var HEIGHT = 240, TOP = 12, BOTTOM = 28, LEFT = 64, RIGHT = 16;

  function add(parent, tag, attributes, text) {
    var node = document.createElementNS(NS, tag);
    Object.keys(attributes).forEach(function (key) { node.setAttribute(key, attributes[key]); });
    if (text !== undefined) node.textContent = text;
    parent.appendChild(node);
    return node;
  }
  function money(value) {
    return (value < 0 ? "-$" : "$") + Math.abs(value).toLocaleString("en-CA", {
      minimumFractionDigits: value % 1 ? 2 : 0, maximumFractionDigits: 2
    });
  }
  // Labels are 2026-12-28 for a day and 2026-12 for a month; others are shown as they are.
  function period(label, long) {
    var parts = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(label);
    if (!parts) return label;
    var options = { month: "short", timeZone: "UTC" };
    if (parts[3]) options.day = "numeric";
    if (long || !parts[3]) options.year = "numeric";
    return new Date(Date.UTC(+parts[1], parts[2] - 1, +(parts[3] || 1))).toLocaleDateString("en-CA", options);
  }
  function step(range) {
    var rough = range / 4, power = Math.pow(10, Math.floor(Math.log10(rough)));
    return [1, 2, 5, 10].map(function (n) { return n * power; }).find(function (s) { return s >= rough; });
  }

  function draw(box) {
    var data = JSON.parse(box.getAttribute("data-chart"));
    var labels = data.labels, values = data.datasets[0].values, name = box.getAttribute("data-name");
    var width = box.clientWidth;
    if (!width || !labels.length) return;
    box.textContent = "";

    var high = Math.max.apply(null, values.concat(0)), low = Math.min.apply(null, values.concat(0));
    var tick = step(high - low || 4);
    high = Math.ceil(high / tick) * tick || tick * 4;
    low = Math.floor(low / tick) * tick;
    function x(i) { return labels.length === 1 ? (LEFT + width - RIGHT) / 2 : LEFT + i * (width - LEFT - RIGHT) / (labels.length - 1); }
    function y(v) { return TOP + (high - v) * (HEIGHT - TOP - BOTTOM) / (high - low); }

    var svg = add(box, "svg", { width: width, height: HEIGHT, role: "img", "aria-label": name + " over time. The figures are in the table on this page." });
    for (var v = low; v <= high + tick / 2; v += tick) {
      var zero = Math.abs(v) < tick / 2;
      add(svg, "line", { x1: LEFT, x2: width - RIGHT, y1: y(v), y2: y(v), "class": zero ? "cx-axis" : "cx-gridline" });
      add(svg, "text", { x: LEFT - 8, y: y(v) + 4, "text-anchor": "end" }, money(zero ? 0 : Number(v.toPrecision(12))));
    }
    var every = Math.max(1, Math.ceil(labels.length / Math.max(1, Math.floor((width - LEFT) / 80))));
    for (var i = 0; i < labels.length; i += every) {
      var edge = labels.length > 1 && i === labels.length - 1;
      add(svg, "text", { x: x(i), y: HEIGHT - 8, "text-anchor": edge ? "end" : "middle" }, period(labels[i]));
    }
    add(svg, "polyline", { "class": "cx-line", points: values.map(function (value, n) { return x(n) + "," + y(value); }).join(" ") });
    if (labels.length === 1) add(svg, "circle", { cx: x(0), cy: y(values[0]), r: 4, "class": "cx-dot" });

    var guide = add(svg, "line", { y1: TOP, y2: HEIGHT - BOTTOM, "class": "cx-guide", visibility: "hidden" });
    var dot = add(svg, "circle", { r: 4, "class": "cx-dot", visibility: "hidden" });
    var tip = document.createElement("div");
    tip.className = "cx-chart-tip";
    tip.hidden = true;
    var tipValue = tip.appendChild(document.createElement("strong"));
    var tipLabel = tip.appendChild(document.createElement("span"));
    box.appendChild(tip);

    svg.addEventListener("pointermove", function (event) {
      var at = event.clientX - svg.getBoundingClientRect().left;
      var n = labels.length === 1 ? 0 : Math.round((at - LEFT) / (width - LEFT - RIGHT) * (labels.length - 1));
      n = Math.max(0, Math.min(labels.length - 1, n));
      guide.setAttribute("x1", x(n));
      guide.setAttribute("x2", x(n));
      dot.setAttribute("cx", x(n));
      dot.setAttribute("cy", y(values[n]));
      guide.setAttribute("visibility", "visible");
      dot.setAttribute("visibility", "visible");
      tipValue.textContent = money(values[n]);
      tipLabel.textContent = period(labels[n], true);
      tip.hidden = false;
      var left = x(n) + 12;
      if (left + tip.offsetWidth > width) left = x(n) - 12 - tip.offsetWidth;
      tip.style.left = Math.max(0, left) + "px";
    });
    svg.addEventListener("pointerleave", function () {
      tip.hidden = true;
      guide.setAttribute("visibility", "hidden");
      dot.setAttribute("visibility", "hidden");
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll(".cx-line-chart").forEach(function (box) {
      var width = 0;
      function redraw() {
        if (box.clientWidth === width) return;
        width = box.clientWidth;
        draw(box);
      }
      redraw();
      window.addEventListener("resize", redraw);
    });
  });
})();

// Retail Store draws every menu section as a collapsible group.
// In a consignor's own portal, show the links directly, without the "Consignment" group.
(function () {
  function flattenMenu() {
    if (!document.body || !document.body.classList.contains("cx-consignor-user")) return;
    document.querySelectorAll(".rs-menu details.rs-acc-group").forEach(function (group) {
      var head = group.querySelector(":scope > .rs-acc-head");
      var children = group.querySelector(":scope > .rs-acc-children");
      if (!children) return;
      var label = head ? Array.prototype.slice.call(head.querySelectorAll("span")).filter(function (el) {
        return !el.classList.contains("rs-acc-icon") && !el.closest(".rs-acc-icon");
      }).map(function (el) { return el.textContent.trim(); }).join(" ") : "";
      if (label !== "" && label !== "Consignment" && label !== "Consignment group") return;
      var flat = document.createElement("div");
      flat.className = "cx-menu-flat";
      while (children.firstChild) flat.appendChild(children.firstChild);
      group.replaceWith(flat);
    });
  }
  flattenMenu();
  document.addEventListener("DOMContentLoaded", flattenMenu);

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-cx-description]").forEach(function (section) {
      var text = section.querySelector(".cx-description-text");
      var button = section.querySelector(".cx-description-toggle");
      if (!text || !button) return;
      function update() {
        if (section.classList.contains("is-expanded")) return;
        button.hidden = text.scrollHeight <= text.clientHeight + 1;
      }
      button.addEventListener("click", function () {
        var expanded = section.classList.toggle("is-expanded");
        button.textContent = expanded ? "Show less" : "Show more";
        button.setAttribute("aria-expanded", String(expanded));
      });
      update();
      window.addEventListener("resize", update);
    });
  });
})();

// Keep the staff "Show terminated" choice when moving between Consignor portal pages.
(function () {
  function enabled() {
    var box = document.getElementById("show-terminated");
    if (box) return !!box.checked;
    var params = new URLSearchParams(window.location.search || "");
    if (params.has("show_terminated")) return params.get("show_terminated") === "1";
    return !!document.querySelector('meta[name="consignor-show-terminated"][content="1"]');
  }

  function portalUrl(value) {
    if (!value) return null;
    try {
      var url = new URL(value, window.location.href);
      if (url.origin !== window.location.origin) return null;
      if (!/^\/consignor(?:$|[\/_-])/.test(url.pathname)) return null;
      if (/^\/consignor-(applicant|contract-sign)/.test(url.pathname)) return null;
      return url;
    } catch (e) {
      return null;
    }
  }

  function updateLink(link) {
    if (!link || link.hasAttribute("download")) return;
    var href = link.getAttribute("href");
    if (!href || href.charAt(0) === "#") return;
    var url = portalUrl(href);
    if (!url) return;
    if (enabled()) {
      url.searchParams.set("show_terminated", "1");
    } else if (url.searchParams.has("show_terminated")) {
      url.searchParams.set("show_terminated", "0");
    } else {
      return;
    }
    link.setAttribute("href", url.pathname + url.search + url.hash);
  }

  function updateAll() {
    document.querySelectorAll("a[href]").forEach(updateLink);
  }

  ["click", "auxclick", "contextmenu"].forEach(function (name) {
    document.addEventListener(name, function (event) {
      var target = event.target;
      var link = target && target.closest ? target.closest("a[href]") : null;
      if (link) updateLink(link);
    }, true);
  });

  function updateForm(form) {
    if (!form || String(form.getAttribute("method") || form.method || "get").toLowerCase() !== "get") return;
    if (form.classList.contains("cx-picker")) return;
    var action = form.getAttribute("action");
    if (action && !portalUrl(action)) return;
    if (!action && !portalUrl(window.location.href)) return;
    var hidden = form.querySelector('input[type="hidden"][name="show_terminated"]');
    if (enabled()) {
      if (!hidden) {
        hidden = document.createElement("input");
        hidden.type = "hidden";
        hidden.name = "show_terminated";
        form.appendChild(hidden);
      }
      hidden.value = "1";
    } else if (hidden) {
      hidden.parentNode.removeChild(hidden);
    }
  }

  document.addEventListener("submit", function (event) { updateForm(event.target); }, true);

  // Many filter controls call form.submit(), which does not fire a submit event.
  var originalSubmit = window.HTMLFormElement && window.HTMLFormElement.prototype.submit;
  if (originalSubmit) {
    window.HTMLFormElement.prototype.submit = function () {
      try { updateForm(this); } catch (e) {}
      return originalSubmit.apply(this, arguments);
    };
  }

  document.addEventListener("change", function (event) {
    if (event.target && event.target.id === "show-terminated") updateAll();
  }, true);

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", updateAll);
  else updateAll();
  window.addEventListener("pageshow", updateAll);
})();
