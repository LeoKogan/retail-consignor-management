// Copyright (c) 2026, Nardo and contributors
// For license information, please see license.txt
frappe.ui.form.on("Consignor Product", {
    refresh: show_product_photos,
    product_image: show_product_photos
});

frappe.ui.form.on("Consignor Product Photo", {
    image: show_product_photos,
    photos_add: show_product_photos,
    photos_remove: show_product_photos
});

function show_product_photos(frm) {
    const field = frm.get_field("product_photos_view");
    if (!field) return;
    const wrapper = $(field.wrapper).empty();
    const row = $('<div style="display:flex;flex-wrap:wrap;gap:10px;margin-bottom:12px"></div>').appendTo(wrapper);
    const urls = [];
    [frm.doc.product_image].concat((frm.doc.photos || []).map(function (p) { return p.image; })).forEach(function (url) {
        if (!url || urls.includes(url)) return;
        // Local files and web addresses only.
        if (/^\/(?!\/)/.test(url) || /^https?:\/\//i.test(url)) urls.push(url);
    });
    if (!urls.length) {
        $('<p class="text-muted"></p>').text(__("No pictures.")).appendTo(row);
        return;
    }
    urls.forEach(function (url, i) {
        const label = url === frm.doc.product_image || (!frm.doc.product_image && i === 0)
            ? __("Main picture") : __("Picture {0}", [i + 1]);
        const card = $('<div style="width:140px"></div>').appendTo(row);
        $('<a target="_blank" rel="noopener"></a>')
            .attr({ href: url, title: label })
            .append(
                $('<img loading="lazy" style="width:140px;height:140px;object-fit:cover;border:1px solid var(--border-color);border-radius:var(--border-radius)">')
                    .attr({ src: url, alt: label })
            )
            .appendTo(card);
        $('<div class="text-muted small"></div>').text(label).appendTo(card);
    });
}
