# OmniMart AI

Browser-first autonomous checkout prototype. The web app runs TensorFlow.js in the browser, the FastAPI service stores visits in local SQLite, and Streamlit provides store views. Online checkout uses Razorpay Standard Checkout when server credentials are configured. Start with Razorpay test keys; never put the key secret in browser code or commit it. Cash remains a manual in-store payment.

## Start the demo

1. Configure local dependencies and test payment credentials from the backend folder:

   ```powershell
   cd omnimart-phase1
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   Copy-Item .env.example .env
   notepad .env
   ```

   In Notepad, replace the placeholder Key ID and Key Secret with your Razorpay **test** credentials. Create a long random JWT secret. Save the file and close Notepad. Never commit `.env` or share its contents.

2. Start the API in that same terminal:

   ```powershell
   python -m uvicorn app.main:app --reload
   ```

   Startup creates `omnimart.db` and seeds the catalog, including a demo smartphone item so COCO-SSD's `cell phone` detection can be tested end to end. API docs are at `http://localhost:8000/docs`. The key secret remains server-side. Razorpay test mode does not debit a real account. For a published deployment, set a webhook URL at `https://YOUR_PUBLIC_HOST/api/payments/razorpay/webhook`, subscribe to `payment.captured` and `payment.failed`, and store its signing secret in the server environment. A public HTTPS deployment is needed for webhook delivery.
3. Open `http://localhost:8000/`. FastAPI serves the checkout site there (and at `/smart-checkout/`), the store webcam monitor at `http://localhost:8000/store-monitor.html`, and the recorded-footage analyser at `http://localhost:8000/cctv_analyser.html`. Camera access works on localhost. The store monitor uses a USB/webcam, detects objects locally, can scan the shopper pairing QR from the live frame, and lets an operator confirm a mapped object into that visit's cart. For a phone or another LAN device, the site must be served over HTTPS; browsers restrict camera access to secure origins such as localhost/HTTPS.
4. If payment setup still fails, open `http://localhost:8000/api/health`. Check `payment_mode`, `payment_configured`, `payment_key_id_loaded`, `payment_secret_loaded`, and `payment_key_matches_mode`. These fields reveal configuration status only, never the secret value.
5. Store workflow: open the shopper checkout on one screen/device, click **Pair store camera** to display its visit QR, then open **Store monitor** on the computer connected to the USB camera. Present the QR in the camera view or paste the token. The monitor shows the paired basket and lets staff confirm detected catalog matches into it. The QR is a short-lived bearer pairing code; the local prototype does not yet have staff accounts or role-based access.
6. Optional dashboard dependencies: `pip install -r requirements-dashboard.txt`, then run `streamlit run dashboard.py` from the repository root. Use `streamlit run omnimart-phase2/dashboard_phase2.py` for the phase-two CSV review.
7. Open `cctv_analyser.html` to upload and analyse a recording. Install `requirements-training.txt`, then use `python collect_images.py <label>` to collect training samples; press SPACE to save and Q to quit.

## Project map

- `smart-checkout/` — HTML/CSS/JS checkout with live camera, uploaded video, catalog/cart, and Razorpay Checkout integration.
- `cctv_analyser.html` — recorded video detection timeline and CSV export.
- `store-monitor.html` — live USB/webcam monitor, QR visit pairing, and operator-confirmed cart updates.
- `omnimart-phase1/app/` — FastAPI, SQLAlchemy async models, seed data, and JWT exit verification.
- `omnimart-phase2/tracker.py` — in-memory digital-twin prototype and four explainable review signals.
- `dashboard.py`, `omnimart-phase2/dashboard_phase2.py` — phase-one operations dashboard and phase-two CSV review dashboard.
- `collect_images.py` — OpenCV webcam capture organized by class label.

## API

All application routes are under `/api`. Payment uses `POST /sessions/{id}/payment/order` to create a provider order, `POST /sessions/{id}/payment/verify` to validate the checkout signature and captured payment, and `POST /payments/razorpay/webhook` for signed provider events. The old simulated `/sessions/{id}/checkout` endpoint is disabled. Session creation returns a four-hour pairing token; only its SHA-256 digest is stored. Set `OMNIMART_DATABASE_URL` to change the async SQLAlchemy URL, `OMNIMART_JWT_SECRET` to set the signing secret, and `OMNIMART_CORS_ORIGINS` to restrict CORS origins. Payment settings are `OMNIMART_PAYMENT_MODE` (`razorpay_test` or `razorpay_live`), `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET`. Secrets belong only in the server environment. Cash is manual at the store and does not issue an online exit QR. Do not enable live mode until the merchant account, test flow, webhook, refund handling, and deployment have been reviewed.

## Detection model notes

The default browser detector is COCO-SSD MobileNet v2. COCO-SSD recognizes general COCO object classes, not retail SKUs, so its item-to-product mapping is only a demonstration. Bring a custom TensorFlow.js GraphModel by entering its `model.json` URL in the checkout UI. The current adapter expects YOLOv8-style raw output shaped `[1,84,N]` or `[1,N,84]` with 640×640 input, normalized float pixels, center-xywh boxes, and 80 COCO class scores. Export a compatible model or adapt the small `yoloDetect` function for your model's input/output contract and labels. The upload analyser uses COCO-SSD and reports visible detections; it does not infer identity or prove a pickup.

## Phase-two limits

The tracker is a state/alert prototype; a person or object tracker must provide stable track IDs, zone transitions, carry/conceal actions, and product IDs. The four signals need human review and are not findings of theft. State currently lives in process memory. No face recognition or identity database is included.
