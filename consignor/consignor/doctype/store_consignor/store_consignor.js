// koganyyc01 / 2026-08-22 — consignor portal foundation
// Copyright (c) 2026, Nardo and contributors
frappe.ui.form.on("Store Consignor", {
    refresh: function(frm) {
        if (!frm.doc.name) return;
        if (frappe.user.has_role("System Manager") || frappe.user.has_role("Consignor Manager")) {
            frm.add_custom_button(__("Create Portal User"), function() {
                frappe.prompt([
                    {fieldname: "email", fieldtype: "Data", label: "Email", options: "Email", default: frm.doc.email, reqd: 1},
                    {fieldname: "send_welcome", fieldtype: "Check", label: "Send welcome / password email", default: 1}
                ], function(values) {
                    frappe.call({
                        method: "consignor.portal.create_portal_user",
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
    }
});
