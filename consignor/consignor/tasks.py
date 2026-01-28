# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import formatdate, flt, today, get_site_path
import csv


def send_reports_to_consignors():
    """
    Scheduled task to send monthly sales reports to consignors.
    Finds all reports with status 'New' and emails them with PDF attachment.
    """
    DOCTYPE = "Consignor Sales Report"
    PRINT_FORMAT = "Format for Consignor Monthly Sales Report"

    names = frappe.get_all(
        DOCTYPE,
        filters={"report_status": "New"},
        pluck="name"
    )

    if not names:
        return

    for name in names:
        try:
            doc = frappe.get_doc(DOCTYPE, name)
            frappe.log_error(
                message=f"Executing Send Report Consignor for {name}",
                title="Executing Send Report Consignor"
            )

            consignor_name = (doc.consignor_name or "").strip() or "Consignor"
            recipient_email = (doc.email_id or "").strip()
            total_payment = flt(doc.total_payment_to_artisan or 0)
            total_gst = flt(doc.total_gst or 0)
            payment_method = (doc.artisan_payment_method or "").strip().lower()
            etransfer_code = (doc.etransfer_code or "").strip() or "[Password Not Provided]"

            if not recipient_email:
                frappe.log_error(
                    f"No email on file for {DOCTYPE} {doc.name}. Leaving status as 'New'.",
                    title=f"{DOCTYPE}: Missing recipient email"
                )
                continue

            try:
                month_label = formatdate(doc.month_of_sales, "MMMM yyyy")
            except Exception:
                month_label = str(doc.month_of_sales or "this month")

            subject = f"Crafted Monthly Sales Report for {consignor_name}"

            # Build HTML body
            email_message = f"""
                <p>Dear <strong>{frappe.utils.escape_html(consignor_name)}</strong>,</p>

                <p>Please find attached your monthly report for <strong>{frappe.utils.escape_html(month_label)}</strong>.</p>

                <p>
                    Total payment for the month is <strong>${total_payment:,.2f}</strong>
            """

            if total_gst > 0:
                email_message += f""". This includes <strong>${total_gst:,.2f} of GST</strong>."""

            email_message += "</p>"

            email_message += """
                <p>
                    Please send us your invoice at your earliest convenience to
                    <a href="mailto:invoices@craftedgoods.ca">invoices@craftedgoods.ca</a>.
                </p>
            """

            if payment_method in ["e-transfer", "etransfer", "e transfer"]:
                email_message += f"""
                    <p>
                        Your payment will be sent via <strong>e-transfer</strong> to the email we have on file.<br>
                        Password to accept the transfer: <strong>{frappe.utils.escape_html(etransfer_code)}</strong>
                    </p>
                """
            elif payment_method == "eft":
                email_message += """
                    <p>
                        Your payment will be made via <strong>EFT (Electronic Funds Transfer)</strong> within the next 10 days.
                    </p>
                """
            elif payment_method == "wire":
                email_message += """
                    <p>
                        We will initiate a <strong>wire transfer</strong> to the bank account you provided.
                    </p>
                """
            else:
                email_message += """
                    <p>
                        <strong>Note:</strong> Your payment method is not specified. Please confirm your preferred method as soon as possible.
                    </p>
                """

            email_message += """
                <p>
                    You can find your sales report and current inventory attached as well.
                    Also, you can find this and all other reports at
                    <a href="https://erp.craftedgoods.ca/consignor-monthly-report" target="_blank" rel="noopener">
                        https://erp.craftedgoods.ca/consignor-monthly-report
                    </a>.
                </p>

                <p>
                    <strong>Thank you for supporting local!</strong><br><br>
                    <em>The CRAFTED Team</em><br>
                    +1-587-597-3900
                </p>
            """

            # Generate PDF
            pdf_content = frappe.get_print(
                DOCTYPE,
                doc.name,
                print_format=PRINT_FORMAT,
                as_pdf=True
            )
            filename = f"{DOCTYPE} - {doc.name}.pdf"

            # Send email
            frappe.sendmail(
                recipients=[recipient_email],
                subject=subject,
                message=email_message,
                attachments=[{"fname": filename, "fcontent": pdf_content}],
            )

            # Update status
            frappe.db.set_value(DOCTYPE, doc.name, "report_status", "Sent", update_modified=True)
            frappe.db.commit()

        except Exception as e:
            frappe.log_error(
                message=f"Error on Send Report to Consignor: {str(e)}",
                title=f"{DOCTYPE}: Failed to send for {name}"
            )
            frappe.db.rollback()


def generate_consignor_fees_report():
    """
    Scheduled task to generate a daily report of consignor scheduled fees.
    Sends a CSV report via email.
    """
    consignors = frappe.get_all(
        'Store Consignor',
        fields=['name', 'brand_name', 'email_id'],
        filters={'enabled': 1}
    )

    # Prepare CSV data
    csv_data = [["Brand Name", "Email Address", "Fee Type", "First Payment Date", "Frequency", "Amount"]]

    for cons in consignors:
        # Fetch child table data for each consignor
        fees = frappe.get_all(
            'Consignor Scheduled Fees',
            fields=['consignor_fee_name', 'first_payment_date', 'frecuency', 'amount'],
            filters={'parent': cons.name}
        )
        for fee in fees:
            csv_data.append([
                cons.brand_name,
                cons.email_id,
                fee.consignor_fee_name,
                str(fee.first_payment_date) if fee.first_payment_date else "",
                fee.frecuency,
                str(fee.amount) if fee.amount else "0"
            ])

    # Convert to CSV string
    import io
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerows(csv_data)
    csv_content = output.getvalue()

    # Send email with CSV attachment
    frappe.sendmail(
        recipients=["nardo.kogan@gmail.com"],  # TODO: Make this configurable
        subject="Daily Consignor Fees Report",
        message="Please find attached the daily consignor fees report.",
        attachments=[{
            'fname': 'daily_consignor_report.csv',
            'fcontent': csv_content.encode('utf-8')
        }]
    )
