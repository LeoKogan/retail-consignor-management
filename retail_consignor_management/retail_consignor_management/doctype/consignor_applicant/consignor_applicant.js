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

        show_photos(frm);
        show_social_links(frm);
        show_terms_button(frm);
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

function show_social_links(frm) {
    const instagram = (frm.doc.instagram || "").trim().replace(/^@/, "");
    if (instagram && frm.fields_dict.instagram) {
        const href = "https://instagram.com/" + encodeURIComponent(instagram);
        frm.fields_dict.instagram.$wrapper.find(".control-value, .like-disabled-input").html(
            '<a href="' + href + '" target="_blank" rel="noopener noreferrer">@' + frappe.utils.escape_html(instagram) + "</a>"
        );
    }
    const website = (frm.doc.website || "").trim();
    if (website && frm.fields_dict.website) {
        const href = /^https?:\/\//i.test(website) ? website : "http://" + website;
        frm.fields_dict.website.$wrapper.find(".control-value, .like-disabled-input").html(
            '<a href="' + frappe.utils.escape_html(href) + '" target="_blank" rel="noopener noreferrer">' + frappe.utils.escape_html(website) + "</a>"
        );
    }
    [
        ["etsy", (value) => /^https?:\/\//i.test(value) ? value : "https://www.etsy.com/shop/" + encodeURIComponent(value.replace(/^shop\//i, ""))],
        ["facebook", (value) => /^https?:\/\//i.test(value) ? value : "https://www.facebook.com/" + encodeURIComponent(value.replace(/^@/, ""))],
        ["tiktok", (value) => /^https?:\/\//i.test(value) ? value : "https://www.tiktok.com/@" + encodeURIComponent(value.replace(/^@/, ""))],
    ].forEach(([field, toUrl]) => {
        const value = (frm.doc[field] || "").trim();
        if (!value || !frm.fields_dict[field]) return;
        const href = toUrl(value);
        frm.fields_dict[field].$wrapper.find(".control-value, .like-disabled-input").html(
            '<a href="' + frappe.utils.escape_html(href) + '" target="_blank" rel="noopener noreferrer">' + frappe.utils.escape_html(value) + "</a>"
        );
    });
}

function show_photos(frm) {
    const field = frm.get_field("product_photos_view");
    if (!field) return;
    const wrapper = $(field.wrapper).empty();
    const row = $('<div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px"></div>').appendTo(wrapper);
    (frm.doc.product_photos || []).forEach((photo, i) => {
        if (!photo.image) return;
        const label = __("Photo {0}", [i + 1]);
        $('<a target="_blank" rel="noopener"></a>')
            .attr({ href: photo.image, title: label })
            .append(
                $('<img loading="lazy" style="width:140px;height:140px;object-fit:cover;border:1px solid var(--border-color);border-radius:var(--border-radius)">')
                    .attr({ src: photo.image, alt: label })
            )
            .appendTo(row);
    });
}

function show_terms_button(frm) {
    if (frm.is_new() || !is_consignor_manager() || frm.doc.application_status !== "Terms Shared") {
        return;
    }
    const sent_on = frm.doc.terms_email_sent_on;
    frm.add_custom_button(sent_on ? __("Send terms again") : __("Send terms"), function() {
        const email = frappe.utils.escape_html(frm.doc.email_id || "");
        frappe.confirm(
            sent_on
                ? __("The terms were already emailed on {0}. Send them to {1} again?", [frappe.datetime.str_to_user(sent_on), email])
                : __("Email the terms to {0}?", [email]),
            function() {
                frappe.call({
                    method: "retail_consignor_management.terms.send_terms",
                    args: { applicant: frm.doc.name },
                    freeze: true,
                    callback: function() {
                        frm.reload_doc();
                    },
                });
            }
        );
    }, __("Terms"));
}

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
