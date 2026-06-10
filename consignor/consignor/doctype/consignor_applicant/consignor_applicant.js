// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt

frappe.ui.form.on("Consignor Applicant", {
    refresh: function(frm) {
        // Instagram button (only if handle is present)
        if (frm.doc.instagram && frm.doc.instagram.trim() !== "") {
            let handle = frm.doc.instagram.trim();
            if (!handle.startsWith('@')) {
                handle = '@' + handle;
            }
            frm.add_custom_button(__('<i class="fa fa-instagram" style="color:purple"></i> ' + handle), function() {
                window.open("https://www.instagram.com/" + frm.doc.instagram.replace("@", ""));
            }, __("Social"));
        }

        // Website button (only if URL is present)
        if (frm.doc.website && frm.doc.website.trim() !== "") {
            let displayUrl = frm.doc.website.replace(/^https?:\/\//, '').replace(/\/$/, '');
            frm.add_custom_button(__('<i class="fa fa-globe" style="color:blue"></i> ' + displayUrl), function() {
                window.open(frm.doc.website);
            }, __("Social"));
        }
    }
});
