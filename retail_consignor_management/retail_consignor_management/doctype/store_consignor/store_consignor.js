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
        add_social_menu(frm);
        show_social_links(frm);
        frm.add_custom_button(__("Sales Report"), function() {
            frappe.set_route("List", "Consignor Sales Report", {email_id: frm.doc.name});
        }, __("Reports"));
        frm.add_custom_button(__("Products"), function() {
            frappe.set_route("List", "Consignor Product", {email_id: frm.doc.name});
        }, __("Reports"));
    }
});

const SOCIAL_FIELDS = [
    ["instagram", "Instagram", "fa-instagram", (value) => "https://www.instagram.com/" + encodeURIComponent(value.replace(/^@/, "")), (value) => "@" + value.replace(/^@/, "")],
    ["website", "Web", "fa-globe", (value) => /^https?:\/\//i.test(value) ? value : "http://" + value, (value) => value],
    ["etsy", "Etsy", "fa-shopping-bag", (value) => /^https?:\/\//i.test(value) ? value : "https://www.etsy.com/shop/" + encodeURIComponent(value.replace(/^shop\//i, "")), (value) => value],
    ["facebook", "Facebook", "fa-facebook", (value) => /^https?:\/\//i.test(value) ? value : "https://www.facebook.com/" + encodeURIComponent(value.replace(/^@/, "")), (value) => value],
    ["tiktok", "TikTok", "fa-music", (value) => /^https?:\/\//i.test(value) ? value : "https://www.tiktok.com/@" + encodeURIComponent(value.replace(/^@/, "")), (value) => value],
];

function add_social_menu(frm) {
    SOCIAL_FIELDS.forEach(function (item) {
        const value = (frm.doc[item[0]] || "").trim();
        if (!value) return;
        const href = item[3](value);
        const label = item[4](value);
        frm.add_custom_button(
            '<i class="fa ' + item[2] + '"></i> ' + frappe.utils.escape_html(label),
            function () {
                window.open(href, "_blank", "noopener");
            },
            __("Social")
        );
    });
}

function show_social_links(frm) {
    SOCIAL_FIELDS.forEach(function (item) {
        const field = item[0];
        const control = frm.fields_dict[field];
        if (!control || !control.$wrapper) return;
        control.$wrapper.find(".cx-social-open").remove();
        const value = (frm.doc[field] || "").trim();
        if (!value) return;
        const href = item[3](value);
        const label = item[4](value);
        const anchor =
            '<a href="' + frappe.utils.escape_html(href) + '" target="_blank" rel="noopener noreferrer">' +
            frappe.utils.escape_html(label) +
            "</a>";
        control.$wrapper.find(".control-value, .like-disabled-input").html(anchor);
        const $open = $(
            '<a class="cx-social-open btn btn-xs btn-default" target="_blank" rel="noopener noreferrer"></a>'
        )
            .attr({ href: href, title: __("Open {0}", [__(item[1])]) })
            .html('<i class="fa fa-external-link" aria-hidden="true"></i>');
        const $input = control.$wrapper.find(".control-input");
        if ($input.length) {
            $input.css({ display: "flex", alignItems: "center", gap: "6px" });
            $input.append($open);
        }
    });
}

function set_location_query(frm) {
	// Only the stores. Other warehouses are refused when the document is saved.
	frappe.call({
		method: "retail_consignor_management.locations.get_location_warehouses",
		callback: (r) => frm.set_query("locations", () => ({ filters: { name: ["in", r.message || []] } })),
	});
}
