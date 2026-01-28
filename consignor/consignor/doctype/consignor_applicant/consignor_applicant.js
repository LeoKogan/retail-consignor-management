// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt

frappe.ui.form.on("Consignor Applicant", {
    refresh: function(frm) {
        // Instagram button (only if handle is present)
        if (frm.doc.instagram && frm.doc.instagram.trim() !== "") {
            frm.add_custom_button(__('<i class="fa fa-instagram" style="font-size:24px;color:purple"></i>'), function() {
                window.open("https://www.instagram.com/" + frm.doc.instagram.replace("@", ""));
            }, __("Social"));
        }

        // Website button (only if URL is present)
        if (frm.doc.website && frm.doc.website.trim() !== "") {
            frm.add_custom_button(__('<i class="fa fa-globe" style="font-size:24px;color:blue"></i> www'), function() {
                window.open(frm.doc.website);
            }, __("Social"));
        }
    }
});
