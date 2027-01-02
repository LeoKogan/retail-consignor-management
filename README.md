# Consignor

Consignment management for Frappe v16 and ERPNext v16. Consignors sign in to a website portal and see only their own products, drop-offs, returns, sales, monthly reports, and ledger history.

## Fresh install

Requirements: Frappe v16, ERPNext v16, Frappe HR (`hrms`) v16 and the [Retail Store app](https://github.com/LeoKogan/retail-store) (`retail_store`). This app can't be installed without them. Retail Store owns the staff portal (`/staff`, `/clock`, `/manage-shifts`) and Consignor owns the consignor portal.

On a bench that already has ERPNext, get the apps in this order:

```bash
bench get-app hrms --branch version-16
bench get-app https://github.com/LeoKogan/retail-store.git --branch develop
bench get-app https://github.com/LeoKogan/retail-consignor-management.git --branch develop
bench --site your-site install-app hrms
bench --site your-site install-app retail_store
bench --site your-site install-app retail_consignor_management
bench --site your-site migrate
```

If a site already has this app without Retail Store, back it up and install `hrms` and `retail_store` before you run `migrate`. Until then `migrate` stops with a message that says so.

Use `version-16` instead of `develop` once this version has been merged there. On Frappe Cloud, add all three apps to the bench, deploy, and install Frappe HR, Retail Store and then **Retail Consignor Management** on the new site.

The app can be installed before the ERPNext setup wizard creates a Company. Installation creates only configuration:

- Roles: Consignor, Consignor User, Consignor Manager, Store Associate, Store Manager, and Sales Associate. Existing roles are preserved, and no role is assigned to a user automatically.
- Custom Fields and Property Setters for Item, Consignor Product, drop-offs, returns, and Stock Entry.
- Approval workflows for Consignor Dropoff and Consignor Adjustment.
- Applicant email notifications.
- The Consignor workspace and, on Frappe releases that support it, a collapsible Consignors section in the Selling, Stock, and Buying sidebars.
- A **Consignment Stock Clearing** liability account for the company, created during installation or when the company is created.

No sample consignors, products, users, or transactions are installed. To load anonymized test records through Data Import, follow [`sample_data/README.md`](sample_data/README.md).

## Post-install configuration

1. Complete the ERPNext setup wizard, or create a **Company** with a chart of accounts and at least one enabled, non-group **Warehouse**. Set the default company in **Global Defaults**.
2. Open **Consignor Settings** and select the Company. Optionally set a default warehouse, restrict the allowed warehouses, and choose a different clearing account. If Company is left blank, the app uses the site configuration value `consignor_company`, then Global Defaults, then the only company on the site.
3. Assign **Consignor Manager**, **Store Manager**, or **Store Associate** to staff who handle consignment. All three can receive and approve drop-offs in Desk. Only **Consignor Manager** can create and approve returns and inventory adjustments. A staff member's default warehouse comes from their Warehouse user permission, user default, POS Profile, or Employee branch matching a warehouse name, then from Consignor Settings.
4. Create a default outgoing **Email Account**. Notifications are skipped until outgoing email is available, and setting an applicant to **Contract Sent** fails until it is configured. **Applicant Notification Email** in **Consignor Settings** defaults to `shop@craftedgoods.ca` when it is empty. Separate multiple addresses with commas. If staff clear that setting, the app emails enabled users with the Consignor Manager role, or Store Manager if none have that role, and also creates an in-app notification for them. Review the three notifications for **Consignor Applicant** and adjust their text if needed. To email applicants your terms, read **Terms Email** in **Consignor Settings**, correct it, and turn on **Send the Terms Email**. It is off by default. Set `host_name` in the site config to the public site URL, including `https://`, so welcome and signing links are reachable from outside. After migrate, the standard **Sent via ERPNext** email footer is replaced with Crafted Goods unless staff already saved a custom footer.
5. Optionally create **Consignor Category** records.
6. Add consignors in either of these ways:
   - Create a **Consignor Applicant**, or have the applicant use the public **/consignor-applicant** form. Applicants can add up to 10 photos. **Terms Shared** is an optional step before the contract. **Accepted** only marks the application as accepted. Optionally set **Consignor Prefix** before the contract goes out; it must be unique among Store Consignors. Leave it blank to generate a unique prefix from the brand name. Set it to **Contract Sent** to email the contract PDF. After uploading the returned file to **Signed Contract**, set the status to **Contract Signed** or **Consignor Created**. This creates or links the Consignor, its Brand, and a website user. If online signing records the signature but conversion fails, the applicant sees a thank-you, staff are notified, and a manager can use **Contract > Retry consignor conversion**. The same steps are on the website at **/consignor-applicants**, in the shared menu of everyone who can read Consignor Applicant in Desk. Each button there says whether it emails the applicant.
   - Create a Brand and a **Store Consignor**, then use **Create Portal User** on the Store Consignor.
7. Create **Consignor Product** records or let consignors submit them through the portal, and approve them. To post ERPNext stock, link each product to a stock **Item** in the product's **Item** field.
8. In **Consignor Settings**, enable **Post ERPNext Stock Entries** when approved drop-offs and returns should create ERPNext Stock Entries. It is disabled by default. The site configuration flag `dropoff_posts_stock` also enables it.

Optional configuration:

- Contract email: the app installs the Email Template **Contract to New Consignor** and the Print Format **Consignor Applicant Contract**. These are overwritten on migration; customize their files in the app. Desk PDF downloads of this app's print formats inline local CSS and images, so they do not fetch `host_name`.
- Payment file export: set `consignor_payout_header` in the site configuration. Keep bank details there, never in the repository.
- Branch mapping: set `consignor_branch_warehouses` in the site configuration to map Employee branches to warehouses whose names differ.

To rerun the idempotent setup manually:

```bash
bench --site your-site execute retail_consignor_management.consignment_dropoff.setup_stage3
```

## Applications

- The public form is at **/consignor-applicant**. The website top bar, footer and login page link to it as **Apply to consign**. After a successful application the visitor sees a thank-you page.
- Instagram, website, Etsy, Facebook and TikTok are optional. If they are filled, the handle or URL is checked and stored as a link. An empty submit names every missing required field.
- **Send the Terms Email** stays off by default.
- The public form takes up to 10 photos: JPG, PNG or WebP. Each one is checked on the server, saved again as a JPEG without its location data, and stored as a private file that only a Store Manager or Consignor Manager can open. People who aren't signed in can send 10 applications with photos an hour from one address, and 100 a day in total. Applications without photos still work after that.
- **Terms Shared** emails the applicant the terms from **Consignor Settings**, once, the first time a Store Manager or Consignor Manager sets that status, and only when **Send the Terms Email** is on. Coming back to the status, imports and updates send nothing. **Terms > Send terms again** sends them on purpose.
- Application Status changes are checked on save. Allowed moves: Received → Terms Shared, Hold, Accepted, Rejected, Contract Sent, Contract Received, Contract Signed, Consignor Created; Terms Shared → Hold, Accepted, Rejected, Contract Sent, Contract Received, Contract Signed, Consignor Created; Hold → Received, Terms Shared, Accepted, Rejected, Contract Sent, Contract Received, Contract Signed, Consignor Created; Accepted → Hold, Rejected, Contract Sent, Contract Received, Contract Signed, Consignor Created; Contract Sent → Hold, Contract Signed, Contract Received, Declined Terms, Consignor Created; Contract Received → Hold, Contract Signed, Consignor Created, Declined Terms; Contract Signed → Consignor Created. Contract Signed and Consignor Created still need the signed contract attached. Consignor Created, Rejected and Declined Terms are final. A System Manager can override a final or otherwise blocked move. Received cannot jump to Declined Terms, and Consignor Created cannot go back to Contract Received.

## Drop-offs and returns

- An approved **Consignor Dropoff** increases the consignor's stock and writes a ledger entry. When stock posting is enabled, it also creates a Material Receipt at the retail price multiplied by the consignor rate (default 50%).
- The **ledger** lists all of a consignor's activity: sales, sale returns, payouts, consignor stock drop-offs, consignor stock returns, adjustments and inventory counts, and cancellations of them. A **consignor stock return** goes back to the consignor. A **sale return** is a product that a customer brings back: it goes back into the store's stock, and the consignor's share is taken back at the rate of the original sale. After a payout this can make the balance negative, which comes off the next payout. Sales show the invoice number, or the receipt number of a sale copied from an older till. POS and Sales Invoice sales add the consignor's share to **Account Balance**, and payouts are taken from it.
- **Rent and fees** are deducted from what the consignor earns, as **Consignor Fee** records. They are never billed. They show in the ledger, on `/consignor-fees`, on the monthly report and on the payout. Nothing is charged until **Charge Rent Automatically** is on in Consignor Settings; use **Preview Rent** there first to see who pays what, and when.
  - The starting value is $25 a month, without GST, for each of the **Locations** on the consignor, from 90 days after the contract start, deducted at the start of every month. **Months per Rent Charge** changes that, for example to three months at once. Applicants tick their stores on the application, and staff can change them there or, after signing, on the consignor. A contract can't be sent without locations. A consignor without locations pays no standard rent, and Preview Rent names them. On the **Consignor Fees** tab of a consignor, choose the locations, their own amount or no rent, and list extra shelves or other spaces with their own rent. The contract takes the rent per location from the settings when it is sent. Its text always says 90 days and every month, so change that text if you change those settings. Contracts sent or signed before that text changed keep the earlier text until they are sent again.
  - A period that already started is never charged when rent is turned on. **Next Rent Date** on the consignor shows when the next charge is. It can be moved later, not into the past. A month of a rented space is charged when the space is rented on the first day of that month.
  - Disabled consignors, and those with the contract status Terminated or On Hold or a contract that has ended, are not charged. A period in which staff already charged rent by hand is skipped.
  - The payout and the monthly report show the sales share, less rent, equals the payout. Rent above the sales is carried forward and deducted from later sales: the balance is below zero until then, and there is no payout.
  - Cancel a Consignor Fee to give it back. The ledger keeps the charge and the reversal. Create one by hand for a one-time fee.
  - Each fee has a Journal Entry when stock posting is on: it lowers the cost of the consignor's goods. Rent is never income and has no invoice.
- **Payouts in the accounts:** every submitted payout has a Journal Entry, and cancelling it cancels the entry. Set the accounts under **Accounts** in Consignor Settings, or leave them empty to use the company's default bank, cash and cost of goods sold accounts. A payout stops with a message when an account is missing. Turn **Record Payouts and Rent in the Accounts** off to record them yourself.
  - With stock posting on, a sale already books the consignor's share as cost, so a payout is taken from **Consignment Stock Clearing**. With it off, the payout itself is the cost, already lower by the rent.
  - Prices, rates and consignor discounts that change after a drop-off leave a difference on the clearing account. Lost products that the store pays for are not booked as a loss. Payouts made before this was recorded have no entry.
- **Store credit** is held by the Retail Store app on the consignor's **Customer** record, so it can be spent at the till. A payout can be all store credit or a percentage of it (**Store Credit (%)**), and the rest is paid by the payment method. The part taken as store credit gets the bonus from Consignor Settings (10%), the money part does not. New payouts start with the consignor's own **Take as Store Credit (%)**. The bank files hold only the money part. It needs **Set Up Store Credit** in Retail Store Settings first. The customer is found by email or created with the first such payout. A payout can't be cancelled once its credit is spent.
- The **Details** page shows the emails logged on the Store Consignor as a conversation. Consignors only see emails they sent or received. Managers see all of them. Comments and notes are never shown.
- New products are counted in **Unit**, and so are the Items made from them. A manager can choose another **Unit of Measure** on the product until its Item is made. Products of Items that already exist keep the unit of the Item.
- **Discounts:** when the store gives a discount, on the product, at the till, or by the automatic age and expiry discounts, the consignor is still paid their share of the full price. When the consignor gives it, the new price is split at the rate of the product, or the consignor's overall rate. A discount at the till on top of the consignor's own discount doesn't lower their share further. A new discount on a product replaces the one it has. **Consignor Is Paid On** on the product shows the price that counts, and the Consignor Sales report shows the **Discount Paid by Store**.
- When a manager approves an edited price, the Item Price in the default selling price list changes to match. Manual prices, their end date, and automatic age and expiry discounts change it too.
- Reports in the Consignment menu: **Consignor Sales** lists every sale, **Consignor Sales Summary** adds them up for each consignor with the balance owed today, and **Consignor Inventory** shows the stock each consignor has in the stores and its value. Consignors can download their sales and monthly reports as CSV files from the portal, and print a monthly report.
- Outlets are ERPNext warehouses. Set **Outlet Warehouse Group** in Consignor Settings to a group warehouse, and every enabled warehouse under it is an outlet. Without a group, list them under **Outlets** there. With neither, the app uses the warehouses under the group named **Retail**, which the Retail Store app creates. Other warehouses are never offered or accepted. With stock posting enabled, drop-offs, returns, adjustments and counts ask for the outlet, and products show what each outlet holds. Quantities come from ERPNext stock, less sales of tills that are still open. Without stock posting there is only a total.
- A Consignor Manager moves products between outlets at `/consignor-transfer` (**Transfer Stock** in the Consignment menu), which submits a Material Transfer. A transfer or consignor stock return is refused when the chosen outlet holds too few. Transfers made directly in ERPNext appear in the consignor's ledger too. The transfer page and `/consignor-adjustments` list each transfer, adjustment or count once; open it to see its products.
- Products can be imported from the app's own template or from a Shopify product export. A Shopify file is copied once: products that don't fit are skipped with a reason, stock figures are ignored, and new products wait for approval.
- Consignors tick which products to sell on the store's website too. Staff save the page address on the product once it is online, and the consignor sees the link. The app does not publish products by itself.
- Inventory counts are entered at `/consignor-adjustments` by a Consignor Manager. When stock posting is enabled, adjustments and counts also create a Material Receipt or Material Issue in the chosen store, so warehouse stock follows.
- Consigned products are also part of the store counts at `/inventory-count` in the Retail Store app. When a Store Manager completes such a count, the app compares each consigned product with the consignor's stock record and creates **Consignor Adjustments** for the differences: for each consignor one for missing pieces and one for extra pieces, linked to the count. They wait in **Prepared** for a Consignor Manager, and no consigned stock changes before they are approved. Missing pieces start with the responsibility **Store**, which pays the consignor. Choose **Consignor** to pay nothing. To refuse an adjustment, delete it. When a product is counted again before its adjustment is approved, the later count replaces it. This needs stock posting, and the store must be one of the outlets.
- **Consignor Stock Differences** (report, for Consignor Managers) lists products whose stock on the consignor's record differs from the stock of the Item in all stores together. It is checked every day, and Consignor Managers get a notification in the Desk while there are differences. Nothing is corrected automatically.
- The store pays the consignor for **lost and damaged** products, and for products missing in a count: the consignor's share of today's price goes on their balance and in the ledger. **Found again** takes that payment back. **Correct the quantity**, or a count with **Pay the consignor for missing products** off, changes stock without a payment.
- Drop-off and return forms in the portal can be filled from a CSV or Excel file with the columns **SKU** and **Qty**. The form has a template to download. If any row has a problem, nothing is imported and each problem is listed with its row.
- Approving a portal **Consignor Return** creates and submits a **Consignor Adjustment**. Staff can also create a Consignor Adjustment directly. When stock posting is enabled, an approved adjustment creates a Material Issue.
- A **Consignor Adjustment** created directly in Desk requires a **Responsibility** for the whole adjustment. **Store** (the store broke or lost the products) removes the stock and credits the consignor the same share as a sale at the current price. **Consignor** (defective or arrived damaged) removes the stock and credits nothing. Both write a **Damage** ledger entry. Earlier adjustments and products returned through an approved portal **Consignor Return** keep their previous **Return** ledger entries.
- Cancelling an approved drop-off or adjustment reverses its stock movements and any amount credited to the consignor.
- After turning on stock posting on a site where consignors already have stock, run `retail_consignor_management.consignment_dropoff.post_opening_stock` once. It uses **Quantity Per Outlet** on the products to choose the stores, and returns the products it left out. Add `--kwargs "{'preview': 1}"` to see the result without posting. If the products were copied from another system without ERPNext prices, run `retail_consignor_management.pricing.add_missing_item_prices` too, because the till can't sell an Item without a price. Don't also repost earlier documents, or their stock is received twice.
- Drop-offs, returns and adjustments copied from an older system must have a name that starts with `HIST-`. Approving, cancelling or reposting them never moves stock or changes the ledger, because today's quantities already include them.
- Past sales copied from another system as Sales Invoices need `is_backfilled_sale = 1`, a field of the Retail Store app. They then credit no consignor, change no stock and stay out of the consignor sales report, because the same sales are copied as **Consignor Product Sale** records.
- Documents approved while stock posting was disabled can be posted later with `retail_consignor_management.consignment_dropoff.repost_dropoff_stock` or `retail_consignor_management.consignment_dropoff.repost_adjustment_stock`.

## Portal

Consignors sign in at `/login` and land on `/consignor/home`.

| Page | Path |
| --- | --- |
| Home | `/consignor/home` |
| Products | `/consignor-products` |
| Consignor Stock Drop-offs | `/consignor-dropoff` |
| Consignor Stock Returns | `/consignor-return` |
| Ledger | `/consignor-ledger` |
| Rent and fees | `/consignor-fees` |
| Sales | `/consignor-sales` |
| Monthly reports | `/consignor-monthly-report` |
| Send reports (consignor managers) | `/consignor-send-reports` |

Sales reports combine submitted ERPNext Sales Invoices for linked Items with **Consignor Product Sale** records. Do not record the same sale in both places. Managers generate monthly reports with `retail_consignor_management.monthly_reports.generate_monthly_report` (POST, with `consignor` and `month` as `YYYY-MM`), or for every consignor at once on `/consignor-send-reports`. That page also emails the reports, one or all, and records when and to whom. **Consignor Settings > Monthly Report Emails** can create and send them automatically each month. This is on for a new site. Updating an existing site keeps its current setting.

The portal's **Print / PDF** link, Desk printing and the PDF attached to the monthly email all use the standard Print Format **Format for Consignor Monthly Sales Report**, with the PDF generator chosen in **Print Settings**. The report ends with **Products and Stock**, which starts on a new printed page and shows each warehouse's stock at the end of the report month. The email also keeps its CSV attachment.

## Fixtures

`retail_consignor_management/hooks.py` registers only the configuration fixtures shipped in `retail_consignor_management/fixtures/`. The Item and Consignor Product Custom Fields and Property Setters moved here from the `retail` app and belong to the **Retail Consignor Management** module.

## Local checks

These checks do not need a Frappe site:

```bash
python3 scripts/verify_fresh_install.py
python3 scripts/verify_fresh_install.py --retail /path/to/retail-store
python3 -m unittest discover -s tests -v
```

GitHub runs them on every pull request, and also installs the app with Retail Store on a new ERPNext v16 site and tests drop-offs, sales and payouts there (`retail_consignor_management/tests/test_consignment_site.py`). See `.github/workflows/ci.yml`. They need `jinja2`, `beautifulsoup4` and `pillow`.

## Consignor Status

**Consignor Status** stores each status name, a short description and its colour. **Store Consignor** links to it through **Consignor Status** (consignor_status). The previous contract_status field remains synchronized for existing integrations and is hidden in Desk.

On /consignor-details, the selector hides Terminated consignors unless **Show terminated** is checked. The page shows the selected consignor's status and description above the other details. Managers can edit descriptions and colours in **Consignor Status**. Built-in names are fixed because rent and filtering rules use them.
