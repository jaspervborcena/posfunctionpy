# posfunctionpy

## Cloud Functions (Python)

Deployed endpoints:

- BigQuery APIs
	- get_orders_by_store_bq (asia-east1)
	- get_order_details_bq (asia-east1)
	- get_orders_by_date_bq (asia-east1)
	- get_sales_summary_details_bq (asia-east1)
	- salesSummaryDetailsProxy (asia-east1): compatibility alias for the sales summary UI
	- get_sales_summary_order_details_bq (asia-east1)
	- get_recon_summary_bq (asia-east1): invoice-level inventory exceptions by store and date range
	- get_recon_invoice_details_bq (asia-east1): item-level sales/inventory details for one reconciliation invoice
	- get_inventory_summary_bq (asia-east1): inventory-tracking rows by store and creation date range
- Firestore → BigQuery Triggers
	- sync_order_to_bigquery (asia-east1)
	- sync_order_details_to_bigquery (asia-east1)
- App Logs
	- app_logs (asia-east1): HTTP endpoint for structured UI logs
- Delivery Quotes
	- get_lalamove_quote (asia-east1): public Lalamove Philippines sandbox quote endpoint (motorcycle)
- Payments
	- paymongo_create_test_qrph (asia-east1): creates or reuses a PayMongo test-mode QR Ph payment for an order
	- paymongo_get_test_qrph_status (asia-east1): checks the current test Payment Intent status
- AI reporting
	- ai_query (asia-east1): authenticated, structured natural-language reports backed by BigQuery

See [AI reporting architecture and setup](docs/ai-reporting.md) for authorization,
supported metrics, configuration, and deployment requirements.

### Lalamove delivery quotes

Send a `POST` request to `https://asia-east1-<project-id>.cloudfunctions.net/get_lalamove_quote`
without authentication and with a JSON body containing `storeId`, optional `branchId`,
`pickupCoordinates` (`lat`/`lng`), and `destination` with an `address`
and resolved `coordinates` (`lat`/`lng`). The pickup address is loaded from the active store
or its active branch in Firestore. The function always requests the `MOTORCYCLE` service in
the Philippines sandbox and returns the quoted fee and currency. Anyone with the endpoint URL
can request a quote and consume the Lalamove sandbox quota.

Configure the `LALAMOVE_SANDBOX_API_KEY` and `LALAMOVE_SANDBOX_API_SECRET` Firebase secrets
before deploying the function. Credentials must remain in Secret Manager and are never sent
to the client.

### PayMongo test-mode QR Ph

Send a `POST` request to
`https://asia-east1-<project-id>.cloudfunctions.net/paymongo_create_test_qrph` with JSON
`{"invoiceNumber":"<receipt invoice number>"}`. To request a fresh test QR when the previous
test source has been consumed, include `"forceNew":true`. The function finds the matching order in
the `orders` collection, reads its `totalAmount`, creates a PayMongo test-mode Payment Intent
and QR Ph payment method, and returns `paymentIntentId`, `qrImageUrl`, `testUrl`, amount in
centavos, and expiry time. The UI can display the returned image directly using
`<img src="qrImageUrl">`. For example:

```javascript
const response = await fetch(
  "https://asia-east1-<project-id>.cloudfunctions.net/paymongo_create_test_qrph",
  {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ invoiceNumber }),
  }
);
const payment = await response.json();
if (!response.ok) throw new Error(payment.error || "Could not create QR payment");
setQrImageUrl(payment.qrImageUrl);
```

The client must not send an amount or API key.

The endpoint accepts only a PayMongo test secret key (`sk_test_...`) and rejects live keys.
It is public by invoice number, so anyone who knows an invoice number can request a test QR.
Invoice numbers must identify exactly one order; ambiguous matches are rejected. The endpoint
reuses an unexpired QR for that order. After authorizing through PayMongo's `testUrl`, poll
`paymongo_get_test_qrph_status` with the same invoice number. It retrieves the Payment Intent
from PayMongo and updates the order's `paymongoTestPayment.status`. The UI should show success
only when the status response has `"paid":true`. **Do not scan and pay a test QR; use `testUrl`
to simulate test outcomes.**

Example status request:

```javascript
const response = await fetch(
  "https://asia-east1-<project-id>.cloudfunctions.net/paymongo_get_test_qrph_status",
  {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ invoiceNumber }),
  }
);
const paymentStatus = await response.json();
if (!response.ok) throw new Error(paymentStatus.error || "Could not check payment status");
if (paymentStatus.paid) showPaymentSuccess();
```

Set the test secret key as a Firebase Secret in each project before deploying:

```powershell
firebase functions:secrets:set PAYMONGO_SECRET_KEY_TEST --project jasperpos-dev
firebase functions:secrets:set PAYMONGO_SECRET_KEY_TEST --project jasperpos-1dfd5
```

The endpoint only needs the test secret key because all PayMongo calls are made server-side;
the public key is not sent to or needed by the UI.

Deploy it with:

```powershell
firebase deploy --only functions:paymongo_create_test_qrph --project jasperpos-dev
firebase deploy --only functions:paymongo_create_test_qrph --project jasperpos-1dfd5
firebase deploy --only functions:paymongo_get_test_qrph_status --project jasperpos-dev
firebase deploy --only functions:paymongo_get_test_qrph_status --project jasperpos-1dfd5
```

## TODO

- [ ] Extend `get_sales_summary_bq` to accept a named period (`today`, `yesterday`, `this_week`, `last_week`, `this_month`, or `last_month`) or a custom `from`/`to` date range (`YYYY-MM-DD`). The current endpoint accepts 14-digit timestamps; standardize the date-range contract and convert calendar periods to start-inclusive/end-exclusive timestamps.
- [ ] Define the timezone used for day, week, and month boundaries.
- [ ] Preserve Firebase authentication (`Authorization: Bearer <Firebase ID token>`) and verify the caller can access the requested `storeId`.
- [ ] Query BigQuery through the server-side `get_bigquery_client()` and runtime service-account credentials; never require or expose BigQuery credentials in the request.
- [ ] Test each preset, custom ranges, invalid ranges, and authentication/store-access failures.

Docs:
- docs/cloud-logging-endpoint.md — contract, examples, and configuration for `app_logs`
- docs/uiguide.md — Angular integration guides for `get_recon_summary_bq` and `get_inventory_summary_bq`
