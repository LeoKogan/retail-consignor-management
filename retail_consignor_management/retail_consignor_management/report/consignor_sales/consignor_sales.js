// Copyright (c) 2026, Nardo and contributors
frappe.query_reports["Consignor Sales"] = {
	filters: [
		{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date", default: frappe.datetime.month_start(), reqd: 1 },
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
		{ fieldname: "consignor", label: __("Consignor"), fieldtype: "Link", options: "Store Consignor" },
		{ fieldname: "outlet", label: __("Store"), fieldtype: "Data" },
		{ fieldname: "product", label: __("Product"), fieldtype: "Link", options: "Consignor Product" },
	],
	// product, sale_doctype and sale_record come with every row (consignor_sales.py), but have no column.
	formatter(value, row, column, data, default_formatter) {
		const text = default_formatter(value, row, column, data);
		if (!value || !data) return text;
		if (column.fieldname === "sku" && data.product && frappe.model.can_read("Consignor Product")) {
			return consignor_sales_link(frappe.utils.get_form_link("Consignor Product", data.product), text);
		}
		if (column.fieldname === "invoice_number" && data.sale_record) {
			if (data.sale_doctype && frappe.model.can_read(data.sale_doctype)) {
				return consignor_sales_link(frappe.utils.get_form_link(data.sale_doctype, data.sale_record), text);
			}
			// A past sale without an invoice, or no right to open invoices: this page lists
			// every consigned line of the receipt.
			const url = `/consignor-sales?consignor=&invoice=${encodeURIComponent(data.sale_record)}`;
			return consignor_sales_link(url, text, true);
		}
		return text;
	},
};

function consignor_sales_link(url, text, new_tab) {
	return `<a href="${frappe.utils.escape_html(url)}"${new_tab ? ' target="_blank"' : ""}>${text}</a>`;
}
