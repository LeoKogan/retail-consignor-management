// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt

frappe.ui.form.on("Consignor Sales Report", {
    refresh: function(frm) {
        // View Consignor button
        frm.add_custom_button(__("View Consignor"), function() {
            window.open("/app/store-consignor/" + frm.doc.email_id);
        });

        // Download CSV button
        frm.add_custom_button(__('Download CSV'), function() {
            // Helper function to sanitize data by replacing commas
            const sanitize = (value) => {
                if (typeof value === 'string') {
                    return value.replace(/,/g, ' ');
                }
                return value || 0;
            };

            // First header row
            let mainHeader = [
                'Report Date', 'Month of Sales', 'Consignor Name',
                'Total Vendor Sales', 'Total GST', 'Total Payment to Artisan'
            ];

            // Second header row for the child table
            let childHeader = [
                'Product Name', 'SKU', 'Supply Price', 'Sale Price',
                'Quantity Sold', 'Total Monthly Sales Product',
                'Current Inventory', 'Discounted Amount', 'Comments',
                'Errors', 'Item Notes'
            ];

            // Data array for main fields
            let mainData = [
                [
                    sanitize(frm.doc.report_date),
                    sanitize(frm.doc.month_of_sales),
                    sanitize(frm.doc.consignor_name),
                    sanitize(frm.doc.total_month_sales),
                    sanitize(frm.doc.total_gst),
                    sanitize(frm.doc.total_payment_to_artisan)
                ]
            ];

            // Data array for child table rows
            let childData = [];
            (frm.doc.summary_of_consignor_sales || []).forEach(row => {
                childData.push([
                    sanitize(row.product_name),
                    sanitize(row.sku),
                    sanitize(row.supply_price),
                    sanitize(row.product_price),
                    sanitize(row.sold_qty),
                    sanitize(row.artistant_total_per_item),
                    sanitize(row.current_inventory),
                    sanitize(row.discounts),
                    sanitize(row.comments),
                    sanitize(row.errors),
                    sanitize(row.item_notes)
                ]);
            });

            // Combine all data into CSV format
            let csvContent = "data:text/csv;charset=utf-8,"
                + mainHeader.join(",") + "\n"
                + mainData.map(row => row.join(",")).join("\n")
                + "\n"
                + childHeader.join(",") + "\n"
                + childData.map(row => row.join(",")).join("\n");

            // Create a download link and trigger the download
            let encodedUri = encodeURI(csvContent);
            let link = document.createElement("a");
            link.setAttribute("href", encodedUri);
            link.setAttribute("download", frm.doc.name + ".csv");
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
        });
    }
});
