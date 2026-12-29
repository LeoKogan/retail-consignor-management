// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt
frappe.ui.form.on("Consignor Applicant", {
    setup: function(frm) {
        if (frappe.user.has_role(["System Manager", "Consignor Manager"])) set_location_query(frm);
    },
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

        show_contract_signing(frm);
    }
});

const SIGNING_LABELS = {
    signed: [__("Signed online by the applicant"), "green"],
    signed_manually: [__("Signed contract uploaded by a manager"), "green"],
    awaiting: [__("Waiting for the applicant to sign online"), "blue"],
    expired: [__("Signing link expired. Resend the contract to issue a new link"), "orange"],
    no_link: [__("No signing link yet. Resend the contract to issue one"), "orange"],
    unavailable: [__("The signing link is not active while the status is not Contract Sent"), "gray"],
    not_sent: [__("Contract not sent yet"), "gray"],
};

function is_consignor_manager() {
    return frappe.session.user === "Administrator" || frappe.user.has_role(["System Manager", "Consignor Manager"]);
}

function show_contract_signing(frm) {
    if (frm.is_new() || !is_consignor_manager()) {
        return;
    }
    frappe.call({
        method: "retail_consignor_management.contract_signing.get_signing_status",
        args: { applicant: frm.doc.name },
        callback: function(r) {
            if (!r.message) return;
            const info = SIGNING_LABELS[r.message.status] || SIGNING_LABELS.not_sent;
            let text = info[0];
            if (r.message.status === "awaiting" && r.message.expires_on) {
                text += " (" + __("link expires on") + " " + frappe.datetime.str_to_user(r.message.expires_on) + ")";
            }
            if (r.message.status === "signed" && r.message.signed_on) {
                text += " (" + frappe.datetime.str_to_user(r.message.signed_on) + ")";
            }
            frm.dashboard.clear_headline();
            frm.dashboard.set_headline_alert(
                '<span class="indicator ' + info[1] + '">' + frappe.utils.escape_html(__("Contract signing") + ": " + text) + "</span>"
            );

            if (r.message.status === "awaiting") {
                frm.add_custom_button(__("Copy signing link"), function() {
                    frappe.call({
                        method: "retail_consignor_management.contract_signing.get_signing_link",
                        args: { applicant: frm.doc.name },
                        callback: function(res) {
                            if (res.message && res.message.link) {
                                frappe.utils.copy_to_clipboard(res.message.link);
                            } else {
                                frappe.msgprint(__("There is no active signing link. Use Resend contract to issue a new one."));
                            }
                        },
                    });
                }, __("Contract"));
            }

            if (frm.doc.application_status === "Contract Sent") {
                frm.add_custom_button(__("Resend contract"), function() {
                    frappe.confirm(
                        __("Send the contract again to {0}? A new signing link will be created and the previous link will stop working.", [frappe.utils.escape_html(frm.doc.email_id || "")]),
                        function() {
                            frappe.call({
                                method: "retail_consignor_management.contract_signing.resend_contract",
                                args: { applicant: frm.doc.name },
                                freeze: true,
                                callback: function() {
                                    frappe.show_alert({ message: __("Contract email queued"), indicator: "green" });
                                    frm.reload_doc();
                                },
                            });
                        }
                    );
                }, __("Contract"));
            }
        },
    });
}

function set_location_query(frm) {
	// Only the stores. Other warehouses are refused when the document is saved.
	frappe.call({
		method: "retail_consignor_management.locations.get_location_warehouses",
		callback: (r) => frm.set_query("locations", () => ({ filters: { name: ["in", r.message || []] } })),
	});
}
