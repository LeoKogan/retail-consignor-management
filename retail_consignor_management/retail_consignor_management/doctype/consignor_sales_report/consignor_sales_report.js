// Copyright (c) 2026, Nardo and contributors
frappe.ui.form.on("Consignor Sales Report", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Download CSV"), () => {
			window.open(
				"/api/method/retail_consignor_management.downloads.download_monthly_report?name=" +
					encodeURIComponent(frm.doc.name)
			);
		});
		if (frappe.user.has_role(["Consignor Manager", "System Manager"])) {
			const sent = frm.doc.report_sent || frm.doc.report_status === "Sent";
			frm.add_custom_button(sent ? __("Email Again") : __("Email to Consignor"), () => {
				if (frm.is_dirty()) {
					frappe.msgprint(__("Save the report first."));
					return;
				}
				frappe.confirm(
					sent
						? __("This report was already sent. Send it to {0} again?", [frm.doc.consignor_name])
						: __("Email this report to {0}?", [frm.doc.consignor_name]),
					() =>
						frappe
							.call({
								method: "retail_consignor_management.report_emails.send_report",
								type: "POST",
								args: { name: frm.doc.name, resend: sent ? 1 : 0 },
								freeze: true,
							})
							.then((r) => {
								frappe.show_alert(__("The report is on its way to {0}.", [r.message.sent_to]));
								frm.reload_doc();
							})
				);
			});
		}
		if (frm.doc.email_id) {
			frm.add_custom_button(__("View Consignor"), () => {
				frappe.set_route("Form", "Store Consignor", frm.doc.email_id);
			});
		}
	},
});
