// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt

frappe.ui.form.on("Consignor Product", {
    refresh: function(frm) {
        // See in Vend button
        frm.add_custom_button(__("See in Vend"), function() {
            window.open("https://crafted.retail.lightspeed.app/product/" + frm.doc.vend_product_id + "/update");
        });
    },

    validate: function(frm) {
        // Sum quantities & check duplicate outlets
        let total_qty = 0;
        const seenOutlets = new Set();

        (frm.doc.quantity_per_outlet || []).forEach(row => {
            const qty = flt(row.quantity_in_stock) || 0;
            total_qty += qty;

            if (row.outlet_id) {
                if (seenOutlets.has(row.outlet_id)) {
                    frappe.msgprint(
                        __('There is more than one stock entry for Outlet: {0}', [row.outlet_id])
                    );
                    frappe.validated = false;
                } else {
                    seenOutlets.add(row.outlet_id);
                }
            }
        });

        frm.set_value('quantity_in_stock', total_qty);

        // Build product_sku = "prefix - code"
        const prefix = (frm.doc.consignor_prefix || '').toString().trim();
        const code = (frm.doc.consignor_code || '').toString().trim();

        if (prefix && code) {
            frm.set_value('product_sku', prefix + '-' + code);
        }
    }
});

// Child table events for Consignor Product Stock
frappe.ui.form.on('Consignor Product Stock', {
    quantity_per_outlet_add: function(frm) {
        $.each(frm.doc.quantity_per_outlet, function(i, d) {
            d.product_sku = frm.doc.name;
            cur_frm.refresh_field('quantity_per_outlet');
        });
    }
});
