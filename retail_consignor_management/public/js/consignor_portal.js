document.addEventListener("DOMContentLoaded", function () {
  var path = (window.location.pathname || "").replace(/\/$/, "") || "/";
  document.querySelectorAll(".cx-nav a").forEach(function (a) {
    var href = (a.getAttribute("href") || "").replace(/\/$/, "");
    if (!href) return;
    if (path === href || (href !== "/consignor/home" && path.indexOf(href + "-detail") === 0)) {
      a.classList.add("cx-nav-active");
      a.setAttribute("aria-current", "page");
    }
  });
});

// Consignor website portals should never show Label Creator site brand
(function () {
  try {
    var path = location.pathname || "";
    if (!(path.indexOf("/consignor") === 0)) return;
    var brand = document.querySelector(".navbar-brand");
    if (brand && /label\s*creator/i.test((brand.textContent || "").trim())) {
      brand.textContent = "Consignor Portal";
      brand.setAttribute("href", "/consignor/home");
    }
  } catch (e) {}
})();
