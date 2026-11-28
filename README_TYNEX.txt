TYNEX BR RANK GLORY
===================

This is the TYNEX edition of the BR Rank Glory project. Existing application routes, API endpoints, data files, and runtime behavior were intentionally preserved.

Run:
  pip install -r requirements.txt
  python app.py

Set ADMIN_PASSWORD in your hosting environment before deployment. Do not rely on the built-in fallback password.

Persistent JSON files (users, coupons, clan history, notices, glory, and device data) were retained to avoid breaking existing records and coupon codes.
