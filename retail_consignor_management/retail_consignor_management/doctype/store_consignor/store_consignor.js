// koganyyc01 / 2026-08-22 — consignor portal foundation
// Copyright (c) 2026, Nardo and contributors
frappe.ui.form.on("Store Consignor", {
    // Keep the dependent contract end date in step with the selected status.
    consignor_status: function(frm) {
        frm.doc.contract_status = frm.doc.consignor_status;
    },
    setup: function(frm) {
        if (frappe.user.has_role(["System Manager", "Consignor Manager"])) set_location_query(frm);
    },
    refresh: function(frm) {
        if (!frm.doc.name) return;
        if (frappe.user.has_role("System Manager") || frappe.user.has_role("Consignor Manager")) {
            frm.add_custom_button(__("Create Portal User"), function() {
                frappe.prompt([
                    {fieldname: "email", fieldtype: "Data", label: "Email", options: "Email", default: frm.doc.email_id, reqd: 1},
                    {fieldname: "send_welcome", fieldtype: "Check", label: "Send welcome / password email", default: 1}
                ], function(values) {
                    frappe.call({
                        method: "retail_consignor_management.portal.create_portal_user",
                        args: {
                            store_consignor: frm.doc.name,
                            email: values.email,
                            send_welcome: values.send_welcome
                        },
                        freeze: true,
                        callback: function(r) {
                            frappe.show_alert({message: __("Portal user {0}", [r.message.user]), indicator: "green"});
                            frm.reload_doc();
                        }
                    });
                }, __("Create Website User"));
            });
        }
        if (frm.doc.instagram && frm.doc.instagram.trim() !== "") {
            const raw = frm.doc.instagram.trim().replace(/^@/, "");
            const handle = "@" + raw;
            frm.add_custom_button('<i class="fa fa-instagram" style="color:purple"></i> ' + frappe.utils.escape_html(handle), function() {
                window.open("https://www.instagram.com/" + encodeURIComponent(raw), "_blank", "noopener");
            }, __("Social"));
        }

        [["etsy", "Etsy"], ["facebook", "Facebook"], ["tiktok", "TikTok"]].forEach(function (item) {
            const value = (frm.doc[item[0]] || "").trim();
            if (!value) return;
            const href = /^https?:\/\//i.test(value) ? value : value;
            frm.add_custom_button(frappe.utils.escape_html(item[1]), function () {
                window.open(href, "_blank", "noopener");
            }, __("Social"));
        });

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
        frm.add_custom_button(__("Sales Report"), function() {
            frappe.set_route("List", "Consignor Sales Report", {email_id: frm.doc.name});
        }, __("Reports"));
        frm.add_custom_button(__("Products"), function() {
            frappe.set_route("List", "Consignor Product", {email_id: frm.doc.name});
        }, __("Reports"));
    }
});

function set_location_query(frm) {
	// Only the stores. Other warehouses are refused when the document is saved.
	frappe.call({
		method: "retail_consignor_management.locations.get_location_warehouses",
		callback: (r) => frm.set_query("locations", () => ({ filters: { name: ["in", r.message || []] } })),
	});
}
