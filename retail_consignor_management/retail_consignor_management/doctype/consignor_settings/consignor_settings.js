// Copyright (c) 2026, Nardo and contributors
frappe.ui.form.on("Consignor Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Preview Rent"), () => {
			if (frm.is_dirty()) {
				frappe.msgprint(__("Save your changes first. The preview uses the saved settings."));
				return;
			}
			frappe.call({
				method: "retail_consignor_management.rent.preview_rent",
				freeze: true,
				callback: (r) => show_rent_preview(r.message || [], frm.doc.charge_rent),
			});
		});
	},
});

function show_rent_preview(rows, is_on) {
	const esc = frappe.utils.escape_html;
	const has_gst = rows.some((row) => row.gst);
	const money = (value) => format_currency(value, frappe.boot.sysdefaults.currency);
	const intro = is_on
		? __("The next rent charge of each consignor.")
		: __("Rent is off, so none of this is charged. This is the next charge of each consignor if you turn it on today.");
	const body = rows
		.map(
			(row) => `<tr>
				<td>${esc(row.consignor_name)}</td>
				<td>${frappe.datetime.str_to_user(row.date)}</td>
				${has_gst ? `<td class="text-right">${money(row.net)}</td><td class="text-right">${money(row.gst)}</td>` : ""}
				<td class="text-right">${money(row.total)}</td>
				<td class="text-right">${money(row.account_balance)}</td>
			</tr>`
		)
		.join("");
	const table = `<table class="table table-bordered"><thead><tr>
			<th>${__("Consignor")}</th><th>${__("Date")}</th>
			${has_gst ? `<th class="text-right">${__("Before GST")}</th><th class="text-right">${__("GST")}</th>` : ""}
			<th class="text-right">${__("Rent")}</th><th class="text-right">${__("Balance Today")}</th>
		</tr></thead><tbody>${body}</tbody></table>`;
	const dialog = new frappe.ui.Dialog({ title: __("Preview Rent"), size: "large" });
	dialog.$body.html(`<p>${intro}</p>${rows.length ? table : `<p>${__("No consignor pays rent with these settings.")}</p>`}`);
	dialog.show();
}
