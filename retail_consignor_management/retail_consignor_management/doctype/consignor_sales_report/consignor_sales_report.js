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
		if (frm.doc.email_id) {
			frm.add_custom_button(__("View Consignor"), () => {
				frappe.set_route("Form", "Store Consignor", frm.doc.email_id);
			});
		}
	},
});
