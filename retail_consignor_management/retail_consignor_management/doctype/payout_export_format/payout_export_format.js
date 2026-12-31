frappe.ui.form.on("Payout Export Format", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Preview"), () => {
			frappe.call({
				method: "retail_consignor_management.payout_export.preview_format",
				args: { export_format: frm.doc.name },
				freeze: true,
				callback(r) {
					const p = r.message || {};
					let body;
					if (p.note) {
						body = `<p>${frappe.utils.escape_html(p.note)}</p>`;
					} else if (p.file_type === "Excel (.xlsx)") {
						const rows = (p.rows || [])
							.map((row, i) => `<tr>${row.map((c) => (i === 0 && frm.doc.include_header_row ? `<th>${frappe.utils.escape_html(c)}</th>` : `<td>${frappe.utils.escape_html(c)}</td>`)).join("")}</tr>`)
							.join("");
						body = `<div style="overflow:auto"><table class="table table-bordered table-sm" style="white-space:nowrap">${rows}</table></div>`;
					} else {
						body = `<pre style="white-space:pre;overflow:auto">${frappe.utils.escape_html(p.text || "")}</pre>`;
					}
					const bank = p.legacy
						? `<p class="text-muted">${__("Bank details come from the old site configuration. Set the Bank Account on this format.")}</p>`
						: p.bank_account
						? `<p class="text-muted">${__("Bank Account")}: ${frappe.utils.escape_html(p.bank_account)}</p>`
						: `<p class="text-danger">${__("No Bank Account is set, so the store bank details are blank.")}</p>`;
					const d = new frappe.ui.Dialog({ title: __("Preview: {0}", [p.filename || frm.doc.name]), size: "extra-large" });
					d.$body.html(bank + body);
					d.show();
				},
			});
		});
	},
});
