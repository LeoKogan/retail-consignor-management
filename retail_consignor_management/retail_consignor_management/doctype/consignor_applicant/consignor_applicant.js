// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt
frappe.ui.form.on("Consignor Applicant", {
    refresh: function(frm) {
        if (frm.doc.instagram && frm.doc.instagram.trim() !== "") {
            const raw = frm.doc.instagram.trim().replace(/^@/, "");
            const handle = "@" + raw;
            frm.add_custom_button('<i class="fa fa-instagram" style="color:purple"></i> ' + frappe.utils.escape_html(handle), function() {
                window.open("https://www.instagram.com/" + encodeURIComponent(raw), "_blank", "noopener");
            }, __("Social"));
        }

        if (frm.doc.website && frm.doc.website.trim() !== "") {
            let url = frm.doc.website.trim();
            if (!/^https?:\/\//i.test(url)) {
                url = "http://" + url;
            }
            const displayUrl = url.replace(/^https?:\/\//i, "").replace(/\/$/, "");
            frm.add_custom_button('<i class="fa fa-globe" style="color:blue"></i> ' + frappe.utils.escape_html(displayUrl), function() {
                window.open(url, "_blank", "noopener");
            }, __("Social"));
        }
    }
});
